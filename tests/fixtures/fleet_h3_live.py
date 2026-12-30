"""Explicit isolated H3 qualification. Not a production adapter or owner service.

Private configuration comes over stdin. Never runs during test discovery.
Unknown render completion retains the fence and does not reload Strata.
"""

import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


def main():
    config = json.load(sys.stdin)
    if config.pop("authorization", None) != "3080-synthetic-h3-qualification":
        raise ValueError("explicit live qualification authorization required")
    mode = config.pop("mode")
    if mode not in ("dry-run", "render"):
        raise ValueError("invalid qualification mode")
    run = Path(__file__).absolute().parent
    root = run.parent
    if root.name != "wangp-f4cfc125" or not run.name.startswith("live-"):
        raise ValueError("isolated qualification directory required")
    if (
        json.loads((root / "hash-verification.json").read_text()).get("state")
        != "verified"
    ):
        raise ValueError("verified weights required")
    result = dict(
        stage="h3_qualification",
        mode=mode,
        generation_submitted=False,
        automatic_exclusivity_proven=False,
    )
    changed = started = terminal = False
    process = None

    def event(stage):
        with (run / "events.jsonl").open("a") as stream:
            stream.write(json.dumps({"stage": stage}) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    def api(method, path, timeout=10):
        cls = (
            http.client.HTTPConnection
            if config["scheme"] == "http"
            else http.client.HTTPSConnection
        )
        conn = cls(config["host"], config["port"], timeout=timeout)
        try:
            conn.request(
                method,
                path,
                body=b"{}" if method == "POST" else None,
                headers={
                    "Authorization": "Bearer " + config["key"],
                    "Content-Type": "application/json",
                    "Connection": "close",
                },
            )
            response = conn.getresponse()
            body = response.read(65537)
            if len(body) > 65536:
                raise ValueError("oversized control response")
            return response.status, json.loads(body)
        finally:
            conn.close()

    def prior():
        code, data = api("GET", "/v1/models")
        rows = data.get("data", [])
        if code != 200 or len(rows) != 1 or rows[0].get("id") != config["model"]:
            raise ValueError("prior model identity changed")
        return rows[0].get("status", {}).get("value")

    def quiet():
        code, data = api("GET", "/metrics")
        live = data.get("live", {})
        return (
            code == 200
            and live.get("queued") == 0
            and live.get("state") in ("idle", "unloaded")
        )

    def compute():
        response = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        return [int(line) for line in response.stdout.splitlines() if line.strip()]

    def available_mib():
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
        raise ValueError("unknown host memory")

    def stop_own():
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=10)

    try:
        if prior() != "loaded" or not quiet():
            raise ValueError("prior model not idle and loaded")
        event("unload_intent")
        changed = True
        result["unload_http"], _ = api("POST", "/unload?wait=10", 40)
        if result["unload_http"] != 200:
            raise ValueError("unload refused")
        deadline = time.monotonic() + 30
        while prior() != "unloaded" and time.monotonic() < deadline:
            time.sleep(1)
        if prior() != "unloaded" or compute():
            raise ValueError("GPU not released")
        if available_mib() < 45000:
            raise ValueError("insufficient available host RAM")
        event("unload_verified")
        (run / "config").mkdir(mode=0o700)
        (run / "output").mkdir(mode=0o700)
        # Let the vendor create its complete default configuration. A partial
        # config is not merged with vendor defaults and can fail before dry run.
        # Default checkpoint roots include ./ckpts; bind only this isolated tree.
        checkpoint_alias = root / "src/ckpts"
        if not checkpoint_alias.exists() and not checkpoint_alias.is_symlink():
            checkpoint_alias.symlink_to(root / "checkpoints", target_is_directory=True)
        if checkpoint_alias.resolve() != (root / "checkpoints").resolve():
            raise ValueError("isolated checkpoint root changed")
        request = run / "request.json"
        rows = json.loads(request.read_text())
        if (
            len(rows) != 1
            or rows[0].get("model_type") != "minimax_h3_ref2va"
            or rows[0].get("num_inference_steps") != 1
            or rows[0].get("video_length") != 107
        ):
            raise ValueError("unexpected synthetic request")
        result["request_sha256"] = hashlib.sha256(request.read_bytes()).hexdigest()
        env = {
            "HOME": str(run / "config"),
            "PATH": "/usr/bin:/bin",
            "XDG_CACHE_HOME": str(run / "cache"),
            "HF_HOME": str(root / "cache/hf"),
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "CUDA_VISIBLE_DEVICES": "0",
            "PYTHONUNBUFFERED": "1",
            "_WANGP_LAUNCH_CHILD": "initial",
        }
        command = [
            str(root / "src/.venv/bin/python"),
            "wgp.py",
            "--process",
            str(request),
            "--output-dir",
            str(run / "output"),
            "--config",
            str(run / "config"),
            "--profile",
            "4",
            "--bf16",
            "--attention",
            "sdpa",
            "--max-ram",
            "48",
            "--perc-reserved-mem-max",
            "0.10",
            "--offline",
        ]
        if mode == "dry-run":
            command.append("--dry-run")
        else:
            # Revalidate this exact synthetic payload before every render.
            # A passing older payload is never reused as launch approval.
            event("vendor_validation_intent")
            validation = subprocess.run(
                command + ["--dry-run"],
                cwd=root / "src",
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=180,
            )
            validation_text = validation.stdout + validation.stderr
            (run / "validation.log").write_text(validation_text)
            result["dry_run_passed"] = (
                validation.returncode == 0 and "1/1 task(s) valid." in validation_text
            )
            if not result["dry_run_passed"]:
                raise ValueError("exact render payload rejected by vendor dry run")
        if prior() != "unloaded" or compute():
            raise ValueError("GPU not released")
        if available_mib() < 45000:
            raise ValueError("insufficient available host RAM")
        event("worker_intent")
        with (run / "worker.log").open("x") as log:
            process = subprocess.Popen(
                command,
                cwd=root / "src",
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        started = True
        result["generation_submitted"] = mode == "render"
        deadline = time.monotonic() + (180 if mode == "dry-run" else 1800)
        while process.poll() is None:
            if time.monotonic() > deadline:
                result["abort_reason"] = "qualification_timeout"
                stop_own()
                break
            if available_mib() < 12000:
                result["abort_reason"] = "host_ram_guard"
                stop_own()
                break
            time.sleep(0.25)
        result["worker_exit_code"] = process.poll()
        text = (run / "worker.log").read_text(errors="replace")
        if mode == "dry-run":
            result["dry_run_passed"] = (
                process.returncode == 0 and "1/1 task(s) valid." in text
            )
        if mode == "render":
            marker = re.search(r"Queue completed: ([01])/1 tasks", text)
            terminal = (
                marker is not None
                and "skipped" not in marker.group(0)
                and "abort_reason" not in result
            )
            result["backend_terminal_observed"] = terminal
            result["backend_completed_jobs"] = int(marker.group(1)) if marker else None
            if terminal and process.returncode == 0 and marker.group(1) == "1":
                paths = list((run / "output").glob("*.mp4"))
                if (
                    len(paths) != 1
                    or paths[0].is_symlink()
                    or not 12 <= paths[0].stat().st_size <= 64 * 1024 * 1024
                ):
                    raise ValueError("missing or invalid video batch")
                video = paths[0]
                probe = subprocess.run(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-show_entries",
                        "stream=codec_type,width,height,nb_frames,duration:format=duration",
                        "-of",
                        "json",
                        str(video),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=True,
                )
                media = json.loads(probe.stdout)
                streams = media.get("streams", [])
                videos = [s for s in streams if s.get("codec_type") == "video"]
                audios = [s for s in streams if s.get("codec_type") == "audio"]
                duration = float(media.get("format", {}).get("duration", 0))
                if (
                    len(videos) != 1
                    or len(audios) != 1
                    or not 0 < duration <= 10
                    or videos[0].get("width", 0) * videos[0].get("height", 0)
                    > 1024 * 1024
                ):
                    raise ValueError("unexpected synthetic media layout")
                subprocess.run(
                    [
                        "ffmpeg",
                        "-nostdin",
                        "-v",
                        "error",
                        "-i",
                        str(video),
                        "-f",
                        "null",
                        "-",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=30,
                    check=True,
                )
                result["artifact"] = dict(
                    name=video.name,
                    size=video.stat().st_size,
                    sha256=hashlib.sha256(video.read_bytes()).hexdigest(),
                    duration_seconds=duration,
                    width=videos[0]["width"],
                    height=videos[0]["height"],
                    audio_streams=len(audios),
                )
        result["state"] = (
            "passed"
            if (mode == "dry-run" and result["dry_run_passed"])
            or (mode == "render" and terminal and result.get("artifact") is not None)
            else "failed"
        )
    except Exception as exc:
        result.update(state="failed", error_type=type(exc).__name__)
        known_reasons = {
            "insufficient available host RAM",
            "GPU not released",
            "prior model not idle and loaded",
            "unexpected synthetic request",
            "missing or invalid video batch",
            "unexpected synthetic media layout",
        }
        if str(exc) in known_reasons:
            result["reason"] = str(exc)
    finally:
        cleanup_ok = True
        try:
            stop_own()
        except (OSError, subprocess.SubprocessError) as exc:
            cleanup_ok = False
            result.update(
                state="failed",
                cleanup_error_type=type(exc).__name__,
                execution_unknown=True,
            )
        safe = cleanup_ok and (not started or mode == "dry-run" or terminal)
        if changed and safe:
            try:
                if compute():
                    raise ValueError("GPU resources still resident")
                if prior() == "unloaded" and quiet():
                    event("restore_intent")
                    result["load_http"], _ = api("POST", "/load", 90)
                result["restored_verified"] = prior() == "loaded"
            except Exception as exc:
                result.update(
                    restored_verified=False, restore_error_type=type(exc).__name__
                )
        elif changed:
            result.update(restored_verified=False, execution_unknown=True)
            event("unknown_execution_fenced_no_restore")
        with (run / "result.json").open("x") as stream:
            json.dump(result, stream)
            stream.flush()
            os.fsync(stream.fileno())
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()

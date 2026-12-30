"""Authorized 3080 qualification supervisor; NEVER run via unit-test discovery.

Inputs come through private stdin, not command arguments; credentials are not
persisted. This is a manual test window, not enforceable host-wide authority.
Only the isolated ACE process started here is stopped. Unknown task execution
keeps it running and prevents restore. Requires explicit live authorization.
"""

import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time


def main():
    config = json.load(sys.stdin)
    if config.pop("authorization", None) != "3080-synthetic-qualification":
        raise ValueError("explicit live qualification authorization required")
    run = Path(__file__).absolute().parent
    root = run.parent
    if root.name != "ace-step-1.5-6d467e4b" or not run.name.startswith("live-"):
        raise ValueError("isolated qualification directory required")
    result = dict(
        stage="live_ace_generation",
        automatic_exclusivity_proven=False,
        generation_submitted=False,
        service_restarted=False,
    )
    proc = None
    changed = False
    terminal = False
    task = None
    endpoint_port = None

    def event(stage):
        with (run / "events.jsonl").open("a") as stream:
            stream.write(json.dumps({"stage": stage}) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    def api(method, path, timeout=10, ace=False):
        host = "127.0.0.1" if ace else config["host"]
        port = endpoint_port if ace else config["port"]
        cls = (
            http.client.HTTPConnection
            if ace or config["scheme"] == "http"
            else http.client.HTTPSConnection
        )
        conn = cls(host, port, timeout=timeout)
        try:
            headers = {"Connection": "close", "Content-Type": "application/json"}
            if not ace:
                headers["Authorization"] = "Bearer " + config["key"]
            conn.request(
                method, path, body=b"{}" if method == "POST" else None, headers=headers
            )
            response = conn.getresponse()
            body = response.read(65537)
            if len(body) > 65536:
                raise ValueError("oversize response")
            return response.status, json.loads(body)
        finally:
            conn.close()

    def prior_state():
        code, data = api("GET", "/v1/models")
        rows = data.get("data", [])
        if code != 200 or len(rows) != 1 or rows[0].get("id") != config["model"]:
            raise ValueError("prior model identity changed")
        return rows[0].get("status", {}).get("value")

    def quiescent():
        code, data = api("GET", "/metrics")
        live = data.get("live", {})
        return (
            code == 200
            and live.get("state") in ("idle", "unloaded")
            and live.get("queued") == 0
        )

    def compute():
        query = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        return [int(line.strip()) for line in query.stdout.splitlines() if line.strip()]

    try:
        if prior_state() != "loaded" or not quiescent():
            raise ValueError("prior model not loaded and idle")
        event("unload_intent")
        changed = True
        code, _ = api("POST", "/unload?wait=10", 40)
        result["unload_http"] = code
        if code != 200:
            raise ValueError("unload refused")
        deadline = time.monotonic() + 30
        while prior_state() != "unloaded" and time.monotonic() < deadline:
            time.sleep(1)
        if prior_state() != "unloaded" or compute():
            raise ValueError("card not released")
        event("unload_verified")
        checkpoint = root / "src/checkpoints"
        if not checkpoint.exists():
            checkpoint.symlink_to(root / "checkpoints", target_is_directory=True)
        if checkpoint.resolve() != (root / "checkpoints").resolve():
            raise ValueError("checkpoint identity changed")
        env = {
            "HOME": str(run / "server-home"),
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(root / "src"),
            "XDG_CACHE_HOME": str(run / "cache"),
            "HF_HOME": str(root / "hf-cache"),
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
            "CUDA_VISIBLE_DEVICES": "0",
            "ACESTEP_CONFIG_PATH": "acestep-v15-turbo",
            "ACESTEP_INIT_LLM": "true",
            "ACESTEP_LM_MODEL_PATH": "acestep-5Hz-lm-0.6B",
            "ACESTEP_LM_BACKEND": "pt",
            "ACESTEP_OFFLOAD_TO_CPU": "true",
            "ACESTEP_USE_FLASH_ATTENTION": "false",
            "ACESTEP_NO_INIT": "false",
            "ACESTEP_TMPDIR": str(run / "scratch"),
            "PYTHONUNBUFFERED": "1",
        }
        (run / "server-home").mkdir(mode=0o700)
        app_source = """from acestep.api_server import create_app
from fastapi import HTTPException
app=create_app()
@app.get("/cesar_qualification/{task}")
def observe(task: str):
 record=app.state.job_store.get(task)
 if record is None: raise HTTPException(status_code=404)
 return {"task_id":record.job_id,"status":record.status,"finished":record.finished_at is not None}
"""
        (run / "qualification_app.py").write_text(app_source)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(16)
        endpoint_port = sock.getsockname()[1]
        with (run / "server.log").open("x") as log:
            proc = subprocess.Popen(
                [
                    str(root / "src/.venv/bin/python"),
                    "-m",
                    "uvicorn",
                    "--app-dir",
                    str(run),
                    "qualification_app:app",
                    "--fd",
                    str(sock.fileno()),
                    "--log-level",
                    "warning",
                ],
                cwd=root / "src",
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                pass_fds=(sock.fileno(),),
                start_new_session=True,
            )
        sock.close()
        deadline = time.monotonic() + 240
        ready = False
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                code, _ = api("GET", "/health", ace=True)
                if code == 200:
                    ready = True
                    break
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(1)
        if not ready or prior_state() != "unloaded":
            raise ValueError("ACE startup failed or inference reloaded")
        if any(pid != proc.pid for pid in compute()):
            raise ValueError("unexpected compute process")
        os.environ["HOME"] = str(run / "client-home")
        (run / "client-home").mkdir(mode=0o700)
        os.environ["CESAR_QUALIFICATION_ACE"] = "http://127.0.0.1:" + str(endpoint_port)
        sys.path.insert(0, str(run / "modules"))
        import fleet
        from fleet_endpoint import bind
        from fleet_ace_generate import generate

        # This inventory is real; no patched GPU telemetry in the live trial.
        fleet.register("qualification", None, None, ["ace-step"], True)
        bind(
            "qualification-ace",
            "qualification",
            fleet.read_node("qualification"),
            "ace-step",
            "acestep-v15-turbo",
            "CESAR_QUALIFICATION_ACE",
            apply=True,
        )
        for name in ("state", "output"):
            (run / name).mkdir(mode=0o700)
        request = run / "request.json"
        request.write_text(
            json.dumps(
                dict(
                    model="acestep-v15-turbo",
                    prompt="A simple quiet instrumental sine-like synthesizer melody, no vocals, synthetic technical test",
                    lyrics="[Instrumental]",
                    audio_duration=10,
                    batch_size=1,
                    seed=12345,
                )
            )
        )
        event("generation_intent")
        response = generate(
            "qualification-ace",
            "acestep-v15-turbo",
            "synthetic",
            request,
            run / "state",
            run / "output",
            "synthetic",
            apply=True,
        )
        result["generation_submitted"] = response.get("submitted", False)
        if "error" in response:
            result["workflow_stage_error"] = response["error"]
        receipt = run / "state/synthetic.task.json"
        if not receipt.is_file():
            if (run / "state/synthetic.intent.json").exists():
                result["execution_unknown"] = True
            raise ValueError("no task receipt")
        task = json.loads(receipt.read_text())["task_id"]
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline and proc.poll() is None:
            code, evidence = api("GET", "/cesar_qualification/" + task, ace=True)
            if (
                code == 200
                and evidence.get("task_id") == task
                and evidence.get("finished") is True
                and evidence.get("status") in ("succeeded", "failed")
            ):
                terminal = True
                result["backend_terminal"] = evidence["status"]
                event("backend_terminal_verified")
                break
            time.sleep(2)
        if not terminal:
            result["execution_unknown"] = True
            raise ValueError("terminal execution unconfirmed")
        if response.get("state") != "downloaded":
            response = generate(
                "qualification-ace",
                "acestep-v15-turbo",
                "synthetic",
                request,
                run / "state",
                run / "output",
                "synthetic",
                resume=True,
            )
        result["artifact_state"] = response.get("state")
        result["files"] = response.get("files", [])
        result["state"] = (
            "passed"
            if response.get("state") == "downloaded"
            and result["backend_terminal"] == "succeeded"
            else "failed"
        )
    except Exception as exc:
        result.update(state="failed", error_type=type(exc).__name__)
    finally:
        safe_to_restore = not result.get("execution_unknown")
        if proc is not None and safe_to_restore:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=10)
            result["own_server_reaped"] = proc.poll() is not None
        if changed and safe_to_restore:
            try:
                if compute():
                    raise ValueError("GPU resources still resident")
                if prior_state() == "unloaded" and quiescent():
                    event("restore_intent")
                    result["load_http"], _ = api("POST", "/load", 90)
                result["restored_verified"] = prior_state() == "loaded"
                event(
                    "restore_verified"
                    if result["restored_verified"]
                    else "restore_unconfirmed"
                )
            except Exception as exc:
                result.update(
                    restored_verified=False, restore_error_type=type(exc).__name__
                )
        elif changed:
            result["restored_verified"] = False
            event("unknown_execution_fenced_no_restore")
        with (run / "result.json").open("x") as stream:
            json.dump(result, stream)
            stream.flush()
            os.fsync(stream.fileno())
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()

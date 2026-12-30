"""Explicit manual window for live qualification of the direct H3 adapter.

No production deployment. Private credentials supplied over stdin and not saved.
Uncertain direct execution does not authorize model restore or replay.
"""

import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


SCRIPT_SHA256 = "47442e8ab41660552b856377e76669afe09070c0491bd1e0560ae6642beac1dc"
REQUEST_SHA256 = "37394050d5cf0588714ef4766e78136f541eaf5858f18884351f90a46d27ae8a"


def qualification_request(original, *, historical_v2=False):
    """Only the fresh listener trial is accepted by main; v2 is for auditing."""
    if (
        hashlib.sha256(original).hexdigest()
        != "59de1fad4b98ea55bde2334c1f4db79496a333a1549c32397b7aecefb3683412"
    ):
        raise ValueError("unexpected fixture")
    rows = json.loads(original)
    if historical_v2:
        rows[0].update(
            seed=20261230,
            num_inference_steps=2,
            output_filename="synthetic-window-v2.mp4",
        )
    else:
        rows[0].update(
            seed=20261231,
            num_inference_steps=3,
            output_filename="synthetic-listener-v3.mp4",
        )
    return json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()


def _process(pid):
    proc = Path("/proc") / str(pid)
    if proc.stat().st_uid != os.getuid():
        raise ValueError("unexpected process owner")
    fields = (proc / "stat").read_text().rsplit(") ", 1)[1].split()
    exe = proc / "exe"
    info = exe.stat()
    return (
        int(fields[1]),
        int(fields[19]),
        (info.st_dev, info.st_ino, exe.resolve(strict=True).name),
    )


def _listener(port):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("explicit local listener port required")
    result = subprocess.run(
        ["ss", "-H", "-lntp", f"sport = :{port}"],
        capture_output=True,
        text=True,
        check=True,
        timeout=5,
    )
    rows = result.stdout.splitlines()
    owners = re.findall(r"pid=([0-9]+),", result.stdout)
    if len(rows) != 1 or len(owners) != 1:
        raise ValueError("one unambiguous service listener required")
    pid = int(owners[0])
    return (pid, *_process(pid)[1:])


def resident_identity(port, workers):
    """A reload may spawn a different child. Pin its binary and stable parent."""
    if len(workers) != 1:
        raise ValueError("exactly one GPU worker required")
    service = _listener(port)
    parent, _, exe = _process(workers[0])
    if parent != service[0] or exe[2] != "strata" or _listener(port) != service:
        raise ValueError("GPU worker cannot be attributed to the stable listener")
    return service, exe


def main():
    config = json.load(sys.stdin)
    if config.pop("authorization", None) != "3080-direct-h3-qualification":
        raise ValueError("explicit qualification authorization required")
    run = Path(__file__).absolute().parent
    root = run.parent
    if root.name != "wangp-f4cfc125" or not run.name.startswith("direct-live-"):
        raise ValueError("isolated qualification directory required")
    if (
        json.loads((root / "hash-verification.json").read_text()).get("state")
        != "verified"
    ):
        raise ValueError("verified model weights required")
    result = dict(
        stage="direct_h3_live",
        automatic_exclusivity_proven=False,
        generation_submitted=False,
    )
    changed = False
    safe = False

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
            return response.status, json.loads(response.read(65536))
        finally:
            conn.close()

    def prior():
        code, data = api("GET", "/v1/models")
        rows = data.get("data", [])
        if code != 200 or len(rows) != 1 or rows[0].get("id") != config["model"]:
            raise ValueError("prior model changed")
        return rows[0].get("status", {}).get("value")

    def quiet(expected):
        code, data = api("GET", "/metrics")
        live = data.get("live", {})
        return (
            code == 200
            and type(live.get("queued")) is int
            and live["queued"] == 0
            and live.get("state") == expected
        )

    def inventory():
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=uuid", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        rows = proc.stdout.splitlines()
        if len(rows) != 1:
            raise ValueError("one qualified GPU required")
        return rows[0].strip()

    def compute():
        proc = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        return [int(line) for line in proc.stdout.splitlines() if line.strip()]

    def capacity():
        from fleet_node import sample, valid_device

        devices = sample().get("gpus", {})
        device = devices.get(gpu)
        if (
            set(devices) != {gpu}
            or not valid_device(gpu, device)
            or device["ticket"]
            or device["pids"]
            or device["free_mib"] < 15640
        ):
            raise ValueError("prior model reload capacity not established")
        return device["free_mib"]

    try:
        for name in ("state", "output"):
            (run / name).mkdir(mode=0o700)
        sys.path.insert(0, str(run / "modules"))
        from fleet_h3_direct import run_h3
        from fleet_window_log import ManualWindow, binding_digest

        gpu = inventory()
        runtime = root / "src"
        if (
            gpu != config["gpu"]
            or hashlib.sha256((run / "request.json").read_bytes()).hexdigest()
            != REQUEST_SHA256
        ):
            raise ValueError("unexpected qualification GPU or input")
        args = (
            runtime,
            SCRIPT_SHA256,
            gpu,
            "synthetic",
            run / "request.json",
            run / "state",
            run / "output",
        )
        preview = run_h3(*args)
        if preview.get("state") != "preview":
            result["preflight_error"] = preview.get("error", "invalid preview")
            raise ValueError("adapter preflight failed")
        if (
            prior() != "loaded"
            or not quiet("idle")
            or compute() != [config["resident_pid"]]
        ):
            raise ValueError("prior model not idle and loaded")
        original = resident_identity(config["port"], [config["resident_pid"]])
        # One stable private ledger for all direct qualification windows in
        # this isolated installation, never one ledger per invocation.
        ledger = root / "manual-windows"
        ledger.mkdir(mode=0o700, exist_ok=True)
        binding = binding_digest(
            model=config["model"],
            service=json.dumps(
                [config["scheme"], config["host"], config["port"], original]
            ),
            request=REQUEST_SHA256,
            script=SCRIPT_SHA256,
            execution=run.name,
        )
        window = ManualWindow(
            ledger, gpu, run.name.removeprefix("direct-live-"), binding
        )
        if (
            _listener(config["port"]) != original[0]
            or compute() != [config["resident_pid"]]
            or prior() != "loaded"
            or not quiet("idle")
        ):
            raise ValueError("pre-window identity or load changed")
        window.record("unload_intent")
        changed = True
        result["unload_http"], _ = api("POST", "/unload?wait=10", 40)
        if result["unload_http"] != 200:
            raise ValueError("unload refused")
        deadline = time.monotonic() + 30
        while prior() != "unloaded" and time.monotonic() < deadline:
            time.sleep(1)
        if (
            prior() != "unloaded"
            or not quiet("unloaded")
            or inventory() != gpu
            or _listener(config["port"]) != original[0]
            or compute()
        ):
            raise ValueError("GPU not released")
        window.record("unloaded")
        result["before_media_free_mib"] = capacity()
        window.record("media_intent")
        result["generation_submitted"] = None
        applied = run_h3(*args, apply=True, timeout=1800)
        result["adapter_state"] = applied.get("state")
        result["generation_submitted"] = applied.get("started")
        if (
            applied.get("state") in ("verified", "failed")
            and applied.get("started") is True
        ):
            terminal = (run / "state/synthetic.terminal.json").read_bytes()
            record = json.loads(terminal)
            expected = "completed" if applied["state"] == "verified" else "failed"
            if (
                record.get("state") != expected
                or record.get("started") is not True
                or record.get("intent_digest")
                != hashlib.sha256(
                    (run / "state/synthetic.intent.json").read_bytes()
                ).hexdigest()
            ):
                raise ValueError("terminal binding mismatch")
            window.record(
                "media_terminal", evidence=hashlib.sha256(terminal).hexdigest()
            )
            safe = True
        elif (
            applied.get("state") in ("unavailable", "rejected")
            and applied.get("started") is False
        ):
            window.record("not_submitted")
            safe = True
        if applied.get("state") == "verified":
            resumed = run_h3(*args, resume=True)
            result["resume_verified"] = (
                resumed.get("state") == "verified"
                and resumed.get("started") is False
                and all(
                    resumed[k] == applied[k] for k in ("artifact", "sha256", "size")
                )
            )
            result["artifact"] = {
                key: applied[key] for key in ("artifact", "sha256", "size")
            }
            result["state"] = "passed" if result["resume_verified"] else "failed"
        else:
            result.update(
                state="failed", adapter_error=applied.get("error", "no verified result")
            )
    except Exception as exc:
        result.update(state="failed", error_type=type(exc).__name__)
    finally:
        if changed and safe:
            try:
                if (
                    inventory() != gpu
                    or compute()
                    or _listener(config["port"]) != original[0]
                ):
                    raise ValueError("GPU changed or still occupied")
                if prior() == "unloaded" and quiet("unloaded"):
                    result["before_restore_free_mib"] = capacity()
                    window.record("resources_free")
                    window.record("restore_intent")
                    result["load_http"], _ = api("POST", "/load", 90)
                workers = compute()
                result["restored_verified"] = (
                    result.get("load_http") == 200
                    and prior() == "loaded"
                    and quiet("idle")
                    and inventory() == gpu
                    and resident_identity(config["port"], workers) == original
                    and compute() == workers
                )
                if result["restored_verified"]:
                    result["worker_pid_rotated"] = workers != [config["resident_pid"]]
                    result["listener_and_worker_binary_matched"] = True
                    window.record("restored")
            except Exception as exc:
                result.update(
                    restored_verified=False, restore_error_type=type(exc).__name__
                )
        elif changed:
            result.update(restored_verified=False, execution_unknown=True)
        result["window_fenced"] = changed and not result.get("restored_verified", False)
        if not result.get("restored_verified"):
            result["state"] = "failed"
        with (run / "result.json").open("x") as stream:
            json.dump(result, stream)
            stream.flush()
            os.fsync(stream.fileno())
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()

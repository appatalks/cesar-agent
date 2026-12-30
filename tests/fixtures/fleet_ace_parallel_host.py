"""Explicit two-host synthetic ACE test supervisor, not a production service.

Private stdin config; no credentials saved. One pinned request per server.
Unknown execution leaves its own server and window fenced, with no restore.
"""

import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

APP = """import hashlib, json, os, subprocess, threading
from pathlib import Path
from fastapi.responses import JSONResponse
from acestep.api_server import create_app
app=create_app()
root=Path(__file__).parent
policy=json.loads((root/'policy.json').read_text())
mutex=threading.Lock()
submitted=False
@app.middleware("http")
async def one_request(request,call_next):
 global submitted
 if request.method=="POST" and request.url.path=="/release_task":
  body=await request.body()
  with mutex:
   if submitted or hashlib.sha256(body).hexdigest()!=policy['request_sha256'] or not (root/'armed').is_file():
    return JSONResponse({'error':'qualification request refused'},status_code=409)
   with (root/'server-submission.json').open('x') as f:
    json.dump({'sha256':hashlib.sha256(body).hexdigest()},f);f.flush();os.fsync(f.fileno())
   submitted=True
 return await call_next(request)
@app.get('/cesar_qualification')
def observe():
 store=app.state.job_store
 with store._lock:
  rows=[dict(task_id=r.job_id,status=r.status,started=r.started_at,finished=r.finished_at) for r in store._jobs.values()]
 smi=subprocess.check_output(['nvidia-smi','--query-compute-apps=gpu_uuid,pid','--format=csv,noheader,nounits'],timeout=5,text=True)
 devices=[x.split(',')[0].strip() for x in smi.splitlines() if int(x.split(',')[1])==os.getpid()]
 return {'jobs':rows,'submitted':submitted,'gpu_bound':devices==[policy['gpu']]}
"""


def main():
    os.umask(0o077)
    config = json.load(sys.stdin)
    if config.pop("authorization", None) != "5070-3080-synthetic-ace-wave":
        raise ValueError("explicit two-GPU authorization required")
    run = Path(__file__).absolute().parent
    root = run.parent
    if (
        root != Path.home() / ".local/share/cesar-fleet/ace-step-1.5-6d467e4b"
        or not run.name.startswith("wave-live-")
    ):
        raise ValueError("isolated test root required")
    sys.path.insert(0, str(run / "modules"))
    from fleet_strata_guard import resident_identity, listener, require_quiet, _process
    from fleet_window_log import ManualWindow, binding_digest
    from fleet_artifact import create_private
    from fleet_state import PrivateDirectory

    def save(name, data):
        with PrivateDirectory(run) as directory:
            create_private(directory, name, json.dumps(data, sort_keys=True).encode())

    def api(path, method="GET", ace=False):
        cls = (
            http.client.HTTPConnection
            if ace or config["scheme"] == "http"
            else http.client.HTTPSConnection
        )
        conn = cls(
            "127.0.0.1" if ace else config["host"],
            port if ace else config["port"],
            timeout=90 if method == "POST" else 8,
        )
        try:
            headers = {"Connection": "close", "Content-Type": "application/json"}
            if not ace:
                headers["Authorization"] = "Bearer " + config["key"]
            conn.request(
                method, path, body=b"{}" if method == "POST" else None, headers=headers
            )
            reply = conn.getresponse()
            body = reply.read(524289)
            if reply.status != 200 or len(body) > 524288:
                raise ValueError("API reply failed")
            return json.loads(body)
        finally:
            conn.close()

    def model():
        rows = api("/v1/models")["data"]
        if len(rows) != 1 or rows[0]["id"] != config["model"]:
            raise ValueError("prior pin changed")
        return rows[0]["status"]["value"]

    def devices():
        rows = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=uuid,memory.free",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=6,
        ).splitlines()
        if len(rows) != 1 or rows[0].split(",")[0] != config["gpu"]:
            raise ValueError("GPU changed")
        processes = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-compute-apps=gpu_uuid,pid,used_memory",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=6,
        ).splitlines()
        result = {}
        for row in processes:
            gpu, pid, mib = map(str.strip, row.split(","))
            if gpu != config["gpu"]:
                raise ValueError("other compute GPU")
            result[int(pid)] = int(mib)
        for baseline in config["preserved"]:
            pid = baseline["pid"]
            if (
                pid not in result
                or result[pid] > 100
                or json.loads(json.dumps(_process(pid))) != baseline["identity"]
            ):
                raise ValueError("preserved terminal changed")
            del result[pid]
        return result, int(rows[0].split(",")[1])

    proc = None
    changed = False
    settled = False
    port = None
    window = None
    result = dict(state="failed", automatic_exclusivity_proven=False)
    try:
        if model() != "loaded":
            raise ValueError("original model not loaded")
        instance = require_quiet(api("/v1/telemetry"))
        pids, _ = devices()
        if list(pids) != [config["resident_pid"]]:
            raise ValueError("unrelated workload")
        original = resident_identity(config["port"], list(pids))
        ledger = root / "parallel-windows"
        ledger.mkdir(mode=0o700, exist_ok=True)
        pin = hashlib.sha256(
            (root / "src/acestep/api_server.py").read_bytes()
        ).hexdigest()
        if pin != config["script_sha256"]:
            raise ValueError("runtime changed")
        binding = binding_digest(
            model=config["model"],
            service=json.dumps([config["host"], config["port"], original, instance]),
            request=config["request_sha256"],
            script=pin,
            execution=run.name,
        )
        window = ManualWindow(
            ledger, config["gpu"], run.name.removeprefix("wave-live-"), binding
        )
        require_quiet(api("/v1/telemetry"), instance)
        window.record("unload_intent")
        changed = True
        api("/unload?wait=10", "POST")
        if (
            model() != "unloaded"
            or devices()[0]
            or listener(config["port"]) != original[0]
        ):
            raise ValueError("GPU not released")
        require_quiet(api("/v1/telemetry"), instance)
        if devices()[1] < 13000:
            raise ValueError("not enough free VRAM")
        window.record("unloaded")
        save(
            "policy.json",
            dict(request_sha256=config["request_sha256"], gpu=config["gpu"]),
        )
        (run / "qualification_app.py").write_text(APP)
        for path in ("home", "cache", "scratch"):
            (run / path).mkdir(mode=0o700)
        env = dict(
            HOME=str(run / "home"),
            PATH="/usr/bin:/bin",
            PYTHONPATH=str(root / "src"),
            XDG_CACHE_HOME=str(run / "cache"),
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
            CUDA_VISIBLE_DEVICES=config["gpu"],
            ACESTEP_CONFIG_PATH="acestep-v15-turbo",
            ACESTEP_INIT_LLM="true",
            ACESTEP_LM_MODEL_PATH="acestep-5Hz-lm-0.6B",
            ACESTEP_LM_BACKEND="pt",
            ACESTEP_OFFLOAD_TO_CPU="true",
            ACESTEP_USE_FLASH_ATTENTION="false",
            ACESTEP_NO_INIT="false",
            ACESTEP_TMPDIR=str(run / "scratch"),
            PYTHONUNBUFFERED="1",
            PYTHONDONTWRITEBYTECODE="1",
        )
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(16)
        port = sock.getsockname()[1]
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
        deadline = time.monotonic() + 300
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                inventory = api("/v1/model_inventory", ace=True)
                if any(
                    r["name"] == "acestep-v15-turbo" and r["is_loaded"]
                    for r in inventory["data"]["models"]
                ):
                    break
            except (OSError, ValueError, KeyError, http.client.HTTPException):
                pass
            time.sleep(1)
        else:
            raise ValueError("ACE not ready")
        if model() != "unloaded" or any(pid != proc.pid for pid in devices()[0]):
            raise ValueError("unrelated workload or automatic reload")
        window.record("media_intent")
        save("ready.json", dict(port=port, gpu=config["gpu"], server_pid=proc.pid))
        deadline = time.monotonic() + 1200
        while proc.poll() is None and time.monotonic() < deadline:
            status = api("/cesar_qualification", ace=True)
            if len(status["jobs"]) > 1:
                raise ValueError("unexpected extra job")
            if (
                status["jobs"]
                and status["jobs"][0]["finished"] is not None
                and status["jobs"][0]["status"] in ("succeeded", "failed")
            ):
                save("terminal.json", status)
                window.record(
                    "media_terminal",
                    evidence=hashlib.sha256(
                        (run / "terminal.json").read_bytes()
                    ).hexdigest(),
                )
                settled = True
                result["backend_terminal"] = status["jobs"][0]["status"]
                # Leave the real endpoint available for the approved collector.
                while not (run / "collected").is_file() and time.monotonic() < deadline:
                    time.sleep(1)
                result["collected_ack"] = (run / "collected").is_file()
                result["state"] = (
                    "passed"
                    if result["collected_ack"]
                    and result["backend_terminal"] == "succeeded"
                    else "failed"
                )
                break
            if (
                (run / "abort-before-submit").is_file()
                and not (run / "armed").exists()
                and not status["submitted"]
                and not status["jobs"]
            ):
                window.record("not_submitted")
                settled = True
                break
            time.sleep(0.5)
    except Exception as exc:
        result["error_type"] = type(exc).__name__
    finally:
        # Before exposing ready.json the endpoint has no external submitter.
        safe = settled or not (run / "ready.json").exists()
        if proc is not None and safe:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=10)
                result["own_server_reaped"] = True
            except Exception as exc:
                safe = False
                result["cleanup_error_type"] = type(exc).__name__
        if changed and safe:
            try:
                if not settled:
                    # Only a recorded unloaded window with no external exposure.
                    from fleet_window_log import status as window_status

                    if window_status(ledger, config["gpu"])["stage"] not in (
                        "unloaded",
                        "media_intent",
                    ):
                        raise ValueError("unfinished unload or launch")
                    window.record("not_submitted")
                if (
                    devices()[0]
                    or devices()[1] < 13000
                    or model() != "unloaded"
                    or listener(config["port"]) != original[0]
                ):
                    raise ValueError("restore gate blocked")
                require_quiet(api("/v1/telemetry"), instance)
                window.record("resources_free")
                window.record("restore_intent")
                api("/load", "POST")
                pids, _ = devices()
                if (
                    model() != "loaded"
                    or resident_identity(config["port"], list(pids)) != original
                ):
                    raise ValueError("restore identity mismatch")
                require_quiet(api("/v1/telemetry"), instance)
                window.record("restored")
                result["restored_verified"] = True
            except Exception as exc:
                result.update(
                    restored_verified=False, restore_error_type=type(exc).__name__
                )
        if not result.get("restored_verified"):
            result.update(state="failed", window_fenced=changed)
        else:
            result["window_fenced"] = False
        save("result.json", result)
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()

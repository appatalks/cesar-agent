"""Disposable native-HTTP gate test using exact vendor source and MockEngine.

Only explicitly staged source is modified. No real config, engine or GPU use.
"""

import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time


def main():
    p = json.load(sys.stdin)
    if p.pop("authorization", None) != "native-strata-cpu-fixture":
        raise ValueError("explicit fixture authorization required")
    sys.path.insert(0, p["tools"])
    from fleet_strata_patch import patch_source
    from fleet_strata_native import NativeWindow
    from fleet_window_log import ManualWindow

    root = Path(p["root"])
    if root.resolve() != root or not root.name.startswith("native-cpu-"):
        raise ValueError("private fixture root required")
    os.umask(0o077)
    runtime = root / "runtime"
    shutil.copytree(
        p["source"], runtime, ignore=shutil.ignore_patterns("__pycache__", "python")
    )
    (runtime / "python").symlink_to(
        Path(p["source"]) / "python", target_is_directory=True
    )
    (runtime / "serve/server.py").write_bytes(
        patch_source((runtime / "serve/server.py").read_bytes())
    )
    gpu = "GPU-00000000-0000-0000-0000-000000000099"
    ledger = root / "ledger"
    ledger.mkdir(mode=0o700)
    baseline = ManualWindow(ledger, gpu, "b" * 32, "c" * 64)
    for stage in (
        "unload_intent",
        "unloaded",
        "not_submitted",
        "resources_free",
        "restore_intent",
        "restored",
    ):
        baseline.record(stage)
    (runtime / "serve/cesar_native.py").write_text(
        "import sys\nsys.path.insert(0, "
        + repr(p["tools"])
        + ")\nfrom fleet_strata_native import Gate\nGATE = Gate("
        + repr(str(ledger))
        + ", "
        + repr(gpu)
        + ")\n"
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    env = dict(
        HOME=str(root),
        PATH="/usr/bin:/bin",
        CUDA_VISIBLE_DEVICES="",
        PYTHONDONTWRITEBYTECODE="1",
        STRATA_BLOCKING_CONSOLE="1",
    )
    command = [
        p["python"],
        "-B",
        str(runtime / "serve/server.py"),
        "--engine",
        "mock",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--tokenizer",
        str(root / "absent-tokenizer"),
        "--script",
        "READY",
        "--offline",
        "--api-key",
        "synthetic-native-only",
    ]

    def api(path, method="GET", payload=None, token=None, auth=True):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            headers = {
                "Content-Type": "application/json",
                "Connection": "close",
                "Authorization": "Bearer synthetic-native-only" if auth else "wrong",
            }
            if token:
                headers["X-Cesar-Window"] = token
            conn.request(
                method,
                path,
                body=json.dumps(payload).encode() if payload is not None else None,
                headers=headers,
            )
            r = conn.getresponse()
            return r.status, json.loads(r.read(65536))
        finally:
            conn.close()

    proc = None
    window = None
    result = dict(
        state="failed", real_engine_used=False, production_service_changed=False
    )
    try:
        with (root / "server.log").open("x") as log:
            proc = subprocess.Popen(
                command,
                cwd=runtime,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        deadline = time.monotonic() + 25
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                code, status = api("/cesar/fleet/status")
                if code == 200:
                    break
            except (OSError, ValueError, http.client.HTTPException):
                pass
            time.sleep(0.1)
        else:
            raise ValueError("mock server startup failed")
        code, models = api("/v1/models")
        assert code == 200
        request = dict(
            model=models["data"][0]["id"],
            messages=[dict(role="user", content="Reply READY")],
            max_tokens=32,
            stream=False,
            chat_template_kwargs=dict(enable_thinking=False),
        )
        assert api("/v1/chat/completions", "POST", request)[0] == 200
        window = NativeWindow(ledger, gpu, "a" * 32, "c" * 64, status["instance"])
        window.begin()
        refused = []
        for route in (
            "/v1/chat/completions",
            "/v1/messages",
            "/v1/responses",
            "/completion",
            "/v1/images/generations",
            "/settings",
            "/config",
            "/v1/load",
            "/load",
            "/unload?wait=10",
            "/v1/vram",
        ):
            assert api(route, "POST", request)[0] == 503
            refused.append(route)
        assert api("/v1/chat/completions", "POST", request, auth=False)[0] == 401
        with window.permit("unload") as token:
            assert api("/unload?wait=10", "POST", {}, token)[0] == 200
            assert api("/unload?wait=10", "POST", {}, token)[0] == 503
        # MockEngine has no model allocation: observations below are invented
        # solely to exercise vendor HTTP integration, never live evidence.
        window.record("unloaded")
        window.record("not_submitted")
        window.record("resources_free")
        window.record("restore_intent")
        with window.permit("load") as token:
            assert api("/load", "POST", {}, token)[0] == 200
        window.record("restored")
        window.close()
        assert api("/v1/chat/completions", "POST", request)[0] == 200
        result.update(
            state="passed",
            normal_chat_before_after=True,
            blocked_post_routes=refused,
            unauthorized_refused=True,
            control_permit_single_use=True,
        )
    except Exception as exc:
        result["error_type"] = type(exc).__name__
    finally:
        if window:
            window.close()
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        (root / "result.json").write_text(json.dumps(result))
        print(json.dumps(result))


if __name__ == "__main__":
    main()

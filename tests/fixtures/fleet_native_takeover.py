"""Explicit 3080 native-service takeover with preserved original launch.

No credential/config edits. Stops the identified listener only, never its shell
or transient unit. Original argv/environment kept in memory for rollback.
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

PROC = Path("/proc")


def main():
    p = json.load(sys.stdin)
    if p.pop("authorization", None) != "approved-3080-native-maintenance":
        raise ValueError("explicit maintenance approval required")
    os.umask(0o077)
    root = Path(__file__).absolute().parent
    if (
        root.parent != Path.home() / ".local/share/cesar-fleet"
        or not root.name.startswith("native-maintenance-")
    ):
        raise ValueError("private maintenance directory required")
    sys.path.insert(0, p["tools"])
    from fleet_strata_guard import listener, resident_identity, require_quiet, _process
    from fleet_state import PrivateDirectory
    from fleet_artifact import create_private
    from fleet_window_log import status as ledger_status

    def save(name, data):
        with PrivateDirectory(root) as directory:
            create_private(directory, name, json.dumps(data, sort_keys=True).encode())

    def api(path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", p["port"], timeout=8)
        try:
            conn.request(
                "POST" if body is not None else "GET",
                path,
                body=json.dumps(body).encode() if body is not None else None,
                headers={
                    "Authorization": "Bearer " + p["key"],
                    "Connection": "close",
                    "Content-Type": "application/json",
                },
            )
            r = conn.getresponse()
            data = r.read(524289)
            if r.status != 200 or len(data) > 524288:
                raise ValueError("service observation failed")
            return json.loads(data)
        finally:
            conn.close()

    def verify_model():
        rows = api("/v1/models")["data"]
        if (
            len(rows) != 1
            or rows[0]["id"] != p["model"]
            or rows[0]["status"]["value"] != "loaded"
        ):
            raise ValueError("wrong model or load state")
        return require_quiet(api("/v1/telemetry"))

    def gpu():
        rows = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=uuid,memory.free",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=6,
        ).splitlines()
        if len(rows) != 1 or rows[0].split(",")[0] != p["gpu"]:
            raise ValueError("GPU changed")
        processes = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-compute-apps=gpu_uuid,pid",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=6,
        ).splitlines()
        if any(x.split(",")[0] != p["gpu"] for x in processes):
            raise ValueError("different compute GPU")
        return [int(x.split(",")[1]) for x in processes], int(rows[0].split(",")[1])

    def start(argv, env, cwd, name):
        with (root / name).open("x") as log:
            return subprocess.Popen(
                argv,
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                umask=0o077,
            )

    original = Path.home() / ".local/share/strata/components/control/0.1.75.2"
    replacement = Path(p["runtime"])
    proc = None
    stopped = False
    changed = False
    new_ready = False
    result = dict(
        state="failed",
        activated=False,
        credentials_changed=False,
        existing_profile_edited_by_fixture=False,
    )
    try:
        if (
            hashlib.sha256((original / "serve/server.py").read_bytes()).hexdigest()
            != p["original_sha256"]
            or hashlib.sha256(
                (replacement / "serve/server.py").read_bytes()
            ).hexdigest()
            != p["guarded_sha256"]
        ):
            raise ValueError("runtime drift")
        if (
            hashlib.sha256(
                (replacement / "serve/cesar_native.py").read_bytes()
            ).hexdigest()
            != p["bootstrap_sha256"]
        ):
            raise ValueError("native bootstrap drift")
        tools = {f.name: f.read_text() for f in Path(p["tools"]).glob("fleet*.py")}
        if (
            hashlib.sha256(
                json.dumps(tools, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            != p["tools_sha256"]
        ):
            raise ValueError("native tools snapshot drift")
        baseline = ledger_status(p["ledger"], p["gpu"])
        if baseline["fenced"] or baseline["stage"] != "restored":
            raise ValueError("prior window unfinished")
        instance = verify_model()
        workers, _ = gpu()
        identity = resident_identity(p["port"], workers)
        pid = identity[0][0]
        base = PROC / str(pid)
        argv = [x.decode() for x in (base / "cmdline").read_bytes().split(b"\0") if x]
        if (
            len(argv) != 6
            or argv[1] != str(original / "strata.py")
            or argv[2:4] != ["serve", "--profile"]
            or argv[-1] != "--offline"
            or not re.fullmatch("[a-z0-9_.-]{1,80}", argv[4])
            or not Path(argv[0]).is_absolute()
        ):
            raise ValueError("unreviewed original launch shape")
        env = dict(
            x.decode().split("=", 1)
            for x in (base / "environ").read_bytes().split(b"\0")
            if b"=" in x
        )
        cwd = base.joinpath("cwd").resolve()
        if p["key"] in "\n".join(argv):
            raise ValueError("credential in argv")
        save(
            "original-launch.json",
            dict(
                argv=argv,
                cwd=str(cwd),
                listener_identity=identity[0],
                worker_identity=identity[1],
                instance=instance,
                environment_saved=False,
            ),
        )
        # Bypass CLI handover/auto-healing: import the selected private control
        # package directly, then invoke its unchanged saved-profile serve path.
        launcher = replacement / "cesar_launch.py"
        script = "import sys\nsys.dont_write_bytecode = True\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).resolve().parent))\nfrom strata_cli.cli import main\nraise SystemExit(main())\n"
        with launcher.open("x") as stream:
            stream.write(script)
        new_argv = [argv[0], str(launcher), *argv[2:]]
        if (
            listener(p["port"]) != identity[0]
            or verify_model() != instance
            or resident_identity(p["port"], gpu()[0]) != identity
        ):
            raise ValueError("service changed before maintenance")
        save("stop-intent.json", dict(instance=instance, listener_start=identity[0][1]))
        os.kill(pid, signal.SIGTERM)
        changed = True
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            try:
                same = _process(pid)[1] == identity[0][1]
            except (FileNotFoundError, ProcessLookupError):
                # An absent exe may be a briefly unreaped zombie, not proof
                # that the whole PID vanished. Permission/parse failures are
                # never converted into successful shutdown observations.
                same = base.exists()
            if not same and not gpu()[0]:
                listeners = subprocess.check_output(
                    ["ss", "-H", "-lnt", f"sport = :{p['port']}"], text=True, timeout=5
                )
                if listeners.strip():
                    raise ValueError("listener remains or port was reused")
                stopped = True
                break
            time.sleep(0.5)
        if not stopped:
            raise ValueError("original stop or GPU release uncertain")
        if gpu()[1] < 15640:
            raise ValueError("GPU capacity not released")
        save("original-stopped.json", dict(gpu_clear=True))
        proc = start(new_argv, env, cwd, "guarded-server.log")
        save(
            "replacement-started.json",
            dict(pid=proc.pid, start_ticks=_process(proc.pid)[1]),
        )
        deadline = time.monotonic() + 240
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                current = verify_model()
                gate = api("/cesar/fleet/status")
                if (
                    gate.get("version") == 1
                    and gate.get("stage") == "restored"
                    and current != instance
                ):
                    actual = resident_identity(p["port"], gpu()[0])
                    if actual[0][0] != proc.pid or actual[1] != identity[1]:
                        raise ValueError("new process identity mismatch")
                    new_ready = True
                    break
            except (OSError, ValueError, KeyError, http.client.HTTPException):
                pass
            time.sleep(1)
        if not new_ready:
            raise ValueError("replacement readiness failed")
        answer = api(
            "/v1/chat/completions",
            dict(
                model=p["model"],
                messages=[dict(role="user", content="Reply READY only.")],
                max_tokens=32,
                temperature=0,
                stream=False,
                chat_template_kwargs=dict(enable_thinking=False),
            ),
        )
        if (
            answer.get("model") != p["model"]
            or answer["choices"][0]["finish_reason"] != "stop"
            or answer["choices"][0]["message"]["content"].strip() != "READY"
        ):
            raise ValueError("pinned inference check failed")
        if verify_model() != current:
            raise ValueError("postflight changed")
        save(
            "replacement-launch.json",
            dict(
                argv=new_argv,
                cwd=str(cwd),
                instance=current,
                gate_instance=gate["instance"],
                original_environment_reused=True,
                environment_saved=False,
            ),
        )
        result.update(
            state="passed",
            activated=True,
            original_stopped_verified=True,
            same_model_verified=True,
            original_native_worker_binary_verified=True,
            native_gate_available=True,
            ordinary_inference_passed=True,
            gate_instance=gate["instance"],
        )
    except Exception as exc:
        result["error_type"] = type(exc).__name__
        if changed and stopped:
            try:
                if proc is not None and proc.poll() is None:
                    # It may be serving another client even when our readiness
                    # checks failed. Never infer no admission from this fixture's
                    # own workload. A live replacement needs explicit fenced
                    # reconciliation before termination, not automatic rollback.
                    raise ValueError(
                        "live replacement retained; admission/settlement must be reconciled"
                    )
                deadline = time.monotonic() + 20
                while gpu()[0] and time.monotonic() < deadline:
                    time.sleep(0.5)
                if gpu()[0] or gpu()[1] < 15640:
                    raise ValueError("rollback resources uncertain")
                rollback = start(argv, env, cwd, "rollback-server.log")
                deadline = time.monotonic() + 240
                while rollback.poll() is None and time.monotonic() < deadline:
                    try:
                        verify_model()
                        actual = resident_identity(p["port"], gpu()[0])
                        if actual[0][0] == rollback.pid and actual[1] == identity[1]:
                            result["rolled_back_verified"] = True
                            break
                    except (OSError, ValueError, KeyError, http.client.HTTPException):
                        pass
                    time.sleep(1)
                if not result.get("rolled_back_verified"):
                    raise ValueError("rollback unconfirmed")
            except Exception as rollback_error:
                result["rollback_error_type"] = type(rollback_error).__name__
    save("result.json", result)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()

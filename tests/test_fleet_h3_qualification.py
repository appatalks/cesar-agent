"""The live qualification supervisor is exercised only with isolated fake I/O."""

from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

FIXTURES = Path(__file__).parent / "fixtures"
SCRIPTS = FIXTURES.parents[1] / "skills/cesar-hybrid/scripts"
GPU = "GPU-11111111-2222-3333-4444-555555555555"
SPEC = importlib.util.spec_from_file_location(
    "h3_live_fixture", FIXTURES / "fleet_h3_live.py"
)
fixture = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixture)


class Supervisor(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.root = Path(tmp) / "wangp-f4cfc125"
        self.run = self.root / "live-test"
        self.run.mkdir(parents=True)
        (self.root / "src").mkdir()
        (self.root / "checkpoints").mkdir()
        (self.root / "hash-verification.json").write_text('{"state":"verified"}')
        (self.run / "request.json").write_bytes(
            (FIXTURES / "fleet_h3_request.json").read_bytes()
        )
        self.config = dict(
            authorization="3080-synthetic-h3-qualification",
            mode="dry-run",
            host="127.0.0.1",
            port=1,
            scheme="http",
            key="synthetic",
            model="prior-pin",
        )
        self.model_state = "loaded"
        self.calls = []
        outer = self

        class Connection:
            def __init__(self, *args, **kwargs):
                pass

            def request(self, method, path, **kwargs):
                outer.calls.append((method, path))
                self.path = path
                if path.startswith("/unload"):
                    outer.model_state = "unloaded"
                    if getattr(outer, "lose_unload", False):
                        raise TimeoutError("reply lost")
                if path == "/load":
                    outer.model_state = "loaded"

            def getresponse(self):
                if self.path == "/v1/models":
                    body = dict(
                        data=[
                            dict(id="prior-pin", status=dict(value=outer.model_state))
                        ]
                    )
                elif self.path == "/metrics":
                    body = dict(
                        live=dict(
                            state=outer.model_state
                            if outer.model_state == "unloaded"
                            else "idle",
                            queued=0,
                        )
                    )
                else:
                    body = {}
                return SimpleNamespace(
                    status=200, read=lambda n: json.dumps(body).encode()
                )

            def close(self):
                pass

        self.enterContext(
            patch.object(fixture.http.client, "HTTPConnection", Connection)
        )
        original_read = Path.read_text

        def read(path, *args, **kwargs):
            if str(path) == "/proc/meminfo":
                return "MemAvailable: 60000000 kB\n"
            return original_read(path, *args, **kwargs)

        self.enterContext(patch.object(Path, "read_text", read))
        self.enterContext(
            patch.object(fixture, "__file__", str(self.run / "supervisor.py"))
        )
        self.validation_passes = True

        def run(args, **kwargs):
            if args[0] == "nvidia-smi":
                return SimpleNamespace(stdout="", returncode=0)
            if "--dry-run" in args:
                return SimpleNamespace(
                    stdout="1/1 task(s) valid."
                    if self.validation_passes
                    else "0/1 task(s) valid.",
                    stderr="",
                    returncode=0 if self.validation_passes else 1,
                )
            raise AssertionError("unexpected external command")

        self.enterContext(patch.object(fixture.subprocess, "run", side_effect=run))
        self.worker_log = "1/1 task(s) valid."
        self.worker_exit = 0

        def popen(args, **kwargs):
            kwargs["stdout"].write(self.worker_log)
            return SimpleNamespace(
                pid=123456789,
                poll=lambda: self.worker_exit,
                returncode=self.worker_exit,
            )

        self.popen = self.enterContext(
            patch.object(fixture.subprocess, "Popen", side_effect=popen)
        )

    def execute(self):
        out = io.StringIO()
        with (
            patch.object(fixture.sys, "stdin", io.StringIO(json.dumps(self.config))),
            redirect_stdout(out),
        ):
            fixture.main()
        return json.loads(out.getvalue())

    def direct(
        self,
        *,
        state="verified",
        busy=False,
        gpu=GPU,
        fail_restore=False,
        corrupt=False,
    ):
        spec = importlib.util.spec_from_file_location(
            "direct_live", FIXTURES / "fleet_h3_direct_live.py"
        )
        direct = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(direct)
        run = self.root / ("direct-live-" + "a" * 32)
        self.run.rename(run)
        request = run / "request.json"
        request.write_bytes(direct.qualification_request(request.read_bytes()))
        direct.__file__ = str(run / "supervisor.py")
        self.config.update(
            authorization="3080-direct-h3-qualification", gpu=gpu, resident_pid=42
        )
        self.dispatched = []

        def process(pid):
            if pid == 12:
                return (1, 100, (1, 101, "listener"))
            return (
                getattr(self, "restored_parent", 12) if pid == 43 else 12,
                500,
                (1, 102, "strata"),
            )

        def sample(args, **kwargs):
            if args[0] == "ss":
                return SimpleNamespace(stdout="LISTEN users:((server,pid=12,fd=5))\n")
            self.assertEqual(args[0], "nvidia-smi")
            if args[1] == "--query-gpu=uuid":
                return SimpleNamespace(stdout=GPU + "\n")
            if args[1].startswith("--query-gpu=uuid,name,"):
                free = getattr(self, "after_mib", 15968) if self.dispatched else 15968
                return SimpleNamespace(
                    stdout=f"{GPU},test,16384,{free},0\n", returncode=0
                )
            if args[1] == "--query-compute-apps=gpu_uuid,pid":
                return SimpleNamespace(stdout="", returncode=0)
            if self.model_state == "loaded":
                if self.dispatched:
                    return SimpleNamespace(stdout="43\n")
                return SimpleNamespace(stdout="42\n43\n" if busy else "42\n")
            return SimpleNamespace(
                stdout="43\n" if self.dispatched and fail_restore else ""
            )

        def adapter(*args, **kwargs):
            if not kwargs:
                return {"state": "preview"}
            self.dispatched.append("apply" if kwargs.get("apply") else "resume")
            if kwargs.get("apply") and state == "verified":
                (run / "state/synthetic.intent.json").write_bytes(b"synthetic")
                (run / "state/synthetic.terminal.json").write_text(
                    json.dumps(
                        dict(
                            state="completed",
                            started=True,
                            intent_digest=hashlib.sha256(
                                b"changed" if corrupt else b"synthetic"
                            ).hexdigest(),
                        )
                    )
                )
            return dict(
                state=state,
                started=None if state == "uncertain" else bool(kwargs.get("apply")),
                size=32,
                artifact="example.mp4",
                sha256="0" * 64,
            )

        out = io.StringIO()
        with (
            patch.object(direct.sys, "path", [str(SCRIPTS), *direct.sys.path]),
            patch.dict(
                direct.sys.modules, fleet_h3_direct=SimpleNamespace(run_h3=adapter)
            ),
            patch.object(direct.sys, "stdin", io.StringIO(json.dumps(self.config))),
            patch.object(direct.subprocess, "run", side_effect=sample),
            patch.object(direct, "_process", side_effect=process),
            patch("fleet_node.state_dir", return_value=self.root / "empty-tickets"),
            redirect_stdout(out),
        ):
            direct.main()
        result = json.loads(out.getvalue())
        self.assertEqual(result, json.loads((run / "result.json").read_text()))
        if (self.root / "manual-windows").exists():
            path = self.root / "manual-windows" / (GPU.lower() + ".windows.jsonl")
            self.stages = [
                json.loads(row)["stage"] for row in path.read_text().splitlines()
            ]
        return result

    def test_direct_requires_verified_restore_after_resume(self):
        result = self.direct()
        self.assertEqual(self.dispatched, ["apply", "resume"])
        self.assertEqual(
            self.stages,
            [
                "unload_intent",
                "unloaded",
                "media_intent",
                "media_terminal",
                "resources_free",
                "restore_intent",
                "restored",
            ],
        )
        self.assertTrue(result["restored_verified"])
        self.assertTrue(result["worker_pid_rotated"])
        self.assertTrue(result["listener_and_worker_binary_matched"])
        self.assertEqual(result["state"], "passed")

    def test_direct_no_reload_capacity_prevents_restore(self):
        self.after_mib = 15000
        result = self.direct()
        self.assertTrue(result["window_fenced"])
        self.assertEqual(self.stages[-1], "media_terminal")
        self.assertNotIn(("POST", "/load"), self.calls)

    def test_direct_different_worker_parent_does_not_verify_restore(self):
        self.restored_parent = 999
        result = self.direct()
        self.assertTrue(result["window_fenced"])
        self.assertFalse(result["restored_verified"])
        self.assertEqual(self.stages[-1], "restore_intent")

    def test_direct_lost_unload_reply_does_not_attempt_restore(self):
        self.lose_unload = True
        result = self.direct()
        self.assertTrue(result["window_fenced"])
        self.assertEqual(self.stages, ["unload_intent"])
        self.assertEqual(self.dispatched, [])
        self.assertNotIn(("POST", "/load"), self.calls)

    def test_direct_conflicting_terminal_receipt_keeps_fence(self):
        result = self.direct(corrupt=True)
        self.assertTrue(result["window_fenced"])
        self.assertEqual(self.stages[-1], "media_intent")
        self.assertNotIn(("POST", "/load"), self.calls)

    def test_direct_unknown_does_not_restore_or_infer_no_launch(self):
        result = self.direct(state="uncertain")
        self.assertIsNone(result["generation_submitted"])
        self.assertTrue(result["execution_unknown"])
        self.assertNotIn(("POST", "/load"), self.calls)

    def test_direct_occupied_after_render_prevents_passing(self):
        result = self.direct(fail_restore=True)
        self.assertEqual(result["state"], "failed")
        self.assertFalse(result["restored_verified"])
        self.assertNotIn(("POST", "/load"), self.calls)

    def test_direct_wrong_gpu_never_unloads(self):
        self.assertEqual(self.direct(gpu="another")["state"], "failed")
        self.assertEqual(self.calls, [])

    def test_direct_other_compute_never_unloads(self):
        self.assertEqual(self.direct(busy=True)["state"], "failed")
        self.assertFalse(any(method == "POST" for method, _ in self.calls))

    def test_dry_run_pass_does_not_submit_render_and_restores(self):
        result = self.execute()
        self.assertEqual(result["state"], "passed")
        self.assertFalse(result["generation_submitted"])
        self.assertTrue(result["restored_verified"])
        self.assertEqual(self.calls.count(("POST", "/load")), 1)

    def test_passing_validation_cannot_mask_a_failed_render(self):
        self.config["mode"] = "render"
        self.worker_log = "Queue completed: 0/1 tasks in 0.6s"
        self.worker_exit = 1
        result = self.execute()
        self.assertTrue(result["dry_run_passed"])
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["backend_completed_jobs"], 0)
        self.assertTrue(result["restored_verified"])

    def test_unknown_render_completion_does_not_restore(self):
        self.config["mode"] = "render"
        self.worker_log = "RuntimeError: synthetic unexpected startup failure"
        self.worker_exit = 1
        result = self.execute()
        self.assertEqual(result["state"], "failed")
        self.assertTrue(result["execution_unknown"])
        self.assertFalse(result["restored_verified"])
        self.assertNotIn(("POST", "/load"), self.calls)
        self.assertEqual(self.model_state, "unloaded")

    def test_invalid_exact_payload_does_not_launch_render(self):
        self.config["mode"] = "render"
        self.validation_passes = False
        result = self.execute()
        self.popen.assert_not_called()
        self.assertFalse(result["generation_submitted"])
        self.assertTrue(result["restored_verified"])

    def test_cleanup_failure_is_recorded_and_never_restores(self):
        process = SimpleNamespace(
            pid=123456789, poll=Mock(side_effect=[0, 0, None]), returncode=0
        )

        def popen(args, **kwargs):
            kwargs["stdout"].write("1/1 task(s) valid.")
            return process

        self.popen.side_effect = popen
        with patch.object(
            fixture.os, "killpg", side_effect=PermissionError("synthetic")
        ):
            result = self.execute()
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["cleanup_error_type"], "PermissionError")
        self.assertTrue(result["execution_unknown"])
        self.assertFalse(result["restored_verified"])
        self.assertTrue((self.run / "result.json").exists())
        self.assertNotIn(("POST", "/load"), self.calls)

    def test_missing_explicit_authorization_cannot_touch_service(self):
        self.config["authorization"] = "not-authorized"
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(self.calls, [])
        self.popen.assert_not_called()

    def test_wrong_isolation_path_cannot_touch_service(self):
        with patch.object(fixture, "__file__", str(self.root / "unsafe/supervisor.py")):
            with self.assertRaises(ValueError):
                self.execute()
        self.assertEqual(self.calls, [])
        self.popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()

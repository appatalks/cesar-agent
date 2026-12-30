"""Maintenance rollback rules against fake processes/API only."""

import hashlib
import importlib.util
import io
import json
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import test_fleet  # noqa: F401
import fleet_strata_guard as guard
from fleet_window_log import ManualWindow

GPU = "GPU-11111111-2222-3333-4444-555555555555"


class Takeover(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))
        source = Path(__file__).parent / "fixtures/fleet_native_takeover.py"
        spec = importlib.util.spec_from_file_location("native_takeover_fixture", source)
        self.fixture = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.fixture)
        base = self.home / ".local/share/cesar-fleet"
        self.root = base / "native-maintenance-test"
        self.root.mkdir(parents=True, mode=0o700)
        self.fixture.__file__ = str(self.root / "supervisor.py")
        self.original = self.home / ".local/share/strata/components/control/0.1.75.2"
        self.replacement = base / "guarded"
        for runtime in (self.original, self.replacement):
            (runtime / "serve").mkdir(parents=True)
            (runtime / "serve/server.py").write_bytes(b"synthetic")
        (self.replacement / "serve/cesar_native.py").write_bytes(b"synthetic bootstrap")
        self.ledger = base / "ledger"
        self.ledger.mkdir(mode=0o700)
        w = ManualWindow(self.ledger, GPU, "a" * 32, "b" * 64)
        for stage in (
            "unload_intent",
            "unloaded",
            "not_submitted",
            "resources_free",
            "restore_intent",
            "restored",
        ):
            w.record(stage)
        self.proc = self.root / "proc"
        self.fixture.PROC = self.proc
        (self.proc / "11").mkdir(parents=True)
        argv = [
            "/synthetic/python",
            str(self.original / "strata.py"),
            "serve",
            "--profile",
            "reviewed",
            "--offline",
        ]
        (self.proc / "11/cmdline").write_bytes(
            b"\0".join(x.encode() for x in argv) + b"\0"
        )
        (self.proc / "11/environ").write_bytes(
            b"HOME=" + str(self.home).encode() + b"\0SECRET_SYNTHETIC=not-saved\0"
        )
        (self.proc / "11/cwd").symlink_to(self.home, target_is_directory=True)
        self.config = dict(
            authorization="approved-3080-native-maintenance",
            tools=str(Path(guard.__file__).parent),
            port=12345,
            key="test-key",
            model="pin",
            gpu=GPU,
            runtime=str(self.replacement),
            ledger=str(self.ledger),
            original_sha256=hashlib.sha256(b"synthetic").hexdigest(),
            guarded_sha256=hashlib.sha256(b"synthetic").hexdigest(),
            bootstrap_sha256=hashlib.sha256(b"synthetic bootstrap").hexdigest(),
            tools_sha256=hashlib.sha256(
                json.dumps(
                    {
                        f.name: f.read_text()
                        for f in Path(guard.__file__).parent.glob("fleet*.py")
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest(),
        )
        self.stage = "original"
        self.fail_new = False
        self.stuck = False
        self.stop_observation_error = None
        self.live_bad_replacement = False
        self.signals = []
        self.starts = []
        self.terminated = Mock()
        self.waited = Mock()
        self.bad_inference = False
        outer = self

        def identity():
            return (
                (
                    11
                    if self.stage == "original"
                    else 22
                    if self.stage == "new"
                    else 33,
                    100,
                    (1, 2, "python"),
                ),
                (1, 3, "strata"),
            )

        self.enterContext(
            patch.object(guard, "listener", side_effect=lambda port: identity()[0])
        )
        self.enterContext(
            patch.object(
                guard, "resident_identity", side_effect=lambda port, workers: identity()
            )
        )

        def process(pid):
            if pid == 11 and self.stage != "original":
                if self.stop_observation_error:
                    raise self.stop_observation_error(
                        "synthetic unknown process observation"
                    )
                raise ProcessLookupError()
            return (1, 100, (1, 2, "python"))

        self.enterContext(patch.object(guard, "_process", side_effect=process))

        def kill(pid, sig):
            self.signals.append((pid, sig))
            if not self.stuck:
                self.stage = "stopped"
                shutil.rmtree(self.proc / "11")

        self.enterContext(patch.object(self.fixture.os, "kill", side_effect=kill))

        def start(argv, **kwargs):
            self.starts.append(argv)
            if len(self.starts) == 1:
                self.stage = "failed-new" if self.fail_new else "new"
            else:
                self.stage = "rollback"
            failed = self.stage == "failed-new"
            return SimpleNamespace(
                pid=22 if len(self.starts) == 1 else 33,
                poll=lambda: 1 if failed else None,
                terminate=self.terminated,
                wait=self.waited,
            )

        self.enterContext(
            patch.object(self.fixture.subprocess, "Popen", side_effect=start)
        )

        def query(args, **kwargs):
            if args[0] == "ss":
                return ""
            if args[1] == "--query-gpu=uuid,memory.free":
                return GPU + ", 15968\n"
            return "" if self.stage in ("stopped", "failed-new") else GPU + ", 99\n"

        self.enterContext(
            patch.object(self.fixture.subprocess, "check_output", side_effect=query)
        )
        self.clock = 0

        def tick():
            self.clock += 1
            return self.clock

        self.enterContext(
            patch.object(self.fixture.time, "monotonic", side_effect=tick)
        )
        self.enterContext(patch.object(self.fixture.time, "sleep"))

        class Connection:
            def __init__(self, *args, **kwargs):
                pass

            def request(self, method, path, **kwargs):
                self.path = path

            def getresponse(self):
                if self.path == "/v1/models":
                    data = {"data": [{"id": "pin", "status": {"value": "loaded"}}]}
                elif self.path == "/v1/telemetry":
                    data = dict(
                        instance=dict(
                            id=("a" if outer.stage == "original" else "b") * 32,
                            state="ready",
                        ),
                        work=dict(
                            admission_reserved=0,
                            requests_omitted=0,
                            active=0,
                            queued=0,
                            waiting=None,
                            requests=[],
                        ),
                    )
                elif self.path == "/cesar/fleet/status":
                    data = dict(
                        version=0 if outer.live_bad_replacement else 1,
                        stage="restored",
                        instance="c" * 32,
                    )
                elif self.path == "/v1/chat/completions":
                    data = dict(
                        model="pin",
                        choices=[
                            dict(
                                finish_reason="stop",
                                message={
                                    "content": "WRONG"
                                    if outer.bad_inference
                                    else "READY"
                                },
                            )
                        ],
                    )
                else:
                    raise AssertionError(self.path)
                return SimpleNamespace(
                    status=200, read=lambda n: json.dumps(data).encode()
                )

            def close(self):
                pass

        self.enterContext(
            patch.object(self.fixture.http.client, "HTTPConnection", Connection)
        )

    def run_fixture(self):
        with (
            patch.object(
                self.fixture.sys, "stdin", io.StringIO(json.dumps(self.config))
            ),
            patch.object(self.fixture.sys, "path", self.fixture.sys.path.copy()),
            patch("sys.stdout", io.StringIO()),
        ):
            self.fixture.main()
        return json.loads((self.root / "result.json").read_text())

    def test_success_preserves_profile_only_listener_signaled(self):
        result = self.run_fixture()
        self.assertEqual(result["state"], "passed", result)
        self.assertTrue(result["activated"])
        self.assertEqual([x[0] for x in self.signals], [11])
        self.assertEqual(len(self.starts), 1)
        self.assertEqual(
            self.starts[0][2:], ["serve", "--profile", "reviewed", "--offline"]
        )
        self.assertNotIn(
            "not-saved", "".join(p.read_text() for p in self.root.glob("*.json"))
        )

    def test_failed_replacement_returns_to_original_launch(self):
        self.fail_new = True
        result = self.run_fixture()
        self.assertEqual(result["state"], "failed")
        self.assertTrue(result["rolled_back_verified"])
        self.assertFalse(result["activated"])
        self.assertEqual(len(self.starts), 2)
        self.assertEqual(self.starts[1][1], str(self.original / "strata.py"))

    def test_unknown_old_stop_does_not_start_competing_model(self):
        self.stuck = True
        result = self.run_fixture()
        self.assertEqual(result["state"], "failed")
        self.assertEqual(self.starts, [])
        self.assertEqual([x[0] for x in self.signals], [11])

    def test_permission_error_during_stop_is_not_shutdown_proof(self):
        self.stop_observation_error = PermissionError
        result = self.run_fixture()
        self.assertEqual(result["state"], "failed")
        self.assertEqual(self.starts, [])
        self.assertEqual([x[0] for x in self.signals], [11])

    def test_parse_error_during_stop_is_not_shutdown_proof(self):
        self.stop_observation_error = ValueError
        result = self.run_fixture()
        self.assertEqual(result["state"], "failed")
        self.assertEqual(self.starts, [])

    def test_live_failed_readiness_is_not_terminated_or_rolled_back(self):
        self.live_bad_replacement = True
        result = self.run_fixture()
        self.assertEqual(result["state"], "failed")
        self.assertFalse(result.get("rolled_back_verified", False))
        self.assertEqual(len(self.starts), 1)
        self.assertEqual(self.stage, "new")
        self.assertEqual([x[0] for x in self.signals], [11])
        self.assertIn("rollback_error_type", result)
        self.terminated.assert_not_called()
        self.waited.assert_not_called()

    def test_live_service_kept_after_failed_inference_probe(self):
        self.bad_inference = True
        result = self.run_fixture()
        self.assertEqual(result["state"], "failed")
        self.assertFalse(result.get("rolled_back_verified", False))
        self.assertEqual(len(self.starts), 1)
        self.terminated.assert_not_called()
        self.waited.assert_not_called()

    def test_source_drift_never_stops_original(self):
        self.config["original_sha256"] = "0" * 64
        self.assertEqual(self.run_fixture()["state"], "failed")
        self.assertEqual(self.signals, [])
        self.assertEqual(self.starts, [])


if __name__ == "__main__":
    unittest.main()

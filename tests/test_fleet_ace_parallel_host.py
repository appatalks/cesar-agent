"""Synthetic-only checks for the two-host test supervisor."""

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_fleet  # noqa: F401
import fleet_strata_guard as guard

SOURCE = Path(__file__).parent / "fixtures/fleet_ace_parallel_host.py"
GPU = "GPU-11111111-2222-3333-4444-555555555555"


class Supervisor(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))
        spec = importlib.util.spec_from_file_location("parallel_host_fixture", SOURCE)
        self.fixture = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.fixture)
        self.root = self.home / ".local/share/cesar-fleet/ace-step-1.5-6d467e4b"
        self.run = self.root / ("wave-live-" + "a" * 32)
        self.run.mkdir(parents=True, mode=0o700)
        (self.root / "src/acestep").mkdir(parents=True)
        (self.root / "src/acestep/api_server.py").write_bytes(b"synthetic")
        self.fixture.__file__ = str(self.run / "supervisor.py")
        self.config = dict(
            authorization="5070-3080-synthetic-ace-wave",
            gpu=GPU,
            resident_pid=42,
            model="original",
            scheme="http",
            host="127.0.0.1",
            port=1,
            key="synthetic",
            script_sha256=hashlib.sha256(b"synthetic").hexdigest(),
            request_sha256="a" * 64,
            preserved=[],
        )
        self.state = "loaded"
        self.server = False
        self.returncode = None
        self.actions = []
        self.submitted = True
        self.finish = True
        self.lost = False
        outer = self

        class Connection:
            def __init__(self, *args, **kwargs):
                pass

            def request(self, method, path, **kwargs):
                self.path = path
                if method == "POST":
                    outer.actions.append(path)
                if path.startswith("/unload"):
                    outer.state = "unloaded"
                    if outer.lost:
                        raise TimeoutError("synthetic")
                if path == "/load":
                    outer.state = "loaded"

            def getresponse(self):
                p = self.path
                if p.startswith("/unload") or p == "/load":
                    data = {}
                elif p == "/v1/models":
                    data = {
                        "data": [dict(id="original", status=dict(value=outer.state))]
                    }
                elif p == "/v1/telemetry":
                    data = dict(
                        instance=dict(id="b" * 32, state="ready"),
                        work=dict(
                            admission_reserved=0,
                            requests_omitted=0,
                            active=0,
                            queued=0,
                            waiting=None,
                            requests=[],
                        ),
                    )
                elif p == "/v1/model_inventory":
                    data = {
                        "data": {
                            "models": [dict(name="acestep-v15-turbo", is_loaded=True)]
                        }
                    }
                elif p == "/cesar_qualification":
                    if not outer.finish:
                        raise ValueError("missing terminal evidence")
                    data = dict(
                        jobs=[
                            dict(
                                task_id="test",
                                status="succeeded",
                                started=1,
                                finished=2,
                            )
                        ],
                        submitted=True,
                        gpu_bound=True,
                    )
                else:
                    raise AssertionError(p)
                return SimpleNamespace(
                    status=200, read=lambda n: json.dumps(data).encode()
                )

            def close(self):
                pass

        self.enterContext(
            patch.object(self.fixture.http.client, "HTTPConnection", Connection)
        )

        def query(args, **kwargs):
            if "--query-gpu=uuid,memory.free" in args:
                return GPU + ", 15968\n"
            if self.state == "loaded":
                return GPU + ", 42, 12800\n"
            return GPU + ", 1234, 9000\n" if self.server else ""

        self.enterContext(
            patch.object(self.fixture.subprocess, "check_output", side_effect=query)
        )

        def stop(*args, **kwargs):
            self.server = False
            self.returncode = 0

        def popen(*args, **kwargs):
            self.server = True
            return SimpleNamespace(
                pid=1234,
                poll=lambda: self.returncode,
                terminate=stop,
                kill=stop,
                wait=stop,
            )

        self.enterContext(
            patch.object(self.fixture.subprocess, "Popen", side_effect=popen)
        )
        self.enterContext(
            patch.object(
                guard,
                "resident_identity",
                return_value=((12, 100, (1, 2, "server")), (1, 3, "strata")),
            )
        )
        self.enterContext(
            patch.object(guard, "listener", return_value=(12, 100, (1, 2, "server")))
        )
        (self.run / "collected").write_bytes(b"")

    def execute(self):
        with (
            patch.object(
                self.fixture.sys, "stdin", io.StringIO(json.dumps(self.config))
            ),
            patch.object(self.fixture.sys, "path", self.fixture.sys.path.copy()),
            patch("sys.stdout", io.StringIO()),
        ):
            self.fixture.main()
        return json.loads((self.run / "result.json").read_text())

    def test_terminal_and_collection_then_own_cleanup_restore(self):
        result = self.execute()
        self.assertEqual(result["state"], "passed")
        self.assertTrue(result["restored_verified"])
        self.assertFalse(self.server)
        self.assertEqual(self.actions, ["/unload?wait=10", "/load"])

    def test_unknown_keeps_server_and_never_restores(self):
        self.finish = False
        result = self.execute()
        self.assertTrue(result["window_fenced"])
        self.assertTrue(self.server)
        self.assertEqual(self.actions, ["/unload?wait=10"])

    def test_lost_unload_reply_not_replayed(self):
        self.lost = True
        result = self.execute()
        self.assertTrue(result["window_fenced"])
        self.assertFalse(self.server)
        self.assertEqual(self.actions, ["/unload?wait=10"])

    def test_wrong_pin_before_any_unload(self):
        self.config["script_sha256"] = "0" * 64
        self.assertEqual(self.execute()["state"], "failed")
        self.assertEqual(self.actions, [])


if __name__ == "__main__":
    unittest.main()

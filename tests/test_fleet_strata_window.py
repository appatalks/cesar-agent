"""Native managed-window ordering under synthetic API/backend observations."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import test_fleet  # noqa: F401
import fleet_strata_window as managed
from fleet_strata_native import Gate
from fleet_window_log import ManualWindow, status
from fleet_state import PrivateDirectory
from fleet_artifact import create_private

GPU = "GPU-11111111-2222-3333-4444-555555555555"


class Window(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        for name in ("state", "output", "ledger"):
            (self.root / name).mkdir(mode=0o700)
        self.ledger = self.root / "ledger"
        self.state = self.root / "state"
        w = ManualWindow(self.ledger, GPU, "b" * 32, "c" * 64)
        for stage in (
            "unload_intent",
            "unloaded",
            "not_submitted",
            "resources_free",
            "restore_intent",
            "restored",
        ):
            w.record(stage)
        self.gate = Gate(self.ledger, GPU)
        self.model_state = "loaded"
        self.actions = []
        self.calls = []
        self.media = "verified"
        self.lose = None
        self.extra_pid = False
        outer = self

        class Client:
            origin = "http://127.0.0.1:12345"
            port = 12345

            def __init__(self, *args):
                pass

            def call(self, path, token=None):
                outer.calls.append(path)
                if token:
                    fd, control = outer.gate._enter("POST", path, token)
                    assert control and fd is None
                    outer.actions.append(path)
                    if path == "/unload?wait=10":
                        outer.model_state = "unloaded"
                        if getattr(outer, "change_request", False):
                            rows = json.loads((outer.root / "request").read_text())
                            rows[0]["prompt"] = "different unapproved request"
                            (outer.root / "request").write_text(json.dumps(rows))
                    elif path == "/load":
                        outer.model_state = "loaded"
                    else:
                        raise AssertionError(path)
                    if outer.lose == path:
                        raise TimeoutError("uncertain response")
                    return {}
                if path == "/cesar/fleet/status":
                    return outer.gate.status()
                if path == "/v1/models":
                    return {
                        "data": [
                            {"id": "prior", "status": {"value": outer.model_state}}
                        ]
                    }
                if path == "/v1/telemetry":
                    return dict(
                        instance=dict(id="e" * 32, state="ready"),
                        work=dict(
                            admission_reserved=0,
                            requests_omitted=0,
                            queued=0,
                            active=0,
                            waiting=None,
                            requests=[],
                        ),
                    )
                raise AssertionError(path)

        self.enterContext(patch.object(managed, "Client", Client))
        (self.root / "request").write_bytes(
            (Path(__file__).parent / "fixtures/fleet_h3_request.json").read_bytes()
        )
        self.approved_body = managed.h3.profile(self.root / "request")[0]
        identity = ((42, 100, (1, 2, "server")), (1, 3, "strata"))
        self.enterContext(patch.object(managed, "listener", return_value=identity[0]))
        self.enterContext(
            patch.object(managed, "resident_identity", return_value=identity)
        )

        def sample():
            pids = (
                [99]
                if self.model_state == "loaded"
                else ([777] if self.extra_pid else [])
            )
            return {
                GPU: dict(
                    name="card",
                    total_mib=16384,
                    free_mib=15968,
                    util_pct=0,
                    pids=pids,
                    ticket=None,
                )
            }

        self.enterContext(
            patch.object(
                managed.h3.node, "sample", side_effect=lambda: dict(gpus=sample())
            )
        )
        self.executions = 0

        def backend(*args, **kwargs):
            if kwargs.get("apply") or kwargs.get("resume"):
                self.assertEqual(args[4], self.state / "job.native-window.request.json")
                self.assertEqual(managed.h3.profile(args[4])[0], self.approved_body)
            if kwargs.get("resume"):
                return dict(state="verified", started=False)
            if not kwargs.get("apply"):
                return dict(state="preview", started=False)
            self.executions += 1
            self.assertEqual(self.model_state, "unloaded")
            self.assertEqual(self.gate.status()["stage"], "media_intent")
            if self.media == "uncertain":
                return dict(state="uncertain", started=None)
            with PrivateDirectory(self.state) as guard:
                intent = b"direct intent"
                create_private(guard, "job.intent.json", intent)
                create_private(
                    guard,
                    "job.terminal.json",
                    json.dumps(
                        dict(
                            state="completed",
                            started=True,
                            intent_digest=hashlib.sha256(intent).hexdigest(),
                        )
                    ).encode(),
                )
            if self.media == "resource_busy":
                self.extra_pid = True
            return dict(state="verified", started=True)

        self.backend = self.enterContext(
            patch.object(managed.h3, "run_h3", side_effect=backend)
        )

    def call(self, **kwargs):
        return managed.run_window(
            self.root,
            "a" * 64,
            GPU,
            "job",
            self.root / "request",
            self.state,
            self.root / "output",
            self.ledger,
            "prior",
            **kwargs,
        )

    def apply(self):
        return self.call(apply=True, expect_sha256=self.call()["request_digest"])

    def test_whole_window_and_resume_are_no_replay(self):
        self.assertEqual(self.call()["state"], "preview")
        self.assertEqual(self.calls, [])
        report = self.apply()
        self.assertEqual(report["state"], "verified", report)
        self.assertTrue(report["restored_verified"])
        self.assertEqual(self.actions, ["/unload?wait=10", "/load"])
        self.assertFalse(status(self.ledger, GPU)["fenced"])
        self.calls.clear()
        self.assertEqual(self.call(resume=True)["state"], "verified")
        self.assertEqual(self.calls, [])
        with self.assertRaises(ValueError):
            self.call(apply=True, expect_sha256=report["request_digest"])
        self.assertEqual(self.executions, 1)

    def test_resume_rejects_fabricated_release_head(self):
        self.assertEqual(self.apply()["state"], "verified")
        path = self.state / "job.native-window.result"
        receipt = json.loads(path.read_text())
        receipt["head"] = "0" * 64
        path.write_text(json.dumps(receipt))
        self.calls.clear()
        with self.assertRaises(ValueError):
            self.call(resume=True)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.executions, 1)

    def test_request_changed_during_unload_cannot_substitute_execution(self):
        self.change_request = True
        result = self.apply()
        self.assertEqual(result["state"], "verified", result)
        self.assertEqual(self.executions, 1)
        self.assertNotEqual(
            managed.h3.profile(self.root / "request")[0], self.approved_body
        )
        self.assertEqual(
            (self.state / "job.native-window.request.json").read_bytes(),
            self.approved_body,
        )
        with self.assertRaises(ValueError):
            self.call(resume=True)

    def test_unknown_media_never_restores(self):
        self.media = "uncertain"
        report = self.apply()
        self.assertEqual(report["state"], "uncertain")
        self.assertTrue(status(self.ledger, GPU)["fenced"])
        self.assertEqual(self.actions, ["/unload?wait=10"])
        self.calls.clear()
        self.assertEqual(self.call(resume=True)["state"], "uncertain")
        self.assertEqual(self.calls, [])

    def test_lost_unload_reply_fenced_without_replay(self):
        self.lose = "/unload?wait=10"
        self.assertEqual(self.apply()["state"], "uncertain")
        self.assertEqual(self.executions, 0)
        self.assertEqual(status(self.ledger, GPU)["stage"], "unload_intent")
        self.assertEqual(self.actions, ["/unload?wait=10"])

    def test_lost_restore_reply_remains_fenced(self):
        self.lose = "/load"
        self.assertEqual(self.apply()["state"], "uncertain")
        self.assertEqual(status(self.ledger, GPU)["stage"], "restore_intent")
        self.assertEqual(self.call(resume=True)["state"], "uncertain")
        self.assertEqual(self.actions, ["/unload?wait=10", "/load"])

    def test_resources_must_be_released_before_restore(self):
        self.media = "resource_busy"
        self.assertEqual(self.apply()["state"], "uncertain")
        self.assertEqual(status(self.ledger, GPU)["stage"], "media_terminal")
        self.assertEqual(self.actions, ["/unload?wait=10"])

    def test_originally_unloaded_refused_and_wrong_digest_has_no_network(self):
        pin = self.call()["request_digest"]
        with self.assertRaises(ValueError):
            self.call(apply=True, expect_sha256="0" * 64)
        self.assertEqual(self.calls, [])
        self.model_state = "unloaded"
        self.assertEqual(self.call(apply=True, expect_sha256=pin)["state"], "error")
        self.assertEqual(self.actions, [])
        self.assertEqual(list(self.state.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

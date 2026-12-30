"""Immutable mock request binding; no actual inference or network endpoints."""

from dataclasses import replace
import json
import socket
import unittest
from unittest.mock import patch

import test_fleet_owner as support
from fleet_engine_store import DurableMockEngine
from fleet_owner import Owner, Service
from fleet_request import InferenceRequest, freeze
from fleet_request_adapter import BoundMockAdapter

MODEL = "synthetic-model-a"
SECRET = "synthetic-private-prompt-marker"


def payload():
    return {
        "model": MODEL,
        "messages": [{"role": "user", "content": SECRET}],
        "max_tokens": 16,
        "temperature": 0,
        "stream": True,
    }


class RequestOwner(unittest.TestCase):
    ticket = support.OwnerTests.ticket

    def call(self, op, job_id="job", **extra):
        return self.client.call(op=op, job_id=job_id, **{"as": "b"}, **extra)

    def setUp(self):
        support.OwnerTests.setUp(self)
        root = self.home / "engine"
        root.mkdir(mode=0o700)
        self.engine_path = root / "engine.sqlite"
        self.engine = DurableMockEngine(self.engine_path, create=True)
        self.adapter = BoundMockAdapter(self.engine, model=MODEL)
        self.owner.adapter = self.adapter

    def submit(self, body=None, **extra):
        body = payload() if body is None else body
        snapshot = freeze(body, model=MODEL)
        return support.OwnerTests.submit(
            self, principal="b", request=body, digest=snapshot.digest, **extra
        )

    def test_snapshot_is_persisted_private_and_exact_bytes_reach_adapter(self):
        body = payload()
        expected = freeze(body, model=MODEL)
        submitted = self.submit(body)
        body["messages"][0]["content"] = "changed after submission"
        self.assertNotIn("request_body", submitted)
        self.assertEqual(self.owner.journal.get("job")["request_body"], expected.body)
        with patch.object(self.adapter, "launch", wraps=self.adapter.launch) as launch:
            started = self.call("execute")
            self.assertEqual(launch.call_args.args[1], expected.body)
            self.assertEqual(launch.call_args.args[0].digest, expected.digest)
            self.assertFalse(self.call("execute")["launched"])
            self.assertEqual(launch.call_count, 1)
        self.assertEqual(started["state"], "running")
        for response in (submitted, started, self.call("status"), self.call("list")):
            self.assertNotIn(SECRET, json.dumps(response))
            self.assertNotIn("request_body", json.dumps(response))
        terminal = self.adapter.finish(started["execution"], "completed")
        self.assertEqual(self.call("collect")["receipt"], terminal.receipt)
        self.assertIsNone(self.ticket())

    def test_bad_digest_model_or_request_is_rejected_before_reservation(self):
        base = payload()
        expected = freeze(base, model=MODEL)
        wrong_model = {**base, "model": "another-model"}
        for body, digest in (
            (base, "0" * 64),
            (wrong_model, expected.digest),
            ({**base, "max_tokens": 129}, expected.digest),
        ):
            with self.subTest(body=body["model"]):
                response = support.OwnerTests.submit(
                    self, principal="b", request=body, digest=digest
                )
                self.assertEqual(response["code"], "invalid")
                self.assertEqual(self.owner.journal.jobs(), [])
                self.assertIsNone(self.ticket())

    def test_same_job_cannot_be_rebound_and_execute_cannot_override(self):
        initial = self.submit()
        self.assertEqual(self.submit(), initial)
        changed = payload()
        changed["messages"][0]["content"] = "different work"
        self.assertEqual(self.submit(changed)["code"], "conflict")
        for key, value in (
            ("request", changed),
            ("model", "other"),
            ("digest", "0" * 64),
            ("request_body", "forged"),
        ):
            self.assertEqual(self.call("execute", **{key: value})["code"], "invalid")
        self.assertIsNone(self.ticket())
        self.assertEqual(self.owner.journal.get("job")["state"], "queued")

    def test_queued_body_corruption_is_rejected_before_reservation(self):
        self.submit()
        with self.owner.journal.transaction() as db:
            db.execute("UPDATE jobs SET request_body=? WHERE job_id='job'", (b"{}",))
        with patch.object(self.engine, "launch", wraps=self.engine.launch) as launch:
            self.assertEqual(self.call("execute")["code"], "conflict")
            launch.assert_not_called()
        self.assertIsNone(self.ticket())

    def test_corruption_after_admission_retains_fence_without_launch(self):
        self.submit()
        start = self.owner.start

        def corrupt(*args):
            admitted = start(*args)
            admitted["request_body"] = b"{}"
            with self.owner.journal.transaction() as db:
                db.execute(
                    "UPDATE jobs SET request_body=? WHERE job_id='job'", (b"{}",)
                )
            return admitted

        with (
            patch.object(self.owner, "start", side_effect=corrupt),
            patch.object(self.engine, "launch") as launch,
        ):
            self.assertEqual(self.call("execute")["code"], "unavailable")
            launch.assert_not_called()
        self.assertTrue(self.ticket())
        self.assertEqual(self.owner.journal.get("job")["state"], "uncertain")
        self.assertEqual(self.call("collect")["evidence"], "unknown")

    def test_adapter_verifies_bytes_not_forged_snapshot_metadata(self):
        self.submit()
        self.call("execute")
        binding = self.owner._binding(self.owner.journal.get("job"))
        good = freeze(payload(), model=MODEL)
        forged = InferenceRequest(b"{}", good.digest, MODEL)
        with patch.object(self.engine, "launch") as launch:
            for body in (b"{}", forged, good.body + b" "):
                with self.assertRaises((ValueError, TypeError)):
                    self.adapter.launch(binding, body)
            wrong_binding = replace(binding, digest="0" * 64)
            with self.assertRaises(ValueError):
                self.adapter.launch(wrong_binding, good.body)
            launch.assert_not_called()

    def test_model_pin_change_or_adapter_downgrade_cannot_dispatch(self):
        self.submit()
        for adapter in (
            BoundMockAdapter(self.engine, model="other-model"),
            self.engine,
        ):
            self.owner.adapter = adapter
            self.assertEqual(self.call("execute")["code"], "conflict")
            self.assertIsNone(self.ticket())

    def test_request_survives_owner_and_store_reopen(self):
        self.submit()
        expected = freeze(payload(), model=MODEL)
        self.service.__exit__()
        adapter = BoundMockAdapter(DurableMockEngine(self.engine_path), model=MODEL)
        restarted = Owner(
            self.journal_path,
            self.policy_path,
            sample=support.fleet.current,
            adapter=adapter,
        )
        with Service(restarted, self.socket_path):
            with patch.object(adapter, "launch", wraps=adapter.launch) as launch:
                started = self.call("execute")
                self.assertEqual(launch.call_args.args[1], expected.body)
            self.assertEqual(started["digest"], expected.digest)
            adapter.finish(started["execution"], "completed")
            self.assertEqual(self.call("collect")["state"], "completed")
            self.assertIsNone(self.ticket())

    def test_duplicate_wire_keys_and_nonfinite_json_are_invalid(self):
        snapshot = freeze(payload(), model=MODEL)
        envelope = {
            "op": "submit",
            "as": "b",
            "job_id": "job",
            "project": "q",
            "capability": "inference",
            "gpu": support.GPU,
            "digest": snapshot.digest,
            "request": payload(),
        }
        encoded = json.dumps(envelope)
        needle = '"model": "' + MODEL + '"'
        ambiguous = encoded.replace(needle, needle + "," + needle)
        for packet in (ambiguous, '{"op":"list","as":"b","extra":NaN}'):
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(3)
                client.connect(str(self.socket_path))
                client.sendall(packet.encode() + b"\n")
                with client.makefile("rb") as stream:
                    response = json.loads(stream.readline())
            self.assertEqual(response["code"], "invalid")
        self.assertEqual(self.owner.journal.jobs(), [])
        self.assertIsNone(self.ticket())

    def test_policy_precedes_body_validation_and_legacy_jobs_cannot_upgrade(self):
        denied = support.OwnerTests.submit(
            self, principal="b", project="ungranted", request={}
        )
        self.assertEqual(denied["code"], "unauthorized")
        capability_mismatch = support.OwnerTests.submit(
            self, request=payload(), digest=freeze(payload(), model=MODEL).digest
        )
        self.assertEqual(capability_mismatch["code"], "unauthorized")
        self.owner.adapter = None
        rejected = self.submit()
        self.assertEqual(rejected["code"], "invalid")
        self.assertTrue(
            support.OwnerTests.submit(self, principal="b")["ok"]
        )  # digest-only path
        self.owner.adapter = self.adapter
        self.assertEqual(self.call("execute")["code"], "conflict")
        self.assertIsNone(self.ticket())


if __name__ == "__main__":
    unittest.main()

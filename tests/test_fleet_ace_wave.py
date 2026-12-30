"""Distinct endpoint HTTP concurrency and failure isolation, not live GPU proof."""

from http.server import ThreadingHTTPServer
import json
import os
import threading
import unittest
from unittest.mock import patch

import test_fleet as support
import test_fleet_ace_generate as single
from test_fleet_ace_status import answer
import fleet
import fleet_ace_wave as batch
from fleet_endpoint import bind


class ConcurrentHandler(single.SubmitHandler):
    def do_POST(self):
        if self.path == "/api/release_task" and self.server.gate:
            try:
                self.server.gate.wait(timeout=3)
            except threading.BrokenBarrierError:
                self.respond(409, b"not concurrent")
                return
        super().do_POST()


class Wave(unittest.TestCase):
    def setUp(self):
        single.Generate.setUp(self)
        self.second = ThreadingHTTPServer(("127.0.0.1", 0), ConcurrentHandler)
        self.server.RequestHandlerClass = ConcurrentHandler
        self.second.requests = []
        for key in ("poll_body", "submission", "inventory", "downloads"):
            setattr(self.second, key, getattr(self.server, key))
        self.second.gate = self.server.gate = None
        thread = threading.Thread(
            target=self.second.serve_forever,
            kwargs={"poll_interval": 0.02},
            daemon=True,
        )
        thread.start()
        self.addCleanup(self.second.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.second.shutdown)
        self.enterContext(
            patch.dict(
                os.environ,
                WAVE_SECOND=f"http://127.0.0.1:{self.second.server_port}/api",
            )
        )
        fleet.register("node2", None, support.OTHER, ["ace-step"], True)
        bind(
            "second",
            "node2",
            fleet.read_node("node2"),
            "ace-step",
            "ace-pinned",
            "WAVE_SECOND",
            apply=True,
        )
        self.manifest = self.root / "wave.json"
        self.data = dict(
            version=1,
            wave="session",
            jobs=[
                dict(job=job, endpoint=alias, model="ace-pinned")
                for job, alias in (("left", "music"), ("right", "second"))
            ],
        )
        self.manifest.write_text(json.dumps(self.data))
        for job, seed in (("left", 1), ("right", 2)):
            (self.root / f"{job}.json").write_text(
                json.dumps({**self.row, "seed": seed})
            )
        self.allowed = ["music", "second"]

    def call(self, **kwargs):
        return batch.wave(
            self.manifest, self.allowed, self.state, self.output, **kwargs
        )

    def apply(self):
        return self.call(apply=True, expect_sha256=self.call()["request_digest"])

    def counts(self):
        return [
            sum(x[1] == "/api/release_task" for x in server.requests)
            for server in (self.server, self.second)
        ]

    def test_barrier_proves_concurrent_submissions_and_offline_resume(self):
        self.second.gate = self.server.gate = threading.Barrier(2)
        result = self.apply()
        self.assertEqual(result["state"], "verified", result)
        self.assertEqual(result["admission"], "not_assessed")
        self.assertEqual(self.counts(), [1, 1])
        self.assertNotIn("synthetic tone", json.dumps(result))
        self.assertNotIn("task-1", json.dumps(result))
        self.assertNotIn("127.0.0.1", json.dumps(result))
        self.assertEqual(len(list(self.output.iterdir())), 4)
        with patch(
            "http.client.HTTPConnection",
            side_effect=AssertionError("already collected"),
        ):
            self.assertEqual(self.call(resume=True)["state"], "verified")
        with self.assertRaises(ValueError):
            self.call(apply=True, expect_sha256=result["request_digest"])
        (self.output / "left-01.wav").write_bytes(b"corrupt")
        self.assertEqual(self.call(resume=True)["state"], "incomplete")
        self.assertEqual(self.counts(), [1, 1])

    def test_pending_peer_only_collects_its_saved_task(self):
        self.second.poll_body = answer(0)
        result = self.apply()
        self.assertEqual(
            [j["state"] for j in result["jobs"]], ["verified", "not_ready"]
        )
        done = len(self.server.requests)
        self.second.poll_body = answer(1, refs=self.refs)
        self.assertEqual(self.call(resume=True)["state"], "verified")
        self.assertEqual(len(self.server.requests), done)
        self.assertEqual(self.counts(), [1, 1])

    def test_unknown_or_unstarted_leg_never_fails_over(self):
        self.server.submission = b"lost reply"
        self.second.inventory = b"{}"
        self.assertEqual(self.apply()["state"], "incomplete")
        self.second.inventory = self.server.inventory
        self.assertEqual(self.call(resume=True)["state"], "incomplete")
        self.assertEqual(self.counts(), [1, 0])
        self.assertEqual(list(self.output.iterdir()), [])

    def test_changed_request_at_dispatch_not_submitted(self):
        original = batch.create_private

        def drift(guard, name, data):
            original(guard, name, data)
            if name.endswith("ace-wave.json"):
                (self.root / "right.json").write_text(
                    json.dumps({**self.row, "seed": 77})
                )

        with patch.object(batch, "create_private", side_effect=drift):
            result = self.apply()
        self.assertEqual(result["state"], "incomplete")
        self.assertEqual(self.counts(), [1, 0])
        with self.assertRaises(ValueError):
            self.call(resume=True)

    def test_no_network_without_approval_or_matching_digest(self):
        preview = self.call()
        self.assertEqual(preview["state"], "preview")
        with self.assertRaises(ValueError):
            self.call(apply=True)
        with self.assertRaises(ValueError):
            self.call(resume=True)
        self.allowed = ["music", "music"]
        with self.assertRaises(ValueError):
            self.call()
        self.allowed = ["music", "unapproved"]
        with self.assertRaises(ValueError):
            self.call()
        self.assertFalse(self.server.requests + self.second.requests)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_two_routes_on_same_gpu_rejected(self):
        bind(
            "alias",
            "node",
            fleet.read_node("node"),
            "ace-step",
            "ace-pinned",
            "ACE_FETCH_BASE",
            apply=True,
        )
        self.allowed = ["music", "alias"]
        self.data["jobs"][1]["endpoint"] = "alias"
        self.manifest.write_text(json.dumps(self.data))
        with self.assertRaises(ValueError):
            self.call()
        self.assertFalse(self.server.requests + self.second.requests)

    def test_existing_output_refuses_entire_wave(self):
        (self.output / "right-02.wav").write_bytes(b"preserve")
        with self.assertRaises(ValueError):
            self.apply()
        self.assertFalse(self.server.requests + self.second.requests)


if __name__ == "__main__":
    unittest.main()

"""Synthetic host adapter evidence; never contact or execute a real engine."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
import threading
import unittest
from unittest.mock import patch

import test_fleet_owner as support
from fleet_engine import MockEngine
from fleet_owner import Owner, Service


class EngineOwner(unittest.TestCase):
    submit = support.OwnerTests.submit
    ticket = support.OwnerTests.ticket

    def setUp(self):
        support.OwnerTests.setUp(self)
        self.engine = MockEngine()
        self.owner.adapter = self.engine

    def call(self, op, job_id="job", **extra):
        return self.client.call(op=op, job_id=job_id, **{"as": "a", **extra})

    def test_only_host_adapter_can_settle_and_terminal_collection_is_idempotent(self):
        self.submit()
        started = self.call("execute")
        self.assertTrue(started["launched"])
        self.assertNotIn("dispatch", started)
        self.assertEqual(started["state"], "running")
        self.assertNotEqual(started["execution"], started["engine"])
        self.assertEqual(self.ticket(), started["engine"])
        self.assertEqual(self.call("collect")["evidence"], "active")
        forged = self.call(
            "settle",
            generation=started["generation"],
            outcome="completed",
            receipt="claimed",
        )
        self.assertEqual(forged["code"], "unauthorized")
        self.assertEqual(self.ticket(), started["engine"])
        terminal = self.engine.finish(started["execution"], "completed")
        settled = self.call("collect")
        self.assertEqual(settled["receipt"], terminal.receipt)
        self.assertEqual(settled["state"], "completed")
        self.assertIsNone(self.ticket())
        self.assertEqual(
            self.owner.journal.history("job")[-1]["execution"], started["execution"]
        )
        self.assertEqual(self.call("collect")["receipt"], terminal.receipt)
        self.assertEqual(self.call("execute")["code"], "conflict")

    def test_six_execute_calls_launch_once(self):
        self.submit()
        barrier = threading.Barrier(6)

        def execute(_):
            barrier.wait(timeout=5)
            return self.call("execute")

        with patch.object(self.engine, "launch", wraps=self.engine.launch) as launch:
            with ThreadPoolExecutor(max_workers=6) as pool:
                replies = list(pool.map(execute, range(6)))
        self.assertTrue(all(reply["ok"] for reply in replies))
        self.assertEqual(sum(reply["launched"] for reply in replies), 1)
        self.assertTrue(all("dispatch" not in reply for reply in replies))
        self.assertEqual(launch.call_count, 1)
        self.assertEqual(len({reply["execution"] for reply in replies}), 1)

    def test_lost_launch_reply_is_resolved_by_lookup_never_resubmission(self):
        self.submit()
        launch = self.engine.launch
        executions = []

        def lost_reply(binding):
            executions.append(launch(binding))
            raise TimeoutError("synthetic lost reply")

        with patch.object(self.engine, "launch", side_effect=lost_reply) as started:
            uncertain = self.call("execute")
            self.assertEqual(uncertain["code"], "unavailable")
            self.assertEqual(self.call("execute")["code"], "conflict")
            self.assertEqual(started.call_count, 1)
        self.assertEqual(self.call("collect")["evidence"], "active")
        self.assertEqual(self.owner.journal.get("job")["state"], "uncertain")
        self.assertTrue(self.ticket())
        self.engine.finish(executions[0], "completed")
        completed = self.call("collect")
        self.assertEqual(completed["state"], "completed")
        self.assertEqual(completed["execution"], executions[0])
        self.assertIsNone(self.ticket())

    def test_admission_without_engine_start_stays_fenced_when_lookup_is_unknown(self):
        self.submit()
        with patch.object(self.engine, "launch", side_effect=TimeoutError):
            self.assertEqual(self.call("execute")["code"], "unavailable")
        ticket = self.ticket()
        self.assertEqual(self.call("collect")["evidence"], "unknown")
        self.assertEqual(self.call("execute")["code"], "conflict")
        self.assertEqual(self.ticket(), ticket)

    def test_collection_ignores_forged_terminal_fields_and_cancel_is_only_intent(self):
        self.submit()
        started = self.call("execute")
        pending = self.call(
            "collect", receipt="forged", outcome="completed", confirmed_idle=True
        )
        self.assertEqual(pending["evidence"], "active")
        self.assertEqual(self.call("cancel")["cancel_requested"], 1)
        self.assertEqual(self.call("collect")["state"], "running")
        self.assertEqual(self.ticket(), started["engine"])
        self.engine.finish(started["execution"], "cancelled")
        self.assertEqual(self.call("collect")["state"], "cancelled")
        self.assertIsNone(self.ticket())

    def test_binding_or_execution_mismatch_cannot_free_fence(self):
        self.submit()
        started = self.call("execute")
        binding = self.owner._binding(started)
        terminal = self.engine.finish(started["execution"], "completed")
        for changed in (
            replace(terminal, binding=replace(binding, journal_id="wrong-journal")),
            replace(terminal, binding=replace(binding, generation="stale-generation")),
            replace(terminal, binding=replace(binding, digest="0" * 64)),
            replace(terminal, execution_id="different-execution"),
        ):
            with patch.object(self.engine, "lookup", return_value=changed):
                self.assertEqual(self.call("collect")["code"], "conflict")
            self.assertEqual(self.ticket(), started["engine"])
            self.assertEqual(self.owner.journal.get("job")["state"], "running")

        for invalid in ({"engine": None}, {"legacy": 1}):
            with patch.object(
                self.owner.journal, "get", return_value={**started, **invalid}
            ):
                self.assertEqual(self.call("collect")["code"], "conflict")
            self.assertEqual(self.ticket(), started["engine"])

    def test_different_principal_cannot_collect_another_jobs_evidence(self):
        self.submit()
        started = self.call("execute")
        self.engine.finish(started["execution"], "completed")
        self.assertEqual(self.call("collect", **{"as": "b"})["code"], "unauthorized")
        self.assertEqual(self.ticket(), started["engine"])

    def test_restarted_owner_collects_from_surviving_engine_without_relaunch(self):
        self.submit()
        started = self.call("execute")
        self.service.__exit__()
        owner = Owner(
            self.journal_path,
            self.policy_path,
            sample=support.fleet.current,
            adapter=self.engine,
        )
        self.engine.finish(started["execution"], "completed")
        with Service(owner, self.socket_path):
            self.assertEqual(owner.journal.get("job")["state"], "uncertain")
            with patch.object(
                self.engine, "launch", side_effect=AssertionError("must not relaunch")
            ):
                completed = self.call("collect")
            self.assertEqual(completed["state"], "completed")
            self.assertEqual(completed["execution"], started["execution"])
            self.assertIsNone(self.ticket())

    def test_restart_with_missing_engine_memory_never_infers_completion(self):
        self.submit()
        started = self.call("execute")
        self.service.__exit__()
        owner = Owner(
            self.journal_path,
            self.policy_path,
            sample=support.fleet.current,
            adapter=MockEngine(),
        )
        with Service(owner, self.socket_path):
            self.assertEqual(self.call("collect")["evidence"], "unknown")
            self.assertEqual(self.call("execute")["code"], "conflict")
            self.assertEqual(owner.journal.get("job")["state"], "uncertain")
            self.assertEqual(self.ticket(), started["engine"])

    def test_failure_after_commit_strands_fence_without_repeating_engine_work(self):
        self.submit()
        started = self.call("execute")
        terminal = self.engine.finish(started["execution"], "completed")
        with patch.object(
            self.owner, "release", side_effect=OSError("synthetic unlink failure")
        ):
            with self.assertRaises(OSError):
                self.owner.handle(
                    {"op": "collect", "job_id": "job", "as": "a"}, os.getuid()
                )
        self.assertEqual(self.owner.journal.get("job")["receipt"], terminal.receipt)
        self.assertEqual(self.call("collect")["state"], "completed")
        self.assertEqual(self.ticket(), started["engine"])


if __name__ == "__main__":
    unittest.main()

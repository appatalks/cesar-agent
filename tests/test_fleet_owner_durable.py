"""Independent synthetic engine-store and owner restart qualification."""

from contextlib import contextmanager
import multiprocessing
import os
import unittest
from unittest.mock import patch

import test_fleet_owner as support
import test_fleet_owner_engine as engine_support
from fleet_engine_store import DurableMockEngine
from fleet_owner import Owner, Service


def engine_process(path, operation, value, sender):
    """Commit engine-owned state, then die without normal process cleanup."""
    engine = DurableMockEngine(path)
    if operation == "launch-before-commit":
        original = engine._transaction

        @contextmanager
        def interrupted(*args, **kwargs):
            with original(*args, **kwargs) as db:
                yield db
                os._exit(8)  # record inserted, but transaction never committed

        with patch.object(engine, "_transaction", interrupted):
            engine.launch(value)
    result = (
        engine.launch(value)
        if operation == "launch"
        else engine.finish(value, "completed")
    )
    sender.send(result)
    sender.close()
    os._exit(7)


class DurableOwner(unittest.TestCase):
    submit = support.OwnerTests.submit
    ticket = support.OwnerTests.ticket
    call = engine_support.EngineOwner.call

    def setUp(self):
        support.OwnerTests.setUp(self)
        root = self.home / "engine"
        root.mkdir(mode=0o700)
        self.engine_path = root / "engine.sqlite"
        self.engine = DurableMockEngine(self.engine_path, create=True)
        self.owner.adapter = self.engine

    def child(self, operation, value):
        ctx = multiprocessing.get_context("spawn")
        receiving, sending = ctx.Pipe(duplex=False)
        process = ctx.Process(
            target=engine_process, args=(self.engine_path, operation, value, sending)
        )
        process.start()
        sending.close()
        try:
            if operation == "launch-before-commit":
                process.join(10)
                self.assertEqual(process.exitcode, 8)
                return None
            self.assertTrue(receiving.poll(10), "engine process did not reply")
            result = receiving.recv()
            process.join(10)
            self.assertEqual(process.exitcode, 7)
            return result
        finally:
            receiving.close()
            if process.is_alive():
                process.kill()
            process.join(5)
            process.close()

    def test_lost_launch_reply_then_independent_engine_and_owner_restart(self):
        self.submit()
        executions = []

        def lost_reply(binding):
            executions.append(self.child("launch", binding))
            raise TimeoutError("engine committed, caller lost reply")

        with patch.object(self.engine, "launch", side_effect=lost_reply) as launch:
            self.assertEqual(self.call("execute")["code"], "unavailable")
            self.assertEqual(self.call("execute")["code"], "conflict")
            self.assertEqual(launch.call_count, 1)
        uncertain = self.owner.journal.get("job")
        self.assertIsNone(uncertain["execution"])
        self.assertEqual(uncertain["adapter_id"], self.engine.store_id)
        self.assertEqual(self.call("collect")["evidence"], "active")
        ticket = self.ticket()
        self.assertTrue(ticket)
        terminal = self.child("finish", executions[0])
        self.service.__exit__()
        restarted_engine = DurableMockEngine(self.engine_path)
        restarted = Owner(
            self.journal_path,
            self.policy_path,
            sample=support.fleet.current,
            adapter=restarted_engine,
        )
        with Service(restarted, self.socket_path):
            with patch.object(
                restarted_engine,
                "launch",
                side_effect=AssertionError("must not relaunch"),
            ):
                completed = self.call("collect")
            self.assertEqual(completed["state"], "completed")
            self.assertEqual(completed["execution"], executions[0])
            self.assertEqual(completed["receipt"], terminal.receipt)
            self.assertIsNone(self.ticket())
            self.assertEqual(
                restarted.journal.history("job")[-1]["adapter_id"], self.engine.store_id
            )

    def test_active_evidence_survives_engine_process_exit_without_freeing_gpu(self):
        self.submit()
        with patch.object(
            self.engine, "launch", side_effect=lambda b: self.child("launch", b)
        ):
            started = self.call("execute")
        self.assertEqual(started["state"], "running")
        self.owner.adapter = DurableMockEngine(self.engine_path)
        self.assertEqual(self.call("collect")["evidence"], "active")
        self.assertEqual(self.ticket(), started["engine"])
        self.assertFalse(self.call("execute")["launched"])

    def test_engine_death_before_launch_commit_leaves_uncertainty_not_a_grant(self):
        self.submit()
        with patch.object(
            self.engine,
            "launch",
            side_effect=lambda b: self.child("launch-before-commit", b),
        ):
            self.assertEqual(self.call("execute")["code"], "unavailable")
        self.assertEqual(self.owner.journal.get("job")["state"], "uncertain")
        self.assertIsNone(self.owner.journal.get("job")["execution"])
        self.assertEqual(self.call("collect")["evidence"], "unknown")
        self.assertTrue(self.ticket())
        self.assertEqual(self.call("execute")["code"], "conflict")

    def test_missing_engine_store_is_unavailable_not_recreated_or_settled(self):
        self.submit()
        started = self.call("execute")
        self.engine_path.rename(self.engine_path.with_suffix(".saved"))
        response = self.call("collect")
        self.assertEqual(response["code"], "unavailable")
        self.assertFalse(self.engine_path.exists())
        self.assertEqual(self.ticket(), started["engine"])
        self.assertEqual(self.owner.journal.get("job")["state"], "running")

    def test_replacement_engine_store_cannot_resolve_lost_launch_reply(self):
        self.submit()
        launched = self.engine.launch

        def lost_reply(binding):
            launched(binding)
            raise TimeoutError

        with patch.object(self.engine, "launch", side_effect=lost_reply):
            self.assertEqual(self.call("execute")["code"], "unavailable")
        job = self.owner.journal.get("job")
        self.assertIsNone(job["execution"])
        replacement = DurableMockEngine(
            self.engine_path.with_name("replacement.sqlite"), create=True
        )
        binding = self.owner._binding(job)
        new_execution = replacement.launch(binding)
        replacement.finish(new_execution, "completed")
        self.owner.adapter = replacement
        self.assertNotEqual(replacement.store_id, job["adapter_id"])
        self.assertEqual(self.call("collect")["code"], "conflict")
        self.assertEqual(self.ticket(), job["engine"])
        self.assertEqual(self.owner.journal.get("job")["state"], "uncertain")

    def test_durable_terminal_evidence_can_recover_stranded_cleanup_after_reopen(self):
        self.submit()
        started = self.call("execute")
        terminal = self.child("finish", started["execution"])
        with patch.object(self.owner, "release", side_effect=OSError):
            with self.assertRaises(OSError):
                self.owner.handle(
                    {"op": "collect", "job_id": "job", "as": "a"}, os.getuid()
                )
        self.service.__exit__()
        reopened = Owner(
            self.journal_path,
            self.policy_path,
            sample=support.fleet.current,
            adapter=DurableMockEngine(self.engine_path),
        )
        with Service(reopened, self.socket_path):
            self.assertEqual(self.ticket(), started["engine"])
            recovered = self.call("recover")
            self.assertTrue(recovered["recovered"])
            self.assertEqual(recovered["receipt"], terminal.receipt)
            self.assertIsNone(self.ticket())
            self.assertFalse(self.call("recover")["recovered"])


if __name__ == "__main__":
    unittest.main()

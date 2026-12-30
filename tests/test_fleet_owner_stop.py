"""Synthetic request-to-stop lifecycle; acknowledgement never settles work."""

from dataclasses import replace
import multiprocessing
import os
import sqlite3
import unittest
from unittest.mock import patch

import test_fleet_owner as base_support
import test_fleet_owner_request as support
from fleet_engine_store import DurableMockEngine
from fleet_owner import Owner, Service
from fleet_request_adapter import BoundMockAdapter


def acknowledge_then_exit(path, execution_id, sender):
    observation = DurableMockEngine(path).acknowledge_stop(execution_id)
    sender.send(observation)
    sender.close()
    os._exit(7)


class StopOwner(unittest.TestCase):
    setUp = support.RequestOwner.setUp
    submit = support.RequestOwner.submit
    call = support.RequestOwner.call
    ticket = support.RequestOwner.ticket

    def test_queued_cancellation_never_launches_or_contacts_engine(self):
        self.submit()
        with (
            patch.object(self.adapter, "request_stop") as stop,
            patch.object(self.adapter, "launch") as launch,
        ):
            cancelled = self.call("cancel")
            self.assertEqual(cancelled["state"], "cancelled")
            self.assertEqual(cancelled["cancel_requested"], 1)
            stop.assert_not_called()
            launch.assert_not_called()
        self.assertIsNone(self.ticket())

    def test_full_request_stop_ack_then_terminal_evidence_lifecycle(self):
        self.submit()
        started = self.call("execute")
        requested = self.call(
            "cancel", receipt="forged", outcome="cancelled", acknowledged=True
        )
        self.assertEqual(requested["stop"], "requested")
        self.assertEqual(requested["state"], "running")
        acknowledged = self.adapter.engine.acknowledge_stop(started["execution"])
        response = self.call("cancel")
        self.assertEqual(response["stop"], "acknowledged")
        self.assertEqual(response["stop_id"], requested["stop_id"])
        self.assertEqual(response["stop_id"], acknowledged.stop_id)
        self.assertEqual(self.call("collect")["evidence"], "active")
        self.assertEqual(self.ticket(), started["engine"])
        terminal = self.adapter.finish(started["execution"], "cancelled")
        collected = self.call("collect")
        self.assertEqual(collected["state"], "cancelled")
        self.assertEqual(collected["receipt"], terminal.receipt)
        self.assertIsNone(self.ticket())

    def test_completion_race_preserves_actual_outcome_and_needs_collect(self):
        for outcome in ("completed", "failed"):
            self.submit(name=outcome)
            started = self.call("execute", job_id=outcome)
            self.adapter.finish(started["execution"], outcome)
            with patch.object(self.adapter, "request_stop") as stop:
                cancelled = self.call("cancel", job_id=outcome)
                self.assertEqual(cancelled["stop"], "terminal-evidence")
                self.assertEqual(cancelled["state"], "running")
                stop.assert_not_called()
            self.assertEqual(self.ticket(), started["engine"])
            self.assertEqual(self.call("collect", job_id=outcome)["state"], outcome)
            with patch.object(self.adapter, "request_stop") as stop:
                self.assertEqual(self.call("cancel", job_id=outcome)["state"], outcome)
                stop.assert_not_called()
            self.assertIsNone(self.ticket())

    def test_lost_stop_reply_is_idempotently_recovered_not_relaunched(self):
        self.submit()
        started = self.call("execute")
        request_stop = self.adapter.request_stop
        stops = []

        def lost(binding):
            stops.append(request_stop(binding))
            raise TimeoutError

        with patch.object(self.adapter, "request_stop", side_effect=lost):
            self.assertEqual(self.call("cancel")["code"], "unavailable")
        self.assertEqual(self.owner.journal.get("job")["cancel_requested"], 1)
        with patch.object(self.adapter, "launch") as launch:
            retry = self.call("cancel")
            self.assertEqual(retry["stop_id"], stops[0].stop_id)
            self.assertFalse(self.call("execute")["launched"])
            launch.assert_not_called()
        self.assertEqual(self.ticket(), started["engine"])

    def test_unknown_engine_evidence_cannot_send_stop_or_release(self):
        self.submit()
        started = self.call("execute")
        with (
            patch.object(self.adapter, "lookup", return_value=None),
            patch.object(self.adapter, "request_stop") as stop,
        ):
            self.assertEqual(self.call("cancel")["stop"], "unknown")
            stop.assert_not_called()
        self.assertEqual(self.ticket(), started["engine"])

    def test_replacement_store_cannot_receive_stop_for_old_work(self):
        self.submit()
        started = self.call("execute")
        replacement = BoundMockAdapter(
            DurableMockEngine(
                self.engine_path.with_name("replacement.sqlite"), create=True
            ),
            model=support.MODEL,
        )
        self.owner.adapter = replacement
        with patch.object(replacement, "request_stop") as stop:
            self.assertEqual(self.call("cancel")["code"], "conflict")
            stop.assert_not_called()
        self.assertEqual(self.ticket(), started["engine"])

    def test_lookup_identity_mismatch_cannot_send_stop(self):
        self.submit()
        started = self.call("execute")
        binding = self.owner._binding(self.owner.journal.get("job"))
        observed = self.adapter.lookup(binding)
        for forged in (
            replace(observed, execution_id="different"),
            replace(observed, binding=replace(binding, digest="0" * 64)),
        ):
            with (
                patch.object(self.adapter, "lookup", return_value=forged),
                patch.object(self.adapter, "request_stop") as stop,
            ):
                self.assertEqual(self.call("cancel")["code"], "conflict")
                stop.assert_not_called()
        self.assertEqual(self.ticket(), started["engine"])

    def test_stop_observation_identity_and_boolean_are_checked(self):
        self.submit()
        started = self.call("execute")
        binding = self.owner._binding(self.owner.journal.get("job"))
        observed = self.adapter.request_stop(binding)
        forged_records = (
            replace(observed, execution_id="different"),
            replace(observed, binding=replace(binding, ticket="different")),
            replace(observed, acknowledged="true"),
        )
        for forged in forged_records:
            with patch.object(self.adapter, "request_stop", return_value=forged):
                self.assertEqual(self.call("cancel")["code"], "conflict")
        self.assertEqual(self.ticket(), started["engine"])
        self.assertEqual(self.call("collect")["evidence"], "active")

    def test_acknowledgement_survives_real_engine_process_exit_and_owner_reopen(self):
        self.submit()
        started = self.call("execute")
        requested = self.call("cancel")
        ctx = multiprocessing.get_context("spawn")
        receiving, sending = ctx.Pipe(duplex=False)
        process = ctx.Process(
            target=acknowledge_then_exit,
            args=(self.engine_path, started["execution"], sending),
        )
        process.start()
        sending.close()
        try:
            self.assertTrue(receiving.poll(10))
            acknowledged = receiving.recv()
            process.join(10)
            self.assertEqual(process.exitcode, 7)
            self.assertEqual(acknowledged.stop_id, requested["stop_id"])
        finally:
            receiving.close()
            if process.is_alive():
                process.kill()
            process.join(5)
            process.close()
        self.service.__exit__()
        adapter = BoundMockAdapter(
            DurableMockEngine(self.engine_path), model=support.MODEL
        )
        restarted = Owner(
            self.journal_path,
            self.policy_path,
            sample=base_support.fleet.current,
            adapter=adapter,
        )
        with Service(restarted, self.socket_path):
            retry = self.call("cancel")
            self.assertEqual(retry["stop"], "acknowledged")
            self.assertEqual(retry["stop_id"], requested["stop_id"])
            self.assertEqual(self.call("collect")["evidence"], "active")
            self.assertEqual(self.ticket(), started["engine"])
            adapter.finish(started["execution"], "cancelled")
            self.assertEqual(self.call("collect")["state"], "cancelled")
            self.assertIsNone(self.ticket())

    def test_unsupported_stop_is_explicit_and_conservative(self):
        self.submit()
        started = self.call("execute")
        with patch.object(self.adapter, "request_stop", None):
            cancelled = self.call("cancel")
        self.assertEqual(cancelled["stop"], "unsupported")
        self.assertEqual(cancelled["cancel_requested"], 1)
        self.assertEqual(self.ticket(), started["engine"])

    def test_other_principal_cannot_request_stop(self):
        self.submit()
        self.call("execute")
        with patch.object(self.adapter, "request_stop") as stop:
            denied = self.client.call(op="cancel", job_id="job", **{"as": "a"})
            self.assertEqual(denied["code"], "unauthorized")
            stop.assert_not_called()
        self.assertEqual(self.owner.journal.get("job")["cancel_requested"], 0)

    def test_lost_launch_reply_can_be_stopped_by_exact_binding_without_replay(self):
        self.submit()
        original_launch = self.adapter.launch
        executions = []

        def lost(*args):
            executions.append(original_launch(*args))
            raise TimeoutError

        with patch.object(self.adapter, "launch", side_effect=lost):
            self.assertEqual(self.call("execute")["code"], "unavailable")
        self.assertIsNone(self.owner.journal.get("job")["execution"])
        with patch.object(self.adapter, "launch") as launch:
            cancelled = self.call("cancel")
            self.assertEqual(cancelled["stop_execution"], executions[0])
            self.assertEqual(cancelled["state"], "uncertain")
            launch.assert_not_called()
        self.adapter.finish(executions[0], "cancelled")
        self.assertEqual(self.call("collect")["execution"], executions[0])
        self.assertIsNone(self.ticket())

    def test_completion_between_lookup_and_stop_never_frees_early(self):
        self.submit()
        started = self.call("execute")
        request_stop = self.adapter.request_stop

        def racing(binding):
            self.adapter.finish(started["execution"], "completed")
            return request_stop(binding)

        with patch.object(self.adapter, "request_stop", side_effect=racing):
            self.assertEqual(self.call("cancel")["stop"], "unknown")
        self.assertEqual(self.ticket(), started["engine"])
        self.assertEqual(self.call("collect")["state"], "completed")
        self.assertIsNone(self.ticket())

    def test_failed_intent_commit_prevents_stop_side_effect(self):
        self.submit()
        started = self.call("execute")
        with (
            patch.object(
                self.owner.journal,
                "cancel_request",
                side_effect=sqlite3.OperationalError,
            ),
            patch.object(self.adapter, "request_stop") as stop,
        ):
            self.assertEqual(self.call("cancel")["code"], "unavailable")
            stop.assert_not_called()
        self.assertEqual(self.ticket(), started["engine"])
        self.assertEqual(self.owner.journal.get("job")["cancel_requested"], 0)


if __name__ == "__main__":
    unittest.main()

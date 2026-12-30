"""GPU contention evidence: one winner per GPU, tickets never cross devices."""

from concurrent.futures import ThreadPoolExecutor
import threading
import unittest
from unittest.mock import patch

import test_fleet_owner as support
from fleet_engine import MockEngine
from fleet_owner import Client


class ContentionTests(unittest.TestCase):
    submit = support.OwnerTests.submit
    ticket = support.OwnerTests.ticket

    def setUp(self):
        support.OwnerTests.setUp(self)
        self.owner.adapter = MockEngine()

    def call(self, op, job_id, principal, **extra):
        return Client(self.socket_path).call(
            op=op, job_id=job_id, **{"as": principal, **extra}
        )

    def test_race_two_jobs_one_gpu_only_stops_and_cancels_unblock_loser(self):
        self.submit("job-a", principal="a")
        self.submit("job-b", principal="b")
        barrier = threading.Barrier(2)

        def execute(pair):
            job_id, principal = pair
            barrier.wait(timeout=5)
            return self.call("execute", job_id, principal)

        with patch.object(
            self.owner.adapter, "launch", wraps=self.owner.adapter.launch
        ) as launch:
            with ThreadPoolExecutor(max_workers=2) as pool:
                replies = list(pool.map(execute, [("job-a", "a"), ("job-b", "b")]))
        self.assertEqual(launch.call_count, 1)
        winners = [reply for reply in replies if reply.get("launched")]
        losers = [reply for reply in replies if not reply.get("launched")]
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(losers), 1)
        self.assertTrue(winners[0]["ok"])
        self.assertEqual(losers[0]["code"], "unavailable")
        winner = winners[0]
        winner_job = winner["job_id"]
        loser_job = "job-b" if winner_job == "job-a" else "job-a"
        loser_principal = "b" if loser_job == "job-b" else "a"
        winner_principal = "a" if winner_job == "job-a" else "b"
        self.assertEqual(
            self.call("status", loser_job, loser_principal)["state"], "queued"
        )
        self.assertEqual(winner["state"], "running")
        self.assertEqual(self.ticket(), winner["engine"])

        # A cancel request plus an engine stop acknowledgement is intent and
        # bookkeeping only: neither frees the fence nor unblocks the loser.
        cancelled = self.call("cancel", winner_job, winner_principal)
        self.assertEqual(cancelled["stop"], "requested")
        acknowledged = self.owner.adapter.acknowledge_stop(winner["execution"])
        self.assertTrue(acknowledged.acknowledged)
        self.assertEqual(
            self.call("collect", winner_job, winner_principal)["evidence"], "active"
        )
        blocked = self.call("execute", loser_job, loser_principal)
        self.assertEqual(blocked["code"], "unavailable")
        self.assertEqual(self.ticket(), winner["engine"])

        # Only terminal engine evidence collected by the owner frees the fence.
        self.owner.adapter.finish(winner["execution"], "cancelled")
        settled = self.call("collect", winner_job, winner_principal)
        self.assertEqual(settled["state"], "cancelled")
        self.assertIsNone(self.ticket())
        started = self.call("execute", loser_job, loser_principal)
        self.assertTrue(started["launched"])
        self.assertEqual(self.ticket(), started["engine"])

    def test_distinct_gpu_uuids_run_simultaneously_without_ticket_crossing(self):
        def two_gpus(fields):
            if fields.startswith("gpu="):
                return [
                    (support.GPU, "test", 8000, 4096, 0),
                    (support.OTHER, "test", 8000, 4096, 0),
                ]
            return self.apps

        with patch.object(support.node, "query", side_effect=two_gpus):
            self.submit("job-a", principal="a")
            self.client.call(
                op="submit",
                job_id="job-r",
                project="r",
                capability="render",
                gpu=support.OTHER,
                digest=support.DIGEST,
                **{"as": "a"},
            )
            first = self.call("execute", "job-a", "a")
            second = self.call("execute", "job-r", "a")
        self.assertTrue(first["launched"])
        self.assertTrue(second["launched"])
        self.assertEqual(first["gpu"], support.GPU)
        self.assertEqual(second["gpu"], support.OTHER)

        self.owner.adapter.finish(first["execution"], "completed")
        settled = self.call("collect", "job-a", "a")
        self.assertEqual(settled["state"], "completed")
        self.assertIsNone(self.ticket(support.GPU))
        # Collecting one device must never touch the other device's ticket.
        self.assertEqual(self.ticket(support.OTHER), second["engine"])
        self.assertEqual(self.call("collect", "job-r", "a")["evidence"], "active")

    def test_occupancy_appearing_after_submit_blocks_launch(self):
        self.submit()
        self.apps.append((support.GPU, 4242))
        started = self.call("execute", "job", "a")
        self.assertEqual(started["code"], "unavailable")
        self.assertEqual(self.call("status", "job", "a")["state"], "queued")
        self.assertIsNone(self.ticket())


if __name__ == "__main__":
    unittest.main()

"""Process, crash and scheduling experiments with a disposable host journal."""

from dataclasses import replace
import hashlib
import multiprocessing
import os
import sqlite3
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
from fleet_sim import Conflict, Job, Journal, Offer  # noqa: E402

GPU = "GPU-00000000-0000-0000-0000-00000000000a"
OTHER = GPU[:-1] + "b"
HOST = "simulation"
ROUTES = frozenset(
    {("a", "p", "render"), ("b", "q", "inference"), ("a", "q", "render")}
)


def offer(gpu=GPU):
    return Offer(gpu, ROUTES, 4096, True)


def job(name, gpu=GPU, priority=0):
    digest = hashlib.sha256(name.encode()).hexdigest()
    return Job(name, "a", "p", gpu, "render", digest, 1024, priority)


def contender(path, barrier, outputs, gpu, submit=True):
    journal = Journal(path, HOST)
    barrier.wait(timeout=10)
    # Simulate repeated submissions after lost controller responses.
    if submit:
        journal.submit(job("shared" + gpu[-1], gpu), offer(gpu))
    result = journal.claim(offer(gpu))
    outputs.put(result["gpu"] if result else None)


def crash(path, point):
    journal = Journal(path, HOST)
    if point == "before_commit":

        def recorded(db, job_id):
            Journal._record(db, job_id)
            os._exit(7)

        with patch.object(journal, "_record", side_effect=recorded):
            journal.claim(offer())
    owner = journal.claim(offer())
    if point == "after_ack":
        journal.acknowledge("first", owner["generation"], "engine-1")
    os._exit(7)


class Simulation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "host.sqlite"
        self.journal = Journal(self.path, HOST, create=True)
        self.ctx = multiprocessing.get_context("spawn")

    def child(self, target, *args):
        process = self.ctx.Process(target=target, args=(self.path, *args))
        process.start()

        def cleanup():
            if process.is_alive():
                process.kill()
            process.join(5)
            process.close()

        self.addCleanup(cleanup)
        return process

    def complete(self, admitted):
        key = admitted["job_id"], admitted["generation"]
        engine = "engine-" + str(admitted["seq"])
        self.journal.acknowledge(*key, engine)
        return self.journal.settle(*key, engine, "completed", "synthetic-receipt")

    def test_process_race_exactly_one_admission_per_uuid(self):
        outputs = self.ctx.Queue()
        self.addCleanup(outputs.close)
        barrier = self.ctx.Barrier(6)
        workers = [
            self.child(contender, barrier, outputs, gpu) for gpu in (GPU, OTHER) * 3
        ]
        for worker in workers:
            worker.join(15)
            self.assertEqual(worker.exitcode, 0)
        results = [outputs.get(timeout=2) for _ in workers]
        self.assertCountEqual(results, [GPU, OTHER, None, None, None, None])
        for gpu in (GPU, OTHER):
            self.assertEqual(
                [e["state"] for e in self.journal.history("shared" + gpu[-1])],
                ["queued", "admitted"],
            )

    def test_competing_projects_race_for_each_card(self):
        outputs = self.ctx.Queue()
        self.addCleanup(outputs.close)
        barrier = self.ctx.Barrier(4)
        workers = []
        for gpu in (GPU, OTHER):
            for project in ("p", "q"):
                request = replace(job(project + gpu[-1], gpu), project=project)
                self.journal.submit(request, offer(gpu))
                workers.append(self.child(contender, barrier, outputs, gpu, False))
        for worker in workers:
            worker.join(15)
            self.assertEqual(worker.exitcode, 0)
        self.assertCountEqual(
            [outputs.get(timeout=2) for _ in workers], [GPU, OTHER, None, None]
        )
        for gpu in (GPU, OTHER):
            first = self.journal.status("p" + gpu[-1])
            waiting = self.journal.status("q" + gpu[-1])
            self.assertEqual(first["state"], "admitted")
            self.assertEqual(waiting["state"], "queued")
            self.complete(first)
            self.assertEqual(
                self.journal.claim(offer(gpu))["job_id"], waiting["job_id"]
            )

    def test_restart_never_silently_recreates_missing_state(self):
        with self.assertRaises(Conflict):
            Journal(self.path, HOST, create=True)
        self.path.rename(self.path.with_suffix(".backup"))
        with self.assertRaises(sqlite3.OperationalError):
            Journal(self.path, HOST)
        self.assertFalse(self.path.exists())
        Journal(self.path, HOST, create=True)
        with self.assertRaises(Conflict):
            self.journal.claim(offer())

    def test_immutable_identity_and_no_post_completion_replay(self):
        first = job("first")
        queued = self.journal.submit(first, offer())
        self.assertEqual(self.journal.submit(first, offer()), queued)
        for change in (
            dict(priority=1),
            dict(principal="b"),
            dict(project="q"),
            dict(gpu=OTHER),
            dict(capability="speech"),
            dict(minimum=0),
            dict(digest="0" * 64),
        ):
            with self.subTest(change=change), self.assertRaises(Conflict):
                self.journal.submit(replace(first, **change), offer())
        with self.assertRaises(Conflict):
            Journal(self.path, "another-host")
        settled = self.complete(self.journal.claim(offer()))
        self.assertEqual(self.journal.submit(first, offer()), settled)
        self.assertIsNone(self.journal.claim(offer()))
        self.assertEqual(len(self.journal.history("first")), 4)

    def test_eligibility_and_policy_rechecked_before_ranking(self):
        blocked = replace(job("revoked", priority=3), project="q")
        current = replace(offer(), routes=frozenset({("a", "p", "render")}))
        with self.assertRaises(Conflict):
            self.journal.submit(blocked, current)
        self.journal.submit(blocked, offer())
        self.journal.submit(replace(job("large", priority=3), minimum=5000), offer())
        self.journal.submit(job("fits"), replace(current, idle=False))
        for invalid in (
            replace(current, idle=False),
            replace(current, sampled_at=current.sampled_at - 10),
            replace(current, sampled_at=current.sampled_at + 60),
            offer(OTHER),
        ):
            self.assertIsNone(self.journal.claim(invalid))
        self.assertEqual(self.journal.claim(current)["job_id"], "fits")
        with self.assertRaises(ValueError):
            replace(current, idle=None)
        with self.assertRaises(ValueError):
            replace(current, free_mib=-1)

    def test_canonical_uuid_across_projects_and_capabilities(self):
        self.journal.submit(job("first"), offer())
        second = replace(
            job("second", GPU.upper()),
            principal="b",
            project="q",
            capability="inference",
        )
        self.journal.submit(second, offer(GPU.upper()))
        owner = self.journal.claim(offer(GPU.upper()))
        self.assertEqual(owner["job_id"], "first")
        self.assertIsNone(self.journal.claim(offer()))
        self.complete(owner)
        self.assertEqual(self.journal.claim(offer())["job_id"], "second")

    def test_aging_and_round_robin_among_eligible_projects(self):
        self.journal.submit(job("old"), offer())
        for index in range(6):
            self.journal.submit(job(f"urgent-{index}", priority=3), offer())
        self.journal.submit(replace(job("other", priority=3), project="q"), offer())
        order = []
        for _ in range(5):
            owner = self.journal.claim(offer())
            order.append(owner["job_id"])
            self.complete(owner)
        self.assertEqual(order, ["urgent-0", "other", "urgent-1", "old", "urgent-2"])

    def test_new_tenants_cannot_jump_a_fully_aged_waiter(self):
        self.journal.submit(job("seed", priority=3), offer())
        self.journal.submit(job("old"), offer())
        self.complete(self.journal.claim(offer()))
        for index in range(1, 4):
            newcomer = f"arrival-{index}"
            now = replace(offer(), routes=ROUTES | {("a", newcomer, "render")})
            self.journal.submit(
                replace(job(newcomer, priority=3), project=newcomer), now
            )
            owner = self.journal.claim(now)
            self.assertEqual(owner["job_id"], newcomer if index < 3 else "old")
            self.complete(owner)

    def test_cancel_is_not_settlement_and_stale_receipts_cannot_release(self):
        for name in ("first", "withdrawn", "next"):
            self.journal.submit(job(name), offer())
        with self.assertRaises(Conflict):
            self.journal.cancel("first", "a", "q")
        self.assertEqual(
            self.journal.cancel("withdrawn", "a", "p")["state"], "cancelled"
        )
        generation = self.journal.claim(offer())["generation"]
        self.journal.cancel("first", "a", "p")
        self.journal.cancel("first", "a", "p")
        ack = self.journal.acknowledge("first", generation, "engine")
        self.assertEqual(ack["cancel_requested"], 1)
        self.assertIsNone(self.journal.claim(offer()))
        for stale, engine in (("other", "engine"), (generation, "other")):
            with self.assertRaises(Conflict):
                self.journal.settle("first", stale, engine, "cancelled", "receipt")
        self.journal.lost("first", generation)
        self.assertIsNone(self.journal.claim(offer()))
        self.journal.settle("first", generation, "engine", "cancelled", "receipt")
        self.assertEqual(self.journal.claim(offer())["job_id"], "next")
        with self.assertRaises(Conflict):
            self.journal.settle("first", generation, "engine", "cancelled", "receipt")
        self.assertIsNone(self.journal.claim(offer()))
        self.assertEqual(len(self.journal.history("first")), 6)

    def test_crash_before_commit_rolls_back_job_and_event(self):
        self.journal.submit(job("first"), offer())
        worker = self.child(crash, "before_commit")
        worker.join(10)
        self.assertEqual(worker.exitcode, 7)
        self.assertEqual(self.journal.status("first")["state"], "queued")
        self.assertEqual(len(self.journal.history("first")), 1)
        self.assertEqual(self.journal.claim(offer())["grant_round"], 1)

    def test_crash_after_admission_requires_matching_reconciliation(self):
        self.journal.submit(job("first"), offer())
        self.journal.submit(job("next"), offer())
        worker = self.child(crash, "after_commit")
        worker.join(10)
        self.assertEqual(worker.exitcode, 7)
        restarted = Journal(self.path, HOST)
        self.assertIsNone(restarted.claim(offer()))
        owner = restarted.status("first")
        self.assertEqual(owner["state"], "admitted")
        key = "first", owner["generation"]
        with self.assertRaises(Conflict):
            restarted.reconcile(*key, "manual", confirmed_idle=True)
        restarted.lost(*key)
        with self.assertRaises(Conflict):
            restarted.reconcile(*key, "manual", confirmed_idle=False)
        with self.assertRaises(Conflict):
            restarted.reconcile("first", "wrong", "manual", confirmed_idle=True)
        self.assertIsNone(restarted.claim(offer()))
        restarted.reconcile(*key, "manual", confirmed_idle=True)
        self.assertEqual(restarted.status("first")["state"], "failed")
        self.assertEqual(restarted.claim(offer())["job_id"], "next")

    def test_crash_after_ack_keeps_engine_identity(self):
        self.journal.submit(job("first"), offer())
        worker = self.child(crash, "after_ack")
        worker.join(10)
        self.assertEqual(worker.exitcode, 7)
        restarted = Journal(self.path, HOST)
        running = restarted.submit(job("first"), offer())
        self.assertEqual(running["state"], "running")
        self.assertEqual(running["engine_id"], "engine-1")
        self.assertIsNone(restarted.claim(offer()))
        restarted.settle(
            "first", running["generation"], "engine-1", "completed", "receipt"
        )
        self.assertEqual(self.journal.status("first")["state"], "completed")

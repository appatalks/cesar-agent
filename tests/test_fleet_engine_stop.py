"""Stop-request bookkeeping behavior of both mock engines; tempdirs only."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
from fleet_engine import Binding, MockEngine, StopObservation  # noqa: E402
from fleet_engine_store import DurableMockEngine  # noqa: E402


def binding(gpu="GPU-a", digest="d" * 64, ticket="t1", generation="g1"):
    return Binding(
        journal_id="journal",
        job_id="job",
        generation=generation,
        gpu=gpu,
        digest=digest,
        ticket=ticket,
    )


def private_store(root):
    directory = Path(root) / "state"
    directory.mkdir(mode=0o700)
    return DurableMockEngine(directory / "engine.sqlite", create=True)


class TestEngineStop(unittest.TestCase):
    """Every behavior is exercised on MockEngine and DurableMockEngine."""

    def setUp(self):
        self._root = tempfile.TemporaryDirectory()
        self.in_memory = MockEngine()
        self.durable = private_store(self._root.name)
        self.engines = (self.in_memory, self.durable)

    def tearDown(self):
        self._root.cleanup()

    def execution_count(self):
        with closing(sqlite3.connect(self.durable.path.as_uri() + "?mode=rw")) as db:
            return db.execute("SELECT COUNT(*) FROM executions").fetchone()[0]

    def stop_count(self):
        with closing(sqlite3.connect(self.durable.path.as_uri() + "?mode=rw")) as db:
            return db.execute(
                "SELECT COUNT(*) FROM executions WHERE stop_id IS NOT NULL"
            ).fetchone()[0]

    def test_request_stop_duplicate_returns_same_stop_id(self):
        for engine in self.engines:
            with self.subTest(engine=type(engine).__name__):
                engine.launch(binding())
                first = engine.request_stop(binding())
                second = engine.request_stop(binding())
                self.assertIsInstance(first, StopObservation)
                self.assertFalse(first.acknowledged)
                self.assertTrue(first.stop_id)
                self.assertEqual(first.stop_id, second.stop_id)
                self.assertFalse(second.acknowledged)
                self.assertEqual(
                    len(engine._stops) if engine is self.in_memory else 1, 1
                )

    def test_acknowledge_stop_is_stable_true(self):
        for engine in self.engines:
            with self.subTest(engine=type(engine).__name__):
                engine.launch(binding())
                requested = engine.request_stop(binding())
                first = engine.acknowledge_stop(requested.execution_id)
                again = engine.acknowledge_stop(requested.execution_id)
                self.assertTrue(first.acknowledged)
                self.assertEqual(first.stop_id, requested.stop_id)
                self.assertEqual(first.acknowledged, again.acknowledged)
                self.assertEqual(first.stop_id, again.stop_id)

    def test_unknown_or_mismatched_binding_returns_none_and_never_launches(self):
        for engine in self.engines:
            with self.subTest(engine=type(engine).__name__):
                engine.launch(binding())
                self.assertIsNone(engine.request_stop(binding(gpu="GPU-b")))
                self.assertIsNone(engine.request_stop(binding(ticket="t2")))
                fresh = binding(generation="g2")
                self.assertIsNone(engine.request_stop(fresh))
                if engine is self.durable:
                    self.assertEqual(self.execution_count(), 1)
                else:
                    self.assertEqual(len(self.in_memory._by_execution), 1)
                self.assertEqual(len(self.in_memory._stops), 0)
                self.assertEqual(self.stop_count(), 0)

    def test_acknowledge_without_prior_request_rejected(self):
        for engine in self.engines:
            with self.subTest(engine=type(engine).__name__):
                execution_id = engine.launch(binding(generation="g3"))
                with self.assertRaises(ValueError):
                    engine.acknowledge_stop(execution_id)
                with self.assertRaises(ValueError):
                    engine.acknowledge_stop("no-such-id")

    def test_terminal_never_overwritten_by_stop_evidence(self):
        for engine in self.engines:
            with self.subTest(engine=type(engine).__name__):
                execution_id = engine.launch(binding())
                requested = engine.request_stop(binding())
                acknowledged = engine.acknowledge_stop(execution_id)
                finished = engine.finish(execution_id, "completed")
                self.assertEqual(finished.outcome, "completed")
                stable = engine.request_stop(binding())
                self.assertEqual(stable.stop_id, requested.stop_id)
                self.assertTrue(stable.acknowledged)
                after = engine.acknowledge_stop(execution_id)
                self.assertEqual(after, acknowledged)
                observed = engine.lookup(binding())
                self.assertEqual(observed.outcome, "completed")
                self.assertEqual(observed.receipt, finished.receipt)

    def test_terminal_without_prior_stop_creates_no_new_stop(self):
        for engine in self.engines:
            with self.subTest(engine=type(engine).__name__):
                execution_id = engine.launch(binding(generation="g4"))
                engine.finish(execution_id, "failed")
                self.assertIsNone(engine.request_stop(binding(generation="g4")))
                self.assertEqual(self.stop_count() if engine is self.durable else 0, 0)
                if engine is self.in_memory:
                    self.assertEqual(len(engine._stops), 0)

    def test_stop_uuid_and_ack_persist_across_reopen(self):
        target = binding()
        first = self.durable.launch(target)
        requested = self.durable.request_stop(target)
        acknowledged = self.durable.acknowledge_stop(first)
        self.durable.finish(first, "cancelled")
        reopened = DurableMockEngine(self.durable.path)
        self.assertEqual(reopened.request_stop(target).stop_id, requested.stop_id)
        self.assertEqual(reopened.acknowledge_stop(first), acknowledged)
        observed = reopened.lookup(target)
        self.assertEqual(observed.outcome, "cancelled")
        self.assertEqual(observed.receipt, reopened.finish(first, "cancelled").receipt)

    def test_concurrent_request_stop_returns_one_stop_id(self):
        for engine in self.engines:
            with self.subTest(engine=type(engine).__name__):
                target = binding(generation="g5")
                engine.launch(target)
                with ThreadPoolExecutor(max_workers=4) as pool:
                    stops = list(
                        pool.map(lambda _: engine.request_stop(target), range(8))
                    )
                self.assertEqual(len({stop.stop_id for stop in stops}), 1)
                self.assertTrue(all(not stop.acknowledged for stop in stops))

    def test_old_store_version_fails_closed(self):
        with closing(
            sqlite3.connect(
                self.durable.path.as_uri() + "?mode=rw", isolation_level=None
            )
        ) as db:
            db.execute("UPDATE identity SET version=1")
        with self.assertRaises(RuntimeError):
            DurableMockEngine(self.durable.path)


if __name__ == "__main__":
    unittest.main()

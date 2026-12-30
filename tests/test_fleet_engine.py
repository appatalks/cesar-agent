"""Unit tests for the synthetic in-memory fleet engine adapter."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
from fleet_engine import Binding, MockEngine, Observation  # noqa: E402


def binding(gpu="GPU-a", digest="d" * 64, ticket="t1", generation="g1"):
    return Binding(
        journal_id="journal",
        job_id="job",
        generation=generation,
        gpu=gpu,
        digest=digest,
        ticket=ticket,
    )


class TestMockEngine(unittest.TestCase):
    def test_duplicate_launch_returns_same_execution_id(self):
        engine = MockEngine()
        first = engine.launch(binding())
        self.assertEqual(first, engine.launch(binding()))

    def test_conflicting_binding_reusing_triple_rejected(self):
        engine = MockEngine()
        engine.launch(binding(gpu="GPU-a"))
        with self.assertRaises(ValueError):
            engine.launch(binding(gpu="GPU-b"))

    def test_active_then_finished_evidence(self):
        engine = MockEngine()
        active = engine.launch(binding())
        seen = engine.lookup(binding())
        self.assertIsInstance(seen, Observation)
        self.assertIsNone(seen.outcome)
        self.assertIsNone(seen.receipt)
        finished = engine.finish(active, "completed")
        self.assertEqual(finished.outcome, "completed")
        self.assertTrue(finished.receipt)
        again = engine.lookup(binding())
        self.assertEqual(again.outcome, "completed")
        self.assertEqual(again.receipt, finished.receipt)

    def test_finish_idempotent_and_conflicting(self):
        engine = MockEngine()
        active = engine.launch(binding())
        engine.finish(active, "failed")
        again = engine.finish(active, "failed")
        self.assertEqual(again.outcome, "failed")
        with self.assertRaises(ValueError):
            engine.finish(active, "cancelled")
        with self.assertRaises(ValueError):
            engine.finish(active, "exploded")
        with self.assertRaises(ValueError):
            engine.finish("no-such-id", "completed")

    def test_concurrent_launch_returns_one_id(self):
        engine = MockEngine()
        target = binding()
        with ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(lambda _: engine.launch(target), range(32)))
        self.assertEqual(len(set(ids)), 1)

    def test_lookup_never_launches(self):
        engine = MockEngine()
        self.assertIsNone(engine.lookup(binding()))
        self.assertEqual(len(engine._by_execution), 0)

    def test_binding_is_frozen_and_validated(self):
        engine = MockEngine()
        engine.launch(binding())
        seen = engine.lookup(binding())
        with self.assertRaises(FrozenInstanceError):
            seen.binding.gpu = "other"
        with self.assertRaises(ValueError):
            Binding("journal", "job", "g1", "GPU-a", "", "t1")
        with self.assertRaises(ValueError):
            engine.launch("not-a-binding")


if __name__ == "__main__":
    unittest.main()

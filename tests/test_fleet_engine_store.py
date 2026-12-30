"""Persistence behavior of the durable mock engine store; tempdirs only."""

from contextlib import closing
import multiprocessing
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
from fleet_engine import Binding, Observation  # noqa: E402
from fleet_engine_store import DurableMockEngine  # noqa: E402
from fleet_state import StateChanged  # noqa: E402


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


def _child_launch(path, target, conn):
    conn.send(DurableMockEngine(path).launch(target))


class DurableMockEngineStore(unittest.TestCase):
    def test_active_execution_survives_reopen(self):
        with tempfile.TemporaryDirectory() as root:
            engine = private_store(root)
            target = binding()
            first = engine.launch(target)
            seen = engine.lookup(target)
            self.assertIsInstance(seen, Observation)
            self.assertEqual(seen.execution_id, first)
            self.assertIsNone(seen.outcome)
            self.assertIsNone(seen.receipt)
            reopened = DurableMockEngine(engine.path)
            self.assertTrue(reopened.store_id)
            self.assertEqual(reopened.store_id, engine.store_id)
            self.assertEqual(reopened.launch(target), first)
            observed = reopened.lookup(target)
            self.assertEqual(observed.execution_id, first)
            self.assertIsNone(observed.outcome)

    def test_terminal_execution_survives_reopen(self):
        with tempfile.TemporaryDirectory() as root:
            engine = private_store(root)
            target = binding()
            first = engine.launch(target)
            finished = engine.finish(first, "completed")
            self.assertEqual(finished.outcome, "completed")
            self.assertTrue(finished.receipt)
            reopened = DurableMockEngine(engine.path)
            observed = reopened.lookup(target)
            self.assertEqual(observed.execution_id, first)
            self.assertEqual(observed.outcome, "completed")
            self.assertEqual(observed.receipt, finished.receipt)
            repeat = reopened.finish(first, "completed")
            self.assertEqual(repeat.receipt, finished.receipt)
            # A terminal record still answers an exact duplicate launch.
            self.assertEqual(reopened.launch(target), first)

    def test_conflicting_binding_rejected_across_restart(self):
        with tempfile.TemporaryDirectory() as root:
            engine = private_store(root)
            target = binding()
            first = engine.launch(target)
            reopened = DurableMockEngine(engine.path)
            for conflicting in (
                binding(gpu="GPU-b"),
                binding(digest="e" * 64),
                binding(ticket="t2"),
            ):
                with self.assertRaises(ValueError):
                    reopened.launch(conflicting)
            self.assertEqual(reopened.launch(target), first)

    def test_finish_idempotent_and_conflicting(self):
        with tempfile.TemporaryDirectory() as root:
            engine = private_store(root)
            first = engine.launch(binding())
            finished = engine.finish(first, "failed")
            again = engine.finish(first, "failed")
            self.assertEqual(again.outcome, "failed")
            self.assertEqual(again.receipt, finished.receipt)
            with self.assertRaises(ValueError):
                engine.finish(first, "cancelled")
            with self.assertRaises(ValueError):
                engine.finish(first, "exploded")
            with self.assertRaises(ValueError):
                engine.finish("no-such-id", "completed")

    def test_lookup_never_launches(self):
        with tempfile.TemporaryDirectory() as root:
            engine = private_store(root)
            uri = engine.path.as_uri() + "?mode=rw"
            self.assertIsNone(engine.lookup(binding()))
            with closing(sqlite3.connect(uri, uri=True)) as db:
                count = db.execute("SELECT COUNT(*) FROM executions").fetchone()[0]
            self.assertEqual(count, 0)
            engine.launch(binding())
            # Only an exact full binding matches; another gpu is not found.
            self.assertIsNone(engine.lookup(binding(gpu="GPU-b")))
            with closing(sqlite3.connect(uri, uri=True)) as db:
                count = db.execute("SELECT COUNT(*) FROM executions").fetchone()[0]
            self.assertEqual(count, 1)

    def test_explicit_create_requires_private_existing_parent(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / "state"
            directory.mkdir(mode=0o700)
            path = directory / "engine.sqlite"
            with self.assertRaises(FileNotFoundError):
                DurableMockEngine(path)
            engine = DurableMockEngine(path, create=True)
            self.assertEqual(stat.S_IMODE(os.lstat(path).st_mode), 0o600)
            self.assertTrue(engine.store_id)
            with self.assertRaises(FileExistsError):
                DurableMockEngine(path, create=True)
            public = Path(root) / "public"
            public.mkdir(mode=0o700)
            os.chmod(public, 0o750)
            with self.assertRaises(StateChanged):
                DurableMockEngine(public / "engine.sqlite")
            with self.assertRaises(ValueError):
                DurableMockEngine(Path(root) / "absent" / "engine.sqlite")

    def test_store_file_replacement_and_unsafe_files_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            engine = private_store(root)
            target = binding()
            first = engine.launch(target)
            path = engine.path
            replacement = path.with_name("replacement.sqlite")
            replacement.write_bytes(path.read_bytes())
            os.chmod(replacement, 0o600)
            os.replace(replacement, path)  # new inode, identical content
            with self.assertRaises(RuntimeError):
                engine.lookup(target)
            adopted = DurableMockEngine(path)
            self.assertEqual(adopted.store_id, engine.store_id)
            alias = path.with_name("alias.sqlite")
            os.link(path, alias)
            with self.assertRaises(RuntimeError):
                adopted.launch(target)
            alias.unlink()
            real = path.with_name("real.sqlite")
            os.replace(path, real)
            path.symlink_to(real)
            with self.assertRaises(RuntimeError):
                adopted.lookup(target)
            path.unlink()
            os.replace(real, path)
            os.chmod(path, 0o644)
            with self.assertRaises(RuntimeError):
                adopted.lookup(target)
            os.chmod(path, 0o600)
            self.assertEqual(adopted.launch(target), first)

    def test_concurrent_launch_race(self):
        context = multiprocessing.get_context("spawn")
        with tempfile.TemporaryDirectory() as root:
            engine = private_store(root)
            target = binding()
            receiving, sending = context.Pipe(duplex=False)
            children = [
                context.Process(
                    target=_child_launch,
                    args=(str(engine.path), target, sending),
                )
                for _ in range(4)
            ]
            try:
                for child in children:
                    child.start()
                sending.close()
                ids = []
                for _ in children:
                    self.assertTrue(receiving.poll(20), "child never answered")
                    ids.append(receiving.recv())
                for child in children:
                    child.join(10)
                    self.assertEqual(child.exitcode, 0)
                self.assertEqual(len(set(ids)), 1)
                observed = engine.lookup(target)
                self.assertEqual(observed.execution_id, ids[0])
            finally:
                receiving.close()
                for child in children:
                    if child.is_alive():
                        child.kill()
                    child.join(5)
                    child.close()


if __name__ == "__main__":
    unittest.main()

"""Explicit synthetic recovery. Never infer GPU settlement from client exit."""

from dataclasses import replace
import os
from pathlib import Path
import socket
import unittest
from unittest.mock import patch

import test_fleet_owner as support
import test_fleet_owner_engine as engine_support
from fleet_owner import Owner, OwnerError, Service
from fleet_state import StateChanged


class ReservationRecovery(unittest.TestCase):
    submit = support.OwnerTests.submit
    ticket = support.OwnerTests.ticket
    call = engine_support.EngineOwner.call

    def setUp(self):
        engine_support.EngineOwner.setUp(self)

    def stranded(self):
        self.submit()
        started = self.call("execute")
        terminal = self.engine.finish(started["execution"], "completed")
        with patch.object(self.owner, "release", side_effect=OSError):
            with self.assertRaises(OSError):
                self.owner.handle(
                    {"op": "collect", "job_id": "job", "as": "a"}, os.getuid()
                )
        return started, terminal

    def test_explicit_recovery_checks_engine_again_and_audits_cleanup(self):
        started, terminal = self.stranded()
        self.assertEqual(self.ticket(), started["engine"])
        self.assertEqual(self.call("collect")["state"], "completed")
        self.assertTrue(self.ticket(), "status/collection must not silently recover")
        recovered = self.call("recover")
        self.assertTrue(recovered["recovered"])
        self.assertEqual(recovered["receipt"], terminal.receipt)
        self.assertIsNone(self.ticket())
        self.assertFalse(self.call("recover")["recovered"])
        history = self.owner.journal.history("job")
        self.assertEqual(
            [e["action"] for e in history[-4:]],
            ["recovery-requested", "recovery-completed"] * 2,
        )
        self.assertTrue(
            all(e["execution"] == started["execution"] for e in history[-4:])
        )
        self.assertEqual(self.call("execute")["code"], "conflict")

    def test_missing_or_mismatched_evidence_cannot_recover(self):
        started, terminal = self.stranded()
        for observed in (
            None,
            replace(terminal, receipt="wrong"),
            replace(terminal, outcome="failed"),
            replace(terminal, execution_id="other"),
            replace(terminal, binding=replace(terminal.binding, generation="other")),
        ):
            with patch.object(self.engine, "lookup", return_value=observed):
                reply = self.call(
                    "recover", confirmed_idle=True, receipt=terminal.receipt
                )
                self.assertEqual(reply["code"], "conflict")
            self.assertEqual(self.ticket(), started["engine"])

    def test_other_principal_and_active_job_cannot_recover(self):
        self.submit()
        started = self.call("execute")
        self.assertEqual(self.call("recover")["code"], "conflict")
        self.assertEqual(self.call("recover", **{"as": "b"})["code"], "unauthorized")
        self.assertEqual(self.ticket(), started["engine"])

    def test_newer_ticket_is_never_removed_by_old_terminal_evidence(self):
        self.stranded()
        target = support.node.state_dir() / support.GPU
        target.write_text("b" * 32)
        self.assertEqual(self.call("recover")["code"], "conflict")
        self.assertEqual(self.ticket(), "b" * 32)
        self.assertEqual(
            self.owner.journal.history("job")[-1]["action"], "recovery-requested"
        )

    def test_interrupted_recovery_keeps_intent_and_retry_does_not_launch(self):
        started, _ = self.stranded()
        with patch.object(self.owner, "release", side_effect=OSError):
            with self.assertRaises(OSError):
                self.owner.handle(
                    {"op": "recover", "job_id": "job", "as": "a"}, os.getuid()
                )
        self.assertEqual(
            self.owner.journal.history("job")[-1]["action"], "recovery-requested"
        )
        self.assertEqual(self.ticket(), started["engine"])
        with patch.object(
            self.engine, "launch", side_effect=AssertionError("must not relaunch")
        ):
            self.assertTrue(self.call("recover")["recovered"])

    def test_lost_reply_after_unlink_retries_only_cleanup_not_execution(self):
        self.stranded()
        original = self.owner.journal.audit_recovery

        def interrupted(job_id, action):
            if action == "recovery-completed":
                raise OSError("synthetic audit failure after unlink")
            return original(job_id, action)

        with patch.object(
            self.owner.journal, "audit_recovery", side_effect=interrupted
        ):
            with self.assertRaises(OSError):
                self.owner.handle(
                    {"op": "recover", "job_id": "job", "as": "a"}, os.getuid()
                )
        self.assertIsNone(self.ticket())
        self.assertEqual(
            self.owner.journal.history("job")[-1]["action"], "recovery-requested"
        )
        with patch.object(
            self.engine, "launch", side_effect=AssertionError("must not relaunch")
        ):
            self.assertFalse(self.call("recover")["recovered"])
        self.assertEqual(
            self.owner.journal.history("job")[-1]["action"], "recovery-completed"
        )


class SocketRecovery(unittest.TestCase):
    def setUp(self):
        support.OwnerTests.setUp(self)

    def stale(self):
        self.service.__exit__()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as endpoint:
            endpoint.bind(str(self.socket_path))
            info = self.socket_path.lstat()
        return info.st_dev, info.st_ino

    def test_stale_socket_requires_exact_identity_and_explicit_opt_in(self):
        expected = self.stale()
        with self.assertRaises(OSError):
            with Service(self.owner, self.socket_path):
                self.fail("implicit recovery")
        with Service(self.owner, self.socket_path, recover_socket=expected):
            reply = self.client.call(op="list", **{"as": "a"})
            self.assertTrue(reply["ok"])
        self.assertFalse(self.socket_path.exists())

    def test_active_owner_cannot_be_displaced_even_with_exact_socket_identity(self):
        info = self.socket_path.lstat()
        with self.assertRaises(BlockingIOError):
            with Service(
                self.owner, self.socket_path, recover_socket=(info.st_dev, info.st_ino)
            ):
                self.fail("active owner displaced")
        self.assertTrue(self.client.call(op="list", **{"as": "a"})["ok"])

    def test_live_foreign_listener_is_not_treated_as_stale(self):
        self.service.__exit__()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as endpoint:
            endpoint.bind(str(self.socket_path))
            endpoint.listen(1)
            info = self.socket_path.lstat()
            with self.assertRaises(OwnerError):
                with Service(
                    self.owner,
                    self.socket_path,
                    recover_socket=(info.st_dev, info.st_ino),
                ):
                    self.fail("live listener removed")
            self.assertTrue(self.socket_path.exists())
        self.socket_path.unlink()

    def test_wrong_inode_and_non_socket_are_rejected_without_unlink(self):
        expected = self.stale()
        with self.assertRaises(OwnerError):
            with Service(
                self.owner,
                self.socket_path,
                recover_socket=(expected[0], expected[1] + 1),
            ):
                self.fail("wrong identity accepted")
        self.assertTrue(self.socket_path.exists())
        self.socket_path.unlink()
        self.socket_path.write_text("keep")
        info = self.socket_path.lstat()
        with self.assertRaises(OwnerError):
            with Service(
                self.owner, self.socket_path, recover_socket=(info.st_dev, info.st_ino)
            ):
                self.fail("regular file removed")
        self.assertEqual(self.socket_path.read_text(), "keep")


class FilesystemIdentity(unittest.TestCase):
    def setUp(self):
        support.OwnerTests.setUp(self)

    def test_directory_replacement_blocks_requests_until_original_is_restored(self):
        root = support.node.state_dir()
        saved = root.with_name("saved-state")
        root.rename(saved)
        root.mkdir(mode=0o700)
        try:
            reply = self.client.call(op="list", **{"as": "a"})
            self.assertEqual(reply["code"], "unavailable")
        finally:
            root.rmdir()
            saved.rename(root)
        self.assertTrue(self.client.call(op="list", **{"as": "a"})["ok"])

    def test_unsafe_directory_permissions_are_not_silently_repaired(self):
        root = support.node.state_dir()
        root.chmod(0o755)
        try:
            self.assertEqual(
                self.client.call(op="list", **{"as": "a"})["code"], "unavailable"
            )
            self.assertEqual(root.stat().st_mode & 0o777, 0o755)
        finally:
            root.chmod(0o700)

    def test_lock_or_binding_symlink_is_rejected_without_touching_target(self):
        self.service.__exit__()
        root = support.node.state_dir()
        for name in ("owner.lock", "owner-journal"):
            path = root / name
            saved = path.with_name(name + ".saved")
            path.rename(saved)
            target = self.home / "target"
            target.write_text("keep")
            target.chmod(0o600)
            path.symlink_to(target)
            try:
                with self.assertRaises(StateChanged):
                    with Service(self.owner, self.socket_path):
                        self.fail("symlink accepted")
                self.assertEqual(target.read_text(), "keep")
                self.assertTrue(path.is_symlink())
            finally:
                path.unlink()
                saved.rename(path)
        with Service(self.owner, self.socket_path):
            self.assertTrue(self.client.call(op="list", **{"as": "a"})["ok"])

    def test_journal_symlink_is_rejected_not_resolved(self):
        saved = self.journal_path.with_name("saved.sqlite")
        self.journal_path.rename(saved)
        self.journal_path.symlink_to(saved)
        try:
            with self.assertRaises(OwnerError):
                Owner(self.journal_path, self.policy_path, sample=support.fleet.current)
            self.assertEqual(
                self.client.call(op="list", **{"as": "a"})["code"], "conflict"
            )
        finally:
            self.journal_path.unlink()
            saved.rename(self.journal_path)

    def test_all_guards_close_even_when_lock_close_raises(self):
        root_guard = self.service._guard
        socket_guard = self.service._socket_guard
        lock = self.service._lock

        class FailingClose:
            def close(self):
                lock.close()
                raise OSError("synthetic close failure")

        self.service._lock = FailingClose()
        with self.assertRaises(OSError):
            self.service.__exit__()
        for guard in (root_guard, socket_guard):
            with self.assertRaises(StateChanged):
                guard.check()
        self.assertIsNone(self.owner._guard)
        self.assertIsNone(self.service._lock)

    def test_startup_identity_probe_failure_preserves_error_and_unknown_socket(self):
        self.service.__exit__()
        original = Path.lstat

        def probe(path, *args, **kwargs):
            if path == self.socket_path:
                raise OSError("synthetic identity probe failure")
            return original(path, *args, **kwargs)

        attempt = Service(self.owner, self.socket_path)
        with patch.object(Path, "lstat", probe):
            with self.assertRaisesRegex(OSError, "identity probe"):
                attempt.__enter__()
        self.assertIsNone(attempt._lock)
        self.assertIsNone(attempt._guard)
        self.assertTrue(self.socket_path.exists())
        info = self.socket_path.lstat()
        with Service(
            self.owner, self.socket_path, recover_socket=(info.st_dev, info.st_ino)
        ):
            self.assertTrue(self.client.call(op="list", **{"as": "a"})["ok"])

    def test_shutdown_never_unlinks_replacement_socket_path(self):
        self.socket_path.unlink()
        self.socket_path.write_text("replacement-file")
        with self.assertRaises(OwnerError):
            self.service.__exit__()
        self.assertEqual(self.socket_path.read_text(), "replacement-file")


if __name__ == "__main__":
    unittest.main()

"""Fault injection around owner file publication; not a power-loss test."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_fleet_owner as support
import fleet_owner as owner_module
from fleet_owner import Owner, Service, publish


class Publication(unittest.TestCase):
    def test_failed_link_leaves_no_ticket_or_temporary_file(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "ticket"
            with patch.object(owner_module.os, "link", side_effect=OSError):
                with self.assertRaises(OSError):
                    publish(target, "a" * 32)
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_publication_is_complete_private_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "ticket"
            publish(target, "a" * 32)
            self.assertEqual(target.read_text(), "a" * 32)
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                publish(target, "b" * 32)
            self.assertEqual(target.read_text(), "a" * 32)
            self.assertEqual(list(Path(root).iterdir()), [target])


class OwnerFiles(unittest.TestCase):
    submit = support.OwnerTests.submit
    ticket = support.OwnerTests.ticket

    def setUp(self):
        support.OwnerTests.setUp(self)

    def direct(self, op, **extra):
        return self.owner.handle(
            {"op": op, "job_id": "job", "as": "a", **extra}, os.getuid()
        )

    def test_directory_sync_failure_after_ticket_link_never_grants_admission(self):
        self.submit()
        with patch.object(owner_module, "sync_directory", side_effect=OSError):
            with self.assertRaises(OSError):
                self.direct("start")
        self.assertEqual(self.owner.journal.get("job")["state"], "queued")
        ticket = self.ticket()
        self.assertTrue(ticket)
        self.service.__exit__()
        restarted = Owner(
            self.journal_path, self.policy_path, sample=support.fleet.current
        )
        with Service(restarted, self.socket_path):
            self.assertEqual(
                restarted.journal.get("legacy:" + ticket)["state"], "uncertain"
            )
            response = self.client.call(op="start", job_id="job", **{"as": "a"})
            self.assertEqual(response["code"], "unavailable")
        self.assertEqual(self.ticket(), ticket)

    def test_terminal_state_is_committed_before_unlink_directory_sync(self):
        self.submit()
        started = self.direct("start")
        self.direct("acknowledge", generation=started["generation"])
        states = []

        def interrupted_sync(root):
            states.append(self.owner.journal.get("job")["state"])
            raise OSError("synthetic directory-sync failure")

        with patch.object(owner_module, "sync_directory", side_effect=interrupted_sync):
            with self.assertRaises(OSError):
                self.direct(
                    "settle",
                    generation=started["generation"],
                    outcome="completed",
                    receipt="synthetic",
                )
        self.assertEqual(states, ["completed"])
        self.assertEqual(self.owner.journal.get("job")["state"], "completed")
        self.assertIsNone(self.ticket())
        self.assertEqual(
            self.client.call(op="start", job_id="job", **{"as": "a"})["code"],
            "conflict",
        )

    def test_interrupted_binding_publication_retries_sync_not_replacement(self):
        self.service.__exit__()
        binding = support.node.state_dir() / "owner-journal"
        binding.unlink()  # disposable fixture, no service or execution remains
        with patch.object(owner_module, "sync_directory", side_effect=OSError):
            with self.assertRaises(OSError):
                with Service(self.owner, self.socket_path):
                    self.fail("service acknowledged failed publication")
        expected = binding.read_text()
        self.assertIn(self.owner.journal.journal_id, expected)
        self.assertFalse(self.socket_path.exists())
        with patch.object(
            owner_module, "sync_directory", wraps=owner_module.sync_directory
        ) as sync:
            with Service(self.owner, self.socket_path):
                self.assertTrue(self.submit()["ok"])
                sync.assert_called_once_with(binding.parent)
        self.assertEqual(binding.read_text(), expected)


if __name__ == "__main__":
    unittest.main()

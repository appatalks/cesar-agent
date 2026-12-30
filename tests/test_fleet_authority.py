"""Cross-controller authority and migration checks with synthetic devices only."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

import test_fleet_owner as support
from fleet_engine import MockEngine
from fleet_owner import Client, Owner, OwnerError, Service
import fleet
import fleet_node as node


def idle(gpu):
    return dict(
        name="synthetic",
        total_mib=8192,
        free_mib=4096,
        util_pct=0,
        pids=[],
        ticket=None,
    )


class AuthorityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))
        self.root = node.state_dir()
        self.root.mkdir(mode=0o700, parents=True)
        self.journal = self.root / "owner.sqlite"
        self.policy = self.home / "policy.json"
        support.write_policy(self.policy)
        self.host = uuid.uuid4().hex
        self.socket = self.home / "service.sock"
        self.client = Client(self.socket)
        self.owner = self.make(create=True, adapter=MockEngine())

    def make(self, **kwargs):
        return Owner(
            self.journal,
            self.policy,
            host=self.host,
            authority_root=self.root,
            sample=idle,
            **kwargs,
        )

    def execute(self):
        self.assertTrue(support.OwnerTests.submit(self)["ok"])
        return self.client.call(op="execute", job_id="job", **{"as": "a"})

    def test_two_controller_homes_one_authority_and_persistent_ticket(self):
        with Service(self.owner, self.socket):
            started = self.execute()
            other = self.home / "other"
            other.mkdir(mode=0o700)
            code = """
from fleet_owner import Client
import json,sys
c = Client(sys.argv[1])
assert c.call(op="submit",job_id="job-b",gpu=sys.argv[2],digest=sys.argv[3],project="q",capability="inference",**{"as":"b"})["ok"]
print(json.dumps(c.call(op="execute",job_id="job-b",**{"as":"b"})))
"""
            child = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    code,
                    str(self.socket),
                    support.GPU,
                    support.DIGEST,
                ],
                cwd=support.SCRIPTS,
                env={"HOME": str(other)},
                capture_output=True,
                check=True,
                timeout=8,
            )
            self.assertEqual(json.loads(child.stdout)["code"], "unavailable")
            self.assertEqual(list(other.iterdir()), [])
            with patch.dict(os.environ, HOME=str(other)):
                # Even a service process with a different HOME uses the same root.
                with (
                    self.assertRaises(BlockingIOError),
                    Service(self.make(), other / "second.sock"),
                ):
                    self.fail("second service acquired the same root")
                self.assertEqual(
                    self.client.call(op="collect", job_id="job", **{"as": "a"})[
                        "evidence"
                    ],
                    "active",
                )
        with patch.dict(os.environ, HOME=str(other)):
            restarted = self.make(adapter=self.owner.adapter)
            with Service(restarted, self.socket):
                self.assertEqual(restarted.journal.get("job")["state"], "uncertain")
                self.assertEqual(
                    (self.root / support.GPU).read_text(), started["engine"]
                )
                restarted.adapter.finish(started["execution"], "completed")
                self.assertEqual(
                    self.client.call(op="collect", job_id="job", **{"as": "a"})[
                        "state"
                    ],
                    "completed",
                )
                self.assertTrue(
                    self.client.call(op="execute", job_id="job-b", **{"as": "b"})[
                        "launched"
                    ]
                )
                self.assertFalse(node.state_dir().exists())

    def test_concurrent_second_root_for_same_host_is_refused_in_another_process(self):
        other = self.home / "alternate"
        other.mkdir(mode=0o700)
        code = """
from pathlib import Path
from fleet_owner import Owner, OwnerError, Service
import sys
root = Path(sys.argv[1])
owner = Owner(root/"owner.sqlite", sys.argv[2], host=sys.argv[3], authority_root=root,
              sample=lambda gpu: None, create=True)
try:
    with Service(owner, root/"different.sock"):
        raise SystemExit("duplicate service started")
except OwnerError as error:
    if error.code != "conflict": raise
    print("conflict")
"""
        with Service(self.owner, self.socket):
            child = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    code,
                    str(other),
                    str(self.policy),
                    self.host,
                ],
                cwd=support.SCRIPTS,
                env={"HOME": str(other)},
                capture_output=True,
                timeout=8,
                check=True,
            )
            self.assertEqual(child.stdout, b"conflict\n")
            self.assertFalse((other / "owner-journal").exists())
            self.assertFalse((other / "different.sock").exists())
            self.assertTrue(self.execute()["launched"])

    def test_failed_start_releases_the_host_claim(self):
        self.socket.write_text("not a socket")
        with self.assertRaises(OSError), Service(self.owner, self.socket):
            self.fail("owner replaced an existing file")
        self.assertEqual(self.socket.read_text(), "not a socket")
        self.socket.unlink()
        with Service(self.owner, self.socket):
            self.assertTrue(self.execute()["launched"])

    def test_pinned_root_and_host_cannot_be_redirected_by_environment(self):
        with patch.dict(os.environ, HOME=str(self.home / "elsewhere")):
            with self.assertRaises(OwnerError):
                Owner(self.journal, self.policy, host=self.host, sample=idle)
        with self.assertRaises(OwnerError):
            Owner(
                self.journal,
                self.policy,
                host=uuid.uuid4().hex,
                authority_root=self.root,
                sample=idle,
            )
        with self.assertRaises(OwnerError):
            Owner(self.journal, self.policy, authority_root=self.root, sample=idle)
        with self.assertRaises(OwnerError):
            Owner(
                self.home / "other.sqlite",
                self.policy,
                host=self.host,
                authority_root=self.root,
                sample=idle,
                create=True,
            )
        self.assertFalse((self.home / "other.sqlite").exists())

    def test_old_reconcile_cannot_delete_managed_fence_even_while_stopped(self):
        with patch.object(
            fleet,
            "current",
            side_effect=lambda gpu: {
                **idle(gpu),
                "ticket": (self.root / gpu).read_text(),
            },
        ):
            with Service(self.owner, self.socket):
                started = self.execute()
                with self.assertRaises(fleet.Unavailable):
                    fleet.reconcile(support.GPU, started["engine"])
            with self.assertRaises(fleet.Unavailable):
                fleet.reconcile(support.GPU, started["engine"])
            self.assertEqual((self.root / support.GPU).read_text(), started["engine"])

    def test_legacy_reservations_block_migration_then_cannot_bypass_it(self):
        with patch.object(fleet, "current", side_effect=idle):
            with fleet.reserve(support.GPU, 0):
                with (
                    self.assertRaises(BlockingIOError),
                    Service(self.owner, self.socket),
                ):
                    self.fail("owner raced a legacy client")
                self.assertFalse((self.root / "owner-journal").exists())
                self.assertFalse((self.root / "owner.lock").exists())
            with Service(self.owner, self.socket):
                with (
                    self.assertRaises(fleet.Unavailable),
                    fleet.reserve(support.GPU, 0),
                ):
                    self.fail("legacy client bypassed active owner")
            with self.assertRaises(fleet.Unavailable), fleet.reserve(support.GPU, 0):
                self.fail("legacy client bypassed stopped owner")

    def test_restart_without_adapter_cannot_replace_engine_receipt_with_operator_claim(
        self,
    ):
        with Service(self.owner, self.socket):
            started = self.execute()
        with Service(self.make(), self.socket):
            response = self.client.call(
                op="reconcile",
                job_id="job",
                generation=started["generation"],
                confirmed_idle=True,
                receipt="claimed",
                **{"as": "a"},
            )
            self.assertEqual(response["code"], "unauthorized")
            self.assertEqual((self.root / support.GPU).read_text(), started["engine"])
            self.assertEqual(self.owner.journal.get("job")["state"], "uncertain")

    def test_malformed_telemetry_cannot_issue_a_ticket(self):
        self.owner.sample = lambda gpu: {**idle(gpu), "free_mib": True}
        with Service(self.owner, self.socket):
            self.assertEqual(self.execute()["code"], "unavailable")
            self.assertFalse((self.root / support.GPU).exists())

    def test_stale_telemetry_cannot_replace_independent_fence(self):
        with Service(self.owner, self.socket):
            ticket = self.root / support.GPU
            ticket.write_text(uuid.uuid4().hex)
            ticket.chmod(0o600)
            before = ticket.read_bytes()
            self.assertEqual(self.execute()["code"], "unavailable")
            self.assertEqual(ticket.read_bytes(), before)

    def test_replacing_lock_file_does_not_grant_second_service(self):
        with Service(self.owner, self.socket):
            (self.root / "owner.lock").rename(self.root / "moved-lock")
            with (
                self.assertRaises(BlockingIOError),
                Service(self.make(), self.home / "other.sock"),
            ):
                self.fail("replaced lock bypassed the directory lock")


if __name__ == "__main__":
    unittest.main()

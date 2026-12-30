"""Host owner protocol experiments: identity, policy, fences and recovery."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import multiprocessing
import os
import socket
import sqlite3
import threading
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch
import uuid

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
import fleet  # noqa: E402
import fleet_node as node  # noqa: E402
from fleet_owner import Client, Owner, OwnerError, Policy, Service  # noqa: E402
from fleet_owner import HOST_NAME  # noqa: E402

GPU = "GPU-00000000-0000-0000-0000-00000000000a"
OTHER = GPU[:-1] + "b"
UID = str(os.getuid())
DIGEST = hashlib.sha256(b"synthetic").hexdigest()


def write_policy(path, principals=None, grants=None):
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "operators": ["a"],
                "principals": principals or {UID: ["a", "b"]},
                "grants": grants
                if grants is not None
                else [
                    {"principal": "a", "project": "p", "capability": "render"},
                    {"principal": "b", "project": "q", "capability": "inference"},
                    {
                        "principal": "a",
                        "project": "r",
                        "capability": "render",
                        "gpu": OTHER,
                    },
                ],
            }
        )
    )
    path.chmod(0o600)


def crash_owner(home, point, ready):
    """A separate owner process dies without Python or service cleanup."""
    home = Path(home)
    with (
        patch.dict(os.environ, HOME=str(home)),
        patch.object(
            node,
            "query",
            side_effect=lambda f: [(GPU, "test", 8000, 4096, 0)]
            if f.startswith("gpu=")
            else [],
        ),
    ):
        policy = home / "policy.json"
        write_policy(policy)
        owner = Owner(home / "owner.sqlite", policy, sample=fleet.current, create=True)
        with Service(owner, home / "owner.sock"):
            request = dict(
                op="submit",
                job_id="crashed",
                project="p",
                capability="render",
                gpu=GPU,
                digest=DIGEST,
            )
            owner.handle({**request, "as": "a"}, os.getuid())
            started = owner.handle(
                dict(op="start", job_id="crashed", **{"as": "a"}), os.getuid()
            )
            ready.send(started)
            if point == "release":
                owner.handle(
                    dict(
                        op="acknowledge",
                        job_id="crashed",
                        generation=started["generation"],
                        **{"as": "a"},
                    ),
                    os.getuid(),
                )
                with patch.object(owner, "release", side_effect=lambda *a: os._exit(7)):
                    owner.handle(
                        dict(
                            op="settle",
                            job_id="crashed",
                            generation=started["generation"],
                            outcome="completed",
                            receipt="synthetic",
                            **{"as": "a"},
                        ),
                        os.getuid(),
                    )
            os._exit(7)


class OwnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))
        self.apps = []
        self.enterContext(
            patch.object(
                node,
                "query",
                side_effect=lambda f: [(GPU, "test", 8000, 4096, 0)]
                if f.startswith("gpu=")
                else self.apps,
            )
        )
        self.policy_path = self.home / "policy.json"
        write_policy(self.policy_path)
        self.journal_path = self.home / "owner.sqlite"
        self.socket_path = self.home / "owner.sock"
        self.owner = Owner(
            self.journal_path, self.policy_path, sample=fleet.current, create=True
        )
        self.service = Service(self.owner, self.socket_path)
        self.addCleanup(self.service.__exit__, None, None, None)
        self.service.__enter__()
        self.client = Client(self.socket_path)

    def submit(self, name="job", principal="a", gpu=GPU, **extra):
        request = {
            "op": "submit",
            "job_id": name,
            "project": "p" if principal == "a" else "q",
            "capability": "render" if principal == "a" else "inference",
            "gpu": gpu,
            "digest": DIGEST,
            "as": principal,
        }
        request.update(extra)
        return self.client.call(**request)

    def start(self, name="job", principal="a"):
        return self.client.call(op="start", job_id=name, **{"as": principal})

    def ticket(self, gpu=GPU):
        try:
            return (node.state_dir() / gpu).read_text().strip()
        except FileNotFoundError:
            return None

    def test_untrusted_uid_and_ungranted_routes_fail_before_admission(self):
        with patch.object(self.owner, "policy", Policy(self.policy_for_uid("9999"))):
            response = self.client.call(
                op="submit",
                job_id="x",
                **{"as": "solo"},
                project="p",
                capability="render",
                gpu=GPU,
                digest=DIGEST,
            )
        self.assertEqual(response["code"], "unauthorized")
        response = self.client.call(
            op="submit",
            job_id="x",
            **{"as": "stranger"},
            project="p",
            capability="render",
            gpu=GPU,
            digest=DIGEST,
        )
        self.assertEqual(response["code"], "unauthorized")
        self.assertEqual(
            self.client.call(op="status", job_id="x", **{"as": "a"})["code"],
            "unknown",
        )
        response = self.client.call(
            op="submit",
            job_id="x",
            **{"as": "a"},
            project="q",  # granted to b, not a
            capability="render",
            gpu=GPU,
            digest=DIGEST,
        )
        self.assertEqual(response["code"], "unauthorized")
        self.assertEqual(
            self.client.call(op="status", job_id="x", **{"as": "a"})["code"],
            "unknown",
        )
        self.assertTrue(self.submit()["ok"])

    def policy_for_uid(self, uid):
        path = self.home / f"policy-{uid}.json"
        write_policy(path, principals={uid: ["solo"]})
        return path

    def test_lost_reply_retry_is_a_read_not_a_rerun(self):
        first = self.submit()
        self.assertTrue(first["ok"])
        self.assertEqual(first["state"], "queued")
        retry = self.submit()
        self.assertEqual(retry["job_id"], first["job_id"])
        self.assertEqual(len(self.owner.journal.history("job")), 1)
        conflict = self.submit(digest="0" * 64)
        self.assertEqual(conflict["code"], "conflict")

    def test_status_lookup_never_admits(self):
        self.submit()
        status = self.client.call(op="status", job_id="job", **{"as": "a"})
        self.assertTrue(status["ok"])
        self.assertEqual(status["state"], "queued")
        self.assertIsNone(status["generation"])
        self.assertIsNone(self.ticket())

    def test_start_issues_fence_and_blocks_a_second_job(self):
        self.submit()
        self.submit("second", gpu=OTHER)
        started = self.start()
        self.assertTrue(started["ok"])
        self.assertEqual(started["state"], "admitted")
        self.assertEqual(started["engine"], self.ticket())
        duplicate = self.start()
        self.assertEqual(duplicate["engine"], started["engine"])  # no second fence
        self.submit("third")
        blocked = self.start("third")
        self.assertEqual(blocked["code"], "unavailable")
        self.assertEqual(
            self.client.call(op="status", job_id="third", **{"as": "a"})["state"],
            "queued",
        )

    def test_principal_isolation(self):
        self.submit()
        self.start()
        other = self.client.call(op="status", job_id="job", **{"as": "b"})
        self.assertEqual(other["code"], "unauthorized")
        for op in ("cancel", "settle", "lost", "reconcile", "wait"):
            denied = self.client.call(op=op, job_id="job", **{"as": "b"})
            self.assertEqual(denied["code"], "unauthorized", op)
        self.assertTrue(self.submit("b-job", principal="b", gpu=OTHER)["ok"])

    def test_acknowledge_settle_frees_fence_for_next_job(self):
        self.submit()
        started = self.start()
        acknowledged = self.client.call(
            op="acknowledge",
            job_id="job",
            generation=started["generation"],
            **{"as": "a"},
        )
        self.assertEqual(acknowledged["state"], "running")
        settled = self.client.call(
            op="settle",
            job_id="job",
            generation=started["generation"],
            outcome="completed",
            receipt="receipt-1",
            **{"as": "a"},
        )
        self.assertEqual(settled["state"], "completed")
        self.assertIsNone(self.ticket())
        self.submit("next")
        self.assertEqual(self.start("next")["state"], "admitted")

    def test_uncertain_job_requires_confirmed_reconciliation(self):
        self.submit()
        started = self.start()
        lost = self.client.call(
            op="lost", job_id="job", generation=started["generation"], **{"as": "a"}
        )
        self.assertEqual(lost["state"], "uncertain")
        stale = self.client.call(
            op="settle",
            job_id="job",
            generation=started["generation"],
            outcome="completed",
            receipt="r",
            **{"as": "a"},
        )
        self.assertEqual(stale["code"], "conflict")
        unconfirmed = self.client.call(
            op="reconcile",
            job_id="job",
            generation=started["generation"],
            receipt="r",
            confirmed_idle=False,
            **{"as": "a"},
        )
        self.assertEqual(unconfirmed["code"], "conflict")
        self.assertEqual(self.ticket(), started["engine"])
        reconciled = self.client.call(
            op="reconcile",
            job_id="job",
            generation=started["generation"],
            receipt="r",
            confirmed_idle=True,
            **{"as": "a"},
        )
        self.assertEqual(reconciled["state"], "failed")
        self.assertIsNone(self.ticket())

    def test_owner_restart_marks_in_flight_work_uncertain(self):
        self.submit()
        started = self.start()
        restarted = Owner(self.journal_path, self.policy_path, sample=fleet.current)
        with self.assertRaises(OwnerError):
            restarted.adopt()
        self.assertEqual(self.owner.journal.get("job")["state"], "admitted")
        self.service.__exit__()
        self.enterContext(Service(restarted, self.socket_path))
        job = restarted.journal.get("job")
        self.assertEqual(job["state"], "uncertain")
        self.assertEqual(self.ticket(), started["engine"])
        reconciled = self.client.call(
            op="reconcile",
            job_id="job",
            generation=started["generation"],
            receipt="r",
            confirmed_idle=True,
            **{"as": "a"},
        )
        self.assertEqual(reconciled["state"], "failed")

    def test_legacy_fence_blocks_until_reconciled(self):
        legacy = uuid.uuid4().hex
        (node.state_dir()).mkdir(parents=True, exist_ok=True)
        (node.state_dir() / GPU).write_text(legacy)
        (node.state_dir() / GPU).chmod(0o600)
        self.service.__exit__()
        owner = Owner(self.journal_path, self.policy_path, sample=fleet.current)
        self.enterContext(Service(owner, self.socket_path))
        job = self.client.call(op="status", job_id="legacy:" + legacy, **{"as": "a"})
        self.assertTrue(job["ok"])
        self.assertEqual(job["state"], "uncertain")
        self.submit("new")
        blocked = self.start("new")
        self.assertEqual(blocked["code"], "unavailable")
        reconciled = self.client.call(
            op="reconcile",
            job_id="legacy:" + legacy,
            generation=owner.journal.get("legacy:" + legacy)["generation"],
            receipt="r",
            confirmed_idle=True,
            **{"as": "a"},
        )
        self.assertEqual(reconciled["state"], "failed")
        self.assertIsNone(self.ticket())
        self.assertEqual(self.start("new")["state"], "admitted")

    def test_wait_is_bounded_then_completes(self):
        self.submit()
        waiting = self.client.call(
            op="wait", job_id="job", timeout_ms=200, **{"as": "a"}
        )
        self.assertTrue(waiting["timed_out"])
        self.assertEqual(waiting["state"], "queued")
        started = self.start()
        self.client.call(
            op="acknowledge",
            job_id="job",
            generation=started["generation"],
            **{"as": "a"},
        )
        self.client.call(
            op="settle",
            job_id="job",
            generation=started["generation"],
            outcome="completed",
            receipt="r",
            **{"as": "a"},
        )
        done = self.client.call(op="wait", job_id="job", **{"as": "a"})
        self.assertEqual(done["state"], "completed")

    def test_cancel_is_terminal_for_queued_and_intent_for_inflight(self):
        self.submit("queued")
        self.submit("live")
        cancelled = self.client.call(op="cancel", job_id="queued", **{"as": "a"})
        self.assertEqual(cancelled["state"], "cancelled")
        started = self.start("live")
        requested = self.client.call(op="cancel", job_id="live", **{"as": "a"})
        self.assertEqual(requested["state"], "admitted")
        self.assertEqual(requested["cancel_requested"], 1)
        self.client.call(
            op="acknowledge",
            job_id="live",
            generation=started["generation"],
            **{"as": "a"},
        )
        settled = self.client.call(
            op="settle",
            job_id="live",
            generation=started["generation"],
            outcome="cancelled",
            receipt="r",
            **{"as": "a"},
        )
        self.assertEqual(settled["state"], "cancelled")
        self.assertIsNone(self.ticket())

    def test_journal_identity_refuses_a_different_host(self):
        with self.assertRaises(OwnerError):
            Owner(
                self.journal_path,
                self.policy_path,
                host="another-host",
                sample=fleet.current,
            )
        reopened = Owner(self.journal_path, self.policy_path, sample=fleet.current)
        self.assertEqual(reopened.journal.host, HOST_NAME)

    def test_start_race_grants_dispatch_once_and_retry_is_read_only(self):
        self.submit()
        barrier = threading.Barrier(6)

        def contender(_):
            barrier.wait(timeout=5)
            return Client(self.socket_path).call(
                op="start", job_id="job", **{"as": "a"}
            )

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(contender, range(6)))
        self.assertTrue(all(r["ok"] for r in results))
        self.assertEqual(sum(r["dispatch"] for r in results), 1)
        self.assertEqual(len({r["generation"] for r in results}), 1)
        self.assertEqual({r["engine"] for r in results}, {self.ticket()})
        self.assertEqual(len(self.owner.journal.history("job")), 2)

    def test_second_service_cannot_unlink_or_replace_live_socket(self):
        with self.assertRaises(BlockingIOError):
            with Service(self.owner, self.socket_path):
                self.fail("second owner started")
        self.assertTrue(self.socket_path.exists())
        self.assertTrue(self.submit()["ok"])
        self.assertEqual(self.socket_path.stat().st_mode & 0o777, 0o600)

    def test_fence_directory_refuses_a_different_journal_after_shutdown(self):
        self.service.__exit__()
        other = Owner(
            self.home / "other.sqlite",
            self.policy_path,
            sample=fleet.current,
            create=True,
        )
        with self.assertRaises(OwnerError):
            with Service(other, self.home / "other.sock"):
                self.fail("second journal took over old fences")
        with Service(self.owner, self.socket_path):
            self.assertTrue(self.submit()["ok"])

    def test_settlement_before_ack_and_stale_generation_cannot_release(self):
        self.submit()
        started = self.start()
        for generation in (started["generation"], "wrong"):
            response = self.client.call(
                op="settle",
                job_id="job",
                generation=generation,
                outcome="completed",
                receipt="r",
                **{"as": "a"},
            )
            self.assertEqual(response["code"], "conflict")
            self.assertEqual(self.ticket(), started["engine"])
            self.assertEqual(self.owner.journal.get("job")["state"], "admitted")

    def test_non_operator_cannot_settle_own_job_with_a_claimed_receipt(self):
        self.submit("b-job", principal="b")
        started = self.start("b-job", principal="b")
        self.assertTrue(started["ok"])
        for op in ("acknowledge", "settle", "reconcile"):
            denied = self.client.call(
                op=op,
                job_id="b-job",
                generation=started["generation"],
                confirmed_idle=True,
                receipt="claimed",
                outcome="completed",
                **{"as": "b"},
            )
            self.assertEqual(denied["code"], "unauthorized")
        self.assertEqual(self.ticket(), started["engine"])

    def test_admission_failure_after_ticket_creation_strands_a_safe_fence(self):
        self.submit()
        with patch.object(
            self.owner.journal, "transition", side_effect=sqlite3.OperationalError
        ):
            response = self.start()
        self.assertEqual(response["code"], "unavailable")
        ticket = self.ticket()
        self.assertTrue(ticket)
        self.assertEqual(self.owner.journal.get("job")["state"], "queued")
        self.service.__exit__()
        restarted = Owner(self.journal_path, self.policy_path, sample=fleet.current)
        with Service(restarted, self.socket_path):
            self.assertEqual(
                restarted.journal.get("legacy:" + ticket)["state"], "uncertain"
            )
            self.assertEqual(self.start()["code"], "unavailable")
        self.assertEqual(self.ticket(), ticket)

    def test_missing_or_replaced_journal_is_not_silently_recreated(self):
        self.service.__exit__()
        backup = self.journal_path.with_suffix(".backup")
        self.journal_path.rename(backup)
        with self.assertRaises((sqlite3.Error, FileNotFoundError)):
            Owner(self.journal_path, self.policy_path, sample=fleet.current)
        self.assertFalse(self.journal_path.exists())
        Owner(self.journal_path, self.policy_path, sample=fleet.current, create=True)
        with self.assertRaises(OwnerError):
            self.owner.journal.jobs()
        with self.assertRaises(OwnerError):
            with Service(
                Owner(self.journal_path, self.policy_path, sample=fleet.current),
                self.socket_path,
            ):
                self.fail("new journal replaced bound authority")

    def test_busy_gpu_cannot_be_reconciled_by_boolean_assertion(self):
        self.submit()
        started = self.start()
        self.client.call(
            op="lost", job_id="job", generation=started["generation"], **{"as": "a"}
        )
        self.apps.append((GPU, "123"))
        response = self.client.call(
            op="reconcile",
            job_id="job",
            generation=started["generation"],
            receipt="claimed-idle",
            confirmed_idle=True,
            **{"as": "a"},
        )
        self.assertEqual(response["code"], "unavailable")
        self.assertEqual(self.ticket(), started["engine"])

    def test_malformed_requests_do_not_kill_service(self):
        for request in ({"op": []}, {"op": "submit", "minimum": 2**80}, []):
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                conn.settimeout(2)
                conn.connect(str(self.socket_path))
                conn.sendall(json.dumps(request).encode() + b"\n")
                with conn.makefile("rb") as stream:
                    response = json.loads(stream.readline())
            self.assertFalse(response["ok"])
        self.assertTrue(self.submit()["ok"])

    def test_process_crash_and_restart_never_reclaims_by_age_or_status(self):
        ctx = multiprocessing.get_context("spawn")
        for point in ("admission", "release"):
            with self.subTest(point=point):
                home = self.home / point
                home.mkdir(mode=0o700)
                receiving, sending = ctx.Pipe(duplex=False)
                child = ctx.Process(target=crash_owner, args=(home, point, sending))
                child.start()
                sending.close()
                try:
                    self.assertTrue(receiving.poll(10), "owner did not admit")
                    started = receiving.recv()
                    child.join(10)
                    self.assertEqual(child.exitcode, 7)
                    # Recovery is an explicit inode-bound request after the
                    # child was reaped; startup must still prove lock ownership.
                    info = (home / "owner.sock").lstat()
                    with patch.dict(os.environ, HOME=str(home)):
                        owner = Owner(
                            home / "owner.sqlite",
                            home / "policy.json",
                            sample=fleet.current,
                        )
                        with Service(
                            owner,
                            home / "owner.sock",
                            recover_socket=(info.st_dev, info.st_ino),
                        ):
                            job = owner.journal.get("crashed")
                            self.assertEqual(
                                job["state"],
                                "uncertain" if point == "admission" else "completed",
                            )
                            self.assertEqual(self.ticket(), started["engine"])
                            with self.assertRaises(fleet.Unavailable):
                                with fleet.reserve(GPU, 0):
                                    self.fail(
                                        "legacy client bypassed crashed owner fence"
                                    )
                finally:
                    receiving.close()
                    if child.is_alive():
                        child.kill()
                    child.join(5)
                    child.close()

    def test_policy_with_other_writers_is_rejected(self):
        self.policy_path.chmod(0o666)
        with self.assertRaises(OwnerError):
            Policy(self.policy_path)

    def test_missing_policy_fails_closed(self):
        with self.assertRaises(OwnerError):
            Owner(self.journal_path, self.home / "absent.json", sample=fleet.current)


if __name__ == "__main__":
    unittest.main()

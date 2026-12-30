"""End-to-end synthetic ACE-Step tasks. No HTTP, asset access or GPU commands."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
import threading
import unittest
from unittest.mock import patch

import test_fleet_owner as support
import fleet
from fleet_ace_mock import AceMockAdapter
from fleet_endpoint import bind, resolve
from fleet_engine_store import DurableMockEngine
from fleet_owner import EndpointAdapters, Owner, Policy, Service
from fleet_request import freeze
from fleet_request_adapter import BoundMockAdapter


class AceTasks(unittest.TestCase):
    ticket = support.OwnerTests.ticket

    def setUp(self):
        support.OwnerTests.setUp(self)
        self.enterContext(
            patch.dict(
                os.environ,
                ACE_BASE="https://example.invalid:8001",
                ALT_BASE="https://example.invalid:8002",
                CHAT_BASE="https://example.invalid:8003/v1",
            )
        )
        support.write_policy(
            self.policy_path,
            grants=[
                dict(principal="b", project="q", capability=cap)
                for cap in ("ace-step", "inference")
            ],
        )
        self.owner.policy = Policy(self.policy_path)
        fleet.register("gpu", None, support.GPU, ["inference", "ace-step"], True)
        for alias, env, cap in (
            ("audio", "ACE_BASE", "ace-step"),
            ("other", "ALT_BASE", "ace-step"),
            ("text", "CHAT_BASE", "inference"),
        ):
            bind(
                alias, "gpu", fleet.read_node("gpu"), cap, "test-model", env, apply=True
            )
        self.path = self.home / "engine.sqlite"
        self.engine = DurableMockEngine(self.path, create=True)
        self.adapter = self.ace(self.engine)
        self.owner.adapter = self.adapter

    def ace(self, engine, alias="audio", batch=2):
        return AceMockAdapter(
            engine,
            endpoint=resolve(alias, model="test-model", capability="ace-step"),
            batch_size=batch,
        )

    def submit(self, name="job", **kwargs):
        request = self.adapter.request
        values = dict(
            principal="b",
            capability="ace-step",
            request=json.loads(request.body),
            digest=request.digest,
        )
        return support.OwnerTests.submit(self, name, **{**values, **kwargs})

    def call(self, op, job="job", **extra):
        return self.client.call(op=op, job_id=job, **{"as": "b"}, **extra)

    def test_submit_pending_and_complete_batch_after_restart_without_relaunch(self):
        accepted = self.submit()
        self.assertEqual(accepted["endpoint_id"], self.adapter.endpoint.identity)
        self.assertNotIn("request_body", accepted)
        running = self.call("execute")
        self.assertTrue(running["launched"])
        self.assertEqual(self.call("collect")["evidence"], "active")
        self.assertEqual(self.ticket(), running["engine"])
        self.service.__exit__()
        reopened = self.ace(DurableMockEngine(self.path))
        owner = Owner(
            self.journal_path, self.policy_path, sample=fleet.current, adapter=reopened
        )
        with (
            Service(owner, self.socket_path),
            patch.object(reopened, "_release_task") as submit,
        ):
            self.assertEqual(self.call("collect")["evidence"], "active")
            terminal = reopened.engine.finish(running["execution"], "completed")
            result = self.call("collect")
            self.assertEqual(result["state"], "completed")
            self.assertEqual(result["execution"], running["execution"])
            self.assertEqual(result["receipt"], terminal.receipt)
            self.assertNotIn("/v1/audio", json.dumps(result))
            self.assertIsNone(self.ticket())
            submit.assert_not_called()

    def test_no_caller_route_override_or_arbitrary_inputs(self):
        self.assertEqual(self.submit(endpoint="other")["code"], "invalid")
        self.assertEqual(self.submit(gpu=support.OTHER)["code"], "conflict")
        for change in (
            {"batch_size": 3},
            {"prompt": "new"},
            {"model": "other"},
            {"src_audio_path": "/not-an-input"},
        ):
            body = {**json.loads(self.adapter.request.body), **change}
            self.assertEqual(self.submit(request=body)["code"], "invalid")
        self.assertEqual(self.owner.journal.jobs(), [])
        self.submit()
        self.assertEqual(self.call("execute", endpoint="other")["code"], "invalid")
        self.assertIsNone(self.ticket())

    def test_queued_request_refuses_target_or_batch_changes_before_fencing(self):
        self.submit()
        for other in (self.ace(self.engine, "other"), self.ace(self.engine, batch=1)):
            self.owner.adapter = other
            self.assertEqual(self.call("execute")["code"], "conflict")
        self.owner.adapter = self.adapter
        with patch.dict(os.environ, ACE_BASE="http://unapproved.invalid"):
            self.assertEqual(self.call("execute")["code"], "conflict")
        self.assertIsNone(self.ticket())
        self.assertEqual(self.call("status")["state"], "queued")

    def test_store_evidence_cannot_be_settled_from_a_replacement_endpoint(self):
        self.submit()
        started = self.call("execute")
        self.engine.finish(started["execution"], "completed")
        self.owner.adapter = self.ace(self.engine, "other")
        self.assertEqual(self.call("collect")["code"], "conflict")
        self.assertEqual(self.ticket(), started["engine"])
        self.owner.adapter = self.adapter
        self.assertEqual(self.call("collect")["state"], "completed")

    def test_lost_submission_response_recovers_exact_independent_execution(self):
        self.submit()
        release = self.adapter._release_task

        def lost(binding, body):
            release(binding, body)
            raise TimeoutError

        with patch.object(self.adapter, "_release_task", side_effect=lost) as send:
            self.assertEqual(self.call("execute")["code"], "unavailable")
            self.assertEqual(self.call("execute")["code"], "conflict")
            self.assertEqual(send.call_count, 1)
        job = self.owner.journal.get("job")
        self.assertIsNone(job["execution"])
        self.assertEqual(self.call("collect")["evidence"], "active")
        observed = self.engine.lookup(self.owner._binding(job))
        self.engine.finish(observed.execution_id, "failed")
        result = self.call("collect")
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["execution"], observed.execution_id)
        self.assertIsNone(self.ticket())

    def test_timeout_forgery_and_partial_result_keep_ticket(self):
        self.submit()
        started = self.call("execute")
        task_id = started["execution"]

        def reply(task_id, count):
            return json.dumps(
                {
                    "code": 200,
                    "data": [
                        dict(
                            task_id=task_id,
                            status=1,
                            result=[
                                dict(file=f"/v1/audio?path=/mock/{i}.wav")
                                for i in range(count)
                            ],
                        )
                    ],
                }
            ).encode()

        with patch.object(self.adapter, "_query_result", side_effect=TimeoutError):
            self.assertEqual(self.call("collect")["code"], "unavailable")
        with patch.object(
            self.adapter, "_query_result", return_value=reply(task_id, 2)
        ):
            self.assertEqual(self.call("collect")["code"], "unavailable")
        self.engine.finish(task_id, "completed")
        for invalid in (
            reply("different", 2),
            reply(task_id, 1),
            reply(task_id, 3),
            reply(task_id, 2),
        ):
            with patch.object(self.adapter, "_query_result", return_value=invalid):
                self.assertEqual(self.call("collect")["code"], "unavailable")
            self.assertEqual(self.ticket(), started["engine"])
        self.assertEqual(self.call("collect")["state"], "completed")

    def test_simultaneous_mock_music_tasks_on_two_gpus_keep_separate_fences(self):
        def two_gpus(fields):
            if fields.startswith("gpu="):
                return [
                    (support.GPU, "a", 8000, 4096, 0),
                    (support.OTHER, "b", 8000, 4096, 0),
                ]
            return self.apps

        with (
            patch.object(support.node, "query", side_effect=two_gpus),
            patch.dict(os.environ, THIRD_BASE="https://example.invalid:8004"),
        ):
            fleet.register("gpu-b", None, support.OTHER, ["ace-step"], True)
            bind(
                "audio-b",
                "gpu-b",
                fleet.read_node("gpu-b"),
                "ace-step",
                "test-model",
                "THIRD_BASE",
                apply=True,
            )
            second_engine = DurableMockEngine(
                self.home / "engine-b.sqlite", create=True
            )
            second = self.ace(second_engine, "audio-b")
            self.owner.adapter = EndpointAdapters([self.adapter, second])
            self.assertTrue(self.submit("first", gpu=support.GPU)["ok"])
            self.assertTrue(self.submit("second", gpu=support.OTHER)["ok"])
            self.assertTrue(self.submit("waiting", gpu=support.GPU)["ok"])
            barrier = threading.Barrier(2)

            def start(name):
                barrier.wait(timeout=5)
                return self.call("execute", name)

            with ThreadPoolExecutor(max_workers=2) as pool:
                first, other = list(pool.map(start, ("first", "second")))
            self.assertTrue(first["launched"] and other["launched"])
            self.assertNotEqual(first["adapter_id"], other["adapter_id"])
            self.assertEqual(self.ticket(support.GPU), first["engine"])
            self.assertEqual(self.ticket(support.OTHER), other["engine"])
            self.assertEqual(self.call("execute", "waiting")["code"], "unavailable")
            self.engine.finish(first["execution"], "completed")
            self.assertEqual(self.call("collect", "first")["state"], "completed")
            self.assertEqual(self.ticket(support.OTHER), other["engine"])
            self.assertEqual(self.call("collect", "second")["evidence"], "active")
            self.assertTrue(self.call("execute", "waiting")["launched"])
            self.assertEqual(self.ticket(support.OTHER), other["engine"])

    def test_duplicate_or_unpinned_routes_are_not_host_policy(self):
        with self.assertRaises(ValueError):
            EndpointAdapters([self.adapter, self.ace(self.engine, "other")])
        with self.assertRaises(ValueError):
            EndpointAdapters([BoundMockAdapter(self.engine, model="test-model")])
        self.owner.adapter = EndpointAdapters([self.adapter])
        self.assertEqual(self.submit(gpu=support.OTHER)["code"], "unavailable")
        self.assertIsNone(self.ticket())

    def test_chat_and_media_pins_share_one_owner_reservation(self):
        endpoint = resolve("text", model="test-model", capability="inference")
        chat = BoundMockAdapter(
            DurableMockEngine(self.home / "chat.sqlite", create=True),
            model="test-model",
            endpoint=endpoint,
        )
        self.owner.adapter = EndpointAdapters([self.adapter, chat])
        self.submit()
        running = self.call("execute")
        self.assertEqual(self.call("cancel")["stop"], "unsupported")
        body = dict(
            messages=[dict(role="user", content="synthetic")],
            model="test-model",
            temperature=0,
            max_tokens=10,
            stream=False,
        )
        request = freeze(body, model="test-model")
        self.assertTrue(
            support.OwnerTests.submit(
                self, "chat", principal="b", request=body, digest=request.digest
            )["ok"]
        )
        self.assertEqual(self.call("execute", "chat")["code"], "unavailable")
        self.engine.finish(running["execution"], "completed")
        self.assertEqual(self.call("collect")["state"], "completed")
        started = self.call("execute", "chat")
        self.assertTrue(started["launched"])
        self.assertEqual(started["adapter_id"], chat.store_id)
        self.assertNotEqual(started["adapter_id"], running["adapter_id"])
        chat.finish(started["execution"], "completed")
        self.assertEqual(self.call("collect", "chat")["state"], "completed")
        self.assertIsNone(self.ticket())


if __name__ == "__main__":
    unittest.main()

"""Direct submission has no authority claims and never replays uncertain work."""

import json
import unittest
from unittest.mock import patch

import test_fleet_ace_fetch as fetch_support
from test_fleet_ace_fetch import Handler
from fleet_ace_generate import generate


class SubmitHandler(Handler):
    def do_GET(self):
        if self.path == "/api/v1/model_inventory":
            self.server.requests.append(("GET", self.path, b""))
            self.respond(200, self.server.inventory)
        else:
            super().do_GET()

    def do_POST(self):
        if self.path == "/api/release_task":
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.server.requests.append(("POST", self.path, body))
            self.respond(200, self.server.submission)
        else:
            super().do_POST()


class Generate(unittest.TestCase):
    def setUp(self):
        fetch_support.AceFetch.setUp(self)
        self.server.RequestHandlerClass = SubmitHandler
        self.server.submission = b'{"code":200,"data":{"task_id":"task-1"}}'
        self.server.inventory = (
            b'{"code":200,"data":{"models":[{"name":"ace-pinned","is_loaded":true}]}}'
        )
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        self.request = self.root / "approved.json"
        self.row = dict(
            model="ace-pinned",
            prompt="synthetic tone",
            lyrics="",
            audio_duration=10,
            batch_size=2,
            seed=123,
        )
        self.request.write_text(json.dumps(self.row))

    def call(self, **kwargs):
        return generate(
            "music",
            "ace-pinned",
            "job",
            self.request,
            self.state,
            self.output,
            "take",
            **kwargs,
        )

    def test_preview_no_network_or_state(self):
        result = self.call()
        self.assertEqual(result["state"], "preview")
        self.assertEqual(self.server.requests, [])
        self.assertEqual(list(self.state.iterdir()), [])

    def test_apply_submits_once_records_receipt_and_retrieves(self):
        result = self.call(apply=True)
        self.assertEqual(result["state"], "downloaded")
        self.assertTrue(result["submitted"])
        submissions = [r for r in self.server.requests if r[1] == "/api/release_task"]
        self.assertEqual(len(submissions), 1)
        sent = json.loads(submissions[0][2])
        self.assertEqual(sent["model"], self.row["model"])
        self.assertFalse(sent["thinking"])
        self.assertFalse(sent["use_format"])
        self.assertEqual((self.state / "job.intent.json").stat().st_mode & 0o777, 0o600)
        self.assertNotIn("synthetic tone", json.dumps(result))
        self.assertNotIn("task-1", json.dumps(result))
        self.assertIn("error", self.call(apply=True))
        self.assertEqual(
            len([r for r in self.server.requests if r[1] == "/api/release_task"]), 1
        )

    def test_lost_receipt_never_resubmits(self):
        self.server.submission = b"invalid reply"
        result = self.call(apply=True)
        self.assertEqual(result["state"], "uncertain")
        self.assertTrue((self.state / "job.intent.json").exists())
        self.assertFalse((self.state / "job.task.json").exists())
        for mode in (dict(apply=True), dict(resume=True), {}):
            self.assertEqual(self.call(**mode)["state"], "uncertain")
        self.assertEqual(len(self.server.requests), 2)

    def test_pending_resume_retrieves_only_existing_task(self):
        self.server.poll_body = b'{"code":200,"data":[{"task_id":"task-1","status":0}]}'
        first = self.call(apply=True)
        self.assertEqual(first["state"], "not_ready")
        from test_fleet_ace_status import answer

        self.server.poll_body = answer(1, refs=self.refs)
        second = self.call(resume=True)
        self.assertEqual(second["state"], "downloaded")
        self.assertFalse(second["submitted"])
        self.assertEqual(
            len([r for r in self.server.requests if r[1] == "/api/release_task"]), 1
        )

    def test_request_drift_after_submission_refuses_all_network(self):
        self.server.submission = b"invalid reply"
        self.call(apply=True)
        self.row["seed"] = 124
        self.request.write_text(json.dumps(self.row))
        self.assertIn("error", self.call(resume=True))
        self.assertEqual(len(self.server.requests), 2)

    def test_input_paths_auto_rewrite_and_invalid_values_rejected(self):
        for change in (
            dict(model="other"),
            dict(src_audio_path="private.wav"),
            dict(audio_duration=True),
            dict(batch_size=5),
            dict(seed=-1),
            dict(prompt=""),
        ):
            self.request.write_text(json.dumps({**self.row, **change}))
            with self.assertRaises(ValueError):
                self.call(apply=True)
        self.assertEqual(self.server.requests, [])

    def test_saved_task_commit_failure_stays_uncertain(self):
        from fleet_artifact import create_private

        def fail_task(guard, name, data):
            if name.endswith(".task.json"):
                raise OSError("synthetic failure")
            return create_private(guard, name, data)

        with patch("fleet_ace_generate.create_private", side_effect=fail_task):
            self.assertEqual(self.call(apply=True)["state"], "uncertain")
        self.assertEqual(self.call(resume=True)["state"], "uncertain")
        self.assertEqual(len(self.server.requests), 2)

    def test_missing_or_unloaded_actual_model_refuses_submission(self):
        for row in (
            {"name": "other", "is_loaded": True},
            {"name": "ace-pinned", "is_loaded": False},
        ):
            self.server.inventory = json.dumps(
                {"code": 200, "data": {"models": [row]}}
            ).encode()
            self.assertIn("error", self.call(apply=True))
            self.assertFalse((self.state / "job.intent.json").exists())
        self.assertTrue(
            all(r[1] == "/api/v1/model_inventory" for r in self.server.requests)
        )

    def test_resume_without_intent_refuses_submission(self):
        self.assertIn("error", self.call(resume=True))
        self.assertEqual(self.server.requests, [])


if __name__ == "__main__":
    unittest.main()

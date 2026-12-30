"""One-shot read-only ACE status against disposable loopback HTTP fixtures."""

import json
import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import test_fleet as support
import fleet
from fleet_ace_status import observe
from fleet_endpoint import bind, resolve


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.server.seen.append((self.path, body))
        status, payload, extra = self.server.reply
        self.send_response(status)
        for name, value in extra.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def answer(status, task="task-1", refs=()):
    task_data = {"task_id": task, "status": status}
    if status == 1:
        task_data["result"] = json.dumps([{"file": ref} for ref in refs])
    return json.dumps({"code": 200, "data": [task_data]}).encode()


class AceObservation(unittest.TestCase):
    def setUp(self):
        support.Fleet.setUp(self)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.seen = []
        self.server.reply = (200, answer(0), {})
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}/api"
        self.enterContext(patch.dict(os.environ, ACE_STATUS_BASE=self.base))
        fleet.register("node", None, support.GPU, ["ace-step"], True)
        bind(
            "music",
            "node",
            fleet.read_node("node"),
            "ace-step",
            "ace-pinned",
            "ACE_STATUS_BASE",
            apply=True,
        )

    def call(self, **kwargs):
        return observe("music", "ace-pinned", "task-1", 2, **kwargs)

    def test_preview_is_offline_and_redacted(self):
        with patch("http.client.HTTPConnection") as connection:
            result = self.call()
            connection.assert_not_called()
        self.assertEqual(result["state"], "preview")
        self.assertFalse(result["submitted"])
        self.assertFalse(result["artifacts_downloaded"])
        self.assertNotIn(self.base, json.dumps(result))
        self.assertNotIn("task-1", json.dumps(result))
        self.assertEqual(self.server.seen, [])

    def test_pending_and_complete_are_reports_not_gpu_settlement(self):
        pending = self.call(apply=True)
        self.assertEqual(pending["reported_status"], "pending")
        self.assertEqual(
            self.server.seen, [("/api/query_result", b'{"task_id_list":["task-1"]}')]
        )
        refs = [
            "/v1/audio?path=%2Ftmp%2FACE-Step-1.5%2Fsecret%2Fsong-a.wav",
            "/v1/audio?path=%2Ftmp%2FACE-Step-1.5%2Fsecret%2Fsong-b.wav",
        ]
        self.server.reply = (200, answer(1, refs=refs), {})
        completed = self.call(apply=True)
        self.assertEqual(completed["reported_status"], "completed")
        self.assertEqual(completed["reported_files"], 2)
        self.assertEqual(completed["terminal_authority"], "not_established")
        self.assertEqual(completed["admission"], "not_assessed")
        self.assertFalse(completed["reserved"])
        self.assertNotIn("secret", json.dumps(completed))
        self.assertEqual(len(self.server.seen), 2)

    def test_failure_and_missing_wrong_or_malformed_results(self):
        for body in (
            answer(1, refs=["/v1/audio?path=/one.wav"]),
            answer(
                1, task="other", refs=["/v1/audio?path=/a.wav", "/v1/audio?path=/b.wav"]
            ),
            b"{",
            b"x" * 65537,
        ):
            self.server.reply = (200, body, {})
            result = self.call(apply=True)
            self.assertEqual(result["state"], "unknown")
            self.assertEqual(result["terminal_authority"], "not_established")
        self.server.reply = (200, answer(2), {})
        self.assertEqual(self.call(apply=True)["reported_status"], "failed")
        self.assertEqual(len(self.server.seen), 5)

    def test_redirect_is_not_followed(self):
        self.server.reply = (302, b"", {"Location": self.base + "/secret"})
        result = self.call(apply=True)
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(len(self.server.seen), 1)
        self.assertNotIn(self.base, json.dumps(result))

    def test_invalid_id_pin_size_or_changed_base_never_connects(self):
        with patch("http.client.HTTPConnection") as connection:
            for task, size in (
                ("../private", 2),
                ("task-1", 0),
                ("task-1", True),
                ("task-1", 5),
            ):
                with self.assertRaises(ValueError):
                    observe("music", "ace-pinned", task, size, apply=True)
            with self.assertRaises(ValueError):
                observe("music", "other-model", "task-1", 2, apply=True)
            with patch.dict(os.environ, ACE_STATUS_BASE=self.base + "/changed"):
                with self.assertRaises(ValueError):
                    self.call(apply=True)
            connection.assert_not_called()
        self.assertEqual(self.server.seen, [])

    def test_unexpected_scheme_cannot_fall_back_to_http(self):
        endpoint = resolve("music", model="ace-pinned", capability="ace-step")
        with (
            patch("fleet_ace_status.resolve", return_value=endpoint),
            patch("fleet_ace_status._fingerprint", return_value=endpoint.url_digest),
            patch.dict(os.environ, ACE_STATUS_BASE="ftp://example.invalid"),
            patch("http.client.HTTPConnection") as connection,
        ):
            self.assertEqual(self.call(apply=True)["state"], "unknown")
            connection.assert_not_called()

    def test_cli_requires_explicit_apply(self):
        cmd = [
            sys.executable,
            "-B",
            str(support.SCRIPTS / "fleet.py"),
            "media",
            "ace-status",
            "--endpoint",
            "music",
            "--model",
            "ace-pinned",
            "--task-id",
            "task-1",
            "--batch-size",
            "2",
        ]
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=8, env=dict(os.environ)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["state"], "preview")
        self.assertEqual(self.server.seen, [])
        result = subprocess.run(
            [*cmd, "--apply"],
            capture_output=True,
            text=True,
            timeout=15,
            env=dict(os.environ),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["reported_status"], "pending")
        self.assertEqual(len(self.server.seen), 1)


if __name__ == "__main__":
    unittest.main()

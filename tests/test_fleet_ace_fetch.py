"""Opt-in ACE WAV recovery against disposable loopback HTTP only."""

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
import struct
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

import test_fleet as support
from test_fleet_ace_status import answer
import fleet
from fleet_ace_fetch import fetch
from fleet_endpoint import bind


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.server.requests.append(("POST", self.path, body))
        self.respond(200, self.server.poll_body)

    def do_GET(self):
        self.server.requests.append(("GET", self.path, b""))
        status, body, headers = self.server.downloads[self.path]
        self.respond(status, body, headers)

    def respond(self, status, body, headers=None):
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def wav(value):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16000)
        stream.writeframes(struct.pack("<100h", *([value] * 100)))
    return buf.getvalue()


class AceFetch(unittest.TestCase):
    def setUp(self):
        support.Fleet.setUp(self)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.requests = []
        self.refs = [
            "/v1/audio?path=%2Ftmp%2Fsecret%2Fa.wav",
            "/v1/audio?path=%2Ftmp%2Fsecret%2Fb.wav",
        ]
        self.server.poll_body = answer(1, refs=self.refs)
        self.audio = [wav(100), wav(-200)]
        self.server.downloads = {
            "/api" + ref: (200, data, {}) for ref, data in zip(self.refs, self.audio)
        }
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}/api"
        self.enterContext(patch.dict(os.environ, ACE_FETCH_BASE=self.base))
        fleet.register("node", None, support.GPU, ["ace-step"], True)
        bind(
            "music",
            "node",
            fleet.read_node("node"),
            "ace-step",
            "ace-pinned",
            "ACE_FETCH_BASE",
            apply=True,
        )
        self.output = self.root / "output"
        self.output.mkdir(mode=0o700)

    def call(self, **kwargs):
        return fetch("music", "ace-pinned", "task-1", 2, self.output, "take", **kwargs)

    def test_preview_is_offline_and_makes_no_files(self):
        with patch("http.client.HTTPConnection") as connection:
            result = self.call()
            connection.assert_not_called()
        self.assertEqual(result["state"], "preview")
        self.assertEqual(list(self.output.iterdir()), [])
        self.assertNotIn("task-1", json.dumps(result))
        self.assertNotIn(self.base, json.dumps(result))

    def test_fetch_whole_batch_once_and_verify_local_wavs(self):
        result = self.call(apply=True)
        self.assertEqual(result["state"], "downloaded")
        self.assertEqual(len(self.server.requests), 3)
        self.assertEqual([x[0] for x in self.server.requests], ["POST", "GET", "GET"])
        for index, audio in enumerate(self.audio, 1):
            path = self.output / f"take-{index:02}.wav"
            self.assertEqual(path.read_bytes(), audio)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(
                result["files"][index - 1]["sha256"], hashlib.sha256(audio).hexdigest()
            )
        self.assertEqual(
            sorted(p.name for p in self.output.iterdir()),
            ["take-01.wav", "take-02.wav"],
        )
        self.assertEqual(result["terminal_authority"], "not_established")
        self.assertFalse(result["submitted"])
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn(self.base, json.dumps(result))

    def test_existing_destination_rejected_before_network_without_overwrite(self):
        target = self.output / "take-02.wav"
        target.write_bytes(b"preserve")
        result = self.call(apply=True)
        self.assertEqual(result["state"], "error")
        self.assertEqual(target.read_bytes(), b"preserve")
        self.assertEqual(self.server.requests, [])

    def test_incomplete_task_and_invalid_second_wav_never_publish(self):
        self.server.poll_body = answer(0)
        result = self.call(apply=True)
        self.assertEqual(result["state"], "not_ready")
        self.assertEqual(len(self.server.requests), 1)
        self.server.poll_body = answer(1, refs=self.refs)
        self.server.downloads["/api" + self.refs[1]] = (200, b"not a real wav!", {})
        result = self.call(apply=True)
        self.assertEqual(result["state"], "error")
        self.assertEqual(list(self.output.iterdir()), [])

    def test_defensive_batch_count_recheck_rejects_truncated_query(self):
        with patch(
            "fleet_ace_fetch.query", return_value=("completed", (self.refs[0],))
        ):
            result = self.call(apply=True)
        self.assertEqual(result["state"], "error")
        self.assertEqual(list(self.output.iterdir()), [])
        self.assertEqual(self.server.requests, [])

    def test_redirect_not_followed_and_no_files_published(self):
        self.server.downloads["/api" + self.refs[0]] = (
            302,
            b"",
            {"Location": self.base + "/other"},
        )
        result = self.call(apply=True)
        self.assertEqual(result["state"], "error")
        self.assertEqual(len(self.server.requests), 2)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_partial_publication_is_reported_and_prior_output_preserved(self):
        real_link = os.link
        count = 0

        def fail_second(*args, **kwargs):
            nonlocal count
            count += 1
            if count == 2:
                raise FileExistsError("private detail")
            return real_link(*args, **kwargs)

        with patch("fleet_ace_fetch.os.link", side_effect=fail_second):
            result = self.call(apply=True)
        self.assertEqual(result["state"], "partial")
        self.assertEqual(result["published"], ["take-01.wav"])
        self.assertEqual((self.output / "take-01.wav").read_bytes(), self.audio[0])
        self.assertEqual([p.name for p in self.output.iterdir()], ["take-01.wav"])
        self.assertNotIn("private detail", json.dumps(result))

    def test_existing_temporary_name_is_not_deleted(self):
        temp = self.output / (".cesar-ace-" + "a" * 32 + ".tmp")
        temp.write_bytes(b"do not delete")
        with patch(
            "fleet_ace_fetch.uuid.uuid4", return_value=SimpleNamespace(hex="a" * 32)
        ):
            result = self.call(apply=True)
        self.assertEqual(result["state"], "error")
        self.assertEqual(temp.read_bytes(), b"do not delete")

    def test_cli_preview_then_explicit_fetch(self):
        command = [
            sys.executable,
            "-B",
            str(support.SCRIPTS / "fleet.py"),
            "media",
            "ace-fetch",
            "--endpoint",
            "music",
            "--model",
            "ace-pinned",
            "--task-id",
            "task-1",
            "--batch-size",
            "2",
            "--output-dir",
            str(self.output),
            "--stem",
            "take",
        ]
        first = subprocess.run(
            command, capture_output=True, text=True, timeout=8, env=dict(os.environ)
        )
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(json.loads(first.stdout)["state"], "preview")
        self.assertEqual(self.server.requests, [])
        second = subprocess.run(
            [*command, "--apply"],
            capture_output=True,
            text=True,
            timeout=20,
            env=dict(os.environ),
        )
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(json.loads(second.stdout)["state"], "downloaded")
        self.assertNotIn("secret", second.stdout)
        self.assertEqual(len(self.server.requests), 3)

    def test_output_directory_must_be_private(self):
        os.chmod(self.output, 0o755)
        result = self.call(apply=True)
        self.assertEqual(result["state"], "error")
        self.assertEqual(self.server.requests, [])


if __name__ == "__main__":
    unittest.main()

"""Strict synthetic-audio worker contract, with no network or real GPU work."""

import base64
from dataclasses import FrozenInstanceError
import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from test_fleet_media_transport import packet
import fleet_media as media


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.request = media.MediaRequest("job-a", "project-a")
        self.packet = packet(self.request)

    def test_request_canonical_immutable_roundtrip(self):
        body = encode(
            dict(
                version=1,
                kind="synthetic-silence",
                job_id="job-a",
                project="project-a",
                duration_ms=100,
            )
        )
        self.assertEqual(self.request.body, body)
        self.assertEqual(self.request.digest, hashlib.sha256(body).hexdigest())
        self.assertEqual(media.MediaRequest.from_bytes(body), self.request)
        with self.assertRaises(FrozenInstanceError):
            self.request.project = "other"

    def test_request_ids_duration_and_types(self):
        for bad in ("", "-o", "./x", "a\n", "a" * 65, "a;b", 1, None):
            for args in ((bad, "p"), ("job", bad)):
                with self.assertRaises((ValueError, TypeError)):
                    media.MediaRequest(*args)
        for duration in (True, 100.0, -1, 99, 1001, "100"):
            with self.assertRaises((TypeError, ValueError)):
                media.MediaRequest("job", "p", duration)
        self.assertEqual(media.MediaRequest("a" * 64, "p", 1000).duration_ms, 1000)

    def test_wire_request_is_closed_and_canonical(self):
        body = self.request.body
        data = json.loads(body)
        for bad in (
            b" " + body,
            b" " * 1025,
            b"\xff",
            body.decode(),
            b"[]",
            b'{"version":1,' + body[1:],
            encode({**data, "version": True}),
            encode({**data, "kind": "render"}),
            encode({**data, "url": "file:///private"}),
            encode({**data, "duration_ms": float("inf")}),
            encode({**data, "project": []}),
        ):
            with self.assertRaises((ValueError, TypeError)):
                media.MediaRequest.from_bytes(bad)

    def fake_tool(self, raw, status=0):
        def fake(argv, **options):
            options["stdout"].write(raw)
            return subprocess.CompletedProcess(argv, status)

        return patch.object(media.subprocess, "run", side_effect=fake)

    @patch.object(media.shutil, "which", return_value="/mock/ffmpeg")
    def test_producer_is_fixed_cpu_command_with_private_output(self, which):
        with self.fake_tool(bytes(3200)) as run:
            result = media.produce(self.request)
        which.assert_called_once_with("ffmpeg")
        self.assertEqual(json.loads(result), json.loads(self.packet))
        argv = run.call_args.args[0]
        opts = run.call_args.kwargs
        self.assertEqual(argv[0], "/mock/ffmpeg")
        self.assertEqual(argv[-1], "pipe:1")
        for flag, value in (
            ("-threads", "1"),
            ("-filter_threads", "1"),
            ("-c:a", "pcm_s16le"),
            ("-t", "0.1"),
        ):
            self.assertEqual(argv[argv.index(flag) + 1], value)
        self.assertNotIn(self.request.project, " ".join(argv))
        self.assertFalse(opts.get("shell"))
        self.assertEqual(opts["timeout"], 5)
        self.assertEqual(opts["stdin"], subprocess.DEVNULL)
        self.assertEqual(opts["stderr"], subprocess.DEVNULL)
        self.assertTrue(opts["stdout"].closed)

    @patch.object(media.shutil, "which", return_value="/mock/ffmpeg")
    def test_no_trimming_or_substituting_bad_pcm(self, _which):
        for raw, status in (
            (bytes(3199), 0),
            (bytes(3201), 0),
            (bytes(65536), 0),
            (bytes(3199) + b"x", 0),
            (bytes(3200), 7),
        ):
            with self.fake_tool(raw, status), self.assertRaises(RuntimeError):
                media.produce(self.request)

    def test_missing_or_failed_tool_no_retry_or_raw_diagnostics(self):
        with (
            patch.object(media.shutil, "which", return_value=None),
            self.assertRaises(RuntimeError),
        ):
            media.produce(self.request)
        for failure in (
            OSError("private-path"),
            subprocess.TimeoutExpired("private-path", 5),
        ):
            with (
                patch.object(media.shutil, "which", return_value="/mock/ffmpeg"),
                patch.object(media.subprocess, "run", side_effect=failure) as run,
                self.assertRaises(RuntimeError) as error,
            ):
                media.produce(self.request)
            self.assertNotIn("private-path", str(error.exception))
            self.assertEqual(run.call_count, 1)

    def test_binding_and_exact_silence_independent_of_packet_hash(self):
        wav = media.verify_packet(self.request, self.packet)
        self.assertEqual(len(wav), 3244)
        for other in (
            media.MediaRequest("other", "project-a"),
            media.MediaRequest("job-a", "other"),
            media.MediaRequest("job-a", "project-a", 101),
        ):
            with self.assertRaises(ValueError):
                media.verify_packet(other, self.packet)
        # A valid hash and matching request ID do not excuse unexpected bytes.
        for changed in (wav[:-1] + b"x", b"FAIL" + wav[4:], wav + bytes(32)):
            data = json.loads(self.packet)
            data["artifact"].update(
                data=base64.b64encode(changed).decode(),
                size=len(changed),
                sha256=hashlib.sha256(changed).hexdigest(),
            )
            with self.assertRaises(ValueError):
                media.verify_packet(self.request, encode(data))

    def test_packet_rejects_wrong_fields_encodings_and_limits(self):
        data = json.loads(self.packet)
        art = data["artifact"]
        invalid = [
            self.packet.decode(),
            b"\xff",
            b"[" * 1500 + b"]" * 1500,
            self.packet.ljust(65537),
            b'{"version":1,' + self.packet[1:],
            encode({**data, "version": True}),
            encode({**data, "extra": None}),
        ]
        for change in (
            {"url": "file:///private"},
            {"size": True},
            {"size": len(self.packet)},
            {"mime": "video/mp4"},
            {"sha256": "0" * 64},
            {"data": "!" + art["data"]},
            {"data": art["data"] + "="},
            {"data": None},
        ):
            invalid.append(encode({**data, "artifact": {**art, **change}}))
        for bad in invalid:
            with self.assertRaises((ValueError, TypeError)):
                media.verify_packet(self.request, bad)

    def test_cli_rejects_unknown_mode_and_invalid_body_privately(self):
        for args in ([], ["worker"], ["worker", "extra"]):
            child = subprocess.run(
                [sys.executable, "-I", "-B", media.__file__, *args],
                input=b'{"private-marker":1}',
                capture_output=True,
                timeout=5,
            )
            self.assertNotEqual(child.returncode, 0)
            self.assertFalse(child.stdout)
            self.assertIn(child.stderr, (b"error\n", b"usage: worker\n"))

    @unittest.skipUnless(
        os.getenv("CESAR_TEST_MEDIA") == "1" and shutil.which("ffmpeg"),
        "opt-in CPU ffmpeg",
    )
    def test_real_tool_maximum_duration(self):
        request = media.MediaRequest("job", "p", 1000)
        result = media.produce(request)
        self.assertEqual(len(media.verify_packet(request, result)), 32044)


if __name__ == "__main__":
    unittest.main()

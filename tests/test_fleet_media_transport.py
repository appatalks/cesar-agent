"""Bounded worker transport tests; fixtures never contact an SSH host."""

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
import fleet_media_transport as transport  # noqa: E402
from fleet_artifact import publish  # noqa: E402
from fleet_media import MediaRequest  # noqa: E402


def packet(request):
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(bytes(request.duration_ms * 32))
    body = output.getvalue()
    return json.dumps(
        {
            "version": 1,
            "request_digest": request.digest,
            "artifact": {
                "mime": "audio/wav",
                "size": len(body),
                "sha256": hashlib.sha256(body).hexdigest(),
                "data": base64.b64encode(body).decode("ascii"),
            },
        }
    ).encode()


class MediaTransport(unittest.TestCase):
    def setUp(self):
        self.request = MediaRequest("job-a", "project-a")

    def fixture(self, code):
        return patch.object(
            transport, "_command", return_value=[sys.executable, "-I", "-B", "-c", code]
        )

    def test_approved_alias_is_separate_from_request_and_no_shell_flag_exists(self):
        command = transport._command("approved-host")
        self.assertEqual(command[0], "ssh")
        self.assertIn("BatchMode=yes", command)
        self.assertIn("StrictHostKeyChecking=yes", command)
        self.assertIn("ConnectionAttempts=1", command)
        self.assertIn("ConnectTimeout=5", command)
        self.assertEqual(command[-2], "approved-host")
        self.assertTrue(command[-1].startswith("python3 -I -B -c "))
        with patch.object(transport.subprocess, "Popen") as spawn:
            for host, allowed in (
                ("unapproved", ()),
                ("-o", ("-o",)),
                ("approved-host;touch", ("approved-host;touch",)),
                ("approved-host", "approved-host"),
            ):
                with self.assertRaises(ValueError):
                    transport.run(self.request, host=host, allowed_hosts=allowed)
            for timeout in (True, 0, 31, float("nan"), float("inf")):
                with self.assertRaises(ValueError):
                    transport.run(self.request, timeout=timeout)
            spawn.assert_not_called()

    def test_success_requires_verified_packet_eof_and_worker_exit(self):
        expected = packet(self.request)
        code = (
            "import sys; body=sys.stdin.buffer.read(1025); assert body=="
            + repr(self.request.body)
            + "; sys.stdout.buffer.write("
            + repr(expected)
            + ")"
        )
        with self.fixture(code):
            self.assertEqual(transport.run(self.request), expected)

    def test_wrong_binding_fails_once_without_retry(self):
        wrong = packet(MediaRequest("other-job", "project-a"))
        code = (
            "import sys; sys.stdin.buffer.read(); sys.stdout.buffer.write("
            + repr(wrong)
            + ")"
        )
        with (
            self.fixture(code),
            patch.object(
                transport.subprocess, "Popen", wraps=subprocess.Popen
            ) as spawn,
        ):
            with self.assertRaises(transport.TransportError) as error:
                transport.run(self.request)
            self.assertTrue(error.exception.uncertain)
            self.assertEqual(spawn.call_count, 1)

    def test_valid_packet_with_failed_exit_is_not_accepted(self):
        code = (
            "import sys; sys.stdin.buffer.read(); sys.stdout.buffer.write("
            + repr(packet(self.request))
            + "); sys.exit(7)"
        )
        with self.fixture(code), self.assertRaises(transport.TransportError) as error:
            transport.run(self.request)
        self.assertTrue(error.exception.uncertain)

    def test_oversize_or_truncated_response_is_not_accepted(self):
        for code in (
            "import sys; sys.stdin.buffer.read(); sys.stdout.buffer.write(b'x'*65537)",
            "import sys; sys.stdin.buffer.read(); sys.stdout.buffer.write(b'{')",
        ):
            with (
                self.fixture(code),
                self.assertRaises(transport.TransportError) as error,
            ):
                transport.run(self.request)
            self.assertTrue(error.exception.uncertain)

    def test_timeout_reaps_only_the_locally_created_process(self):
        children = []
        original = subprocess.Popen

        def record(*args, **kwargs):
            child = original(*args, **kwargs)
            children.append(child)
            return child

        with (
            self.fixture("import sys,time; sys.stdin.buffer.read(); time.sleep(60)"),
            patch.object(transport.subprocess, "Popen", side_effect=record),
        ):
            with self.assertRaises(transport.TransportError) as error:
                transport.run(self.request, timeout=1)
        self.assertTrue(error.exception.uncertain)
        self.assertEqual(len(children), 1)
        self.assertIsNotNone(children[0].returncode)

    def test_spawn_failure_is_known_not_started(self):
        with (
            patch.object(transport.subprocess, "Popen", side_effect=FileNotFoundError),
            self.assertRaises(transport.TransportError) as error,
        ):
            transport.run(self.request)
        self.assertFalse(error.exception.uncertain)

    @unittest.skipUnless(
        os.environ.get("CESAR_TEST_MEDIA") == "1", "opt-in real CPU media test"
    )
    def test_real_local_worker_to_verified_artifact(self):
        response = transport.run(self.request)
        with tempfile.TemporaryDirectory() as root:
            receipt = publish(self.request, response, root, "synthetic.wav")
            artifact = Path(root) / receipt["artifact"]
            self.assertEqual(receipt["request_digest"], self.request.digest)
            self.assertEqual(receipt["size"], 3244)
            self.assertEqual(
                receipt["sha256"], hashlib.sha256(artifact.read_bytes()).hexdigest()
            )
            self.assertEqual(artifact.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()

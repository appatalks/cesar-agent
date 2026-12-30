"""CLI tests for `fleet.py media inspect-wav` (stdlib unittest, no tools/network)."""

import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

FLEET = str(
    Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts/fleet.py"
)


def write_wav(path, samples, rate=8000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack("<%dh" % len(samples), *samples))


def run_inspect(*args, cwd):
    env = dict(os.environ)
    env["PATH"] = ""
    return subprocess.run(
        [sys.executable, "-B", FLEET, "media", "inspect-wav", *args],
        capture_output=True,
        text=True,
        timeout=5,
        cwd=cwd,
        env=env,
    )


class InspectWavCliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def wav(self, name, samples):
        path = self.dir / name
        write_wav(path, samples)
        return path

    def assert_json_error(self, proc, path):
        self.assertNotEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertIn("error", payload)
        self.assertNotIn(str(path), proc.stdout)

    def test_inspect_valid_wav_returns_json(self):
        path = self.wav("tone.wav", [1000, -1000, 2000, -2000])
        proc = run_inspect("--input", str(path), cwd=self.dir)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["state"], "inspected")
        self.assertEqual(payload["frames"], 4)
        self.assertEqual(payload["channels"], 1)
        self.assertEqual(payload["sample_rate"], 8000)
        self.assertEqual(len(payload["sha256"]), 64)

    def test_silence_and_full_scale_default_not_errors(self):
        cases = (("silence.wav", [0] * 8), ("full.wav", [-32768, 32767, -32768]))
        for name, samples in cases:
            with self.subTest(name):
                path = self.wav(name, samples)
                proc = run_inspect("--input", str(path), cwd=self.dir)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(json.loads(proc.stdout)["state"], "inspected")

    def test_wrong_expect_sha256_fails_without_path(self):
        path = self.wav("tone.wav", [1000, -1000])
        proc = run_inspect(
            "--input", str(path), "--expect-sha256", "0" * 64, cwd=self.dir
        )
        self.assert_json_error(proc, path)

    def test_require_signal_on_silence_fails_without_path(self):
        path = self.wav("silence.wav", [0] * 8)
        proc = run_inspect("--input", str(path), "--require-signal", cwd=self.dir)
        self.assert_json_error(proc, path)

    def test_reject_full_scale_fails_without_path(self):
        path = self.wav("clipped.wav", [-32768, 32767, 0])
        proc = run_inspect("--input", str(path), "--reject-full-scale", cwd=self.dir)
        self.assert_json_error(proc, path)

    def test_missing_and_invalid_wav_fail_with_json_error(self):
        missing = self.dir / "ghost.wav"
        proc = run_inspect("--input", str(missing), cwd=self.dir)
        self.assert_json_error(proc, missing)
        bad = self.dir / "broken.wav"
        bad.write_text("definitely not a wav", encoding="utf-8")
        proc = run_inspect("--input", str(bad), cwd=self.dir)
        self.assert_json_error(proc, bad)

    def test_conflicting_flags_are_argparse_failures(self):
        path = self.wav("tone.wav", [1000])
        extras = (
            ["--apply"],
            ["--resume"],
            ["--output", "out.json"],
            ["--ssh", "host"],
        )
        for extra in extras:
            with self.subTest(extra):
                proc = run_inspect("--input", str(path), *extra, cwd=self.dir)
                self.assertNotEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()

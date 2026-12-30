"""WAV checks with generated sample vectors only. No project files or tools."""

import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
import fleet_audio as audio  # noqa: E402


def chunk(name, body):
    return struct.pack("<4sI", name, len(body)) + body + bytes(len(body) % 2)


def riff(*chunks):
    body = b"WAVE" + b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def fmt(bits=16, channels=1, rate=8000, tag=1, extra=b""):
    block = channels * (bits // 8)
    return chunk(
        b"fmt ",
        struct.pack("<HHIIHH", tag, channels, rate, rate * block, block, bits) + extra,
    )


class AudioInspection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "input.wav"

    def inspect(self, body, **flags):
        self.path.write_bytes(body)
        return audio.inspect_wav(self.path, **flags)

    def test_stereo_half_scale_and_silent_channel_span_read_boundary(self):
        samples = struct.pack("<hh", 16384, 0) * 16384 + struct.pack("<hh", -16384, 0)
        body = riff(fmt(channels=2), chunk(b"data", samples))
        report = self.inspect(body, require_signal=True, reject_full_scale=True)
        self.assertEqual(report["state"], "inspected")
        self.assertEqual(report["duration_seconds"], 2.048125)
        self.assertFalse(report["silent"])
        left, right = report["per_channel"]
        self.assertEqual(left["peak_dbfs"], -6.021)
        self.assertEqual(left["rms_dbfs"], -6.021)
        self.assertTrue(right["silent"])
        self.assertIsNone(right["peak_dbfs"])
        self.assertIsNone(right["rms_dbfs"])
        json.dumps(report, allow_nan=False)

    def test_signed_integer_extremes_and_odd_packed_pcm(self):
        for bits in (16, 24, 32):
            scale = 1 << (bits - 1)
            raw = b"".join(
                value.to_bytes(bits // 8, "little", signed=True)
                for value in (-scale, scale - 1, 0)
            )
            report = self.inspect(
                riff(fmt(bits), chunk(b"data", raw)), reject_full_scale=True
            )
            self.assertEqual(report["state"], "rejected")
            self.assertEqual(report["full_scale_samples"], 2)
            self.assertEqual(report["per_channel"][0]["peak_dbfs"], 0)
            self.assertEqual(report["frames"], 3)

    def test_float_overs_and_nonfinite_samples(self):
        def floats(sample):
            return riff(
                fmt(32, tag=3), chunk(b"data", struct.pack("<fff", 0.0, 1.0, sample))
            )

        report = self.inspect(floats(-2.0))
        self.assertEqual(report["encoding"], "float")
        self.assertEqual(report["full_scale_samples"], 2)
        self.assertEqual(report["per_channel"][0]["peak_dbfs"], 6.021)
        for value in (float("inf"), float("nan"), -float("inf")):
            self.assertIn("error", self.inspect(floats(value)))

    def test_full_width_extensible_pcm_and_float_only(self):
        for subtype, bits in ((1, 24), (3, 32)):
            extension = struct.pack("<HHII", 22, bits, 3, subtype) + bytes.fromhex(
                "00001000800000aa00389b71"
            )
            data = chunk(b"data", bytes(bits // 4))
            report = self.inspect(riff(fmt(bits, 2, tag=0xFFFE, extra=extension), data))
            self.assertEqual(report["frames"], 1)
            self.assertTrue(report["silent"])
            invalid = extension[:-1] + b"x"
            self.assertIn(
                "error",
                self.inspect(riff(fmt(bits, 2, tag=0xFFFE, extra=invalid), data)),
            )

    def test_hash_includes_metadata_and_padding_but_report_does_not_echo_it(self):
        body = riff(
            fmt(),
            chunk(b"JUNK", b"private"),
            chunk(b"data", bytes(4)),
            chunk(b"LIST", b"x" * 66000),
        )
        report = self.inspect(body, expect_sha256=hashlib.sha256(body).hexdigest())
        self.assertEqual(report["state"], "inspected")
        self.assertNotIn("private", json.dumps(report))
        self.assertEqual(self.path.read_bytes(), body)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_malformed_chunks_and_unsupported_formats_fail_closed(self):
        data = chunk(b"data", bytes(4))
        valid = riff(fmt(), data)
        for body in (
            valid[:-1],
            valid + b"extra",
            riff(data, fmt()),
            riff(fmt(), data, data),
            riff(fmt(), fmt(), data),
            riff(fmt(), chunk(b"data", b"")),
            riff(fmt(), chunk(b"data", b"x")),
            riff(fmt(), data, b"x"),
            riff(fmt(), b"JUNK\xff\xff\xff\xff"),
            riff(fmt(8), data),
            riff(fmt(16, tag=3), data),
            riff(fmt(16, channels=4), data),
            riff(fmt(rate=0), data),
            riff(fmt(), chunk(b"data", bytes(4)))[:20] + bytes(16) + data,
        ):
            self.assertIn("error", self.inspect(body))

    def test_resource_bounds_and_no_special_files(self):
        body = riff(fmt(rate=1), chunk(b"data", bytes(2 * (audio.MAX_SECONDS + 1))))
        self.assertIn("error", self.inspect(body))
        with patch.object(audio, "MAX_CHUNKS", 1):
            self.assertIn("error", self.inspect(riff(fmt(), chunk(b"data", bytes(2)))))
        with self.path.open("wb") as stream:
            stream.truncate(audio.MAX_BYTES + 1)
        self.assertIn("error", audio.inspect_wav(self.path))
        self.path.unlink()
        os.mkfifo(self.path)
        self.assertIn("error", audio.inspect_wav(self.path))
        self.path.unlink()
        real = self.path.with_name("real.wav")
        real.write_bytes(riff(fmt(), chunk(b"data", bytes(2))))
        self.path.symlink_to(real)
        self.assertIn("error", audio.inspect_wav(self.path))

    def test_replacement_during_read_cannot_return_success(self):
        original = audio._scan

        def replace(stream, size):
            result = original(stream, size)
            self.path.rename(self.path.with_name("moved.wav"))
            self.path.write_bytes(b"new")
            return result

        with patch.object(audio, "_scan", side_effect=replace):
            self.assertIn("error", self.inspect(riff(fmt(), chunk(b"data", bytes(2)))))


if __name__ == "__main__":
    unittest.main()

"""Manual supervisory log: subprocess crash and competing-window boundaries."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import test_fleet  # noqa: F401 (script import path)
import fleet_window_log as ledger

GPU = "GPU-aaaa1111-2222-3333-4444-555555555555"
OTHER = GPU[:-1] + "6"
SCRIPT = Path(ledger.__file__).parent
STAGES = [
    "unload_intent",
    "unloaded",
    "media_intent",
    "media_terminal",
    "resources_free",
    "restore_intent",
    "restored",
]


class Log(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / (GPU.lower() + ".windows.jsonl")

    def writer(self, window="a", gpu=GPU):
        return ledger.ManualWindow(self.root, gpu, window * 32, "c" * 64)

    def record(self, writer, stages):
        for stage in stages:
            writer.record(
                stage, evidence="2" * 64 if stage == "media_terminal" else None
            )

    def inspect(self):
        cmd = [
            sys.executable,
            "-B",
            str(SCRIPT / "fleet.py"),
            "media",
            "window-status",
            "--gpu",
            GPU,
            "--state-dir",
            str(self.root),
        ]
        result = subprocess.run(cmd, timeout=8, capture_output=True, text=True)
        self.assertNotIn(str(self.root), result.stdout)
        self.assertNotIn(GPU, result.stdout)
        return result.returncode, json.loads(result.stdout)

    def test_cli_no_state_is_not_authority_or_a_write(self):
        code, report = self.inspect()
        self.assertEqual(code, 0)
        self.assertEqual(report["stage"], "no_record")
        self.assertEqual(report["admission"], "not_assessed")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_exit_after_each_intent_blocks_reopen_and_replay(self):
        for n in (1, 3, 6):
            with self.subTest(n=n), TemporaryDirectory() as tmp:
                program = """import sys, os
sys.path.insert(0, sys.argv[1])
from fleet_window_log import ManualWindow
window=ManualWindow(sys.argv[2], sys.argv[3], 'a'*32, 'c'*64)
for stage in sys.argv[4:]:
    window.record(stage, evidence='2'*64 if stage=='media_terminal' else None)
os._exit(27)
"""
                result = subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-c",
                        program,
                        str(SCRIPT),
                        tmp,
                        GPU,
                        *STAGES[:n],
                    ],
                    timeout=8,
                )
                self.assertEqual(result.returncode, 27)
                report = ledger.status(tmp, GPU)
                self.assertTrue(report["fenced"])
                self.assertEqual(report["stage"], STAGES[n - 1])
                with self.assertRaises(ledger.WindowBlocked):
                    ledger.ManualWindow(tmp, GPU, "b" * 32, "c" * 64).record(
                        "unload_intent"
                    )
                with self.assertRaises(ledger.WindowBlocked):
                    ledger.ManualWindow(tmp, GPU, "a" * 32, "c" * 64).record(STAGES[n])

    def test_competing_physical_uuid_aliases_only_one_start(self):
        def reserve(i):
            try:
                self.writer(str(i), GPU if i % 2 else GPU.upper()).record(
                    "unload_intent"
                )
                return True
            except ledger.WindowBlocked:
                return False

        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sum(pool.map(reserve, range(6))), 1)
        self.writer(gpu=OTHER).record("unload_intent")
        self.assertTrue(ledger.status(self.root, OTHER)["fenced"])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        code, report = self.inspect()
        self.assertNotEqual(code, 0)
        self.assertTrue(report["fenced"])

    def test_release_allows_new_window_not_same_id(self):
        writer = self.writer()
        self.record(writer, STAGES)
        self.assertFalse(ledger.status(self.root, GPU)["fenced"])
        with self.assertRaises(ledger.WindowBlocked):
            self.writer().record("unload_intent")
        self.record(
            self.writer("b"),
            [
                "unload_intent",
                "unloaded",
                "media_intent",
                "not_submitted",
                "resources_free",
                "restore_intent",
                "restored",
            ],
        )
        self.assertEqual(ledger.status(self.root, GPU)["stage"], "restored")

    def test_no_restore_by_skipping_release(self):
        writer = self.writer()
        self.record(writer, STAGES[:4])
        with self.assertRaises(ledger.WindowBlocked):
            writer.record("restore_intent")
        self.assertTrue(ledger.status(self.root, GPU)["fenced"])

    def test_invalid_terminal_cannot_advance(self):
        writer = self.writer()
        self.record(writer, STAGES[:3])
        with self.assertRaises(ledger.WindowBlocked):
            writer.record("media_terminal")
        self.assertEqual(ledger.status(self.root, GPU)["stage"], "media_intent")

    def test_sync_failure_never_allows_writer_to_retry(self):
        writer = self.writer()
        with (
            patch.object(os, "fsync", side_effect=OSError("synthetic")),
            self.assertRaises(OSError),
        ):
            writer.record("unload_intent")
        with self.assertRaises(ledger.WindowBlocked):
            writer.record("unloaded")
        self.assertTrue(ledger.status(self.root, GPU)["fenced"])

    def test_malformed_logs_fail_closed_without_repair(self):
        self.record(self.writer(), STAGES)
        body = self.path.read_bytes()
        for bad in (
            b"",
            body[:-1],
            body.replace(b"c" * 64, b"0" * 64, 1),
            body + b"{",
            body + body,
        ):
            self.path.write_bytes(bad)
            with self.assertRaises(ledger.WindowBlocked):
                self.writer("b").record("unload_intent")
            self.assertEqual(self.path.read_bytes(), bad)
        code, report = self.inspect()
        self.assertNotEqual(code, 0)
        self.assertTrue(report["fenced"])

    def test_private_binding_changes_without_disclosing_inputs(self):
        args = dict(
            service="private-origin",
            model="prior",
            request="a" * 64,
            script="b" * 64,
            execution="synthetic",
        )
        binding = ledger.binding_digest(**args)
        self.assertNotEqual(
            binding, ledger.binding_digest(**{**args, "model": "other"})
        )
        ledger.ManualWindow(self.root, GPU, "a" * 32, binding).record("unload_intent")
        self.assertNotIn("private-origin", self.path.read_text())
        self.assertNotIn("prior", self.path.read_text())


if __name__ == "__main__":
    unittest.main()

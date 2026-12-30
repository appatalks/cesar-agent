"""Real Fleet CLI, disposable output roots, and crash points with fake CPU work."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_fleet_media_transport import packet, SCRIPTS
import fleet_workflow as workflow
from fleet_media import MediaRequest, verify_packet


class MediaWorkflow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.target = self.root / "gap.wav"
        self.request = MediaRequest("gap-1", "demo")
        self.args = argparse.Namespace(
            job="gap-1",
            project="demo",
            duration_ms=100,
            output=self.target,
            ssh=None,
            allow_host=[],
            apply=True,
            resume=False,
        )
        self.intent = self.root / ".cesar-gap-1.intent.json"
        self.saved = self.root / ".cesar-gap-1.return.json"

    def cli(self, *flags, real=False):
        env = {"HOME": str(self.root), "PATH": os.environ["PATH"] if real else ""}
        return subprocess.run(
            [
                sys.executable,
                "-B",
                str(SCRIPTS / "fleet.py"),
                "media",
                "silence",
                "--job",
                "gap-1",
                "--project",
                "demo",
                "--output",
                str(self.target),
                *flags,
            ],
            capture_output=True,
            env=env,
            timeout=12,
        )

    def test_preview_is_default_and_ssh_requires_explicit_permission(self):
        local = self.cli()
        self.assertEqual(local.returncode, 0, local.stderr)
        self.assertEqual(json.loads(local.stdout)["state"], "preview")
        for option in ("--ssh", "--allow-host"):
            denied = self.cli(option, "test-host", "--apply")
            self.assertNotEqual(denied.returncode, 0)
        allowed = self.cli("--ssh", "test-host", "--allow-host", "test-host")
        self.assertEqual(json.loads(allowed.stdout)["transport"], "ssh")
        self.assertNotIn(b"test-host", allowed.stdout)
        for flags in (("--app",), ("--apply", "--resume"), ("--resume",)):
            self.assertNotEqual(self.cli(*flags).returncode, 0)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_invalid_inputs_and_existing_destination_never_dispatch(self):
        with patch.object(workflow, "run") as worker:
            for override in (
                dict(job="../job"),
                dict(output=self.root / "gap.mp3"),
                dict(duration_ms=99),
                dict(output=self.root / "missing" / "gap.wav"),
            ):
                with patch.multiple(self.args, **override):
                    self.assertIn("error", workflow.media_command(self.args))
            self.target.write_bytes(b"mine")
            self.target.chmod(0o600)
            self.assertIn("error", workflow.media_command(self.args))
            self.assertEqual(self.target.read_bytes(), b"mine")
            worker.assert_not_called()
        self.assertFalse(self.intent.exists())

    def test_concurrent_apply_dispatches_once_and_rejects_rebinding(self):
        def execute(request, **kwargs):
            self.assertTrue(self.intent.exists())
            return packet(request)

        with patch.object(workflow, "run", side_effect=execute) as worker:
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(workflow.media_command, [self.args] * 4))
            self.assertEqual(sum(r.get("state") == "verified" for r in results), 1)
            self.assertIn("error", workflow.media_command(self.args))
            for override in (
                dict(project="other"),
                dict(output=self.root / "other.wav"),
                dict(duration_ms=200),
                dict(ssh="other", allow_host=["other"]),
            ):
                with patch.multiple(self.args, **override):
                    self.assertIn("error", workflow.media_command(self.args))
            worker.assert_called_once()
        for path in (self.intent, self.saved, self.target):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def crash(self, phase):
        code = """
import os,sys
from argparse import Namespace
from pathlib import Path
import fleet_workflow as wf
args=Namespace(job='gap-1',project='demo',duration_ms=100,output=Path(sys.argv[1]),ssh=None,allow_host=[],apply=True,resume=False)
phase=sys.argv[2]
result=sys.stdin.buffer.read()
def worker(request, **kwargs):
    if phase=='dispatch': os._exit(7)
    return result
wf.run=worker
save=wf.create_private
def interrupted(guard,name,data):
    save(guard,name,data)
    if name.endswith(phase): os._exit(7)
wf.create_private=interrupted
wf.media_command(args)
"""
        p = subprocess.run(
            [sys.executable, "-B", "-c", code, str(self.target), phase],
            cwd=SCRIPTS,
            input=packet(self.request),
            capture_output=True,
            timeout=8,
        )
        self.assertEqual(p.returncode, 7, p.stderr)

    def test_dispatch_crash_blocks_retry_and_resume(self):
        self.crash("dispatch")
        self.assertTrue(self.intent.exists())
        for mode in ([], ["--apply"], ["--resume"]):
            result = self.cli(*mode)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(json.loads(result.stdout)["state"], "uncertain")
        self.assertFalse(self.saved.exists())
        self.assertFalse(self.target.exists())

    def test_return_survives_controller_exit_and_resume_is_local_only(self):
        self.crash(".return.json")
        self.assertEqual(json.loads(self.cli().stdout)["state"], "returned")
        self.assertFalse(self.target.exists())
        restored = self.cli("--resume")
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertEqual(json.loads(restored.stdout)["state"], "verified")
        self.assertEqual(
            self.target.read_bytes(), verify_packet(self.request, packet(self.request))
        )
        self.assertNotIn(str(self.root).encode(), restored.stdout)

    def test_lost_publication_reply_is_verified_without_replacement(self):
        self.crash(".wav")
        inode = self.target.stat().st_ino
        self.assertEqual(json.loads(self.cli("--resume").stdout)["state"], "verified")
        self.assertEqual(self.target.stat().st_ino, inode)
        self.target.write_bytes(b"modified")
        self.assertEqual(self.cli("--resume").returncode, 1)
        self.assertEqual(self.target.read_bytes(), b"modified")

    def test_missing_or_untrusted_return_never_republishes(self):
        self.crash(".return.json")
        for invalid in (b"{}", packet(MediaRequest("other", "demo")), bytes(65537)):
            self.saved.write_bytes(invalid)
            self.assertEqual(self.cli("--resume").returncode, 1)
        self.saved.unlink()
        self.saved.symlink_to(self.intent)
        self.assertEqual(self.cli("--resume").returncode, 1)
        self.assertFalse(self.target.exists())

    def test_ssh_resume_checks_original_target_without_contacting_it(self):
        self.args.ssh = "test-host"
        self.args.allow_host = ["test-host"]
        with patch.object(workflow, "run", return_value=packet(self.request)) as worker:
            self.assertEqual(workflow.media_command(self.args)["state"], "verified")
            worker.assert_called_once_with(
                self.request, host="test-host", allowed_hosts=["test-host"]
            )
        self.target.unlink()
        self.assertEqual(self.cli("--resume").returncode, 1)
        restored = self.cli(
            "--resume", "--ssh", "test-host", "--allow-host", "test-host"
        )
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertTrue(self.target.exists())

    @unittest.skipUnless(os.getenv("CESAR_TEST_MEDIA") == "1", "opt-in real CPU ffmpeg")
    def test_cli_real_apply_and_offline_resume(self):
        applied = self.cli("--apply", real=True)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual(json.loads(applied.stdout)["size"], 3244)
        self.assertEqual(self.cli("--apply").returncode, 1)
        self.assertEqual(self.cli("--resume").stdout, applied.stdout)


if __name__ == "__main__":
    unittest.main()

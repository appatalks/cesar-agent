"""No-clobber publication of verified synthetic media in private roots."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from test_fleet_media_transport import packet
import fleet_artifact as artifact
from fleet_media import MediaRequest, verify_packet
from fleet_state import StateChanged


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "output"
        self.root.mkdir(mode=0o700)
        self.request = MediaRequest("job-a", "project-a")
        self.packet = packet(self.request)
        self.wav = verify_packet(self.request, self.packet)
        self.target = self.root / "sample.wav"

    def publish(self, name="sample.wav"):
        return artifact.publish(self.request, self.packet, self.root, name)

    def test_private_exact_publication_and_receipt(self):
        self.assertEqual(
            self.publish(),
            dict(
                job_id="job-a",
                project="project-a",
                request_digest=self.request.digest,
                artifact="sample.wav",
                size=len(self.wav),
                sha256=hashlib.sha256(self.wav).hexdigest(),
            ),
        )
        self.assertEqual(self.target.read_bytes(), self.wav)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)
        self.assertEqual(self.target.stat().st_nlink, 1)
        self.assertEqual(list(self.root.iterdir()), [self.target])

    def test_invalid_or_misbound_packet_never_stages(self):
        for body in (
            b"{}",
            self.packet[:-1],
            packet(MediaRequest("other", "project-a")),
        ):
            with (
                patch.object(artifact, "PrivateDirectory") as guard,
                self.assertRaises(ValueError),
            ):
                artifact.publish(self.request, body, self.root, self.target.name)
            guard.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_no_escape_or_unexpected_file_type(self):
        for name in (
            "../escape.wav",
            str(self.base / "outside.wav"),
            "subdir/out.wav",
            ".hidden.wav",
            "ok.wav\n",
            "ok.WAV",
            "a" * 92 + ".wav",
            None,
        ):
            with self.assertRaises(ValueError):
                self.publish(name)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(list(self.base.iterdir()), [self.root])

    def test_destination_file_and_symlink_are_never_replaced(self):
        self.target.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            self.publish()
        self.assertEqual(self.target.read_bytes(), b"existing")
        outside = self.base / "outside"
        self.target.rename(outside)
        self.target.symlink_to(outside)
        with self.assertRaises(FileExistsError):
            self.publish()
        self.assertTrue(self.target.is_symlink())
        self.assertEqual(outside.read_bytes(), b"existing")
        self.assertEqual(list(self.root.iterdir()), [self.target])

    def test_missing_public_and_symlink_directory_are_rejected(self):
        self.root.rmdir()
        with self.assertRaises(ValueError):
            self.publish()
        self.assertFalse(self.root.exists())
        self.root.mkdir()
        self.root.chmod(0o755)
        with self.assertRaises(StateChanged):
            self.publish()
        self.root.rmdir()
        self.root.symlink_to(self.base, target_is_directory=True)
        with self.assertRaises(OSError):
            self.publish()
        self.assertFalse((self.base / self.target.name).exists())

    def test_directory_sync_failure_leaves_complete_file_without_receipt(self):
        real = os.fsync

        def sync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError("directory sync failed")
            real(fd)

        with (
            patch.object(artifact.os, "fsync", side_effect=sync),
            self.assertRaises(OSError),
        ):
            self.publish()
        self.assertEqual(self.target.read_bytes(), self.wav)
        self.assertEqual(list(self.root.iterdir()), [self.target])

    def test_close_error_after_release_never_closes_reused_descriptor(self):
        real = os.close
        released = []

        def fail_once(fd):
            if not released:
                real(fd)
                released.append(fd)
                raise OSError("late error")
            self.assertNotIn(fd, released)
            real(fd)

        with (
            patch.object(artifact.os, "close", side_effect=fail_once),
            self.assertRaisesRegex(OSError, "late error"),
        ):
            self.publish()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_concurrent_publication_has_exactly_one_winner(self):
        def race(_):
            try:
                return self.publish()
            except FileExistsError:
                return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(race, range(4)))
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(self.target.read_bytes(), self.wav)
        self.assertEqual(list(self.root.iterdir()), [self.target])


if __name__ == "__main__":
    unittest.main()

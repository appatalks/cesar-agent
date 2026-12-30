"""Interrupted publication checks, all inside disposable private directories."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_fleet_media_transport import packet
import fleet_artifact as artifact
from fleet_media import MediaRequest
from fleet_state import StateChanged


class ArtifactRecovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "output"
        self.root.mkdir(mode=0o700)
        self.request = MediaRequest("job-a", "project-a")
        self.packet = packet(self.request)

    def publish(self):
        return artifact.publish(self.request, self.packet, self.root, "result.wav")

    def test_partial_writes_are_completed_and_zero_write_fails_closed(self):
        original = os.write
        with patch.object(
            artifact.os, "write", side_effect=lambda fd, data: original(fd, data[:13])
        ):
            receipt = self.publish()
        expected = artifact.verify_packet(self.request, self.packet)
        self.assertEqual((self.root / receipt["artifact"]).read_bytes(), expected)
        (self.root / receipt["artifact"]).unlink()
        with (
            patch.object(artifact.os, "write", return_value=0),
            self.assertRaises(OSError),
        ):
            self.publish()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_file_sync_failure_publishes_nothing(self):
        with (
            patch.object(artifact.os, "fsync", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            self.publish()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_link_reply_lost_preserves_complete_artifact_without_overwrite(self):
        original = os.link

        def lost(*args, **kwargs):
            original(*args, **kwargs)
            raise OSError("lost publication reply")

        with (
            patch.object(artifact.os, "link", side_effect=lost),
            self.assertRaises(OSError),
        ):
            self.publish()
        expected = artifact.verify_packet(self.request, self.packet)
        self.assertEqual((self.root / "result.wav").read_bytes(), expected)
        self.assertEqual([p.name for p in self.root.iterdir()], ["result.wav"])
        with self.assertRaises(FileExistsError):
            self.publish()
        self.assertEqual((self.root / "result.wav").read_bytes(), expected)

    def test_directory_replacement_during_link_returns_no_receipt(self):
        original = os.link
        moved = self.root.with_name("moved")

        def replaced(*args, **kwargs):
            self.root.rename(moved)
            self.root.mkdir(mode=0o700)
            return original(*args, **kwargs)

        with (
            patch.object(artifact.os, "link", side_effect=replaced),
            self.assertRaises(StateChanged),
        ):
            self.publish()
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(
            (moved / "result.wav").read_bytes(),
            artifact.verify_packet(self.request, self.packet),
        )

    def test_link_failure_never_double_closes_staging_descriptor(self):
        opened = []
        original_open = os.open
        original_close = os.close

        def capture(*args, **kwargs):
            fd = original_open(*args, **kwargs)
            if args[1] & os.O_CREAT:
                opened.append(fd)
            return fd

        with (
            patch.object(artifact.os, "open", side_effect=capture),
            patch.object(artifact.os, "close", wraps=original_close) as close,
            patch.object(artifact.os, "link", side_effect=OSError),
        ):
            with self.assertRaises(OSError):
                self.publish()
        self.assertEqual(len(opened), 1)
        self.assertEqual(
            sum(call.args[0] == opened[0] for call in close.call_args_list), 1
        )
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

"""Guard behavior for PrivateDirectory; synthetic tempdirs only, no host state."""

import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
from fleet_state import PrivateDirectory, StateChanged  # noqa: E402


def _make_private_dir(root):
    path = Path(root) / "state"
    path.mkdir(mode=0o700)
    return path


def _read_mode(fd):
    return stat.S_IMODE(os.fstat(fd).st_mode)


class PrivateDirectoryTest(unittest.TestCase):
    def test_valid_private_dir_and_new_file_mode(self):
        with tempfile.TemporaryDirectory() as root:
            path = _make_private_dir(root)
            with PrivateDirectory(str(path)) as guard:
                guard.check()
                fd = guard.open_file("data.bin", create=True)
                self.assertEqual(_read_mode(fd), 0o600)
                os.write(fd, b"x")
                os.close(fd)

    def test_unsafe_directory_perms_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "state"
            path.mkdir(mode=0o700)
            os.chmod(path, 0o750)
            with self.assertRaises(StateChanged):
                PrivateDirectory(str(path))

    def test_symlinked_directory_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            real = _make_private_dir(root)
            link = Path(root) / "link"
            link.symlink_to(real, target_is_directory=True)
            with self.assertRaises(OSError):  # O_NOFOLLOW refuses the symlink
                PrivateDirectory(str(link))

    def test_rename_and_replacement_detected(self):
        with tempfile.TemporaryDirectory() as root:
            path = _make_private_dir(root)
            guard = PrivateDirectory(str(path))
            path.rename(Path(root) / "moved")
            with self.assertRaises(StateChanged):
                guard.check()
            path.mkdir(mode=0o700)  # different inode replaces the old path
            with self.assertRaises(StateChanged):
                guard.check()
            guard.close()

    def test_regular_existing_file_preserved(self):
        with tempfile.TemporaryDirectory() as root:
            path = _make_private_dir(root)
            (path / "keep.bin").write_bytes(b"payload")
            os.chmod(path / "keep.bin", 0o600)
            with PrivateDirectory(str(path)) as guard:
                fd = guard.open_file("keep.bin")
                os.close(fd)
            self.assertEqual((path / "keep.bin").read_bytes(), b"payload")

    def test_symlink_file_rejected_target_unchanged(self):
        with tempfile.TemporaryDirectory() as root:
            path = _make_private_dir(root)
            target = path / "target.bin"
            target.write_bytes(b"target")
            os.chmod(target, 0o600)
            (path / "link.bin").symlink_to(target)
            with PrivateDirectory(str(path)) as guard:
                with self.assertRaises(StateChanged):
                    guard.open_file("link.bin")
                with self.assertRaises(StateChanged):
                    guard.open_file("link.bin", create=True)
            self.assertEqual(target.read_bytes(), b"target")

    def test_fifo_rejected_without_blocking(self):
        with tempfile.TemporaryDirectory() as root:
            path = _make_private_dir(root)
            os.mkfifo(path / "pipe.fifo")
            with PrivateDirectory(str(path)) as guard:
                # O_NONBLOCK|O_RDWR on a FIFO returns immediately, then the
                # regular-file check rejects it without blocking.
                with self.assertRaises(StateChanged):
                    guard.open_file("pipe.fifo", create=True)
            self.assertTrue(stat.S_ISFIFO(os.lstat(path / "pipe.fifo").st_mode))

    def test_unsafe_file_mode_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            path = _make_private_dir(root)
            unsafe = path / "loose.bin"
            unsafe.write_bytes(b"loose")
            os.chmod(unsafe, 0o644)
            with PrivateDirectory(str(path)) as guard:
                with self.assertRaises(StateChanged):
                    guard.open_file("loose.bin")

    def test_hardlink_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            path = _make_private_dir(root)
            primary = path / "primary.bin"
            primary.write_bytes(b"data")
            os.chmod(primary, 0o600)
            os.link(primary, path / "alias.bin")
            with PrivateDirectory(str(path)) as guard:
                with self.assertRaises(StateChanged):
                    guard.open_file("alias.bin")
            self.assertEqual(primary.read_bytes(), b"data")

    def test_public_path_and_fd_exposed(self):
        with tempfile.TemporaryDirectory() as root:
            path = _make_private_dir(root)
            with PrivateDirectory(str(path)) as guard:
                self.assertEqual(guard.path, path)
                self.assertIsInstance(guard.fd, int)
                self.assertTrue(stat.S_ISDIR(os.fstat(guard.fd).st_mode))

    def test_missing_file_without_create_raises_filenotfound(self):
        with tempfile.TemporaryDirectory() as root:
            path = _make_private_dir(root)
            with PrivateDirectory(str(path)) as guard:
                with self.assertRaises(FileNotFoundError):
                    guard.open_file("absent.bin")
                self.assertIsNotNone(guard.open_file("absent.bin", create=True))
                guard.check()


if __name__ == "__main__":
    unittest.main()

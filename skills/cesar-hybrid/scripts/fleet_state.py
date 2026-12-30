"""Compact private-directory guard for local Linux state directories.

StateChanged is raised when the guarded path no longer matches the directory
captured at open time. The guard checks identity (dev/ino), owner, permission
bits and directory status; it is not hostile-same-uid proof: a process running
as the same uid can still modify the directory contents and their memory.
"""

import os
from pathlib import Path
import stat

_OPEN_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


class StateChanged(RuntimeError):
    """Raised when the guarded path no longer matches the captured state."""


class PrivateDirectory:
    """Guards an absolute, existing, final-directory path.

    The directory is never created here. After open, check() must be called
    before mutating operations to confirm the path was not renamed, replaced
    or symlinked since capture.
    """

    def __init__(self, path):
        if not os.path.isabs(path):
            raise ValueError(f"private directory path must be absolute: {path!r}")
        self._path = Path(path)  # normalize trailing slash/dot without resolving links
        if not self._path.is_dir():  # final entry must exist; open below rejects links
            raise ValueError(f"private directory does not exist: {path!r}")
        self._closed = False
        fd = os.open(self._path, _OPEN_FLAGS)
        try:
            self._verify_dir(fd)
            st = os.fstat(fd)
            self._identity = (st.st_dev, st.st_ino)
            self._fd = fd
        except BaseException:
            os.close(fd)
            raise

    @property
    def path(self):
        """Absolute path of the guarded directory, as a Path."""
        return Path(self._path)

    @property
    def fd(self):
        """Directory fd opened at guard time; invalid after close()."""
        return self._fd

    def _verify_dir(self, fd):
        st = os.fstat(fd)
        if st.st_uid != os.getuid():
            raise StateChanged(f"owner mismatch for {self._path}")
        if stat.S_ISDIR(st.st_mode) is False:
            raise StateChanged(f"not a directory: {self._path}")
        if st.st_mode & 0o077:
            raise StateChanged(f"group/other permission bits on {self._path}")

    def check(self):
        """Re-verify the open fd and the path; raise StateChanged on drift."""
        if self._closed:
            raise StateChanged("private directory guard is closed")
        self._verify_dir(self._fd)
        st = os.fstat(self._fd)
        try:
            live = os.stat(self._path, follow_symlinks=False)
        except OSError as exc:
            raise StateChanged(f"cannot stat {self._path}: {exc}") from exc
        captured, opened = self._identity, (st.st_dev, st.st_ino)
        if (live.st_dev, live.st_ino) != captured or opened != captured:
            raise StateChanged(f"path replaced or renamed: {self._path}")
        if live.st_uid != st.st_uid or live.st_mode != st.st_mode:
            raise StateChanged(f"path owner or mode changed: {self._path}")

    def open_file(self, name, *, create=False):
        """Open ``name`` inside the guarded directory; caller owns the fd.

        Call check() before calling this and after opening: a same-uid hostile
        process can still mutate the file or directory between checks.
        """
        self.check()
        if not name or "/" in name or name in (os.curdir, os.pardir):
            raise ValueError(f"file must be a plain basename: {name!r}")
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        if create:
            flags |= os.O_CREAT
        try:
            fd = os.open(name, flags, 0o600, dir_fd=self._fd)
        except FileNotFoundError:
            raise  # missing name is distinguishable from guard drift
        except OSError as exc:
            raise StateChanged(f"cannot open {name!r}: {exc}") from exc
        try:
            self._verify_file(fd)
            self.check()
            return fd
        except BaseException:
            os.close(fd)
            raise

    def _verify_file(self, fd):
        st = os.fstat(fd)
        if stat.S_ISREG(st.st_mode) is False:
            raise StateChanged(f"not a regular file (fd {fd})")
        if st.st_uid != os.getuid():
            raise StateChanged(f"file owner mismatch (fd {fd})")
        if st.st_mode & 0o077:
            raise StateChanged(f"group/other bits on file (fd {fd})")
        if st.st_nlink != 1:
            raise StateChanged(f"hard-linked file (fd {fd})")

    def close(self):
        if self._closed:
            return
        self._closed = True
        os.close(self._fd)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()
        return False

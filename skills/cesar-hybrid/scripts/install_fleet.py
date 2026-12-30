"""Opt-in Linux Fleet tools snapshots. No project edits or implicit activation."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from fleet_state import PrivateDirectory

# Do not sweep unrelated or locally added scripts into the release.
MODULES = ("fleet.py",) + tuple(
    f"fleet_{name}.py"
    for name in """
    ace_fetch ace_generate ace_mock ace_protocol ace_status ace_wave artifact audio batch
    endpoint engine engine_store gateway h3_direct h3_project matching media media_transport
    node owner request request_adapter sim state strata_guard strata_native strata_patch strata_window window window_log workflow
    """.split()
)
MAX_SOURCE = 1024 * 1024


def _source(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("expected a regular source file")
        data = stream.read(MAX_SOURCE + 1)
    if not data or len(data) > MAX_SOURCE:
        raise ValueError("empty or oversized module")
    text = data.decode("utf-8")
    compile(text, path.name, "exec")
    return text


def _verify(path, files):
    with PrivateDirectory(path) as installed:
        if set(os.listdir(installed.fd)) != set(files):
            raise ValueError("unexpected files in installed snapshot")
        for name, text in files.items():
            with os.fdopen(installed.open_file(name), "rb") as stream:
                if stream.read(MAX_SOURCE + 1) != text.encode():
                    raise ValueError(
                        "existing snapshot differs; preserve and investigate"
                    )
        installed.check()


def install(destination, *, apply=False, expect_sha256=None, source=None):
    """Stage and verify one immutable module set; never change the selected version."""
    root = Path(destination).absolute()
    if root.resolve(strict=True) != root:
        raise ValueError("linked destination")
    scripts = Path(__file__).resolve().parent if source is None else Path(source)
    files = {name: _source(scripts / name) for name in MODULES}
    payload = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(payload).hexdigest()
    if (apply or expect_sha256 is not None) and digest != expect_sha256:
        raise ValueError("apply requires the full approved preview SHA-256")
    target = root / ("tools-" + digest[:12])
    result = dict(
        directory=target.name, sha256=digest, modules=len(files), activated=False
    )
    with PrivateDirectory(root) as guard:
        fcntl.flock(guard.fd, fcntl.LOCK_EX)
        guard.check()
        if os.path.lexists(target):
            _verify(target, files)
            return dict(result, state="unchanged")
        if not apply:
            return dict(result, state="preview")
        # Same-filesystem staging. A cooperating install never observes or
        # selects a partial bundle, even when staging is interrupted.
        with TemporaryDirectory(prefix=".fleet-install-", dir=root) as staging:
            bundle = Path(staging) / "bundle"
            bundle.mkdir(mode=0o700)
            for name, content in files.items():
                fd = os.open(
                    bundle / name,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                )
                with os.fdopen(fd, "wb") as stream:
                    stream.write(content.encode())
                    stream.flush()
                    os.fsync(fd)
            _verify(bundle, files)
            with PrivateDirectory(bundle) as complete:
                os.fsync(complete.fd)
            guard.check()
            if os.path.lexists(target):
                raise ValueError("destination appeared during install")
            os.rename(bundle, target)
            os.fsync(guard.fd)
        guard.check()
        _verify(target, files)
    return dict(result, state="installed")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "destination",
        type=Path,
        help="existing private directory for side-by-side snapshots",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="install the approved snapshot; default is read-only preview",
    )
    parser.add_argument(
        "--expect-sha256", help="full reviewed content pin, required for apply"
    )
    try:
        report = install(**vars(parser.parse_args()))
    except (OSError, ValueError, RuntimeError, SyntaxError):
        parser.error(
            "check the private destination, approved digest and source/installed files; no activation attempted"
        )
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()

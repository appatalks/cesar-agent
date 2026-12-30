"""Opt-in co-operative admission and Strata before_load hook for one GPU.

No server or config edits. A strict load hook guards *engine starts*, not calls
against an already loaded model. It requires separate ingress control.
"""

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import fleet
from fleet_artifact import create_private
from fleet_window_log import WindowBlocked, _locked, status


def _process(pid):
    proc = Path("/proc") / str(pid)
    if proc.stat().st_uid != os.getuid():
        raise ValueError("unexpected process owner")
    fields = (proc / "stat").read_text().rsplit(") ", 1)[1].split()
    exe = proc / "exe"
    info = exe.stat()
    return (
        int(fields[1]),
        int(fields[19]),
        (info.st_dev, info.st_ino, exe.resolve(strict=True).name),
    )


def listener(port):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("explicit local listener port required")
    result = subprocess.run(
        ["ss", "-H", "-lntp", f"sport = :{port}"],
        capture_output=True,
        text=True,
        check=True,
        timeout=5,
    )
    owners = re.findall(r"pid=([0-9]+),", result.stdout)
    if len(result.stdout.splitlines()) != 1 or len(owners) != 1:
        raise ValueError("one unambiguous service listener required")
    pid = int(owners[0])
    return (pid, *_process(pid)[1:])


def resident_identity(port, workers):
    if len(workers) != 1:
        raise ValueError("exactly one GPU worker required")
    service = listener(port)
    parent, _, exe = _process(workers[0])
    if parent != service[0] or exe[2] != "strata" or listener(port) != service:
        raise ValueError("unattributed GPU worker")
    return service, exe


def require_quiet(telemetry, expected=None):
    """Check anonymous work counts and stable instance; no prompts retained."""
    instance = telemetry.get("instance")
    work = telemetry.get("work")
    if not isinstance(instance, dict) or not isinstance(work, dict):
        raise WindowBlocked("missing admission observations")
    identity = instance.get("id")
    if (
        not isinstance(identity, str)
        or not re.fullmatch(r"[a-f0-9]{32}", identity)
        or instance.get("state") != "ready"
        or expected not in (None, identity)
        or work.get("requests") != []
        or "waiting" not in work
        or (
            work["waiting"] is not None
            and (type(work["waiting"]) is not int or work["waiting"] != 0)
        )
        or any(
            type(work.get(key)) is not int or work[key] != 0
            for key in ("admission_reserved", "requests_omitted", "active", "queued")
        )
    ):
        raise WindowBlocked("busy, incomplete or changed Strata instance")
    return identity


def require_open(directory, gpu):
    """Called under fleet.lock before issuing a cooperating gateway ticket."""
    try:
        if (
            os.path.samefile(directory, fleet.node.state_dir())
            or status(directory, gpu)["stage"] != "restored"
        ):
            raise WindowBlocked("no completed baseline")
    except (ValueError, OSError, RuntimeError) as exc:
        raise fleet.Unavailable("manual window blocked or unknown") from exc


@contextmanager
def exclusive_window(directory, gpu):
    """Fail fast on an active/uncertain legacy ticket. No stealing or waiting."""
    with fleet.lock(gpu) as ticket:
        if os.path.lexists(ticket) or os.path.samefile(directory, ticket.parent):
            raise WindowBlocked("outstanding reservation or ambiguous log directory")
        if status(directory, gpu)["fenced"]:
            raise WindowBlocked("existing unfinished window")
        yield


def _proof(head, pid, start):
    return json.dumps([head, pid, start], separators=(",", ":")).encode()


@contextmanager
def permit_restore(window, service):
    """Authorize one hook only while this original writer is making its load call.

    A crash closes the lock. Never recreate a stale permit or reissue a load
    after a lost response. Hook and writer must be different local processes.
    """
    with _locked(window.root, window.gpu, create=False) as (guard, _, last, head, _):
        if (
            not last
            or last["stage"] != "restore_intent"
            or window._writer != os.getpid()
            or window._failed
            or head != window._head
            or last["window"] != window.window
            or last["binding"] != window.binding
        ):
            raise WindowBlocked("not the active restore writer")
        name = "restore-" + head
        create_private(guard, name, _proof(head, service[0], service[1]))
        fd = guard.open_file(name)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            os.close(fd)
            raise
    try:
        yield
    finally:
        os.close(fd)


def before_load(directory, gpu):
    """Fail closed for every partial window, except an active one-use restore."""
    with _locked(directory, gpu, create=False) as (guard, _, last, head, _):
        if last and last["stage"] == "restored":
            return
        if not last or last["stage"] != "restore_intent":
            raise WindowBlocked("window not ready for reload")
        name = "restore-" + head
        parent = os.getppid()
        with os.fdopen(guard.open_file(name), "rb") as stream:
            if stream.read(512) != _proof(head, parent, fleet.process_start(parent)):
                raise WindowBlocked("wrong service instance")
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                create_private(guard, name + ".consumed", head.encode())
                return
            raise WindowBlocked("restore writer absent")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--gpu", required=True)
    args = parser.parse_args()
    try:
        if not args.state_dir.is_absolute():
            raise ValueError("absolute ledger path required")
        before_load(args.state_dir, args.gpu)
    except (OSError, ValueError, RuntimeError):
        print("GPU window blocked or unverified", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

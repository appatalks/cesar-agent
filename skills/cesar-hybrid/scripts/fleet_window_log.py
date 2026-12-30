"""Local write-ahead log for cooperating, manually authorized GPU windows.

No GPU or provider access, authority grant, automatic recovery or replay. Only
an uninterrupted writer can advance its window. A crash leaves the last intent
visible and blocks all new cooperating writers for the same physical GPU.
"""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re

from fleet_node import UUID
from fleet_state import PrivateDirectory

MAX_BYTES = 8 * 1024 * 1024
DIGEST = re.compile(r"[0-9a-f]{64}")
ID = re.compile(r"[0-9a-f]{32}")
# The first version only supports a loaded, pinned prior model. No generic
# exception/abort transition can bypass terminal evidence or restoration.
NEXT = {
    "unload_intent": {"unloaded"},
    "unloaded": {"media_intent", "not_submitted"},
    "media_intent": {"media_terminal", "not_submitted"},
    "media_terminal": {"resources_free"},
    "not_submitted": {"resources_free"},
    "resources_free": {"restore_intent"},
    "restore_intent": {"restored"},
    "restored": {"unload_intent"},
}


class WindowBlocked(RuntimeError):
    """Another window is outstanding or the retained evidence cannot be trusted."""


def _encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode() + b"\n"


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _validate(row, gpu, last, previous, seen):
    if not isinstance(row, dict) or set(row) != {
        "version",
        "gpu",
        "window",
        "stage",
        "previous",
        "binding",
        "evidence",
    }:
        raise WindowBlocked("invalid window record")
    stage = row["stage"]
    if (
        type(row["version"]) is not int
        or row["version"] != 1
        or row["gpu"] != gpu
        or row["previous"] != previous
        or not isinstance(stage, str)
        or stage not in NEXT[last["stage"] if last else "restored"]
        or not isinstance(row["window"], str)
        or not ID.fullmatch(row["window"])
        or not isinstance(row["binding"], str)
        or not DIGEST.fullmatch(row["binding"])
    ):
        raise WindowBlocked("window chain or transition mismatch")
    if stage == "unload_intent":
        if row["window"] in seen:
            raise WindowBlocked("window identity reused")
        seen.add(row["window"])
    elif row["window"] != last["window"] or row["binding"] != last["binding"]:
        raise WindowBlocked("window binding changed")
    if stage == "media_terminal":
        if not isinstance(row["evidence"], str) or not DIGEST.fullmatch(
            row["evidence"]
        ):
            raise WindowBlocked("missing terminal receipt digest")
    elif row["evidence"] is not None:
        raise WindowBlocked("unexpected evidence")


def _read(fd, gpu):
    last, previous, seen = None, None, set()
    if os.fstat(fd).st_size > MAX_BYTES:
        raise WindowBlocked("manual window log review required")
    with os.fdopen(os.dup(fd), "rb") as stream:
        for line in stream:
            try:
                row = json.loads(line)
                if _encode(row) != line:
                    raise WindowBlocked("incomplete or noncanonical window log")
                _validate(row, gpu, last, previous, seen)
            except (ValueError, TypeError, RecursionError) as exc:
                raise WindowBlocked("invalid window log") from exc
            last, previous = row, _digest(line)
    return last, previous, seen


@contextmanager
def _locked(root, gpu, *, create):
    if not isinstance(gpu, str) or not UUID.fullmatch(gpu):
        raise ValueError("physical GPU UUID required")
    with PrivateDirectory(Path(root).absolute()) as guard:
        # Serialize short read/append sections only, never inference or rendering.
        fcntl.flock(guard.fd, fcntl.LOCK_EX)
        name = gpu.lower() + ".windows.jsonl"
        new = False
        try:
            fd = guard.open_file(name)
        except FileNotFoundError:
            if not create:
                yield None, None, None, None, set()
                return
            fd = guard.open_file(name, create=True)
            new = True
        try:
            last, previous, seen = _read(fd, gpu.lower())
            guard.check()
            if not last and not new:
                raise WindowBlocked("empty window log")
            yield guard, fd, last, previous, seen
        finally:
            os.close(fd)


def status(root, gpu):
    """Inspection only. Even a completed record is not proof of live availability."""
    with _locked(root, gpu, create=False) as (_, _, last, _, _):
        stage = last["stage"] if last else "no_record"
        return dict(
            stage=stage,
            window=last["window"] if last else None,
            fenced=bool(last and stage != "restored"),
            admission="not_assessed",
            automatic_recovery=False,
        )


class ManualWindow:
    """Single-use recording capability; not an enforcement mechanism for other clients."""

    def __init__(self, root, gpu, window, binding):
        if not isinstance(gpu, str) or not UUID.fullmatch(gpu):
            raise ValueError("physical GPU UUID required")
        if (
            not isinstance(window, str)
            or not ID.fullmatch(window)
            or not isinstance(binding, str)
            or not DIGEST.fullmatch(binding)
        ):
            raise ValueError("invalid window or binding")
        self.root = Path(root).absolute()
        self.gpu = gpu
        self.window = window
        self.binding = binding
        self._head = None
        self._writer = os.getpid()
        self._failed = False

    def record(self, stage, *, evidence=None):
        if self._failed or self._writer != os.getpid():
            raise WindowBlocked("writer cannot resume")
        self._failed = True
        first = self._head is None
        if first != (stage == "unload_intent"):
            raise WindowBlocked("window cannot be resumed or restarted")
        with _locked(self.root, self.gpu, create=first) as (
            guard,
            fd,
            last,
            previous,
            seen,
        ):
            if fd is None or (not first and previous != self._head):
                raise WindowBlocked("missing or changed window log")
            row = dict(
                version=1,
                gpu=self.gpu.lower(),
                window=self.window,
                binding=self.binding,
                previous=previous,
                stage=stage,
                evidence=evidence,
            )
            _validate(row, self.gpu.lower(), last, previous, seen)
            data = _encode(row)
            # Leave space for all remaining observations before taking a GPU.
            end = os.lseek(fd, 0, os.SEEK_END)
            if end + (8192 if first else len(data)) > MAX_BYTES:
                raise WindowBlocked("window log full; manual review required")
            if os.write(fd, data) != len(data):
                raise WindowBlocked("partial window write")
            os.fsync(fd)
            os.fsync(guard.fd)
            guard.check()
            self._head = _digest(data)
        self._failed = False


def binding_digest(*, model, service, request, script, execution):
    """Bind the loaded model, non-secret origin, request, runtime and execution privately."""
    if not all(
        isinstance(x, str) and x for x in (model, service, request, script, execution)
    ):
        raise ValueError("missing manual window binding")
    if not DIGEST.fullmatch(request) or not DIGEST.fullmatch(script):
        raise ValueError("invalid input or runtime pin")
    return _digest(_encode(["loaded", model, service, request, script, execution]))

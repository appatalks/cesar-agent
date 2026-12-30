"""Experimental native Strata HTTP window gate; explicit installation required.

One trusted account, private directory, pinned adapter/runtime. This blocks this
HTTP service, not arbitrary GPU programs. No automatic recovery of uncertainty.
"""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import threading
import time

from fleet_artifact import create_private
from fleet_state import PrivateDirectory
from fleet_window_log import ManualWindow, WindowBlocked, _locked

READ_ONLY = frozenset(
    ("/health", "/v1/models", "/models", "/metrics", "/v1/telemetry", "/v1/status")
)
OPERATIONS = {
    "unload": ("unload_intent", "/unload?wait=10"),
    "load": ("restore_intent", "/load"),
}


def _encode(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":")).encode()


def _digest(body):
    return hashlib.sha256(body).hexdigest()


def _lease(directory):
    name = "native-active.lock"
    fd = directory.open_file(name, create=True)
    os.fsync(fd)
    os.fsync(directory.fd)
    return fd


class Gate:
    def __init__(self, directory, gpu):
        self.directory = Path(directory)
        self.gpu = gpu
        self.instance = secrets.token_hex(16)
        self.local = threading.local()
        self._startup = None
        self._startup_thread = None

    def startup(self):
        # Must run before the vendor constructs any engine/vision worker.
        with _locked(self.directory, self.gpu, create=False) as (guard, _, last, _, _):
            if not last or last["stage"] != "restored":
                raise WindowBlocked("server startup blocked by outstanding window")
            self._startup = _lease(guard)
            self._startup_thread = threading.get_ident()
            try:
                fcntl.flock(self._startup, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BaseException:
                os.close(self._startup)
                self._startup = None
                raise

    def ready(self):
        if self._startup is not None:
            os.close(self._startup)
            self._startup = None

    def status(self):
        with _locked(self.directory, self.gpu, create=False) as (_, _, last, head, _):
            return dict(
                version=1,
                instance=self.instance,
                stage=last["stage"] if last else "unknown",
                head=head,
                scope="this-http-service",
                automatic_recovery=False,
            )

    def _enter(self, method, path, token):
        with _locked(self.directory, self.gpu, create=False) as (
            guard,
            _,
            last,
            head,
            _,
        ):
            if not last:
                raise WindowBlocked("no verified baseline")
            if last["stage"] == "restored":
                if token:
                    raise WindowBlocked("unexpected capability")
                fd = _lease(guard)
                try:
                    fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BaseException:
                    os.close(fd)
                    raise
                return fd, False
            if method != "POST" or not isinstance(token, str) or len(token) != 64:
                raise WindowBlocked("media window in progress")
            action = next(
                (
                    key
                    for key, (stage, target) in OPERATIONS.items()
                    if stage == last["stage"] and target == path
                ),
                None,
            )
            if not action:
                raise WindowBlocked("operation not permitted")
            name = "native-" + head + "-" + action
            with os.fdopen(guard.open_file(name), "rb") as permit:
                raw = permit.read(4097)
                expected = _encode(
                    dict(
                        head=head,
                        instance=self.instance,
                        token_sha256=_digest(token.encode()),
                        action=action,
                    )
                )
                if raw != expected:
                    raise WindowBlocked("capability mismatch")
                try:
                    fcntl.flock(permit.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    create_private(guard, name + ".consumed", head.encode())
                    return None, True
                raise WindowBlocked("window writer absent")

    @contextmanager
    def request(self, handler, method):
        if method == "GET" and handler.path == "/cesar/fleet/status":
            if handler._authorized():
                try:
                    handler._json(200, self.status())
                except (OSError, ValueError, RuntimeError):
                    handler._json(503, {"error": "native window unavailable"})
            yield False
            return
        if method == "GET" and handler.path in READ_ONLY:
            yield True
            return
        if method == "POST" and not handler._authorized():
            yield False
            return
        fd = None
        try:
            values = handler.headers.get_all("X-Cesar-Window", [])
            if len(values) > 1:
                raise WindowBlocked("ambiguous capability")
            fd, control = self._enter(
                method, handler.path, values[0] if values else None
            )
        except (OSError, ValueError, RuntimeError):
            handler._json(
                503,
                {
                    "error": {
                        "code": "cesar_window_blocked",
                        "message": "GPU window blocked; do not replay uncertain work",
                    }
                },
                headers={"x-should-retry": "false"},
            )
            yield False
            return
        self.local.control = control
        self.local.admitted = fd is not None
        try:
            yield True
        finally:
            self.local.control = False
            self.local.admitted = False
            if fd is not None:
                os.close(fd)

    def ensure_load_allowed(self):
        # Unloads/loads from this gate's control HTTP call remain subject to the
        # vendor's own authentication, FIFO and model checks.
        if getattr(self.local, "control", False) or getattr(
            self.local, "admitted", False
        ):
            return
        if self._startup is not None and self._startup_thread == threading.get_ident():
            return
        # No check-then-load gap: a caller must already own a request or
        # same-thread startup lease for the entire underlying load operation.
        raise WindowBlocked("unleased automatic model reload blocked")


class NativeWindow:
    """Live writer lease, durable window intent and one-use HTTP capabilities."""

    def __init__(self, directory, gpu, window_id, binding, instance):
        self.window = ManualWindow(directory, gpu, window_id, binding)
        if not isinstance(instance, str) or len(instance) != 32:
            raise ValueError("exact gate instance required")
        self.instance = instance
        self.fd = None
        self.pid = os.getpid()
        self._permits = set()
        self._mutex = threading.RLock()
        self._begun = False

    def begin(self, timeout=30):
        if type(timeout) not in (int, float) or not 0 < timeout <= 300:
            raise ValueError("bounded drain deadline required")
        with self._mutex:
            if self._begun or self.pid != os.getpid():
                raise WindowBlocked("writer changed or already attempted")
            self._begun = True
            # Intent first: future requests are rejected, existing leases drain.
            self.window.record("unload_intent")
            with PrivateDirectory(self.window.root) as directory:
                fd = _lease(directory)
            deadline = time.monotonic() + timeout
            try:
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            raise WindowBlocked("drain deadline; retain fence")
                        time.sleep(0.05)
            except BaseException:
                os.close(fd)
                raise
            # Publish ownership only after acquiring EX, while still serialized
            # against permit(), record() and close(). Allocated != acquired.
            self.fd = fd

    def record(self, stage, **kwargs):
        with self._mutex:
            if self.fd is None or self.pid != os.getpid():
                raise WindowBlocked("writer absent")
            self.window.record(stage, **kwargs)

    def _issue(self, action):
        if self.fd is None or self.pid != os.getpid() or action not in OPERATIONS:
            raise WindowBlocked("writer absent")
        w = self.window
        with _locked(w.root, w.gpu, create=False) as (guard, _, last, head, _):
            if (
                not last
                or last["stage"] != OPERATIONS[action][0]
                or head != w._head
                or w._failed
            ):
                raise WindowBlocked("changed window")
            token = secrets.token_hex(32)
            name = "native-" + head + "-" + action
            create_private(
                guard,
                name,
                _encode(
                    dict(
                        head=head,
                        instance=self.instance,
                        token_sha256=_digest(token.encode()),
                        action=action,
                    )
                ),
            )
            fd = guard.open_file(name)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BaseException:
                os.close(fd)
                raise
        self._permits.add(fd)
        return token, fd

    @contextmanager
    def permit(self, action):
        with self._mutex:
            token, fd = self._issue(action)
        try:
            yield token
        finally:
            with self._mutex:
                if fd in self._permits:
                    self._permits.remove(fd)
                    os.close(fd)

    def close(self):
        with self._mutex:
            # Revoke unused capabilities before releasing the exclusive lease.
            # Already accepted HTTP calls may remain in flight; the durable
            # incomplete phase still forbids another window or replay.
            for fd in tuple(self._permits):
                self._permits.remove(fd)
                os.close(fd)
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None

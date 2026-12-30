"""Experimental local owner protocol; synthetic tests only, not deployable.

SO_PEERCRED identifies the Unix peer; policy binds uid to logical principals.
The journal and legacy-compatible tickets are tested together in disposable
state. Callers must explicitly inject synthetic telemetry. Only a mock engine
adapter is connected; CLI service startup is deliberately disabled pending
host-wide identity, durable filesystem and trusted engine receipt qualification.
"""

import argparse
import errno
from contextlib import ExitStack, closing, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import socket
import socketserver
import sqlite3
import stat
import struct
import sys
import tempfile
import threading
import time
import uuid

import fleet
import fleet_node as node
from fleet_state import PrivateDirectory, StateChanged


HOST_NAME = socket.gethostname()
DEFAULT_JOURNAL = "owner.sqlite"
DEFAULT_SOCKET = "owner.sock"
DEFAULT_POLICY = Path.home() / ".config/cesar-fleet/policy.json"

TERMINAL = ("completed", "failed", "cancelled")
ACTIVE = ("admitted", "running", "uncertain")
IDENTIFIER = re.compile(r"[A-Za-z0-9][\w.:-]{0,127}", re.ASCII)
DIGEST = re.compile("[0-9a-f]{64}")
TICKET = re.compile("[0-9a-f]{32}")


class OwnerError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def public_result(value):
    """Never serialize persisted request content into status/list/ack replies."""
    if isinstance(value, dict):
        return {
            key: public_result(item)
            for key, item in value.items()
            if key != "request_body"
        }
    if isinstance(value, list):
        return [public_result(item) for item in value]
    return value


def protocol_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate request key")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("nonfinite request number")


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise OwnerError("invalid", "expected an opaque identifier")
    return value


def digest(value):
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise OwnerError("invalid", "expected a SHA-256 hex digest")
    return value


def gpu_uuid(value):
    if not isinstance(value, str) or not node.UUID.fullmatch(value):
        raise OwnerError("invalid", "invalid GPU UUID")
    return "GPU-" + value[4:].lower()


SCHEMA = """
CREATE TABLE identity(host TEXT NOT NULL, version INTEGER NOT NULL,
                      journal_id TEXT NOT NULL, fence_root TEXT NOT NULL);
CREATE TABLE jobs(
    job_id TEXT PRIMARY KEY,
    principal TEXT NOT NULL, project TEXT NOT NULL,
    capability TEXT NOT NULL, gpu TEXT NOT NULL,
    digest TEXT NOT NULL, minimum INTEGER NOT NULL, priority INTEGER NOT NULL,
    request_body BLOB, request_model TEXT, endpoint_id TEXT,
    engine_owned INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'queued',
    generation TEXT, engine TEXT, receipt TEXT, execution TEXT, adapter_id TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    legacy INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX one_active ON jobs(gpu)
    WHERE state IN ('admitted','running','uncertain');
CREATE TABLE events(
    seq INTEGER PRIMARY KEY, job_id TEXT NOT NULL,
    at_ns INTEGER NOT NULL, state TEXT NOT NULL,
    generation TEXT, engine TEXT, receipt TEXT, execution TEXT, adapter_id TEXT,
    action TEXT NOT NULL DEFAULT 'state'
);
"""

COLUMNS = {
    "generation",
    "engine",
    "receipt",
    "execution",
    "adapter_id",
    "engine_owned",
    "cancel_requested",
    "legacy",
    "state",
}


def sync_directory(path):
    """Publish namespace changes durably before acknowledging their effects."""
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def publish(path, text):
    """Create a complete private file without replacing an existing fence."""
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w") as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())
        os.link(stream.name, path)
        sync_directory(path.parent)


def connect(uri):
    return sqlite3.connect(uri, uri=True, isolation_level=None)


def fetch(db, job_id):
    row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
    if row is None:
        raise OwnerError("unknown", "unknown job")
    return dict(row)


class Journal:
    """Durable job state. Every mutation commits together with its event."""

    def __init__(self, path, host, *, fence_root, create=False):
        self.path = Path(path).absolute()
        self.fence_root = str(fence_root)
        self.host = identifier(host)
        self.journal_id = None
        self.file_identity = None
        with self.transaction(create=create):
            pass

    def check_file(self):
        info = self.path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
        ):
            raise OwnerError("conflict", "journal must be a private regular file")
        identity = (info.st_dev, info.st_ino)
        if self.file_identity is None:
            self.file_identity = identity
        elif self.file_identity != identity:
            raise OwnerError("conflict", "journal file identity changed")

    @contextmanager
    def transaction(self, create=False, read=False):
        # Do not resolve a final symlink or implicitly create missing state.
        with PrivateDirectory(self.path.parent):
            if create:
                descriptor = os.open(
                    self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600
                )
                os.close(descriptor)
                sync_directory(self.path.parent)
            self.check_file()
        uri = self.path.as_uri() + "?mode=rw"
        with closing(connect(uri)) as db:
            self.check_file()
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN" if read else "BEGIN IMMEDIATE")
            if create:
                if db.execute("SELECT 1 FROM sqlite_master").fetchone():
                    raise OwnerError("conflict", "refusing to reuse a journal")
                for statement in SCHEMA.strip().rstrip(";").split(";"):
                    db.execute(statement)
                db.execute(
                    "INSERT INTO identity VALUES (?,8,?,?)",
                    (self.host, uuid.uuid4().hex, self.fence_root),
                )
            identity = db.execute(
                "SELECT host,version,journal_id,fence_root FROM identity"
            ).fetchone()
            if (
                not identity
                or identity["host"] != self.host
                or identity["version"] != 8
                or identity["fence_root"] != self.fence_root
            ):
                raise OwnerError(
                    "conflict", "wrong host, fence root or journal version"
                )
            if self.journal_id is None:
                self.journal_id = identity["journal_id"]
            elif self.journal_id != identity["journal_id"]:
                raise OwnerError("conflict", "journal replaced")
            yield db
            self.check_file()
            db.commit()
            self.check_file()

    def record(self, db, job_id, action="state"):
        db.execute(
            """INSERT INTO events(job_id,at_ns,state,generation,engine,receipt,execution,adapter_id,action)
               SELECT job_id,?,state,generation,engine,receipt,execution,adapter_id,?
               FROM jobs WHERE job_id=?""",
            (time.time_ns(), action, job_id),
        )
        return fetch(db, job_id)

    def audit_recovery(self, job_id, action):
        if action not in ("recovery-requested", "recovery-completed"):
            raise OwnerError("invalid", "unknown recovery action")
        with self.transaction() as db:
            return self.record(db, identifier(job_id), action)

    def get(self, job_id):
        with self.transaction(read=True) as db:
            return fetch(db, identifier(job_id))

    def history(self, job_id):
        with self.transaction(read=True) as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM events WHERE job_id=? ORDER BY seq",
                    (identifier(job_id),),
                )
            ]

    def jobs(self):
        with self.transaction(read=True) as db:
            return [dict(row) for row in db.execute("SELECT * FROM jobs")]

    def insert(self, values, state="queued"):
        values = {"request_body": None, "request_model": None, **values}
        with self.transaction() as db:
            db.execute(
                """INSERT INTO jobs(job_id,principal,project,capability,gpu,
                                    digest,minimum,priority,state,legacy,request_body,request_model)
                   VALUES (:job_id,:principal,:project,:capability,:gpu,
                           :digest,:minimum,:priority,:state,:legacy,:request_body,:request_model)""",
                dict(values, state=state),
            )
            return self.record(db, values["job_id"])

    def submit(self, values):
        """Check-and-insert in one transaction: a retry is a read, not a rerun."""
        values = {
            "request_body": None,
            "request_model": None,
            "endpoint_id": None,
            **values,
        }
        with self.transaction() as db:
            existing = db.execute(
                "SELECT * FROM jobs WHERE job_id=?", (values["job_id"],)
            ).fetchone()
            if existing:
                job = dict(existing)
                if any(job[key] != value for key, value in values.items()):
                    raise OwnerError("conflict", "job ID bound to a different request")
                return job
            db.execute(
                """INSERT INTO jobs(job_id,principal,project,capability,gpu,
                                    digest,minimum,priority,state,legacy,request_body,request_model,endpoint_id)
                   VALUES (:job_id,:principal,:project,:capability,:gpu,
                           :digest,:minimum,:priority,'queued',:legacy,:request_body,:request_model,:endpoint_id)""",
                values,
            )
            return self.record(db, values["job_id"])

    def transition(self, job_id, state, *, verified=False, **fields):
        """Apply one validated state change and record it."""
        with self.transaction() as db:
            job = fetch(db, identifier(job_id))
            if state == "admitted":
                valid = job["state"] == "queued"
            elif state == "running":
                valid = job["state"] == "admitted"
            elif state == "uncertain":
                valid = job["state"] in ("queued", "admitted", "running")
            elif state == "cancelled" and job["state"] == "queued":
                valid = True
            elif state in TERMINAL:
                valid = job["state"] == "running" or (
                    job["state"] == "uncertain" and (verified or state == "failed")
                )
            else:
                raise OwnerError("invalid", "unknown state " + str(state))
            if not valid:
                raise OwnerError("conflict", f"cannot move {job['state']} to {state}")
            assigns = {key: value for key, value in fields.items() if key in COLUMNS}
            sets = ",".join(f"{key}=?" for key in assigns)
            suffix = f",{sets}" if sets else ""
            db.execute(
                f"UPDATE jobs SET state=?{suffix} WHERE job_id=?",
                (state, *assigns.values(), job_id),
            )
            return self.record(db, job_id)

    def cancel_request(self, job_id):
        with self.transaction() as db:
            job = fetch(db, identifier(job_id))
            if job["cancel_requested"] or job["state"] in TERMINAL:
                return job
            db.execute("UPDATE jobs SET cancel_requested=1 WHERE job_id=?", (job_id,))
            return self.record(db, job_id)

    def active(self, gpu):
        with self.transaction(read=True) as db:
            row = db.execute(
                "SELECT job_id FROM jobs WHERE gpu=? AND state IN "
                "('admitted','running','uncertain')",
                (gpu,),
            ).fetchone()
            return row["job_id"] if row else None


class Policy:
    """Host-owned map from uid to acting principals, and route grants."""

    def __init__(self, path):
        path = Path(path)
        try:
            stat = path.lstat()
            if path.is_symlink() or stat.st_uid != os.getuid() or stat.st_mode & 0o022:
                raise OwnerError(
                    "unauthorized",
                    "policy must be privately owned and not writable by others",
                )
            record = json.loads(path.read_text())
        except (OSError, ValueError) as exc:
            raise OwnerError("unauthorized", "no readable policy") from exc
        if not isinstance(record, dict) or record.get("version") != 1:
            raise OwnerError("unauthorized", "policy must declare version 1")
        principals = record.get("principals")
        if not isinstance(principals, dict) or not principals:
            raise OwnerError("unauthorized", "policy needs a principals map")
        self.principals = {}
        for uid, names in principals.items():
            if (
                not isinstance(names, list)
                or not names
                or not all(
                    isinstance(name, str) and IDENTIFIER.fullmatch(name)
                    for name in names
                )
            ):
                raise OwnerError("unauthorized", "invalid principal list")
            self.principals[str(uid)] = names
        self.operators = record.get("operators", [])
        if not isinstance(self.operators, list) or not all(
            isinstance(name, str) and IDENTIFIER.fullmatch(name)
            for name in self.operators
        ):
            raise OwnerError("unauthorized", "invalid operator list")
        self.grants = []
        if not isinstance(record.get("grants", []), list):
            raise OwnerError("unauthorized", "invalid grants")
        for grant in record.get("grants", []):
            if not isinstance(grant, dict) or set(grant) - {
                "principal",
                "project",
                "capability",
                "gpu",
            }:
                raise OwnerError("unauthorized", "invalid grant")
            try:
                self.grants.append(
                    (
                        identifier(grant["principal"]),
                        identifier(grant["project"]),
                        identifier(grant["capability"]),
                        gpu_uuid(grant["gpu"]) if "gpu" in grant else None,
                    )
                )
            except (KeyError, OwnerError) as exc:
                raise OwnerError("unauthorized", "invalid grant") from exc

    def principal_for(self, uid, claimed):
        allowed = self.principals.get(str(uid), [])
        if not allowed:
            raise OwnerError("unauthorized", "uid is not trusted by host policy")
        if claimed is not None:
            if claimed not in allowed:
                raise OwnerError("unauthorized", "principal not allowed for this uid")
            return claimed
        try:
            name = pwd.getpwuid(uid).pw_name
        except KeyError:
            name = None
        if name in allowed:
            return name
        if len(allowed) == 1:
            return allowed[0]
        raise OwnerError("unauthorized", "select a principal with 'as'")

    def authorized(self, principal, project, capability, gpu):
        return any(
            name == principal
            and route == project
            and kind == capability
            and (scope is None or scope == gpu)
            for name, route, kind, scope in self.grants
        )


class EndpointAdapters:
    """Host configuration: one unambiguous adapter per GPU and capability."""

    def __init__(self, adapters):
        from fleet_endpoint import Endpoint

        self._routes = {}
        for adapter in adapters:
            pin = getattr(adapter, "endpoint", None)
            if (
                not isinstance(pin, Endpoint)
                or pin.model != adapter.request_model
                or pin.capability != adapter.request_capability
            ):
                raise ValueError("host adapter requires a dedicated endpoint")
            key = (gpu_uuid(pin.gpu), pin.capability)
            if key in self._routes:
                raise ValueError("ambiguous GPU capability binding")
            self._routes[key] = adapter
        if not self._routes:
            raise ValueError("expected at least one endpoint adapter")

    def select(self, job):
        try:
            return self._routes[job["gpu"], job["capability"]]
        except KeyError:
            raise OwnerError(
                "unavailable", "no dedicated adapter for this GPU and capability"
            ) from None


class Owner:
    """Admission authority for one host. One process, one journal, one fence."""

    def __init__(
        self,
        journal_path,
        policy_path=None,
        host=None,
        *,
        sample,
        create=False,
        adapter=None,
        authority_root=None,
    ):
        # The service operator, never a socket request, selects a pre-existing
        # private root and stable host ID. No HOME fallback in explicit mode.
        self.authority_root = None
        if authority_root is not None:
            root = Path(authority_root)
            if (
                not root.is_absolute()
                or ".." in root.parts
                or Path(journal_path) != root / DEFAULT_JOURNAL
                or not isinstance(host, str)
                or not re.fullmatch("[0-9a-f]{32}", host)
            ):
                raise OwnerError(
                    "invalid", "expected fixed authority root, journal and host ID"
                )
            with PrivateDirectory(root):
                self.authority_root = root
        if not callable(sample):
            raise OwnerError(
                "invalid", "explicit synthetic telemetry callback required"
            )
        self.policy = Policy(policy_path or DEFAULT_POLICY)
        self.journal = Journal(
            journal_path, host or HOST_NAME, fence_root=self.state_root(), create=create
        )
        self.sample = sample
        self.adapter = adapter  # host-injected object, never resolved from request data
        self._cond = threading.Condition()
        self._mutation = threading.RLock()
        self._guard = None

    # -- startup reconciliation and legacy migration -----------------------

    def state_root(self):
        return (
            self.authority_root if self.authority_root is not None else node.state_dir()
        )

    def adopt(self):
        """Reconcile in-flight jobs only while holding the service authority."""
        self._check_state()
        for job in self.journal.jobs():
            if job["state"] in ("admitted", "running"):
                self.journal.transition(job["job_id"], "uncertain")
        for name in sorted(os.listdir(self._guard.fd)):
            if not node.UUID.fullmatch(name):
                continue
            with os.fdopen(self._guard.open_file(name), "r") as stream:
                ticket = stream.read(256).strip()
            if not TICKET.fullmatch(ticket) or name != gpu_uuid(name):
                raise OwnerError("conflict", "invalid or noncanonical GPU fence")
            matching = [job for job in self.journal.jobs() if job["engine"] == ticket]
            if matching:
                # Includes terminal jobs with a stranded ticket: do not infer
                # cleanup after an interrupted release, and never auto-reclaim.
                continue
            job_id = "legacy:" + ticket
            self.journal.insert(
                dict(
                    job_id=job_id,
                    principal="host",
                    project="host",
                    capability="legacy",
                    gpu=name,
                    digest=hashlib.sha256(ticket.encode()).hexdigest(),
                    minimum=0,
                    priority=0,
                    legacy=1,
                )
            )
            # Bind the fence to the migrated job so a re-adoption cannot
            # duplicate it and reconciliation can release exactly this ticket.
            self.journal.transition(job_id, "uncertain", engine=ticket)

    # -- fence primitives ---------------------------------------------------

    def issue(self, gpu, minimum):
        self._check_state()
        # Service holds the directory exclusively; handle() serializes mutations.
        # The sample may describe a different account's tickets. Always check
        # this authority's actual fence as well, without replacing any entry.
        gpu = gpu_uuid(gpu)
        device = self.sample(gpu)
        if not node.valid_device(gpu, device):
            raise OwnerError("unavailable", "invalid GPU telemetry")
        reason = fleet.blocker(device, minimum)
        if reason:
            raise OwnerError("unavailable", reason)
        self._check_state()
        ticket = uuid.uuid4().hex
        try:
            publish(self._guard.path / gpu, ticket)
        except FileExistsError:
            raise OwnerError("unavailable", "GPU fence present") from None
        self._check_state()
        return ticket

    def _check_state(self):
        if self._guard is None:
            raise OwnerError("unavailable", "owner is not serving")
        self._guard.check()
        if (
            self._guard.path != self.state_root()
            or str(self._guard.path) != self.journal.fence_root
        ):
            raise OwnerError("conflict", "state directory selection changed")

    def release(self, gpu, engine, *, missing_ok=False):
        self._check_state()
        gpu = gpu_uuid(gpu)
        try:
            descriptor = self._guard.open_file(gpu)
        except FileNotFoundError:
            if missing_ok:
                return False
            raise OwnerError("conflict", "fence missing") from None
        with os.fdopen(descriptor, "r") as stream:
            current = stream.read(256).strip()
        if current != engine:
            raise OwnerError("conflict", "fence mismatch; reconcile before retry")
        self._check_state()
        os.unlink(gpu, dir_fd=self._guard.fd)
        sync_directory(self._guard.path)
        return True

    # -- operations ---------------------------------------------------------

    def handle(self, request, uid):
        self._check_state()
        if not isinstance(request, dict):
            raise OwnerError("invalid", "expected an object")
        principal = self.policy.principal_for(uid, request.get("as"))
        op = request.get("op")
        if not isinstance(op, str):
            raise OwnerError("invalid", "expected an operation name")
        if (
            op in ("acknowledge", "settle", "reconcile")
            and principal not in self.policy.operators
        ):
            raise OwnerError("unauthorized", "trusted operator required")
        if self.adapter is not None and op in (
            "start",
            "acknowledge",
            "settle",
            "reconcile",
        ):
            raise OwnerError(
                "unauthorized", "use host adapter execution and evidence collection"
            )
        if op == "wait":
            return public_result(self.wait(request, principal))
        with self._mutation:
            return public_result(self._dispatch(request, principal))

    def _dispatch(self, request, principal):
        op = request["op"]
        actions = {
            "execute": self.execute,
            "collect": self.collect,
            "recover": self.recover,
            "submit": self.submit,
            "status": self.status,
            "start": self.start,
            "acknowledge": self.acknowledge,
            "settle": self.settle,
            "cancel": self.cancel,
            "lost": self.lost,
            "reconcile": self.reconcile,
            "wait": self.wait,
        }
        if op == "list":
            return {
                "ok": True,
                "jobs": [
                    job for job in self.journal.jobs() if job["principal"] == principal
                ],
            }
        action = actions.get(op)
        if action is None:
            raise OwnerError("invalid", "unknown operation " + str(op))
        return action(request, principal)

    def _adapter_for(self, job):
        if isinstance(self.adapter, EndpointAdapters):
            return self.adapter.select(job)
        return self.adapter

    def _owned(self, job, principal):
        if job["principal"] != principal:
            raise OwnerError("unauthorized", "not the job owner")

    def submit(self, request, principal):
        if "endpoint" in request or "endpoint_id" in request:
            raise OwnerError(
                "invalid", "endpoint selection belongs to the host adapter"
            )
        job_id = identifier(request.get("job_id"))
        values = dict(
            job_id=job_id,
            principal=principal,
            project=identifier(request.get("project")),
            capability=identifier(request.get("capability")),
            gpu=gpu_uuid(request.get("gpu")),
            digest=digest(request.get("digest")),
            minimum=request.get("minimum", 0),
            priority=request.get("priority", 0),
            legacy=0,
        )
        if type(values["minimum"]) is not int or not 0 <= values["minimum"] < 2**63:
            raise OwnerError("invalid", "minimum must be a non-negative integer")
        if type(values["priority"]) is not int or not 0 <= values["priority"] <= 3:
            raise OwnerError("invalid", "priority must be 0..3")
        # Eligibility precedes admission: unknown is not yes.
        if not self.policy.authorized(
            principal, values["project"], values["capability"], values["gpu"]
        ):
            raise OwnerError("unauthorized", "route not granted by host policy")
        adapter = self._adapter_for(values)
        model = getattr(adapter, "request_model", None)
        if model is not None:
            if values["capability"] != adapter.request_capability:
                raise OwnerError("unauthorized", "request adapter capability mismatch")
            values["endpoint_id"] = self._endpoint_id(values)
            try:
                snapshot = adapter.freeze_request(request.get("request"), model=model)
                if snapshot.digest != values["digest"]:
                    raise ValueError
            except (TypeError, ValueError, RecursionError):
                raise OwnerError(
                    "invalid", "request body, model or digest invalid"
                ) from None
            values.update(request_body=snapshot.body, request_model=snapshot.model)
        elif "request" in request:
            raise OwnerError("invalid", "no request-bound adapter configured")
        return {"ok": True, **self.journal.submit(values)}

    def status(self, request, principal):
        job = self.journal.get(request.get("job_id"))
        if job["legacy"]:
            if principal not in self.policy.operators:
                raise OwnerError("unauthorized", "trusted operator required")
        else:
            self._owned(job, principal)
        return {"ok": True, **job}

    def start(self, request, principal):
        job = self.journal.get(request.get("job_id"))
        if job["legacy"]:
            raise OwnerError("conflict", "legacy fences are reconciled, not started")
        self._owned(job, principal)
        if job["state"] in ("admitted", "running"):
            return {"ok": True, "dispatch": False, **job}  # never start again
        if job["state"] != "queued":
            raise OwnerError("conflict", "job cannot start from " + job["state"])
        if self.journal.active(job["gpu"]):
            raise OwnerError("unavailable", "GPU already has an active job")
        # Policy is evaluated again at dispatch, not only at submission.
        if not self.policy.authorized(
            principal, job["project"], job["capability"], job["gpu"]
        ):
            raise OwnerError("unauthorized", "route revoked before dispatch")
        self._verify_request(job)
        adapter_id = getattr(self._adapter_for(job), "store_id", None)
        if adapter_id is not None:
            identifier(adapter_id)
        ticket = self.issue(job["gpu"], job["minimum"])
        generation = uuid.uuid4().hex
        self.journal.transition(
            job["job_id"],
            "admitted",
            generation=generation,
            engine=ticket,
            adapter_id=adapter_id,
            engine_owned=int(self.adapter is not None),
        )
        with self._cond:
            self._cond.notify_all()
        return {"ok": True, "dispatch": True, **self.journal.get(job["job_id"])}

    def _binding(self, job):
        from fleet_engine import Binding

        return Binding(
            self.journal.journal_id,
            job["job_id"],
            job["generation"],
            job["gpu"],
            job["digest"],
            job["engine"],
        )

    def _endpoint_id(self, job):
        # The host adapter selects the endpoint, not the socket client.
        adapter = self._adapter_for(job)
        endpoint = getattr(adapter, "endpoint", None)
        if endpoint is None:
            return None
        from fleet_endpoint import resolve

        try:
            current = resolve(
                endpoint.name,
                model=adapter.request_model,
                capability=job["capability"],
            )
        except ValueError:
            raise OwnerError(
                "conflict", "dedicated endpoint unavailable or changed"
            ) from None
        if current != endpoint or gpu_uuid(current.gpu) != job["gpu"]:
            raise OwnerError(
                "conflict", "dedicated endpoint does not match admitted GPU"
            )
        return current.identity

    def _verify_request(self, job):
        adapter = self._adapter_for(job)
        model = getattr(adapter, "request_model", None)
        if job["request_body"] is None:
            if (
                model is not None
                or job["endpoint_id"] is not None
                or job["request_model"] is not None
            ):
                raise OwnerError("conflict", "job has no bound request")
            return None
        if model != job["request_model"]:
            raise OwnerError("conflict", "request model pin changed")
        if job["capability"] != adapter.request_capability:
            raise OwnerError("conflict", "request adapter capability changed")
        if self._endpoint_id(job) != job["endpoint_id"]:
            raise OwnerError("conflict", "dedicated endpoint binding changed")
        try:
            return adapter.verify_request(
                job["request_body"], digest=job["digest"], model=model
            )
        except (TypeError, ValueError, RecursionError):
            raise OwnerError("conflict", "bound request verification failed") from None

    def _observe(self, job):
        # A replacement engine store must never resolve old uncertain work,
        # especially when its launch reply was lost before execution ID binding.
        if not job["engine_owned"]:
            raise OwnerError("conflict", "admission has no host engine binding")
        if self._endpoint_id(job) != job["endpoint_id"]:
            raise OwnerError("conflict", "dedicated endpoint binding changed")
        adapter = self._adapter_for(job)
        if getattr(adapter, "store_id", None) != job["adapter_id"]:
            raise OwnerError("conflict", "engine store identity changed")
        try:
            return adapter.lookup(self._binding(job))
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            raise OwnerError(
                "unavailable", "engine evidence unavailable; reservation retained"
            ) from None

    def execute(self, request, principal):
        if any(
            key in request
            for key in (
                "request",
                "request_body",
                "digest",
                "model",
                "endpoint",
                "endpoint_id",
                "gpu",
            )
        ):
            raise OwnerError("invalid", "execution cannot override submitted work")
        if self.adapter is None:
            raise OwnerError("unavailable", "no host adapter registered")
        admitted = self.start(request, principal)
        if not admitted.pop("dispatch"):
            return {"launched": False, **admitted}
        try:
            # Admission intent commits before this side effect. A lost reply
            # can only trigger lookup, never a second launch.
            snapshot = self._verify_request(admitted)
            binding = self._binding(admitted)
            adapter = self._adapter_for(admitted)
            execution = identifier(
                adapter.launch(binding, snapshot.body)
                if snapshot is not None
                else adapter.launch(binding)
            )
            job = self.journal.transition(
                admitted["job_id"], "running", execution=execution
            )
        except Exception:
            self.journal.transition(admitted["job_id"], "uncertain")
            raise OwnerError(
                "unavailable", "engine launch uncertain; collect evidence, do not retry"
            ) from None
        # Informational acknowledgement, not permission for a client to run
        # anything itself: only the host adapter performed the launch.
        return {"ok": True, "launched": True, **job}

    def collect(self, request, principal):
        if self.adapter is None:
            raise OwnerError("unavailable", "no host adapter registered")
        job = self.journal.get(request.get("job_id"))
        self._owned(job, principal)
        if job["state"] in TERMINAL:
            return {"ok": True, **job}  # no automatic stranded-fence cleanup
        if (
            job["legacy"]
            or job["state"] not in ("running", "uncertain")
            or not job["generation"]
            or not isinstance(job["engine"], str)
            or not TICKET.fullmatch(job["engine"])
        ):
            raise OwnerError("conflict", "no bound engine execution to collect")
        binding = self._binding(job)
        observed = self._observe(job)
        if observed is None:
            return {"ok": True, "evidence": "unknown", **job}
        if observed.binding != binding or (
            job["execution"] is not None and observed.execution_id != job["execution"]
        ):
            raise OwnerError("conflict", "engine observation identity mismatch")
        execution = identifier(observed.execution_id)
        if observed.outcome is None:
            return {"ok": True, "evidence": "active", **job}
        if observed.outcome not in TERMINAL:
            raise OwnerError("conflict", "invalid engine outcome")
        receipt = identifier(observed.receipt)
        settled = self.journal.transition(
            job["job_id"],
            observed.outcome,
            verified=True,
            receipt=receipt,
            execution=execution,
        )
        self.release(job["gpu"], job["engine"])
        with self._cond:
            self._cond.notify_all()
        return {"ok": True, "evidence": "terminal", **settled}

    def recover(self, request, principal):
        """Explicit cleanup only from matching, still-available engine evidence."""
        if self.adapter is None:
            raise OwnerError("unavailable", "host engine evidence required")
        job = self.journal.get(request.get("job_id"))
        self._owned(job, principal)
        if (
            job["legacy"]
            or job["state"] not in TERMINAL
            or not job["engine"]
            or not job["execution"]
        ):
            raise OwnerError("conflict", "only bound terminal work can be recovered")
        observed = self._observe(job)
        if observed is None or (
            observed.binding != self._binding(job)
            or observed.execution_id != job["execution"]
            or observed.outcome != job["state"]
            or not observed.receipt
            or observed.receipt != job["receipt"]
        ):
            raise OwnerError(
                "conflict", "matching terminal engine evidence unavailable"
            )
        # Journal intent before touching the namespace. A lost reply may repeat
        # cleanup checks but never execution or overwrite a newer reservation.
        self.journal.audit_recovery(job["job_id"], "recovery-requested")
        removed = self.release(job["gpu"], job["engine"], missing_ok=True)
        self.journal.audit_recovery(job["job_id"], "recovery-completed")
        return {"ok": True, "recovered": removed, **job}

    def acknowledge(self, request, principal):
        job = self._gate(request, principal, "admitted")
        job = self.journal.transition(job["job_id"], "running")
        with self._cond:
            self._cond.notify_all()
        return {"ok": True, **job}

    def settle(self, request, principal):
        job = self._gate(request, principal, "running")
        outcome = request.get("outcome")
        if outcome not in TERMINAL:
            raise OwnerError("invalid", "expected a terminal outcome")
        receipt = identifier(request.get("receipt"))
        settled = self.journal.transition(job["job_id"], outcome, receipt=receipt)
        # Persist settlement first. A crash before unlink strands a conservative
        # fence; it must never expose the device while the journal is active.
        if job["engine"]:
            self.release(job["gpu"], job["engine"])
        with self._cond:
            self._cond.notify_all()
        return {"ok": True, **settled}

    def cancel(self, request, principal):
        job = self.journal.get(request.get("job_id"))
        self._owned(job, principal)
        if job["state"] == "queued":
            cancelled = self.journal.transition(
                job["job_id"], "cancelled", cancel_requested=1
            )
            with self._cond:
                self._cond.notify_all()
            return {"ok": True, **cancelled}
        if job["state"] in TERMINAL:
            return {"ok": True, **job}
        # Intent must commit before even an idempotent engine stop request.
        job = self.journal.cancel_request(job["job_id"])
        stop_method = getattr(self._adapter_for(job), "request_stop", None)
        if not callable(stop_method):
            return {"ok": True, "stop": "unsupported", **job}
        observed = self._observe(job)
        binding = self._binding(job)
        if observed is None:
            return {"ok": True, "stop": "unknown", **job}
        if observed.binding != binding or (
            job["execution"] is not None and observed.execution_id != job["execution"]
        ):
            raise OwnerError("conflict", "engine observation identity mismatch")
        identifier(observed.execution_id)
        if observed.outcome is not None:
            if observed.outcome not in TERMINAL:
                raise OwnerError("conflict", "invalid engine outcome")
            # Even terminal evidence is collected separately; cancel never
            # settles work or removes a reservation.
            return {"ok": True, "stop": "terminal-evidence", **job}
        try:
            stopped = stop_method(binding)
        except (OSError, RuntimeError, ValueError, TypeError, sqlite3.Error):
            raise OwnerError(
                "unavailable", "engine stop uncertain; reservation retained"
            ) from None
        if stopped is None:
            return {"ok": True, "stop": "unknown", **job}
        from fleet_engine import StopObservation

        if (
            not isinstance(stopped, StopObservation)
            or stopped.binding != binding
            or stopped.execution_id != observed.execution_id
            or type(stopped.acknowledged) is not bool
        ):
            raise OwnerError("conflict", "engine stop observation identity mismatch")
        stop_id = identifier(stopped.stop_id)
        return {
            "ok": True,
            "stop": "acknowledged" if stopped.acknowledged else "requested",
            "stop_id": stop_id,
            "stop_execution": stopped.execution_id,
            **job,
        }

    def lost(self, request, principal):
        # admitted or running may both become uncertain; transition validates.
        job = self._gate(request, principal, None)
        job = self.journal.transition(job["job_id"], "uncertain")
        with self._cond:
            self._cond.notify_all()
        return {"ok": True, **job}

    def reconcile(self, request, principal):
        job = self._gate(request, principal, "reconcile")
        if request.get("confirmed_idle") is not True:
            raise OwnerError("conflict", "settlement not confirmed")
        receipt = identifier(request.get("receipt"))
        device = self.sample(job["gpu"])
        if device["pids"]:
            raise OwnerError("unavailable", "GPU still occupied")
        reconciled = self.journal.transition(job["job_id"], "failed", receipt=receipt)
        if job["engine"]:
            self.release(job["gpu"], job["engine"])
        with self._cond:
            self._cond.notify_all()
        return {"ok": True, **reconciled}

    def wait(self, request, principal):
        job = self.journal.get(request.get("job_id"))
        self._owned(job, principal)
        timeout = request.get("timeout_ms", 5000)
        if type(timeout) is not int or not 0 < timeout <= 5000:
            raise OwnerError("invalid", "timeout must be 1..5000 ms")
        deadline = time.monotonic() + timeout / 1000
        with self._cond:
            while True:
                job = self.journal.get(job["job_id"])
                if job["state"] in TERMINAL:
                    return {"ok": True, **job}
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {"ok": True, "timed_out": True, **job}
                self._cond.wait(remaining)

    # -- helpers ------------------------------------------------------------

    def _gate(self, request, principal, expected):
        job = self.journal.get(request.get("job_id"))
        if job["legacy"]:
            if expected != "reconcile" or principal not in self.policy.operators:
                raise OwnerError("unauthorized", "legacy fence requires an operator")
        else:
            self._owned(job, principal)
            generation = request.get("generation")
            if not generation or generation != job["generation"]:
                raise OwnerError("conflict", "stale admission generation")
        if expected is not None and job["engine_owned"]:
            # An adapter-free restart cannot downgrade an existing execution
            # to the legacy operator-asserted settlement protocol.
            raise OwnerError("unauthorized", "host engine evidence required")
        if expected == "reconcile":
            if job["state"] != "uncertain":
                raise OwnerError("conflict", "job is not uncertain")
        elif expected is not None and job["state"] != expected:
            raise OwnerError("conflict", f"job is {job['state']}, expected {expected}")
        return job


class _Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = False
    allow_reuse_address = False

    def __init__(self, *args):
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(*args)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        pass  # a dropped client must not kill the owner


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            self.request.settimeout(7)
            uid = self.peer_uid()
            with self.request.makefile("rb") as stream:
                line = stream.readline(65536)
            if not line:
                return
            try:
                if len(line) >= 65536 or not line.endswith(b"\n"):
                    raise OwnerError(
                        "invalid", "expected a bounded newline-delimited request"
                    )
                request = json.loads(
                    line,
                    object_pairs_hook=protocol_pairs,
                    parse_constant=reject_constant,
                )
                response = self.server.owner.handle(request, uid)
            except OwnerError as exc:
                response = {"ok": False, "code": exc.code, "error": exc.message}
            except (ValueError, RecursionError, TypeError, OverflowError):
                response = {"ok": False, "code": "invalid", "error": "invalid request"}
            except (sqlite3.Error, fleet.Unavailable, StateChanged):
                response = {
                    "ok": False,
                    "code": "unavailable",
                    "error": "owner state unavailable",
                }
            self.request.sendall(json.dumps(response).encode() + b"\n")
        except (OSError, ValueError):
            pass

    def peer_uid(self):
        raw = self.request.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
        )
        return struct.unpack("3i", raw)[1]


class Client:
    """One request per connection; the owner is stateless between calls."""

    def __init__(self, socket_path, timeout=15):
        self.path = str(socket_path)
        self.timeout = timeout

    def call(self, **request):
        with closing(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)) as sock:
            sock.settimeout(self.timeout)
            sock.connect(self.path)
            sock.sendall(json.dumps(request).encode() + b"\n")
            with sock.makefile("rb") as stream:
                line = stream.readline(65536)
        if not line or len(line) >= 65536 or not line.endswith(b"\n"):
            raise OwnerError(
                "unavailable", "owner closed connection or exceeded reply limit"
            )
        response = json.loads(line)
        if not isinstance(response, dict):
            raise OwnerError("unavailable", "malformed owner response")
        return response


class Service:
    """Run a synthetic owner in this process. CLI startup remains disabled."""

    def __init__(self, owner, socket_path, *, recover_socket=None):
        self.owner = owner
        self.socket_path = Path(socket_path)
        self._server = None
        self._thread = None
        self._lock = None
        self._host_claim = None
        self._guard = None
        self._socket_guard = None
        self._socket_identity = None
        self.recover_socket = recover_socket

    def __enter__(self):
        root = self.owner.state_root()
        if str(root) != self.owner.journal.fence_root:
            raise OwnerError("conflict", "state directory selection changed")
        if self.owner.authority_root is None:
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._guard = PrivateDirectory(root)
        try:
            # Synchronize with legacy sessions before creating any owner marker.
            # The directory lock also survives replacement of the lock basename.
            fcntl.flock(self._guard.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if self.owner.authority_root is not None:
                # Linux abstract name only: no listen, data exchange or on-disk
                # socket. Reject a concurrent second root for the same pinned
                # host within this network namespace. Not a persistent fence.
                host = self.owner.journal.host.encode("ascii")
                claim = b"\0cesar-fleet-owner-" + hashlib.sha256(
                    host
                ).hexdigest().encode("ascii")
                self._host_claim = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    self._host_claim.bind(claim)
                except OSError as exc:
                    if exc.errno != errno.EADDRINUSE:
                        raise
                    raise OwnerError(
                        "conflict", "host authority already claimed"
                    ) from None
            self._lock = os.fdopen(
                self._guard.open_file("owner.lock", create=True), "a"
            )
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # One journal per fence directory, even with a different socket.
            binding = root / "owner-journal"
            expected = f"{self.owner.journal.path}\n{self.owner.journal.journal_id}\n"
            try:
                publish(binding, expected)
            except FileExistsError:
                with os.fdopen(self._guard.open_file("owner-journal"), "r") as stream:
                    actual = stream.read(8192)
                if actual != expected:
                    raise OwnerError(
                        "conflict", "fence directory bound to another journal"
                    )
                # A prior publication may have linked successfully but failed
                # its directory sync. Complete it before acknowledging startup.
                sync_directory(root)
            self._guard.check()
            self.socket_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._socket_guard = PrivateDirectory(self.socket_path.parent)
            if self.recover_socket is not None:
                self._recover_socket()
            # Never unlink a live/stale socket implicitly. Recovery is explicit.
            self._server = _Server(str(self.socket_path), _Handler)
            info = self.socket_path.lstat()
            self._socket_identity = (info.st_dev, info.st_ino)
            os.chmod(self.socket_path, 0o600)
            self._server.owner = self.owner
            self.owner._guard = self._guard
            self.owner.adopt()
            self._thread = threading.Thread(
                target=self._server.serve_forever, daemon=True
            )
            self._thread.start()
            return self
        except BaseException:
            try:
                if self._server is not None:
                    self._server.server_close()
                    if self._socket_identity is not None:
                        self._unlink_socket(self._socket_identity)
            finally:
                self._server = None
                self._close_guards()
            raise

    def _close_guards(self):
        if self.owner._guard is self._guard:
            self.owner._guard = None
        resources = self._host_claim, self._guard, self._socket_guard, self._lock
        self._host_claim = self._guard = self._socket_guard = self._lock = None
        # ExitStack invokes every close even if one of the callbacks fails.
        with ExitStack() as cleanup:
            for resource in resources:
                if resource is not None:
                    cleanup.callback(resource.close)

    def _unlink_socket(self, expected):
        self._socket_guard.check()
        try:
            info = self.socket_path.lstat()
        except FileNotFoundError:
            return
        if not stat.S_ISSOCK(info.st_mode) or (info.st_dev, info.st_ino) != expected:
            raise OwnerError("conflict", "socket identity changed")
        os.unlink(self.socket_path.name, dir_fd=self._socket_guard.fd)
        sync_directory(self.socket_path.parent)

    def _recover_socket(self):
        self._guard.check()
        self._socket_guard.check()
        info = self.socket_path.lstat()
        if (
            not stat.S_ISSOCK(info.st_mode)
            or info.st_uid != os.getuid()
            or (info.st_dev, info.st_ino) != self.recover_socket
        ):
            raise OwnerError("conflict", "stale socket identity does not match")
        with closing(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)) as probe:
            probe.settimeout(0.5)
            if probe.connect_ex(str(self.socket_path)) != errno.ECONNREFUSED:
                raise OwnerError("conflict", "socket is live or its state is unknown")
        self._unlink_socket(self.recover_socket)

    def __exit__(self, *exc):
        if self._server is None:
            return
        try:
            self._server.shutdown()
            self._server.server_close()
            self._thread.join(5)
            self._unlink_socket(self._socket_identity)
        finally:
            self._server = None
            self._close_guards()

    def wait_ready(self, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.socket_path.exists():
                return
            time.sleep(0.01)
        raise OwnerError("unavailable", "owner socket never appeared")


def serve(args):
    print("fleet-owner: experimental; service startup is disabled", file=sys.stderr)
    return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    run = sub.add_parser("serve", help="disabled experimental service")
    run.add_argument("--journal", default=node.state_dir() / DEFAULT_JOURNAL)
    run.add_argument("--policy", default=DEFAULT_POLICY)
    run.add_argument("--socket", default=node.state_dir() / DEFAULT_SOCKET)
    for action in (
        "submit",
        "status",
        "list",
        "start",
        "acknowledge",
        "settle",
        "cancel",
        "lost",
        "reconcile",
        "wait",
    ):
        client = sub.add_parser(action)
        client.add_argument("--job-id", required=action != "list")
        client.add_argument("--socket", default=node.state_dir() / DEFAULT_SOCKET)
        client.add_argument("--as", dest="principal")
        if action == "submit":
            client.add_argument("--project", required=True)
            client.add_argument("--capability", required=True)
            client.add_argument("--gpu", required=True)
            client.add_argument("--digest", required=True)
            client.add_argument("--minimum", type=int, default=0)
            client.add_argument("--priority", type=int, default=0)
        if action == "settle":
            client.add_argument("--outcome", required=True)
            client.add_argument("--receipt", required=True)
        if action == "reconcile":
            client.add_argument("--receipt", required=True)
            client.add_argument("--confirmed-idle", action="store_true")
        if action in ("acknowledge", "lost", "settle", "reconcile"):
            client.add_argument("--generation", required=True)
        if action == "wait":
            client.add_argument("--timeout-ms", type=int, default=5000)
    args = parser.parse_args()
    if args.action == "serve":
        return serve(args)
    client = Client(args.socket)
    request = {"op": args.action, "job_id": args.job_id}
    for key in ("project", "capability", "gpu", "digest", "minimum", "priority"):
        if hasattr(args, key):
            request[key] = getattr(args, key)
    for key in ("outcome", "receipt", "generation", "timeout_ms"):
        if hasattr(args, key):
            request[key] = getattr(args, key)
    if args.action == "reconcile":
        request["confirmed_idle"] = args.confirmed_idle
    if args.principal:
        request["as"] = args.principal
    try:
        response = client.call(**request)
    except OwnerError as exc:
        print(f"fleet-owner: {exc.message}", file=sys.stderr)
        return 1
    print(json.dumps(response, indent=2))
    return int(not response.get("ok"))


if __name__ == "__main__":
    raise SystemExit(main())

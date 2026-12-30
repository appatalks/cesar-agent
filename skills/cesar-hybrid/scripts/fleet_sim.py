"""Local-only scheduler simulation. No hardware access, commands or network.

One trusted test host and one explicit SQLite path. Callers supply simulated
policy/telemetry and receipts; these are not authenticated production inputs.
"""

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
import re
import sqlite3
import time
import uuid

from fleet_node import UUID


class Conflict(RuntimeError):
    """An identity, admission or transition didn't match durable state."""


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z0-9][\w.:-]{0,127}", value, re.ASCII
    ):
        raise ValueError("expected an opaque identifier")
    return value


def device(value):
    if not isinstance(value, str) or not UUID.fullmatch(value):
        raise ValueError("invalid GPU UUID")
    return "GPU-" + value[4:].lower()


def memory(value):
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("invalid MiB count")


@dataclass(frozen=True)
class Job:
    job_id: str
    principal: str
    project: str
    gpu: str
    capability: str
    digest: str  # SHA-256 of the immutable synthetic request, not its content
    minimum: int
    priority: int = 0

    def __post_init__(self):
        for value in (self.job_id, self.principal, self.project, self.capability):
            identifier(value)
        object.__setattr__(self, "gpu", device(self.gpu))
        memory(self.minimum)
        if type(self.priority) is not int or not 0 <= self.priority <= 3:
            raise ValueError("priority must be 0..3")
        if not isinstance(self.digest, str) or not re.fullmatch(
            "[0-9a-f]{64}", self.digest
        ):
            raise ValueError("invalid request digest")


@dataclass(frozen=True)
class Offer:
    """Host-supplied intersection of policy and verified routes for one UUID."""

    gpu: str
    routes: frozenset[tuple[str, str, str]]  # (principal, project, capability)
    free_mib: int
    idle: bool
    sampled_at: float = field(default_factory=time.monotonic)

    def __post_init__(self):
        object.__setattr__(self, "gpu", device(self.gpu))
        memory(self.free_mib)
        if type(self.idle) is not bool or not isinstance(self.routes, frozenset):
            raise ValueError("expected known occupancy and immutable routes")
        for route in self.routes:
            if not isinstance(route, tuple) or len(route) != 3:
                raise ValueError("invalid route")
            for name in route:
                identifier(name)

    def fresh(self):
        return 0 <= time.monotonic() - self.sampled_at <= 5


SCHEMA = """
CREATE TABLE identity(host TEXT NOT NULL, version INTEGER NOT NULL, journal_id TEXT NOT NULL);
CREATE TABLE served(
    gpu TEXT NOT NULL, principal TEXT NOT NULL, project TEXT NOT NULL,
    last_grant INTEGER NOT NULL, PRIMARY KEY(gpu,principal,project)
);
CREATE TABLE jobs(
    seq INTEGER PRIMARY KEY,
    job_id TEXT NOT NULL UNIQUE,
    principal TEXT NOT NULL, project TEXT NOT NULL, gpu TEXT NOT NULL,
    capability TEXT NOT NULL, digest TEXT NOT NULL,
    minimum INTEGER NOT NULL, priority INTEGER NOT NULL,
    queued_round INTEGER NOT NULL, grant_round INTEGER,
    generation TEXT UNIQUE, engine_id TEXT, receipt TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'queued' CHECK(state IN
        ('queued','admitted','running','uncertain','completed','failed','cancelled')),
    UNIQUE(gpu, grant_round)
);
CREATE UNIQUE INDEX one_owner ON jobs(gpu)
    WHERE state IN ('admitted','running','uncertain');
CREATE INDEX pending ON jobs(gpu, state, seq);
CREATE TABLE events(
    seq INTEGER PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(job_id),
    at_ns INTEGER NOT NULL, state TEXT NOT NULL, cancel_requested INTEGER NOT NULL,
    generation TEXT, engine_id TEXT, receipt TEXT
);
"""


class Journal:
    """Single-attempt exclusive scheduling. Every mutation commits with its event."""

    def __init__(self, path, host, *, create=False):
        self.path = Path(path).resolve()
        self.host = identifier(host)
        self.journal_id = None
        with self.transaction(create=create):
            pass

    @contextmanager
    def transaction(self, create=False, read=False):
        # Reopening a vanished journal must not implicitly recreate an idle host.
        uri = self.path.as_uri() + ("?mode=rwc" if create else "?mode=rw")
        with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN" if read else "BEGIN IMMEDIATE")
            if create:
                if db.execute("SELECT 1 FROM sqlite_master").fetchone():
                    raise Conflict("refusing to initialize an existing database")
                # executescript would implicitly commit the writer lock.
                for statement in SCHEMA.strip().rstrip(";").split(";"):
                    db.execute(statement)
                db.execute(
                    "INSERT INTO identity VALUES (?,1,?)", (self.host, uuid.uuid4().hex)
                )
            identity = db.execute(
                "SELECT host,version,journal_id FROM identity"
            ).fetchone()
            if (
                not identity
                or identity["host"] != self.host
                or identity["version"] != 1
            ):
                raise Conflict("wrong host or journal version")
            if self.journal_id is None:
                self.journal_id = identity["journal_id"]
            elif self.journal_id != identity["journal_id"]:
                raise Conflict("journal replaced")
            yield db
            db.commit()  # on exceptions closing rolls back the open transaction

    @staticmethod
    def _get(db, job_id):
        row = db.execute(
            "SELECT * FROM jobs WHERE job_id=?", (identifier(job_id),)
        ).fetchone()
        if row is None:
            raise Conflict("unknown job")
        return dict(row)

    @staticmethod
    def _record(db, job_id):
        db.execute(
            """INSERT INTO events(job_id,at_ns,state,cancel_requested,generation,engine_id,receipt)
               SELECT job_id,?,state,cancel_requested,generation,engine_id,receipt
               FROM jobs WHERE job_id=?""",
            (time.time_ns(), job_id),
        )
        return Journal._get(db, job_id)

    @staticmethod
    def _round(db, gpu):
        return db.execute(
            "SELECT coalesce(max(grant_round),0) FROM jobs WHERE gpu=?", (gpu,)
        ).fetchone()[0]

    def status(self, job_id):
        with self.transaction(read=True) as db:
            return self._get(db, job_id)

    def history(self, job_id):
        with self.transaction(read=True) as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM events WHERE job_id=? ORDER BY seq",
                    (identifier(job_id),),
                )
            ]

    def submit(self, job: Job, offer: Offer):
        with self.transaction() as db:
            row = db.execute(
                "SELECT * FROM jobs WHERE job_id=?", (job.job_id,)
            ).fetchone()
            values = asdict(job)
            if row:
                if any(row[key] != value for key, value in values.items()):
                    raise Conflict("job ID already bound to a different request")
                return dict(row)  # retries are reads, never new attempts
            route = job.principal, job.project, job.capability
            if job.gpu != offer.gpu or route not in offer.routes or not offer.fresh():
                raise Conflict("route not authorized or stale")
            db.execute(
                """INSERT INTO jobs(job_id,principal,project,gpu,capability,digest,
                                    minimum,priority,queued_round)
                   VALUES (:job_id,:principal,:project,:gpu,:capability,:digest,
                           :minimum,:priority,:queued_round)""",
                dict(values, queued_round=self._round(db, job.gpu)),
            )
            return self._record(db, job.job_id)

    def claim(self, offer: Offer):
        """Only this operation returns a new admission. Never reclaim by age."""
        with self.transaction() as db:
            if not offer.idle or not offer.fresh():
                return None
            if db.execute(
                "SELECT 1 FROM jobs WHERE gpu=? AND state IN ('admitted','running','uncertain')",
                (offer.gpu,),
            ).fetchone():
                return None
            current = self._round(db, offer.gpu)
            # Age by committed grants, not wall time. At equal effective priority
            # prefer the longest unserved wait, then FIFO. A new tenant starts
            # at its arrival round, not round zero, so churn cannot jump the queue.
            queue = db.execute(
                """SELECT j.* FROM jobs j LEFT JOIN served USING(gpu,principal,project)
                   WHERE gpu=? AND state='queued' AND minimum<=?
                   ORDER BY min(3,priority + ? - queued_round) DESC,
                            max(queued_round,coalesce(last_grant,0)), seq""",
                (offer.gpu, offer.free_mib, current),
            )
            for job in queue:
                route = job["principal"], job["project"], job["capability"]
                if route not in offer.routes:
                    continue
                if not offer.fresh():
                    return None
                db.execute(
                    """UPDATE jobs SET state='admitted',generation=?,grant_round=?
                       WHERE job_id=?""",
                    (uuid.uuid4().hex, current + 1, job["job_id"]),
                )
                db.execute(
                    """INSERT INTO served VALUES (?,?,?,?)
                       ON CONFLICT(gpu,principal,project) DO UPDATE
                       SET last_grant=excluded.last_grant""",
                    (offer.gpu, job["principal"], job["project"], current + 1),
                )
                return self._record(db, job["job_id"])
            return None

    def cancel(self, job_id, principal, project):
        with self.transaction() as db:
            job = self._get(db, job_id)
            if (principal, project) != (job["principal"], job["project"]):
                raise Conflict("not the job owner")
            if job["cancel_requested"] or job["state"] in (
                "completed",
                "failed",
                "cancelled",
            ):
                return job
            # Only queued work is known not to have escaped the scheduler.
            state = "cancelled" if job["state"] == "queued" else job["state"]
            db.execute(
                "UPDATE jobs SET state=?,cancel_requested=1 WHERE job_id=?",
                (state, job_id),
            )
            return self._record(db, job_id)

    def acknowledge(self, job_id, generation, engine_id):
        return self._transition(
            job_id, generation, "running", engine_id=identifier(engine_id)
        )

    def lost(self, job_id, generation):
        return self._transition(job_id, generation, "uncertain")

    def settle(self, job_id, generation, engine_id, outcome, receipt):
        if outcome not in ("completed", "failed", "cancelled"):
            raise ValueError("expected a terminal outcome")
        return self._transition(
            job_id, generation, outcome, identifier(engine_id), identifier(receipt)
        )

    def reconcile(self, job_id, generation, receipt, *, confirmed_idle):
        """Simulate independent proof of quiescence, never assume success."""
        if confirmed_idle is not True:
            raise Conflict("settlement not confirmed")
        return self._transition(
            job_id, generation, "failed", receipt=identifier(receipt)
        )

    def _transition(self, job_id, generation, state, engine_id=None, receipt=None):
        with self.transaction() as db:
            job = self._get(db, job_id)
            if not generation or generation != job["generation"]:
                raise Conflict("stale admission")
            previous = job["state"]
            if state == "running":
                valid = previous == "admitted"
            elif state == "uncertain":
                valid = previous in ("admitted", "running")
            elif engine_id is None:
                valid = previous == "uncertain"  # explicit manual reconciliation
            else:
                valid = (
                    previous in ("running", "uncertain")
                    and engine_id == job["engine_id"]
                )
            if not valid:
                raise Conflict("invalid transition or engine identity")
            db.execute(
                """UPDATE jobs SET state=?,engine_id=coalesce(engine_id,?),receipt=?
                   WHERE job_id=?""",
                (state, engine_id, receipt, job_id),
            )
            return self._record(db, job_id)

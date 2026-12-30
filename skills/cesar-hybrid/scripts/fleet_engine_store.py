"""Durable mock engine store: SQLite-backed simulation of engine state.

DurableMockEngine mirrors the fleet_engine.MockEngine adapter
(launch/lookup/finish/request_stop/acknowledge_stop over the same
Binding/Observation/StopObservation types) but keeps simulated engine
evidence in a private SQLite file so records survive process restarts.
This is a storage simulation only: it exercises persisted bookkeeping of
launches, terminals and stop requests, not real inference execution, power-loss
qualification or GPU durability. It runs no service, holds no connection or fd
between transactions, and is independent of the fleet_owner journal file.
"""

from __future__ import annotations

from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3
import stat
import uuid

from fleet_engine import TERMINAL_OUTCOMES, Binding, Observation, StopObservation
from fleet_state import PrivateDirectory

STORE_VERSION = 2
_BINDING = "journal_id, job_id, generation, gpu, digest, ticket"

SCHEMA = (
    "CREATE TABLE identity(version INTEGER NOT NULL, store_id TEXT NOT NULL)",
    "CREATE TABLE executions("
    + _BINDING
    + ", execution_id TEXT PRIMARY KEY, outcome TEXT, receipt TEXT,"
    " stop_id TEXT, stop_ack INTEGER NOT NULL DEFAULT 0,"
    " UNIQUE(journal_id, job_id, generation))",
)


def _sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class DurableMockEngine:
    """SQLite engine journal held in one private directory.

    The store must be an existing owner-only, single-link regular file
    inside an existing private directory; create=True creates it exactly
    once with mode 0600 and a missing store otherwise fails closed.
    store_id is the persisted identity UUID, stable across reopens and
    re-checked in every transaction together with the file identity.
    """

    def __init__(self, path, *, create=False):
        self.path = Path(path).absolute()
        self.store_id = None
        self._file_identity = None
        with self._transaction(create=create):
            pass

    def _check_file(self):
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            raise FileNotFoundError(f"engine store missing: {self.path}") from None
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
        ):
            raise RuntimeError("engine store must be a private regular file")
        identity = (info.st_dev, info.st_ino)
        if self._file_identity is None:
            self._file_identity = identity
        elif self._file_identity != identity:
            raise RuntimeError(f"engine store file replaced: {self.path}")

    @contextmanager
    def _transaction(self, *, create=False, read=False):
        with PrivateDirectory(self.path.parent) as directory:
            if create:
                descriptor = os.open(
                    self.path,
                    os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW,
                    0o600,
                )
                os.close(descriptor)
                _sync_directory(directory.path)
            self._check_file()
        uri = self.path.as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
            self._check_file()
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN" if read else "BEGIN IMMEDIATE")
            if create:
                if db.execute("SELECT 1 FROM sqlite_master").fetchone():
                    raise RuntimeError("refusing to reuse an engine store file")
                for statement in SCHEMA:
                    db.execute(statement)
                db.execute(
                    "INSERT INTO identity(version, store_id) VALUES (?, ?)",
                    (STORE_VERSION, uuid.uuid4().hex),
                )
            identity = db.execute("SELECT version, store_id FROM identity").fetchone()
            if identity is None or identity["version"] != STORE_VERSION:
                raise RuntimeError("wrong engine store version")
            if self.store_id is None:
                self.store_id = identity["store_id"]
            elif self.store_id != identity["store_id"]:
                raise RuntimeError("engine store identity replaced")
            yield db
            self._check_file()
            if not read:
                db.commit()

    @staticmethod
    def _observe(row):
        return Observation(
            binding=Binding(
                journal_id=row["journal_id"],
                job_id=row["job_id"],
                generation=row["generation"],
                gpu=row["gpu"],
                digest=row["digest"],
                ticket=row["ticket"],
            ),
            execution_id=row["execution_id"],
            outcome=row["outcome"],
            receipt=row["receipt"],
        )

    @staticmethod
    def _stop(row) -> StopObservation:
        return StopObservation(
            binding=Binding(
                journal_id=row["journal_id"],
                job_id=row["job_id"],
                generation=row["generation"],
                gpu=row["gpu"],
                digest=row["digest"],
                ticket=row["ticket"],
            ),
            execution_id=row["execution_id"],
            stop_id=row["stop_id"],
            acknowledged=bool(row["stop_ack"]),
        )

    def launch(self, binding: Binding) -> str:
        """Return the execution id for binding, committed before returning.

        An exact binding duplicate returns the same id even once terminal;
        a different binding reusing (journal_id, job_id, generation) raises
        ValueError.
        """
        if not isinstance(binding, Binding):
            raise ValueError("expected a Binding")
        with self._transaction() as db:
            row = db.execute(
                f"SELECT {_BINDING}, execution_id FROM executions"
                " WHERE journal_id=? AND job_id=? AND generation=?",
                (binding.journal_id, binding.job_id, binding.generation),
            ).fetchone()
            if row is not None:
                if (
                    row["gpu"] != binding.gpu
                    or row["digest"] != binding.digest
                    or row["ticket"] != binding.ticket
                ):
                    raise ValueError(
                        "conflicting binding reuses journal_id/job_id/generation"
                    )
                return row["execution_id"]
            execution_id = uuid.uuid4().hex
            db.execute(
                f"INSERT INTO executions({_BINDING}, execution_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    binding.journal_id,
                    binding.job_id,
                    binding.generation,
                    binding.gpu,
                    binding.digest,
                    binding.ticket,
                    execution_id,
                ),
            )
            return execution_id

    def lookup(self, binding: Binding) -> Observation | None:
        """Return evidence for an exact full binding, or None. Read-only."""
        if not isinstance(binding, Binding):
            raise ValueError("expected a Binding")
        with self._transaction(read=True) as db:
            row = db.execute(
                f"SELECT {_BINDING}, execution_id, outcome, receipt FROM executions"
                " WHERE journal_id=? AND job_id=? AND generation=?"
                " AND gpu=? AND digest=? AND ticket=?",
                (
                    binding.journal_id,
                    binding.job_id,
                    binding.generation,
                    binding.gpu,
                    binding.digest,
                    binding.ticket,
                ),
            ).fetchone()
            return None if row is None else self._observe(row)

    def request_stop(self, binding: Binding) -> StopObservation | None:
        """Record a stop request for an active execution; never launches.

        An existing stop record is returned for an exact full binding, even
        after execution becomes terminal. An active execution commits a new
        stop record before returning; an unknown binding or terminal execution
        without a prior stop returns None without mutation.
        """
        if not isinstance(binding, Binding):
            raise ValueError("expected a Binding")
        with self._transaction() as db:
            row = db.execute(
                f"SELECT {_BINDING}, execution_id, outcome, stop_id, stop_ack"
                " FROM executions WHERE journal_id=? AND job_id=? AND generation=?"
                " AND gpu=? AND digest=? AND ticket=?",
                (
                    binding.journal_id,
                    binding.job_id,
                    binding.generation,
                    binding.gpu,
                    binding.digest,
                    binding.ticket,
                ),
            ).fetchone()
            if row is None:
                return None
            if row["stop_id"] is not None:
                return self._stop(row)
            if row["outcome"] is not None:
                return None
            stop_id = uuid.uuid4().hex
            db.execute(
                "UPDATE executions SET stop_id=?, stop_ack=0 WHERE execution_id=?",
                (stop_id, row["execution_id"]),
            )
            return StopObservation(
                binding=binding,
                execution_id=row["execution_id"],
                stop_id=stop_id,
                acknowledged=False,
            )

    def acknowledge_stop(self, execution_id: str) -> StopObservation:
        """Acknowledge a prior stop request; repeated acks stay stable.

        Requires a prior request_stop for a known execution, else ValueError.
        A later acknowledge_stop may arrive after the execution turned
        terminal but never alters the outcome or receipt.
        """
        with self._transaction() as db:
            row = db.execute(
                f"SELECT {_BINDING}, execution_id, stop_id, stop_ack"
                " FROM executions WHERE execution_id=?",
                (execution_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"unknown execution id: {execution_id!r}")
            if row["stop_id"] is None:
                raise ValueError(
                    f"execution {execution_id!r} has no prior stop request"
                )
            db.execute(
                "UPDATE executions SET stop_ack=1 WHERE execution_id=?",
                (execution_id,),
            )
            row = db.execute(
                f"SELECT {_BINDING}, execution_id, stop_id, stop_ack"
                " FROM executions WHERE execution_id=?",
                (execution_id,),
            ).fetchone()
            return self._stop(row)

    def finish(self, execution_id: str, outcome: str) -> Observation:
        """Record a terminal outcome once with one fresh UUID receipt.

        Repeating the exact outcome returns the unchanged observation;
        conflicting or unknown ids and invalid outcomes raise ValueError.
        """
        if outcome not in TERMINAL_OUTCOMES:
            raise ValueError(f"outcome must be one of {sorted(TERMINAL_OUTCOMES)}")
        with self._transaction() as db:
            row = db.execute(
                f"SELECT {_BINDING}, execution_id, outcome, receipt FROM executions"
                " WHERE execution_id=?",
                (execution_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"unknown execution id: {execution_id!r}")
            current = self._observe(row)
            if current.outcome is not None:
                if current.outcome != outcome:
                    raise ValueError(f"execution already {current.outcome!r}")
                return current
            receipt = uuid.uuid4().hex
            db.execute(
                "UPDATE executions SET outcome=?, receipt=? WHERE execution_id=?",
                (outcome, receipt, execution_id),
            )
            return Observation(
                binding=current.binding,
                execution_id=execution_id,
                outcome=outcome,
                receipt=receipt,
            )

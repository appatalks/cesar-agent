"""Compact synthetic fleet engine: in-memory launch/lookup/finish/stop journal.

MockEngine is a disposable adapter used by tests and simulations. It keeps
locked dictionaries keyed by Binding and by execution id. Execution,
receipt and stop identifiers are opaque UUID hex strings; there is no
cryptographic protocol and no arbitrary command surface. Stop evidence is
bookkeeping only: MockEngine records the request and acknowledgement but
performs no actual cancellation of running work.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import threading
import uuid

TERMINAL_OUTCOMES = frozenset({"completed", "failed", "cancelled"})


@dataclass(frozen=True)
class Binding:
    """Identity of one unit of fleet work; every field must be a nonempty str."""

    journal_id: str
    job_id: str
    generation: str
    gpu: str
    digest: str
    ticket: str

    def __post_init__(self) -> None:
        for field in ("journal_id", "job_id", "generation", "gpu", "digest", "ticket"):
            value = getattr(self, field)
            if not isinstance(value, str) or not value:
                raise ValueError(f"Binding.{field} must be a nonempty string")


@dataclass(frozen=True)
class StopObservation:
    """Evidence of one stop request; acknowledged True means a later
    acknowledge_stop was recorded. Stop evidence is never terminal evidence:
    it does not replace or alter the execution outcome or receipt.
    """

    binding: Binding
    execution_id: str
    stop_id: str
    acknowledged: bool


@dataclass(frozen=True)
class Observation:
    """Authoritative evidence for one launch. outcome None means still active."""

    binding: Binding
    execution_id: str
    outcome: str | None
    receipt: str | None


def _opaque() -> str:
    return uuid.uuid4().hex


class MockEngine:
    """Synthetic engine owning in-memory state for launches and terminals."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_binding: dict[Binding, str] = {}
        self._by_execution: dict[str, Observation] = {}
        self._stops: dict[str, StopObservation] = {}

    def launch(self, binding: Binding) -> str:
        """Return the execution id for binding; exact duplicates are idempotent.

        Raises ValueError when a different binding reuses the same
        (journal_id, job_id, generation) triple.
        """
        if not isinstance(binding, Binding):
            raise ValueError("expected a Binding")
        with self._lock:
            known = self._by_binding.get(binding)
            if known is not None:
                return known
            for recorded, existing in self._by_binding.items():
                if recorded == binding or (
                    recorded.journal_id == binding.journal_id
                    and recorded.job_id == binding.job_id
                    and recorded.generation == binding.generation
                ):
                    if recorded != binding:
                        raise ValueError(
                            "conflicting binding reuses journal_id/job_id/generation"
                        )
            execution_id = _opaque()
            self._by_binding[binding] = execution_id
            self._by_execution[execution_id] = Observation(
                binding=binding,
                execution_id=execution_id,
                outcome=None,
                receipt=None,
            )
            return execution_id

    def lookup(self, binding: Binding) -> Observation | None:
        """Return immutable current evidence for binding, or None. Never starts work."""
        with self._lock:
            execution_id = self._by_binding.get(binding)
            if execution_id is None:
                return None
            return replace(self._by_execution[execution_id])

    def request_stop(self, binding: Binding) -> StopObservation | None:
        """Record a stop request for an active execution; never launches.

        An existing stop record is returned for an exact full binding, even
        after execution becomes terminal. An active execution gets a new stop
        record; an unknown binding or terminal execution without a prior stop
        returns None without mutation.
        """
        if not isinstance(binding, Binding):
            raise ValueError("expected a Binding")
        with self._lock:
            execution_id = self._by_binding.get(binding)
            if execution_id is None:
                return None
            current = self._by_execution[execution_id]
            existing = self._stops.get(execution_id)
            if existing is not None:
                return replace(existing)
            if current.outcome is not None:
                return None
            stop = StopObservation(
                binding=binding,
                execution_id=execution_id,
                stop_id=_opaque(),
                acknowledged=False,
            )
            self._stops[execution_id] = stop
            return replace(stop)

    def acknowledge_stop(self, execution_id: str) -> StopObservation:
        """Acknowledge a prior stop request; repeated acks stay stable.

        Requires a prior request_stop for a known execution, else ValueError.
        A later acknowledge_stop may arrive after the execution turned
        terminal but never alters the outcome or receipt.
        """
        with self._lock:
            current = self._by_execution.get(execution_id)
            if current is None:
                raise ValueError(f"unknown execution id: {execution_id!r}")
            stop = self._stops.get(execution_id)
            if stop is None:
                raise ValueError(
                    f"execution {execution_id!r} has no prior stop request"
                )
            if not stop.acknowledged:
                acknowledged = replace(stop, acknowledged=True)
                self._stops[execution_id] = acknowledged
                return replace(acknowledged)
            return replace(stop)

    def finish(self, execution_id: str, outcome: str) -> Observation:
        """Record a terminal outcome once; duplicates are idempotent.

        Only completed/failed/cancelled are accepted. Unknown execution ids
        and conflicting terminal outcomes raise ValueError.
        """
        if outcome not in TERMINAL_OUTCOMES:
            raise ValueError(f"outcome must be one of {sorted(TERMINAL_OUTCOMES)}")
        with self._lock:
            current = self._by_execution.get(execution_id)
            if current is None:
                raise ValueError(f"unknown execution id: {execution_id!r}")
            if current.outcome is not None:
                if current.outcome == outcome:
                    return replace(current)
                raise ValueError(
                    f"execution {execution_id!r} already {current.outcome!r}"
                )
            finished = replace(current, outcome=outcome, receipt=_opaque())
            self._by_execution[execution_id] = finished
            return replace(finished)

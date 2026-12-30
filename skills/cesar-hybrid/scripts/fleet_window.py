"""Synthetic in-memory model of a safe GPU switch window (media round trip).

This module is a pure simulation: no subprocess, no network, no backend
action, no engine integration and no CLI. It models the ordered lifecycle a
session must follow to move one GPU from a resident inference model to a
media job and back, so the ordering rules and failure handling can be
reasoned about and tested deterministically. Nothing here observes a real
card; "observations" are dataclass arguments supplied by the caller, and a
green report here is not a production guarantee.

Ordering enforced (each step rejects missing, conflicting, wrong-phase,
repeated or negative observations; invalid observations never mutate state).
Different pre- and post-media observation labels prevent accidental reuse,
but caller-supplied labels cannot authenticate evidence or prove freshness:

1. start(): requires an explicit management grant plus a certified
   exclusive-authority record whose basis is the management grant and whose
   ``blocks_new_requests`` flag is set. A bare user request, telemetry, or
   an endpoint declaration is not enough. The pre-state (whether the prior
   model is loaded, its identity and pin) is recorded and must be preserved.
2. observe_drain(): positively observe that prior in-flight requests reached
   zero.
3. observe_unload(): only when the prior model was loaded; unload exactly the
   recorded model, then observe it gone.
4. observe_gate(): ownership of the card is free ("none") and free VRAM
   meets the requirement; only then is a media launch permitted.
5. observe_launch(): a launch outcome of LAUNCHED records a unique execution
   id; FAILED is a known non-launch; UNKNOWN is distinguished from both and
   holds the fence: while the outcome is uncertain, relaunch, restore and
   release are all prohibited until a matching confirmed outcome arrives.
6. observe_backend_terminal(): only an explicit backend terminal report
   counts as terminal media proof. Timeouts, stop acknowledgements, client
   disconnects, process exits, telemetry alone and failed operations are
   rejected, not accepted as terminal proof.
7. observe_media_release() + observe_gate(): media resources are released and
   ownership/VRAM evidence returns before any restore.
8. observe_restore(): reload exactly the originally pinned model and observe
   it ready, iff it was previously loaded. If the prior state was unloaded,
   observe_never_loaded() confirms the model stayed absent and nothing is
   loaded on its behalf.
9. release(): completes the window only after verified restoration or a
   verified originally-unloaded end state.

No silent fallback and no replay: accepted evidence moves the phase forward,
so a repeat raises instead of being silently re-applied.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass, field

MAX_LABEL_LEN = 64
MAX_MIB = 1_048_576
_OWNER_NONE = "none"
_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")


class FleetWindowError(RuntimeError):
    """Base error for the synthetic window lifecycle."""


class WindowConflictError(FleetWindowError):
    """A window id, gpu uuid or execution id is missing, wrong or conflicting."""


class WindowEvidenceError(FleetWindowError):
    """An observation is present but its content is invalid or negative."""


class WindowPhaseError(FleetWindowError):
    """An observation or action is out of order, repeated, or fenced out."""


class Phase(enum.Enum):
    """Explicit lifecycle phases. Transitions only move forward."""

    INIT = "init"
    AUTHORIZED = "authorized"
    DRAINED = "drained"
    PRIOR_MODEL_FREED = "prior_model_freed"
    LAUNCH_PERMITTED = "launch_permitted"
    MEDIA_RUNNING = "media_running"
    LAUNCH_UNKNOWN = "launch_unknown"
    LAUNCH_FAILED = "launch_failed"
    TERMINAL_PROVEN = "terminal_proven"
    MEDIA_STOP_PROVEN = "media_stop_proven"
    RESTORE_PERMITTED = "restore_permitted"
    MODEL_RESTORED = "model_restored"
    VERIFIED_UNLOADED = "verified_unloaded"
    RELEASED = "released"


class AuthorityBasis(enum.Enum):
    """Why exclusive authority is claimed. Only a management grant certifies."""

    MANAGEMENT_GRANT = "management_grant"
    USER_REQUEST = "user_request"
    TELEMETRY = "telemetry"
    ENDPOINT_DECLARATION = "endpoint_declaration"


class GatePurpose(enum.Enum):
    """A pre-launch sample cannot be reused as a post-media observation."""

    BEFORE_MEDIA = "before_media"
    AFTER_MEDIA = "after_media"


class LaunchOutcomeKind(enum.Enum):
    """FAILED means positively confirmed not started, not a generic API error."""

    LAUNCHED = "launched"
    FAILED = "failed"
    UNKNOWN = "unknown"


class TerminalKind(enum.Enum):
    """What produced a claimed stop signal. Only the backend terminal counts."""

    BACKEND_TERMINAL = "backend_terminal"
    TIMEOUT = "timeout"
    STOP_ACK = "stop_ack"
    CLIENT_DISCONNECT = "client_disconnect"
    PROCESS_EXIT = "process_exit"
    TELEMETRY = "telemetry"
    OPERATION_FAILED = "operation_failed"


def _label(value, name):
    if not isinstance(value, str) or not _LABEL_RE.match(value):
        raise WindowEvidenceError(f"{name} must be a bounded opaque label")
    if len(value) > MAX_LABEL_LEN:
        raise WindowEvidenceError(f"{name} exceeds {MAX_LABEL_LEN} characters")
    return value


@dataclass(frozen=True)
class ManagementGrant:
    """Explicit management permission for one switch window.

    ``basis`` must be MANAGEMENT_GRANT: a user request, telemetry or an
    endpoint declaration does not certify the switch.
    """

    grant_id: str
    window_id: str
    gpu_uuid: str
    granted_to: str
    basis: AuthorityBasis

    def __post_init__(self):
        _label(self.grant_id, "grant_id")
        _label(self.window_id, "window_id")
        _label(self.gpu_uuid, "gpu_uuid")
        _label(self.granted_to, "granted_to")
        if not isinstance(self.basis, AuthorityBasis):
            raise WindowEvidenceError("grant basis must be an AuthorityBasis")


@dataclass(frozen=True)
class ExclusiveAuthority:
    """Certification that the window holds exclusive GPU authority."""

    authority_id: str
    window_id: str
    gpu_uuid: str
    grant_id: str
    blocks_new_requests: bool
    basis: AuthorityBasis

    def __post_init__(self):
        _label(self.authority_id, "authority_id")
        _label(self.window_id, "window_id")
        _label(self.gpu_uuid, "gpu_uuid")
        _label(self.grant_id, "grant_id")
        if not isinstance(self.blocks_new_requests, bool):
            raise WindowEvidenceError("blocks_new_requests must be a bool")
        if not isinstance(self.basis, AuthorityBasis):
            raise WindowEvidenceError("authority basis must be an AuthorityBasis")


@dataclass(frozen=True)
class PriorModelState:
    """Recorded pre-state of the resident inference model. Must be preserved.

    An unloaded service may still have an exact configured model pin; retain
    it without loading the model as part of the window.
    """

    loaded: bool
    model_id: str | None = None
    revision: str | None = None
    pinned: bool = False

    def __post_init__(self):
        if not isinstance(self.loaded, bool):
            raise WindowEvidenceError("prior loaded flag must be a bool")
        if not isinstance(self.pinned, bool):
            raise WindowEvidenceError("prior pinned flag must be a bool")
        if self.loaded:
            _label(self.model_id, "prior model_id")
            _label(self.revision, "prior revision")
        elif self.model_id is not None or self.revision is not None or self.pinned:
            _label(self.model_id, "prior model_id")
            _label(self.revision, "prior revision")
            if not self.pinned:
                raise WindowEvidenceError("configured prior model must be pinned")


@dataclass(frozen=True)
class _Observed:
    """Base for observations: every one is bound to a window and a GPU."""

    window_id: str
    gpu_uuid: str

    def __post_init__(self):
        _label(self.window_id, "window_id")
        _label(self.gpu_uuid, "gpu_uuid")


@dataclass(frozen=True)
class DrainObservation(_Observed):
    """Positive observation that prior in-flight requests reached zero."""

    in_flight: int
    queued: int


@dataclass(frozen=True)
class UnloadObservation(_Observed):
    """Observation that exactly the recorded prior model was unloaded."""

    model_id: str
    revision: str
    unloaded: bool


@dataclass(frozen=True)
class GpuGateObservation(_Observed):
    """Ownership + free-VRAM evidence. ``owner`` must be "none" when free."""

    owner: str
    free_mib: int
    purpose: GatePurpose = GatePurpose.BEFORE_MEDIA
    observation_id: str = "gate-before"
    execution_id: str | None = None

    def __post_init__(self):
        super().__post_init__()
        _label(self.observation_id, "observation_id")
        if not isinstance(self.purpose, GatePurpose):
            raise WindowEvidenceError("invalid gate purpose")
        if self.execution_id is not None:
            _label(self.execution_id, "execution_id")


@dataclass(frozen=True)
class LaunchEvidence(_Observed):
    """Launch outcome for the window's media job."""

    execution_id: str
    outcome: LaunchOutcomeKind


@dataclass(frozen=True)
class BackendTerminalEvidence(_Observed):
    """Claimed stop signal. Only TerminalKind.BACKEND_TERMINAL is real proof."""

    execution_id: str
    kind: TerminalKind


@dataclass(frozen=True)
class MediaReleaseObservation(_Observed):
    """Observation that the media job's resources were released."""

    execution_id: str
    released: bool


@dataclass(frozen=True)
class RestoreObservation(_Observed):
    """Observation that the originally pinned model is loaded and ready."""

    model_id: str
    revision: str
    ready: bool


@dataclass(frozen=True)
class NeverLoadedObservation(_Observed):
    """Observation that a previously-unloaded model stayed absent."""

    model_present: bool


@dataclass(frozen=True)
class WindowReport:
    """Immutable snapshot of window state and safety-relevant booleans."""

    window_id: str
    gpu_uuid: str
    phase: Phase
    admissions_blocked: bool
    authority_held: bool
    prior_state: PriorModelState | None
    launch_execution_id: str | None
    launch_uncertain: bool
    terminal_proven: bool
    media_stopped_proven: bool
    restore_verified: bool
    release_ready: bool
    released: bool
    accepted_events: tuple[str, ...] = field(default=())


class FleetWindow:
    """Deterministic in-memory state machine for one synthetic GPU window."""

    def __init__(self, window_id, gpu_uuid, required_free_mib):
        self._window_id = _label(window_id, "window_id")
        self._gpu_uuid = _label(gpu_uuid, "gpu_uuid")
        if not isinstance(required_free_mib, int) or isinstance(
            required_free_mib, bool
        ):
            raise WindowEvidenceError("required_free_mib must be an int")
        if not 1 <= required_free_mib <= MAX_MIB:
            raise WindowEvidenceError(f"required_free_mib must be within 1..{MAX_MIB}")
        self._required_free_mib = required_free_mib
        self._phase = Phase.INIT
        self._grant: ManagementGrant | None = None
        self._authority: ExclusiveAuthority | None = None
        self._prior_state: PriorModelState | None = None
        self._launch_permitted = False
        self._pre_gate_id: str | None = None
        self._execution_id: str | None = None
        self._terminal_proven = False
        self._media_stopped_proven = False
        self._restore_verified = False
        self._released = False
        self._events: list[str] = []

    @property
    def window_id(self):
        return self._window_id

    @property
    def gpu_uuid(self):
        return self._gpu_uuid

    @property
    def required_free_mib(self):
        return self._required_free_mib

    @property
    def phase(self):
        return self._phase

    def _match(self, window_id, gpu_uuid, source):
        if window_id != self.window_id or gpu_uuid != self.gpu_uuid:
            raise WindowConflictError(
                f"{source} targets window {window_id!r}/{gpu_uuid!r}, "
                f"expected {self.window_id!r}/{self.gpu_uuid!r}"
            )

    def _require_phase(self, expected, source):
        if self.phase is not expected:
            raise WindowPhaseError(
                f"{source} requires phase {expected.value}, window is "
                f"{self.phase.value}"
            )

    def _record(self, name):
        self._events.append(name)

    @property
    def fence_held(self) -> bool:
        """True while admissions are blocked and authority is not released."""
        return self._authority is not None and not self._released

    def start(
        self,
        grant: ManagementGrant,
        authority: ExclusiveAuthority,
        pre_state: PriorModelState,
    ) -> None:
        """Acquire authority, block new admissions and record the pre-state."""
        self._require_phase(Phase.INIT, "start")
        if not isinstance(grant, ManagementGrant) or not isinstance(
            authority, ExclusiveAuthority
        ):
            raise WindowEvidenceError(
                "management grant and exclusive authority required"
            )
        if grant.basis is not AuthorityBasis.MANAGEMENT_GRANT:
            raise WindowEvidenceError(
                f"grant basis must be a management grant, not {grant.basis.value}"
            )
        if authority.basis is not AuthorityBasis.MANAGEMENT_GRANT:
            raise WindowEvidenceError(
                "authority basis must be a management grant, not "
                f"{authority.basis.value}"
            )
        if authority.blocks_new_requests is not True:
            raise WindowEvidenceError(
                "exclusive authority must certify blocked new requests"
            )
        if grant.window_id != self.window_id:
            raise WindowConflictError(
                f"grant targets window {grant.window_id!r}, expected {self.window_id!r}"
            )
        if authority.window_id != self.window_id:
            raise WindowConflictError(
                f"authority targets window {authority.window_id!r}, "
                f"expected {self.window_id!r}"
            )
        if grant.window_id != authority.window_id:
            raise WindowConflictError("grant and authority target different windows")
        if authority.grant_id != grant.grant_id:
            raise WindowConflictError("authority does not reference the supplied grant")
        self._match(grant.window_id, grant.gpu_uuid, "grant")
        self._match(authority.window_id, authority.gpu_uuid, "authority")
        if not isinstance(pre_state, PriorModelState):
            raise WindowEvidenceError("pre_state must be a PriorModelState")
        if pre_state.loaded and not pre_state.pinned:
            raise WindowEvidenceError("loaded prior model must have a verified pin")
        self._grant = grant
        self._authority = authority
        self._prior_state = pre_state
        self._phase = Phase.AUTHORIZED
        self._record("start")

    def _prior(self) -> PriorModelState:
        if self._prior_state is None:
            raise WindowPhaseError("window has not been started")
        return self._prior_state

    def observe_drain(self, obs: DrainObservation) -> None:
        """Positively observe that prior in-flight requests are drained."""
        self._require_phase(Phase.AUTHORIZED, "observe_drain")
        self._match(obs.window_id, obs.gpu_uuid, "drain observation")
        if type(obs.in_flight) is not int or type(obs.queued) is not int:
            raise WindowEvidenceError("drain counts must be ints")
        if obs.in_flight != 0 or obs.queued != 0:
            raise WindowEvidenceError(
                f"requests not drained: in_flight={obs.in_flight} queued={obs.queued}"
            )
        self._phase = Phase.DRAINED
        self._record("drained")

    def observe_unload(self, obs: UnloadObservation) -> None:
        """Unload and observe the exact prior model, only if it was loaded."""
        prior = self._prior()
        self._match(obs.window_id, obs.gpu_uuid, "unload observation")
        if not prior.loaded:
            raise WindowPhaseError("prior model was not loaded; nothing to unload")
        self._require_phase(Phase.DRAINED, "observe_unload")
        if obs.model_id != prior.model_id or obs.revision != prior.revision:
            raise WindowConflictError(
                f"unload targets {obs.model_id!r}@{obs.revision!r}, "
                f"prior pin is {prior.model_id!r}@{prior.revision!r}"
            )
        if obs.unloaded is not True:
            raise WindowEvidenceError("unload observation must confirm gone")
        self._phase = Phase.PRIOR_MODEL_FREED
        self._record("unloaded")

    def observe_gate(self, obs: GpuGateObservation) -> None:
        """Ownership free and enough free VRAM; only then may media launch."""
        prior = self._prior()
        self._match(obs.window_id, obs.gpu_uuid, "gate observation")
        expected = Phase.PRIOR_MODEL_FREED if prior.loaded else Phase.DRAINED
        restoring = self.phase is Phase.MEDIA_STOP_PROVEN
        if self.phase is not expected and not restoring:
            raise WindowPhaseError(
                f"observe_gate requires {expected.value} or media_stop_proven, "
                f"window is {self.phase.value}"
            )
        if restoring:
            if (
                obs.purpose is not GatePurpose.AFTER_MEDIA
                or obs.observation_id == self._pre_gate_id
                or obs.execution_id != self._execution_id
            ):
                raise WindowConflictError(
                    "post-media gate must be a distinct observation for this execution"
                )
        elif (
            obs.purpose is not GatePurpose.BEFORE_MEDIA or obs.execution_id is not None
        ):
            raise WindowConflictError(
                "pre-media gate has the wrong purpose or execution"
            )
        _label(obs.owner, "gate owner")
        if not isinstance(obs.free_mib, int) or isinstance(obs.free_mib, bool):
            raise WindowEvidenceError("free_mib must be an int")
        if obs.owner != _OWNER_NONE:
            raise WindowEvidenceError(f"card still owned by {obs.owner!r}")
        if not self.required_free_mib <= obs.free_mib <= MAX_MIB:
            raise WindowEvidenceError("free VRAM outside the required bounded range")
        if restoring:
            self._phase = Phase.RESTORE_PERMITTED
            self._record("restore_gate_passed")
        else:
            self._pre_gate_id = obs.observation_id
            self._launch_permitted = True
            self._phase = Phase.LAUNCH_PERMITTED
            self._record("gate_passed")

    def observe_launch(self, obs: LaunchEvidence) -> None:
        """Record a simulated outcome; FAILED must mean confirmed no launch."""
        if self.phase in (
            Phase.DRAINED,
            Phase.PRIOR_MODEL_FREED,
            Phase.LAUNCH_PERMITTED,
        ):
            if not self._launch_permitted:
                raise WindowPhaseError("launch attempted before the gate")
        elif self.phase is not Phase.LAUNCH_UNKNOWN:
            raise WindowPhaseError(
                f"observe_launch requires a launchable or uncertain phase, "
                f"window is {self.phase.value}"
            )
        self._match(obs.window_id, obs.gpu_uuid, "launch evidence")
        if not isinstance(obs.outcome, LaunchOutcomeKind):
            raise WindowEvidenceError("outcome must be a LaunchOutcomeKind")
        if self._execution_id is not None and obs.execution_id != self._execution_id:
            raise WindowConflictError(
                f"launch execution id {obs.execution_id!r} conflicts with "
                f"recorded {self._execution_id!r}; relaunch is prohibited"
            )
        if self.phase is Phase.LAUNCH_UNKNOWN and obs.outcome is (
            LaunchOutcomeKind.UNKNOWN
        ):
            raise WindowPhaseError(
                "repeated unknown outcome; only a matching confirmed "
                "outcome resolves the uncertainty"
            )
        if self.phase is Phase.LAUNCH_UNKNOWN and obs.outcome is (
            LaunchOutcomeKind.LAUNCHED
        ):
            # A confirmed start after uncertainty still records one run.
            self._phase = Phase.MEDIA_RUNNING
            self._record("launch_confirmed_after_uncertainty")
            return
        _label(obs.execution_id, "execution_id")
        if obs.outcome is LaunchOutcomeKind.LAUNCHED:
            self._execution_id = obs.execution_id
            self._phase = Phase.MEDIA_RUNNING
            self._record("launched")
        elif obs.outcome is LaunchOutcomeKind.FAILED:
            self._execution_id = obs.execution_id
            self._phase = Phase.LAUNCH_FAILED
            self._record("launch_failed")
        else:
            self._execution_id = obs.execution_id
            self._phase = Phase.LAUNCH_UNKNOWN
            self._record("launch_unknown")

    def observe_backend_terminal(self, obs: BackendTerminalEvidence) -> None:
        """Accept only an explicit backend terminal report as stop proof."""
        self._require_phase(Phase.MEDIA_RUNNING, "observe_backend_terminal")
        self._match(obs.window_id, obs.gpu_uuid, "backend terminal evidence")
        if obs.execution_id != self._execution_id:
            raise WindowConflictError(
                f"terminal evidence for {obs.execution_id!r} does not match "
                f"execution {self._execution_id!r}"
            )
        if not isinstance(obs.kind, TerminalKind):
            raise WindowEvidenceError("kind must be a TerminalKind")
        if obs.kind is not TerminalKind.BACKEND_TERMINAL:
            raise WindowEvidenceError(f"{obs.kind.value} is not terminal media proof")
        self._terminal_proven = True
        self._phase = Phase.TERMINAL_PROVEN
        self._record("terminal_proven")

    def observe_media_release(self, obs: MediaReleaseObservation) -> None:
        """Observe that the media job's resources were released."""
        if self.phase not in (Phase.TERMINAL_PROVEN, Phase.LAUNCH_FAILED):
            raise WindowPhaseError(
                "release requires terminal evidence or confirmed no launch"
            )
        self._match(obs.window_id, obs.gpu_uuid, "media release observation")
        if obs.execution_id != self._execution_id:
            raise WindowConflictError(
                f"release for {obs.execution_id!r} does not match execution "
                f"{self._execution_id!r}"
            )
        if obs.released is not True:
            raise WindowEvidenceError("release observation must confirm released")
        self._media_stopped_proven = True
        self._phase = Phase.MEDIA_STOP_PROVEN
        self._record("media_stopped_proven")

    def observe_restore(self, obs: RestoreObservation) -> None:
        """Reload exactly the originally pinned model and verify readiness."""
        prior = self._prior()
        if not prior.loaded:
            raise WindowPhaseError(
                "prior state was unloaded; the model must not be loaded"
            )
        self._require_phase(Phase.RESTORE_PERMITTED, "observe_restore")
        self._match(obs.window_id, obs.gpu_uuid, "restore observation")
        if obs.model_id != prior.model_id or obs.revision != prior.revision:
            raise WindowConflictError(
                f"restore targets {obs.model_id!r}@{obs.revision!r}, "
                f"prior pin is {prior.model_id!r}@{prior.revision!r}"
            )
        if obs.ready is not True:
            raise WindowEvidenceError("restore observation must confirm ready")
        self._restore_verified = True
        self._phase = Phase.MODEL_RESTORED
        self._record("restored")

    def observe_never_loaded(self, obs: NeverLoadedObservation) -> None:
        """Verify a previously-unloaded model stayed absent."""
        prior = self._prior()
        if prior.loaded:
            raise WindowPhaseError(
                "prior model was loaded; restoration applies instead"
            )
        if self.phase not in (Phase.DRAINED, Phase.RESTORE_PERMITTED):
            raise WindowPhaseError(
                "observe_never_loaded requires pre-launch drain or post-release gate; "
                f"window is {self.phase.value}"
            )
        self._match(obs.window_id, obs.gpu_uuid, "never-loaded observation")
        if obs.model_present is not False:
            raise WindowEvidenceError(
                "model present contradicts the recorded unloaded pre-state"
            )
        self._restore_verified = True
        self._phase = Phase.VERIFIED_UNLOADED
        self._record("never_loaded_verified")

    def release(self) -> WindowReport:
        """Complete the window and release authority."""
        if self._authority is None:
            raise WindowPhaseError("window has not been started")
        if self.phase not in (Phase.MODEL_RESTORED, Phase.VERIFIED_UNLOADED):
            raise WindowPhaseError(
                f"release requires verified restoration or verified "
                f"originally-unloaded state, window is {self.phase.value}"
            )
        self._released = True
        self._phase = Phase.RELEASED
        self._record("released")
        return self.report()

    def report(self) -> WindowReport:
        """Immutable snapshot with explicit safety booleans."""
        prior = self._prior_state
        return WindowReport(
            window_id=self.window_id,
            gpu_uuid=self.gpu_uuid,
            phase=self.phase,
            admissions_blocked=self.fence_held,
            authority_held=self.fence_held,
            prior_state=prior,
            launch_execution_id=self._execution_id,
            launch_uncertain=self.phase is Phase.LAUNCH_UNKNOWN,
            terminal_proven=self._terminal_proven,
            media_stopped_proven=self._media_stopped_proven,
            restore_verified=self._restore_verified,
            release_ready=self.phase in (Phase.MODEL_RESTORED, Phase.VERIFIED_UNLOADED),
            released=self._released,
            accepted_events=tuple(self._events),
        )

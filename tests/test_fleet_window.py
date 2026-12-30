"""Unit tests for the synthetic in-memory GPU switch-window lifecycle."""

from dataclasses import FrozenInstanceError
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
from fleet_window import (  # noqa: E402
    AuthorityBasis,
    BackendTerminalEvidence,
    DrainObservation,
    ExclusiveAuthority,
    FleetWindow,
    FleetWindowError,
    GatePurpose,
    GpuGateObservation,
    LaunchEvidence,
    LaunchOutcomeKind,
    ManagementGrant,
    MediaReleaseObservation,
    NeverLoadedObservation,
    Phase,
    PriorModelState,
    RestoreObservation,
    TerminalKind,
    UnloadObservation,
    WindowConflictError,
    WindowEvidenceError,
    WindowPhaseError,
)

WINDOW = "win-1"
GPU = "GPU-abc123"
GRANT_ID = "grant-1"
AUTH_ID = "auth-1"
EXEC = "exec-77"
MODEL = "strata-engine"
REV = "rev-9"
FREE = 4096
REQUIRED = 2048


def window(required=REQUIRED):
    return FleetWindow(WINDOW, GPU, required)


def grant(**overrides):
    fields = dict(
        grant_id=GRANT_ID,
        window_id=WINDOW,
        gpu_uuid=GPU,
        granted_to="session-a",
        basis=AuthorityBasis.MANAGEMENT_GRANT,
    )
    fields.update(overrides)
    return ManagementGrant(**fields)


def authority(**overrides):
    fields = dict(
        authority_id=AUTH_ID,
        window_id=WINDOW,
        gpu_uuid=GPU,
        grant_id=GRANT_ID,
        blocks_new_requests=True,
        basis=AuthorityBasis.MANAGEMENT_GRANT,
    )
    fields.update(overrides)
    return ExclusiveAuthority(**fields)


def loaded_prior():
    return PriorModelState(loaded=True, model_id=MODEL, revision=REV, pinned=True)


def unloaded_prior():
    return PriorModelState(loaded=False)


def started(prior=None, **gkwargs):
    w = window()
    w.start(grant(**gkwargs), authority(), prior or loaded_prior())
    return w


def drained(w):
    w.observe_drain(DrainObservation(WINDOW, GPU, in_flight=0, queued=0))
    return w


def unloaded(w):
    w.observe_unload(UnloadObservation(WINDOW, GPU, MODEL, REV, True))
    return w


def gated(w):
    extra = {}
    if w.phase is Phase.MEDIA_STOP_PROVEN:
        extra = dict(
            purpose=GatePurpose.AFTER_MEDIA,
            observation_id="gate-after",
            execution_id=EXEC,
        )
    w.observe_gate(GpuGateObservation(WINDOW, GPU, "none", FREE, **extra))
    return w


def launched(w, outcome=LaunchOutcomeKind.LAUNCHED, execution=EXEC):
    w.observe_launch(LaunchEvidence(WINDOW, GPU, execution, outcome))
    return w


def stop_proven(w, *, gate=True):
    w.observe_backend_terminal(
        BackendTerminalEvidence(WINDOW, GPU, EXEC, TerminalKind.BACKEND_TERMINAL)
    )
    w.observe_media_release(MediaReleaseObservation(WINDOW, GPU, EXEC, True))
    if gate:
        gated(w)
    return w


def running(w):
    drained(w)
    unloaded(w)
    gated(w)
    launched(w)
    return w


class TestStart(unittest.TestCase):
    def test_happy_path_records_pre_state_and_blocks_admissions(self):
        w = started()
        report = w.report()
        self.assertIs(w.phase, Phase.AUTHORIZED)
        self.assertTrue(report.admissions_blocked)
        self.assertTrue(report.authority_held)
        self.assertEqual(report.prior_state, loaded_prior())
        self.assertTrue(report.prior_state.pinned)

    def test_user_request_basis_is_insufficient(self):
        w = window()
        with self.assertRaises(WindowEvidenceError):
            w.start(
                grant(basis=AuthorityBasis.USER_REQUEST), authority(), loaded_prior()
            )
        self.assertIs(w.phase, Phase.INIT)

    def test_telemetry_and_endpoint_declarations_are_insufficient(self):
        for basis in (AuthorityBasis.TELEMETRY, AuthorityBasis.ENDPOINT_DECLARATION):
            w = window()
            with self.assertRaises(WindowEvidenceError):
                w.start(grant(basis=basis), authority(basis=basis), loaded_prior())
            self.assertIs(w.phase, Phase.INIT)

    def test_authority_must_block_new_requests(self):
        w = window()
        with self.assertRaises(WindowEvidenceError):
            w.start(grant(), authority(blocks_new_requests=False), loaded_prior())
        self.assertIs(w.phase, Phase.INIT)

    def test_missing_grant_fails(self):
        w = window()
        with self.assertRaises(WindowPhaseError):
            w.observe_drain(DrainObservation(WINDOW, GPU, 0, 0))

    def test_wrong_window_id_on_grant_fails(self):
        w = window()
        with self.assertRaises(WindowConflictError):
            w.start(grant(window_id="win-other"), authority(), loaded_prior())
        self.assertIs(w.phase, Phase.INIT)

    def test_wrong_window_id_on_authority_fails(self):
        w = window()
        with self.assertRaises(WindowConflictError):
            w.start(grant(), authority(window_id="win-other"), loaded_prior())

    def test_conflicting_grant_and_authority_windows_fail(self):
        w = window()
        with self.assertRaises(WindowConflictError):
            w.start(
                grant(window_id=WINDOW),
                authority(window_id="win-other"),
                loaded_prior(),
            )

    def test_grant_and_authority_must_match_gpu(self):
        w = window()
        for g, a in (
            (grant(gpu_uuid="GPU-other"), authority()),
            (grant(), authority(gpu_uuid="GPU-other")),
        ):
            with self.assertRaises(WindowConflictError):
                w.start(g, a, loaded_prior())
            self.assertIs(w.phase, Phase.INIT)

    def test_loaded_prior_without_pin_is_not_restorable(self):
        w = window()
        with self.assertRaises(WindowEvidenceError):
            w.start(grant(), authority(), PriorModelState(True, MODEL, REV, False))
        self.assertIs(w.phase, Phase.INIT)

    def test_missing_grant_or_authority_does_not_mutate(self):
        w = window()
        for g, a in ((None, authority()), (grant(), None)):
            with self.assertRaises(WindowEvidenceError):
                w.start(g, a, loaded_prior())
            self.assertIs(w.phase, Phase.INIT)

    def test_authority_not_referencing_grant_fails(self):
        w = window()
        with self.assertRaises(WindowConflictError):
            w.start(grant(), authority(grant_id="grant-other"), loaded_prior())

    def test_restart_is_rejected(self):
        w = started()
        with self.assertRaises(WindowPhaseError):
            w.start(grant(), authority(), loaded_prior())

    def test_invalid_window_inputs_are_rejected(self):
        with self.assertRaises(WindowEvidenceError):
            FleetWindow("", GPU, REQUIRED)
        with self.assertRaises(WindowEvidenceError):
            FleetWindow(WINDOW, "GPU abc", REQUIRED)
        with self.assertRaises(WindowEvidenceError):
            FleetWindow(WINDOW, "http://gpu.local/abc", REQUIRED)
        with self.assertRaises(WindowEvidenceError):
            FleetWindow("w" * 65, GPU, REQUIRED)
        with self.assertRaises(WindowEvidenceError):
            FleetWindow(WINDOW, GPU, 0)
        with self.assertRaises(WindowEvidenceError):
            FleetWindow(WINDOW, GPU, True)
        with self.assertRaises(WindowEvidenceError):
            FleetWindow(WINDOW, GPU, "2048")

    def test_invalid_prior_state_shapes(self):
        with self.assertRaises(WindowEvidenceError):
            PriorModelState(loaded=True)
        with self.assertRaises(WindowEvidenceError):
            PriorModelState(loaded=False, model_id=MODEL, revision=REV)
        with self.assertRaises(WindowEvidenceError):
            PriorModelState(loaded="yes", model_id=MODEL, revision=REV)

    def test_ids_are_immutable(self):
        g = grant()
        with self.assertRaises(FrozenInstanceError):
            g.window_id = "other"
        p = loaded_prior()
        with self.assertRaises(FrozenInstanceError):
            p.model_id = "other"


class TestDrain(unittest.TestCase):
    def test_ids_and_phase_cannot_be_accidentally_reassigned(self):
        w = window()
        for name in ("window_id", "gpu_uuid", "required_free_mib", "phase"):
            with self.assertRaises(AttributeError):
                setattr(w, name, "other")

    def test_happy_drain(self):
        w = drained(started())
        self.assertIs(w.phase, Phase.DRAINED)

    def test_negative_drain_evidence_does_not_mutate(self):
        w = started()
        with self.assertRaises(WindowEvidenceError):
            w.observe_drain(DrainObservation(WINDOW, GPU, in_flight=2, queued=0))
        self.assertIs(w.phase, Phase.AUTHORIZED)
        with self.assertRaises(WindowEvidenceError):
            w.observe_drain(DrainObservation(WINDOW, GPU, in_flight=0, queued=1))
        self.assertIs(w.phase, Phase.AUTHORIZED)

    def test_boolean_counts_are_not_valid_drain_evidence(self):
        w = started()
        for in_flight, queued in ((False, 0), (0, False)):
            with self.assertRaises(WindowEvidenceError):
                w.observe_drain(DrainObservation(WINDOW, GPU, in_flight, queued))
        self.assertIs(w.phase, Phase.AUTHORIZED)

    def test_wrong_window_or_gpu_does_not_mutate(self):
        w = started()
        with self.assertRaises(WindowConflictError):
            w.observe_drain(DrainObservation("win-other", GPU, 0, 0))
        with self.assertRaises(WindowConflictError):
            w.observe_drain(DrainObservation(WINDOW, "GPU-other", 0, 0))
        self.assertIs(w.phase, Phase.AUTHORIZED)

    def test_repeated_drain_is_rejected(self):
        w = drained(started())
        with self.assertRaises(WindowPhaseError):
            w.observe_drain(DrainObservation(WINDOW, GPU, 0, 0))
        self.assertIs(w.phase, Phase.DRAINED)


class TestUnload(unittest.TestCase):
    def test_happy_unload_preserves_pin(self):
        w = unloaded(drained(started()))
        self.assertIs(w.phase, Phase.PRIOR_MODEL_FREED)
        self.assertEqual(w.report().prior_state, loaded_prior())

    def test_wrong_model_fails(self):
        w = drained(started())
        with self.assertRaises(WindowConflictError):
            w.observe_unload(UnloadObservation(WINDOW, GPU, "other-model", REV, True))
        self.assertIs(w.phase, Phase.DRAINED)

    def test_wrong_revision_fails(self):
        w = drained(started())
        with self.assertRaises(WindowConflictError):
            w.observe_unload(UnloadObservation(WINDOW, GPU, MODEL, "rev-1", True))

    def test_not_yet_unloaded_fails(self):
        w = drained(started())
        with self.assertRaises(WindowEvidenceError):
            w.observe_unload(UnloadObservation(WINDOW, GPU, MODEL, REV, False))
        self.assertIs(w.phase, Phase.DRAINED)

    def test_wrong_window_fails(self):
        w = drained(started())
        with self.assertRaises(WindowConflictError):
            w.observe_unload(UnloadObservation("win-other", GPU, MODEL, REV, True))

    def test_unload_before_drain_fails(self):
        w = started()
        with self.assertRaises(WindowPhaseError):
            w.observe_unload(UnloadObservation(WINDOW, GPU, MODEL, REV, True))


class TestGate(unittest.TestCase):
    def test_happy_gate_permits_launch(self):
        w = gated(unloaded(drained(started())))
        self.assertIs(w.phase, Phase.LAUNCH_PERMITTED)
        self.assertFalse(w.report().release_ready)

    def test_gate_before_unload_fails(self):
        w = drained(started())
        with self.assertRaises(WindowPhaseError):
            w.observe_gate(GpuGateObservation(WINDOW, GPU, "none", FREE))
        self.assertIs(w.phase, Phase.DRAINED)

    def test_gate_on_unloaded_prior_accepts_drained_phase(self):
        w = gated(drained(started(unloaded_prior())))
        self.assertIs(w.phase, Phase.LAUNCH_PERMITTED)

    def test_occupancy_blocks_gate(self):
        w = unloaded(drained(started()))
        with self.assertRaises(WindowEvidenceError):
            w.observe_gate(GpuGateObservation(WINDOW, GPU, "engine-resident", FREE))
        self.assertIs(w.phase, Phase.PRIOR_MODEL_FREED)

    def test_insufficient_vram_blocks_gate(self):
        w = unloaded(drained(started()))
        with self.assertRaises(WindowEvidenceError):
            w.observe_gate(GpuGateObservation(WINDOW, GPU, "none", REQUIRED - 1))
        self.assertIs(w.phase, Phase.PRIOR_MODEL_FREED)
        with self.assertRaises(WindowEvidenceError):
            w.observe_gate(GpuGateObservation(WINDOW, GPU, "none", -5))
        self.assertIs(w.phase, Phase.PRIOR_MODEL_FREED)

    def test_wrong_window_gate_fails(self):
        w = unloaded(drained(started()))
        with self.assertRaises(WindowConflictError):
            w.observe_gate(GpuGateObservation("win-other", GPU, "none", FREE))
        self.assertIs(w.phase, Phase.PRIOR_MODEL_FREED)


class TestLaunch(unittest.TestCase):
    def test_launch_before_gate_is_refused(self):
        w = unloaded(drained(started()))
        with self.assertRaises(WindowPhaseError):
            launched(w)

    def test_happy_launch_records_unique_execution(self):
        w = launched(gated(unloaded(drained(started()))))
        self.assertIs(w.phase, Phase.MEDIA_RUNNING)
        self.assertEqual(w.report().launch_execution_id, EXEC)
        self.assertFalse(w.report().launch_uncertain)

    def test_launch_failure_is_known_and_skips_terminal_proof(self):
        w = launched(gated(unloaded(drained(started()))), LaunchOutcomeKind.FAILED)
        self.assertIs(w.phase, Phase.LAUNCH_FAILED)
        with self.assertRaises(WindowPhaseError):
            w.observe_restore(RestoreObservation(WINDOW, GPU, MODEL, REV, True))
        w.observe_media_release(MediaReleaseObservation(WINDOW, GPU, EXEC, True))
        gated(w)
        w.observe_restore(RestoreObservation(WINDOW, GPU, MODEL, REV, True))
        self.assertIs(w.phase, Phase.MODEL_RESTORED)

    def test_unknown_launch_holds_fence(self):
        w = launched(gated(unloaded(drained(started()))), LaunchOutcomeKind.UNKNOWN)
        report = w.report()
        self.assertIs(w.phase, Phase.LAUNCH_UNKNOWN)
        self.assertTrue(report.launch_uncertain)
        self.assertTrue(report.authority_held)
        with self.assertRaises(WindowPhaseError):
            w.release()
        with self.assertRaises(WindowPhaseError):
            w.observe_restore(RestoreObservation(WINDOW, GPU, MODEL, REV, True))
        with self.assertRaises(WindowPhaseError):
            w.observe_backend_terminal(
                BackendTerminalEvidence(
                    WINDOW, GPU, EXEC, TerminalKind.BACKEND_TERMINAL
                )
            )

    def test_unknown_cannot_relaunch_with_new_execution_id(self):
        w = launched(gated(unloaded(drained(started()))), LaunchOutcomeKind.UNKNOWN)
        with self.assertRaises(WindowConflictError):
            launched(w, execution="exec-999")
        self.assertIs(w.phase, Phase.LAUNCH_UNKNOWN)

    def test_repeated_unknown_is_rejected(self):
        w = launched(gated(unloaded(drained(started()))), LaunchOutcomeKind.UNKNOWN)
        with self.assertRaises(WindowPhaseError):
            launched(w, LaunchOutcomeKind.UNKNOWN)
        self.assertIs(w.phase, Phase.LAUNCH_UNKNOWN)

    def test_uncertainty_resolves_on_matching_confirmation(self):
        w = launched(gated(unloaded(drained(started()))), LaunchOutcomeKind.UNKNOWN)
        launched(w)
        self.assertIs(w.phase, Phase.MEDIA_RUNNING)
        self.assertEqual(w.report().launch_execution_id, EXEC)

    def test_uncertainty_resolves_on_matching_failure(self):
        w = launched(gated(unloaded(drained(started()))), LaunchOutcomeKind.UNKNOWN)
        launched(w, LaunchOutcomeKind.FAILED)
        self.assertIs(w.phase, Phase.LAUNCH_FAILED)

    def test_wrong_window_launch_fails(self):
        w = gated(unloaded(drained(started())))
        with self.assertRaises(WindowConflictError):
            w.observe_launch(
                LaunchEvidence("win-other", GPU, EXEC, LaunchOutcomeKind.LAUNCHED)
            )
        self.assertIs(w.phase, Phase.LAUNCH_PERMITTED)

    def test_repeated_launch_after_running_is_rejected(self):
        w = running(started())
        with self.assertRaises(WindowPhaseError):
            launched(w)


class TestTerminalProof(unittest.TestCase):
    def test_only_backend_terminal_counts(self):
        for kind in TerminalKind:
            if kind is TerminalKind.BACKEND_TERMINAL:
                continue
            w = running(started())
            with self.assertRaises(WindowEvidenceError):
                w.observe_backend_terminal(
                    BackendTerminalEvidence(WINDOW, GPU, EXEC, kind)
                )
            self.assertIs(w.phase, Phase.MEDIA_RUNNING)
            self.assertFalse(w.report().terminal_proven)

    def test_noop_stop_ack_is_not_proof(self):
        w = running(started())
        with self.assertRaises(WindowEvidenceError):
            w.observe_backend_terminal(
                BackendTerminalEvidence(WINDOW, GPU, EXEC, TerminalKind.STOP_ACK)
            )
        with self.assertRaises(WindowPhaseError):
            w.observe_media_release(MediaReleaseObservation(WINDOW, GPU, EXEC, True))

    def test_client_disconnect_is_not_proof(self):
        w = running(started())
        with self.assertRaises(WindowEvidenceError):
            w.observe_backend_terminal(
                BackendTerminalEvidence(
                    WINDOW, GPU, EXEC, TerminalKind.CLIENT_DISCONNECT
                )
            )
        self.assertIs(w.phase, Phase.MEDIA_RUNNING)

    def test_wrong_execution_terminal_fails(self):
        w = running(started())
        with self.assertRaises(WindowConflictError):
            w.observe_backend_terminal(
                BackendTerminalEvidence(
                    WINDOW, GPU, "exec-other", TerminalKind.BACKEND_TERMINAL
                )
            )
        self.assertFalse(w.report().terminal_proven)

    def test_terminal_before_launch_fails(self):
        w = gated(unloaded(drained(started())))
        with self.assertRaises(WindowPhaseError):
            w.observe_backend_terminal(
                BackendTerminalEvidence(
                    WINDOW, GPU, EXEC, TerminalKind.BACKEND_TERMINAL
                )
            )

    def test_release_requires_terminal_then_release(self):
        w = running(started())
        with self.assertRaises(WindowPhaseError):
            w.observe_media_release(MediaReleaseObservation(WINDOW, GPU, EXEC, True))

    def test_release_must_confirm_released(self):
        w = running(started())
        w.observe_backend_terminal(
            BackendTerminalEvidence(WINDOW, GPU, EXEC, TerminalKind.BACKEND_TERMINAL)
        )
        with self.assertRaises(WindowEvidenceError):
            w.observe_media_release(MediaReleaseObservation(WINDOW, GPU, EXEC, False))
        self.assertIs(w.phase, Phase.TERMINAL_PROVEN)

    def test_release_wrong_execution_fails(self):
        w = running(started())
        w.observe_backend_terminal(
            BackendTerminalEvidence(WINDOW, GPU, EXEC, TerminalKind.BACKEND_TERMINAL)
        )
        with self.assertRaises(WindowConflictError):
            w.observe_media_release(
                MediaReleaseObservation(WINDOW, GPU, "exec-other", True)
            )
        self.assertIs(w.phase, Phase.TERMINAL_PROVEN)

    def test_duplicate_terminal_evidence_is_rejected(self):
        w = running(started())
        stop_proven(w, gate=False)
        with self.assertRaises(WindowPhaseError):
            w.observe_backend_terminal(
                BackendTerminalEvidence(
                    WINDOW, GPU, EXEC, TerminalKind.BACKEND_TERMINAL
                )
            )
        self.assertIs(w.phase, Phase.MEDIA_STOP_PROVEN)

    def test_restore_before_full_stop_proof_fails(self):
        w = running(started())
        w.observe_backend_terminal(
            BackendTerminalEvidence(WINDOW, GPU, EXEC, TerminalKind.BACKEND_TERMINAL)
        )
        with self.assertRaises(WindowPhaseError):
            w.observe_restore(RestoreObservation(WINDOW, GPU, MODEL, REV, True))


class TestRestore(unittest.TestCase):
    def test_happy_restore_preserves_exact_pin(self):
        w = started()
        running(w)
        stop_proven(w)
        w.observe_restore(RestoreObservation(WINDOW, GPU, MODEL, REV, True))
        report = w.report()
        self.assertIs(w.phase, Phase.MODEL_RESTORED)
        self.assertTrue(report.restore_verified)
        self.assertEqual(report.prior_state, loaded_prior())
        self.assertTrue(report.release_ready)

    def test_terminal_and_release_do_not_replace_post_media_gate(self):
        w = running(started())
        stop_proven(w, gate=False)
        for owner, free in (
            ("another-worker", FREE),
            ("none", REQUIRED - 1),
            ("none", True),
            ("none", 2_000_000),
        ):
            with self.assertRaises(WindowEvidenceError):
                w.observe_gate(
                    GpuGateObservation(
                        WINDOW,
                        GPU,
                        owner,
                        free,
                        GatePurpose.AFTER_MEDIA,
                        "gate-after",
                        EXEC,
                    )
                )
            with self.assertRaises(WindowPhaseError):
                w.observe_restore(RestoreObservation(WINDOW, GPU, MODEL, REV, True))
        self.assertTrue(w.fence_held)
        gated(w)
        w.observe_restore(RestoreObservation(WINDOW, GPU, MODEL, REV, True))
        self.assertTrue(w.release().released)

    def test_pre_media_gate_cannot_be_reused_after_release(self):
        w = running(started())
        stop_proven(w, gate=False)
        for obs in (
            GpuGateObservation(WINDOW, GPU, "none", FREE),
            GpuGateObservation(
                WINDOW, GPU, "none", FREE, GatePurpose.AFTER_MEDIA, "gate-before", EXEC
            ),
            GpuGateObservation(
                WINDOW,
                GPU,
                "none",
                FREE,
                GatePurpose.AFTER_MEDIA,
                "gate-after",
                "other-execution",
            ),
        ):
            with self.assertRaises(WindowConflictError):
                w.observe_gate(obs)
            self.assertIs(w.phase, Phase.MEDIA_STOP_PROVEN)
            self.assertTrue(w.fence_held)
        gated(w)
        w.observe_restore(RestoreObservation(WINDOW, GPU, MODEL, REV, True))
        self.assertTrue(w.release().released)

    def test_restore_wrong_model_fails(self):
        w = started()
        running(w)
        stop_proven(w)
        with self.assertRaises(WindowConflictError):
            w.observe_restore(RestoreObservation(WINDOW, GPU, "other-model", REV, True))
        self.assertIs(w.phase, Phase.RESTORE_PERMITTED)

    def test_restore_wrong_revision_fails(self):
        w = started()
        running(w)
        stop_proven(w)
        with self.assertRaises(WindowConflictError):
            w.observe_restore(RestoreObservation(WINDOW, GPU, MODEL, "rev-1", True))

    def test_restore_not_ready_fails(self):
        w = started()
        running(w)
        stop_proven(w)
        with self.assertRaises(WindowEvidenceError):
            w.observe_restore(RestoreObservation(WINDOW, GPU, MODEL, REV, False))
        self.assertIs(w.phase, Phase.RESTORE_PERMITTED)

    def test_release_before_restore_is_refused(self):
        w = started()
        running(w)
        stop_proven(w)
        with self.assertRaises(WindowPhaseError):
            w.release()

    def test_release_after_restore_completes_window(self):
        w = started()
        running(w)
        stop_proven(w)
        w.observe_restore(RestoreObservation(WINDOW, GPU, MODEL, REV, True))
        report = w.release()
        self.assertIs(w.phase, Phase.RELEASED)
        self.assertTrue(report.released)
        self.assertFalse(report.admissions_blocked)
        self.assertFalse(report.authority_held)

    def test_release_only_once(self):
        w = started()
        running(w)
        stop_proven(w)
        w.observe_restore(RestoreObservation(WINDOW, GPU, MODEL, REV, True))
        w.release()
        with self.assertRaises(WindowPhaseError):
            w.release()


class TestPriorUnloadedPath(unittest.TestCase):
    def test_unloaded_prior_skips_unload_and_never_loads(self):
        w = started(unloaded_prior())
        drained(w)
        w.observe_never_loaded(NeverLoadedObservation(WINDOW, GPU, model_present=False))
        report = w.report()
        self.assertIs(w.phase, Phase.VERIFIED_UNLOADED)
        self.assertTrue(report.restore_verified)
        self.assertTrue(report.release_ready)
        # Restoring would violate the recorded pre-state.
        w2 = started(unloaded_prior())
        drained(w2)
        with self.assertRaises(WindowPhaseError):
            w2.observe_unload(UnloadObservation(WINDOW, GPU, MODEL, REV, True))

    def test_unloaded_configured_pin_is_preserved_and_not_loaded(self):
        prior = PriorModelState(False, MODEL, REV, True)
        w = started(prior)
        drained(w)
        gated(w)
        launched(w)
        stop_proven(w)
        w.observe_never_loaded(NeverLoadedObservation(WINDOW, GPU, model_present=False))
        self.assertEqual(w.report().prior_state, prior)
        self.assertTrue(w.release().released)

    def test_unloaded_prior_gate_allows_launch_path(self):
        w = started(unloaded_prior())
        drained(w)
        gated(w)
        launched(w)
        self.assertIs(w.phase, Phase.MEDIA_RUNNING)
        stop_proven(w)
        with self.assertRaises(WindowPhaseError):
            w.observe_restore(RestoreObservation(WINDOW, GPU, MODEL, REV, True))
        w.observe_never_loaded(NeverLoadedObservation(WINDOW, GPU, model_present=False))
        self.assertTrue(w.release().released)

    def test_unloaded_prior_release_after_verification(self):
        w = started(unloaded_prior())
        drained(w)
        w.observe_never_loaded(NeverLoadedObservation(WINDOW, GPU, model_present=False))
        report = w.release()
        self.assertTrue(report.released)

    def test_unloaded_prior_release_before_verification_is_refused(self):
        w = started(unloaded_prior())
        drained(w)
        with self.assertRaises(WindowPhaseError):
            w.release()

    def test_present_model_contradicts_unloaded_pre_state(self):
        w = started(unloaded_prior())
        drained(w)
        with self.assertRaises(WindowEvidenceError):
            w.observe_never_loaded(
                NeverLoadedObservation(WINDOW, GPU, model_present=True)
            )
        self.assertIs(w.phase, Phase.DRAINED)

    def test_never_loaded_wrong_window_fails(self):
        w = started(unloaded_prior())
        drained(w)
        with self.assertRaises(WindowConflictError):
            w.observe_never_loaded(
                NeverLoadedObservation("win-other", GPU, model_present=False)
            )
        self.assertIs(w.phase, Phase.DRAINED)

    def test_never_loaded_rejected_when_prior_loaded(self):
        w = started()
        with self.assertRaises(WindowPhaseError):
            w.observe_never_loaded(
                NeverLoadedObservation(WINDOW, GPU, model_present=False)
            )


class TestStaleAndOutOfOrder(unittest.TestCase):
    def test_error_hierarchy(self):
        for err in (WindowConflictError, WindowEvidenceError, WindowPhaseError):
            self.assertTrue(issubclass(err, FleetWindowError))

    def test_out_of_order_restore_before_stop(self):
        w = started()
        running(w)
        with self.assertRaises(WindowPhaseError):
            w.observe_restore(RestoreObservation(WINDOW, GPU, MODEL, REV, True))

    def test_gate_after_launch_is_rejected(self):
        w = running(started())
        with self.assertRaises(WindowPhaseError):
            w.observe_gate(GpuGateObservation(WINDOW, GPU, "none", FREE))

    def test_wrong_gpu_uuid_anywhere_fails_without_mutation(self):
        w = started()
        for call in (
            lambda: w.observe_drain(DrainObservation(WINDOW, "GPU-x", 0, 0)),
            lambda: w.observe_gate(GpuGateObservation(WINDOW, "GPU-x", "none", FREE)),
        ):
            with self.assertRaises(WindowConflictError):
                call()
        self.assertIs(w.phase, Phase.AUTHORIZED)

    def test_invalid_evidence_never_changes_events(self):
        w = started()
        before = w.report().accepted_events
        with self.assertRaises(WindowEvidenceError):
            w.observe_drain(DrainObservation(WINDOW, GPU, 3, 0))
        with self.assertRaises(WindowConflictError):
            w.observe_drain(DrainObservation("win-x", GPU, 0, 0))
        self.assertEqual(w.report().accepted_events, before)
        self.assertIs(w.phase, Phase.AUTHORIZED)


if __name__ == "__main__":
    unittest.main()

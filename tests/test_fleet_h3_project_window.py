"""Isolated tests for the project-preserving native-gated H3 window.

The end-to-end positive exercises the REAL bridge.project preview + apply +
resume with a fixture project runner and disposable FFmpeg test-pattern media
(no production material). Only the runner, the GPU/Strata hardware observations
and the project gate profile are simulated, at narrow edges; the window
orchestration, ledger, permissions and terminal verification run for real.

Negatives cover drift, false terminal, large file, closed gate, replay,
renamed-job claim, incorrect GPU and low RAM. An opt-in class checks the real
stored project code read-only (CESAR_TEST_H3_PROJECT).
"""

import hashlib
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import test_fleet  # noqa: F401  (installs the scripts directory on sys.path)
import fleet_node as node
import fleet_h3_project as bridge
import fleet_h3_project_window as pwin
from fleet_strata_native import Gate
from fleet_window_log import ManualWindow, status

GPU = "GPU-11111111-2222-3333-4444-555555555555"
OTHER_GPU = GPU[:-1] + "6"
SCRIPT_SHA = bridge.WGP
MODEL = "test-model"
WORKER_PID = 4242
LISTENER = (42, 100, (1, 2, "server"))
EXE = (3, 4, "strata")
INSTANCE = "e" * 32

# A disposable project runner. It reads the approved queue, generates one
# FFmpeg test-pattern MP4 at the declared raster/length/24 fps, writes the
# vendor render log and shot-checks receipt, and records each invocation.
RUNNER = r"""
import json, os, subprocess, sys
from pathlib import Path

def main():
    a = sys.argv[1:]
    settings = Path(a[0]); output = Path(a[1])
    raw = json.loads(settings.read_text())
    jobs = raw if isinstance(raw, list) else raw["jobs"]
    assert len(jobs) == 1, "fixture expects exactly one job"
    job = jobs[0]
    name = job["output_filename"]
    if not name.endswith(".mp4"):
        name += ".mp4"
    frames = int(job["video_length"])
    res = job["resolution"]
    out_path = output / name
    output.mkdir(parents=True, exist_ok=True)
    with open(output.parent / "fixture-render-calls.log", "a") as handle:
        handle.write("render\n")
    mode = ""
    break_file = output.parent / "fixture-break"
    if break_file.exists():
        mode = break_file.read_text().strip()
    gen_res, gen_frames = res, frames
    if mode == "frames":
        gen_frames = frames + 1
    elif mode == "vae704" and res == "1280x720":
        gen_res = "1280x704"
    elif mode == "vawrong" and res == "1280x720":
        gen_res = "1280x640"
    duration = gen_frames / 24.0
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=%s:rate=24:duration=%r" % (gen_res, duration),
        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
        "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest", str(out_path),
    ], check=True)
    if mode == "extra":
        (output / "stray.txt").write_text("unexpected")
    log_dir = output.parent / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    if mode == "log":
        summary = "Queue completed: 0/1 tasks in 0.1s"
    else:
        summary = "Queue completed: 1/1 tasks in 0.1s"
    (log_dir / (output.name + "-render.log")).write_text(
        "  Task 1 completed\n" + summary + "\n")
    if mode != "nocheck":
        (log_dir / (output.name + "-shot-checks.json")).write_text(
            json.dumps({"cards": {}, "checks": []}))
    print("fixture runner done")

main()
"""


class ProjectWindowCase(unittest.TestCase):
    """Shared fixture: temp project, seeded ledger, synthetic hardware."""

    resolution = "256x256"
    frames = 107
    artifact = "shot-01"
    break_mode = None

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.song = self.root / "songs/demo"
        (self.song / "scratchpad/cesar").mkdir(parents=True)
        for name in (
            "scratchpad/cesar/state.json",
            "lock.json",
            "queue.json",
            "lora.json",
            "cards.json",
            "proof.json",
        ):
            (self.song / name).write_bytes(b"{}")
        self.write_queue()
        self.state_dir = self.root / "private-state"
        self.state_dir.mkdir(mode=0o700)
        self.output_dir = self.song / "scratchpad/test-output"
        self.ledger = self.root / "ledger"
        self.ledger.mkdir(mode=0o700)
        self.request = self.root / "request.json"
        self.row = dict(
            version=1,
            job="trial",
            gpu=GPU,
            song="demo",
            lock="lock.json",
            settings="queue.json",
            output="scratchpad/test-output",
            cpu_workers=1,
            config=str(self.song),
            lora_config=str(self.song / "lora.json"),
            previs_id="a" * 64,
            proof_manifest="proof.json",
            shot_cards="cards.json",
        )
        self.request.write_text(json.dumps(self.row))

        self.runtime = self.root / "runtime"
        (self.runtime / ".venv").mkdir(parents=True)
        self.runner = self.root / "run_h3_queue_fixture.py"
        self.runner.write_text(RUNNER)
        self.runner.chmod(0o700)

        self.seed_ledger()
        self.gate = Gate(self.ledger, GPU)
        self.model_state = "loaded"
        self.actions = []
        self.calls = []
        self.extra_pid = False
        self.lose = None
        outer = self

        class Client:
            origin = "http://127.0.0.1:12345"
            port = 12345

            def __init__(self, *args):
                pass

            def call(self, path, token=None):
                outer.calls.append(path)
                if token:
                    fd, control = outer.gate._enter("POST", path, token)
                    assert control and fd is None
                    outer.actions.append(path)
                    if path == "/unload?wait=10":
                        outer.model_state = "unloaded"
                    elif path == "/load":
                        outer.model_state = "loaded"
                    else:
                        raise AssertionError(path)
                    if outer.lose == path:
                        raise TimeoutError("uncertain response")
                    return {}
                if path == "/cesar/fleet/status":
                    return outer.gate.status()
                if path == "/v1/models":
                    return {
                        "data": [{"id": MODEL, "status": {"value": outer.model_state}}]
                    }
                if path == "/v1/telemetry":
                    return dict(
                        instance=dict(id=INSTANCE, state="ready"),
                        work=dict(
                            admission_reserved=0,
                            requests_omitted=0,
                            queued=0,
                            active=0,
                            waiting=None,
                            requests=[],
                        ),
                    )
                raise AssertionError(path)

        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "CESAR_STRATA_URL": "http://127.0.0.1:12345",
                    "CESAR_STRATA_KEY": "test-key",
                },
            )
        )
        self.enterContext(patch.object(pwin, "Client", Client))
        self.enterContext(patch.object(pwin, "listener", return_value=LISTENER))
        self.enterContext(
            patch.object(pwin, "resident_identity", return_value=(LISTENER, EXE))
        )
        self.enterContext(patch.object(pwin, "_system_ram_mib", return_value=131072))

        def sample():
            pids = (
                [WORKER_PID]
                if self.model_state == "loaded"
                else ([777] if self.extra_pid else [])
            )
            return dict(
                gpus={
                    GPU: dict(
                        name="card",
                        total_mib=16384,
                        free_mib=15968,
                        util_pct=0,
                        pids=pids,
                        ticket=None,
                    )
                }
            )

        self.sample_fn = sample
        self.enterContext(patch.object(node, "sample", side_effect=lambda: sample()))
        self.enterContext(
            patch.object(
                bridge,
                "_profile",
                return_value=(
                    str(self.runner),
                    (str(self.runtime), str(self.runtime / ".venv/bin/python")),
                ),
            )
        )

    def seed_ledger(self):
        window = ManualWindow(self.ledger, GPU, "b" * 32, "c" * 64)
        for stage in (
            "unload_intent",
            "unloaded",
            "not_submitted",
            "resources_free",
            "restore_intent",
            "restored",
        ):
            window.record(stage)

    def write_queue(self):
        job = dict(
            model_type="minimax_h3_ref2va",
            image_mode=0,
            output_filename=self.artifact,
            video_length=self.frames,
            resolution=self.resolution,
            num_inference_steps=2,
            seed=7,
            prompt="a synthetic test",
            fps=24,
        )
        (self.song / "queue.json").write_text(json.dumps([job]))

    def set_break(self, mode):
        (self.song / "scratchpad" / "fixture-break").write_text(mode)

    def calls_log(self):
        path = self.song / "scratchpad" / "fixture-render-calls.log"
        if not path.is_file():
            return 0
        return len(path.read_text().splitlines())

    def call(
        self,
        gpu=GPU,
        script=SCRIPT_SHA,
        runtime=None,
        output=None,
        floor=15640,
        model=MODEL,
        **kwargs,
    ):
        return pwin.run_project_window(
            self.root,
            self.request,
            self.state_dir,
            output if output is not None else self.output_dir,
            self.ledger,
            gpu,
            model,
            script,
            runtime if runtime is not None else str(self.runtime),
            restore_floor_mib=floor,
            **kwargs,
        )

    def preview_digest(self):
        return self.call()["request_digest"]

    def apply(self):
        return self.call(apply=True, expect_sha256=self.preview_digest())


class TestProjectWindowPreview(ProjectWindowCase):
    def test_preview_is_offline_and_does_not_mutate(self):
        result = self.call()
        self.assertEqual(result["state"], "preview")
        self.assertEqual(result["artifact"], "shot-01.mp4")
        self.assertTrue(pwin.DIGEST.fullmatch(result["request_digest"]))
        # No state mutation, no service calls, no runner launch.
        self.assertEqual(list(self.state_dir.iterdir()), [])
        self.assertEqual(self.calls, [])
        self.assertEqual(self.calls_log(), 0)


class TestProjectWindowEndToEnd(ProjectWindowCase):
    def test_preview_apply_resume_single_call_and_restore(self):
        preview = self.call()
        self.assertEqual(preview["state"], "preview")
        self.assertEqual(self.calls, [])

        report = self.call(apply=True, expect_sha256=preview["request_digest"])
        self.assertEqual(report["state"], "verified", report)
        self.assertTrue(report["restored_verified"])
        self.assertTrue(report["terminal_verified"])
        # The runner was invoked exactly once and the model restored once.
        self.assertEqual(self.calls_log(), 1)
        self.assertEqual(self.actions, ["/unload?wait=10", "/load"])
        self.assertFalse(status(self.ledger, GPU)["fenced"])
        # The sole expected MP4 exists with a streaming hash.
        out = self.output_dir / "shot-01.mp4"
        self.assertTrue(out.is_file())
        digest = hashlib.sha256(out.read_bytes()).hexdigest()
        self.assertEqual(report["sha256"], digest)
        self.assertNotEqual(digest, hashlib.sha256(b"").hexdigest())

        # Resume is offline: no new service calls and no new runner launch.
        self.calls.clear()
        resumed = self.call(resume=True)
        self.assertEqual(resumed["state"], "verified", resumed)
        self.assertTrue(resumed["restored_verified"])
        self.assertTrue(resumed["terminal_verified"])
        self.assertEqual(self.calls, [])
        self.assertEqual(self.calls_log(), 1)

        # A replay after a recorded window is refused.
        with self.assertRaises(ValueError):
            self.call(apply=True, expect_sha256=preview["request_digest"])
        self.assertEqual(self.calls_log(), 1)


class TestProjectWindowResumeBinding(ProjectWindowCase):
    def test_resume_rejects_changed_handoff_and_invocation_without_dispatch(self):
        report = self.apply()
        self.assertEqual(report["state"], "verified", report)
        self.calls.clear()
        original = self.request.read_bytes()
        self.request.write_text(json.dumps({**self.row, "cpu_workers": 2}))
        with self.assertRaises(ValueError):
            self.call(resume=True)
        self.request.write_bytes(original)
        for change in (
            dict(output=self.root / "other-output"),
            dict(runtime=str(self.root / "other-runtime")),
            dict(model="other-model"),
            dict(floor=16000),
            dict(expect_sha256="0" * 64),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.call(resume=True, **change)
        with patch.dict(os.environ, CESAR_STRATA_URL="http://127.0.0.1:12346"):
            with self.assertRaises(ValueError):
                self.call(resume=True)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.calls_log(), 1)

    def test_resume_uses_saved_binding_without_credentials_or_output_absent_plan(self):
        digest = self.preview_digest()
        self.assertEqual(
            self.call(apply=True, expect_sha256=digest)["state"], "verified"
        )
        self.calls.clear()
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(
                pwin,
                "Client",
                side_effect=AssertionError("resume constructed service client"),
            ),
            patch.object(
                bridge,
                "_plan",
                side_effect=AssertionError("resume recomputed output-absent plan"),
            ),
            patch.object(
                pwin,
                "_capacity_preflight",
                side_effect=AssertionError("resume probed capacity"),
            ),
        ):
            result = self.call(resume=True, expect_sha256=digest)
        self.assertEqual(result["state"], "verified", result)
        self.assertEqual(result["request_digest"], digest)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.calls_log(), 1)

    def test_changed_or_missing_binding_refuses_saved_result(self):
        self.assertEqual(self.apply()["state"], "verified")
        path = self.state_dir / "trial.project-window.binding.json"
        saved = json.loads(path.read_text())
        saved["model"] = "other-model"
        path.write_text(json.dumps(saved))
        self.calls.clear()
        with self.assertRaises(ValueError):
            self.call(resume=True)
        path.unlink()
        with self.assertRaises(ValueError):
            self.call(resume=True)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.calls_log(), 1)


class TestProjectWindowLargeFile(ProjectWindowCase):
    resolution = "1280x720"
    frames = 226  # 17*13+5, native H3 length above the 4 MiB hash threshold
    artifact = "big-shot"

    def test_large_file_uses_streaming_hash_not_empty(self):
        out = self.output_dir / "big-shot.mp4"
        report = self.apply()
        self.assertEqual(report["state"], "verified", report)
        self.assertGreater(out.stat().st_size, 4 * 1024 * 1024)
        streaming = hashlib.sha256(out.read_bytes()).hexdigest()
        self.assertEqual(report["sha256"], streaming)
        self.assertNotEqual(report["sha256"], hashlib.sha256(b"").hexdigest())


class TestProjectWindowRaster(ProjectWindowCase):
    resolution = "1280x720"
    frames = 107
    artifact = "raster-shot"

    def test_documented_704_return_is_allowed(self):
        self.set_break("vae704")
        report = self.apply()
        self.assertEqual(report["state"], "verified", report)

    def test_undocumented_raster_is_refused(self):
        self.set_break("vawrong")
        report = self.apply()
        self.assertEqual(report["state"], "uncertain", report)
        self.assertEqual(self.actions, ["/unload?wait=10"])
        self.assertTrue(status(self.ledger, GPU)["fenced"])


class TestProjectWindowFalseTerminal(ProjectWindowCase):
    def test_extra_output_refuses_and_fences(self):
        self.set_break("extra")
        report = self.apply()
        self.assertEqual(report["state"], "uncertain", report)
        self.assertFalse(report["terminal_verified"])
        self.assertEqual(self.calls_log(), 1)
        self.assertEqual(self.actions, ["/unload?wait=10"])
        self.assertTrue(status(self.ledger, GPU)["fenced"])

    def test_failed_vendor_summary_refuses(self):
        self.set_break("log")
        report = self.apply()
        self.assertEqual(report["state"], "uncertain", report)
        self.assertEqual(self.actions, ["/unload?wait=10"])

    def test_missing_shot_checks_refuses(self):
        self.set_break("nocheck")
        report = self.apply()
        self.assertEqual(report["state"], "uncertain", report)

    def test_wrong_frame_count_refuses(self):
        self.set_break("frames")
        report = self.apply()
        self.assertEqual(report["state"], "uncertain", report)


class TestProjectWindowDrift(ProjectWindowCase):
    def test_changed_pinned_input_refuses_apply(self):
        digest = self.preview_digest()
        (self.song / "lock.json").write_text("changed")
        with self.assertRaises(ValueError):
            self.call(apply=True, expect_sha256=digest)
        self.assertEqual(self.calls_log(), 0)

    def test_changed_request_refuses_apply(self):
        digest = self.preview_digest()
        self.row["cpu_workers"] = 2
        self.request.write_text(json.dumps(self.row))
        with self.assertRaises(ValueError):
            self.call(apply=True, expect_sha256=digest)
        self.assertEqual(self.calls_log(), 0)


class TestProjectWindowClosedGate(ProjectWindowCase):
    def test_fenced_ledger_refuses_before_unload(self):
        window = ManualWindow(self.ledger, GPU, "d" * 32, "c" * 64)
        window.record("unload_intent")
        report = self.apply()
        self.assertEqual(report["state"], "error", report)
        self.assertEqual(self.actions, [])
        self.assertEqual(self.calls_log(), 0)


class TestProjectWindowRenamedJobClaim(ProjectWindowCase):
    def test_same_work_under_renamed_job_is_claimed(self):
        first = self.apply()
        self.assertEqual(first["state"], "verified", first)
        # Clean the produced output and vendor logs so a re-run is reachable;
        # the stable work claim (keyed by work digest, not job name) survives.
        shutil.rmtree(self.output_dir)
        shutil.rmtree(self.song / "scratchpad" / "logs")
        # A different job name over the same work hits the stable claim.
        self.row["job"] = "renamed"
        self.request.write_text(json.dumps(self.row))
        digest = self.preview_digest()
        with self.assertRaises(ValueError) as ctx:
            self.call(apply=True, expect_sha256=digest)
        self.assertIn("claimed", str(ctx.exception))
        self.assertEqual(self.calls_log(), 1)


class TestProjectWindowGpuAndCapacity(ProjectWindowCase):
    def test_declared_gpu_must_equal_handoff_gpu(self):
        with self.assertRaises(ValueError):
            self.call(gpu=OTHER_GPU)

    def test_wrong_gpu_sample_refuses_launch(self):
        digest = self.preview_digest()
        device = dict(
            name="card",
            total_mib=16384,
            free_mib=15968,
            util_pct=0,
            pids=[],
            ticket=None,
        )
        with patch.object(
            node, "sample", side_effect=lambda: dict(gpus={OTHER_GPU: device})
        ):
            report = self.call(apply=True, expect_sha256=digest)
        self.assertEqual(report["state"], "error", report)
        self.assertEqual(self.calls_log(), 0)

    def test_low_system_ram_refuses_before_unload(self):
        digest = self.preview_digest()
        with patch.object(pwin, "_system_ram_mib", return_value=65536):
            report = self.call(apply=True, expect_sha256=digest)
        self.assertEqual(report["state"], "error", report)
        self.assertEqual(self.actions, [])
        self.assertEqual(self.calls_log(), 0)

    def test_ticketed_gpu_refuses(self):
        digest = self.preview_digest()
        device = dict(
            name="card",
            total_mib=16384,
            free_mib=15968,
            util_pct=0,
            pids=[],
            ticket="0" * 32,
        )
        with patch.object(node, "sample", side_effect=lambda: dict(gpus={GPU: device})):
            report = self.call(apply=True, expect_sha256=digest)
        self.assertEqual(report["state"], "error", report)
        self.assertEqual(self.calls_log(), 0)


class TestProjectWindowValidation(ProjectWindowCase):
    def test_restore_floor_below_minimum_refused(self):
        with self.assertRaises(ValueError):
            self.call(floor=13000)

    def test_runtime_must_match_resolved_project_runtime(self):
        with self.assertRaises(ValueError):
            self.call(runtime=str(self.root / "other-runtime"))

    def test_script_pin_must_equal_project_wgp_pin(self):
        with self.assertRaises(ValueError):
            self.call(script="0" * 64)

    def test_output_dir_must_equal_canonical_path(self):
        with self.assertRaises(ValueError):
            self.call(output=self.root / "wrong-output")

    def test_apply_and_resume_mutually_exclusive(self):
        with self.assertRaises(ValueError):
            self.call(apply=True, resume=True)

    def test_missing_shot_cards_refused(self):
        del self.row["shot_cards"]
        self.request.write_text(json.dumps(self.row))
        with self.assertRaises(ValueError):
            self.call()


@unittest.skipUnless(
    os.environ.get("CESAR_TEST_H3_PROJECT"), "opt-in real project code (read-only)"
)
class RealProjectCompatibility(unittest.TestCase):
    def test_real_project_profile_and_pins(self):
        project = Path(os.environ["CESAR_TEST_H3_PROJECT"]).resolve(strict=True)
        runner, (runtime, python) = bridge._profile(project)
        self.assertTrue(runner.is_file())
        self.assertTrue(Path(runtime).is_dir())
        self.assertTrue(Path(python).is_file())
        self.assertEqual(
            bridge.GATES,
            "b2d5533d2182c3501f9d9c0ddaab60b98dcba6a9b238425bfb0ec14c6620048d",
        )
        self.assertEqual(
            bridge.WGP,
            "47442e8ab41660552b856377e76669afe09070c0491bd1e0560ae6642beac1dc",
        )
        self.assertEqual(
            bridge.HANDLER,
            "dbe5698db0a1bb7c4848499e65acace90913c73050267d2de3bcedc7c5bc3bc6",
        )
        self.assertEqual(pwin.RESTORE_FLOOR_MIN, 15640)
        self.assertEqual(pwin.MAX_RAM_GIB, 95)


if __name__ == "__main__":
    unittest.main()

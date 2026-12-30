"""Direct H3 dispatch boundary; all backend, GPU and decoder I/O is simulated."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_fleet  # noqa: F401 (script import path)
import fleet_h3_direct as h3
from fleet_artifact import create_private
from fleet_state import PrivateDirectory

GPU = "GPU-11111111-2222-3333-4444-555555555555"


class DirectH3(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.runtime = self.root / "runtime"
        (self.runtime / ".venv/bin").mkdir(parents=True)
        (self.runtime / "ckpts").mkdir()
        (self.runtime / "wgp.py").write_bytes(b"synthetic pinned script")
        interpreter = self.runtime / ".venv/bin/python"
        interpreter.write_bytes(b"synthetic interpreter")
        interpreter.chmod(0o700)
        self.pin = hashlib.sha256((self.runtime / "wgp.py").read_bytes()).hexdigest()
        self.state = self.root / "state"
        self.output = self.root / "output"
        for path in (self.state, self.output):
            path.mkdir(mode=0o700)
        self.request = self.root / "approved.json"
        self.row = json.loads(
            (Path(__file__).parent / "fixtures/fleet_h3_request.json").read_text()
        )[0]
        self.row["prompt"] = "private synthetic text"
        self.request.write_text(json.dumps(self.row))
        self.device = dict(
            name="synthetic",
            total_mib=16384,
            free_mib=16000,
            util_pct=0,
            pids=[],
            ticket=None,
        )
        self.report = {"gpus": {GPU: self.device}}
        self.body = b"synthetic-video-bytes"
        self.calls = []
        self.observation = dict(state="completed", started=True)
        self.enterContext(patch.object(h3, "_memory", return_value=60000))

        def execute(runtime, work, gpu, timeout, script_digest, body):
            self.assertEqual(script_digest, self.pin)
            self.assertEqual(body, (work / "request.json").read_bytes())
            self.calls.append((runtime, gpu, timeout))
            if self.observation["state"] == "completed":
                with PrivateDirectory(work / "output") as guard:
                    create_private(guard, self.row["output_filename"], self.body)
            return self.observation.copy()

        self.execute = self.enterContext(
            patch.object(h3, "_execute", side_effect=execute)
        )

        def verify(work, name, expected=None, request_body=None):
            self.assertEqual((work / "request.json").read_bytes(), request_body)
            data = (work / "output" / name).read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if expected is not None and expected != digest:
                raise ValueError("changed synthetic artifact")
            return data, dict(artifact=name, sha256=digest, size=len(data))

        self.verify = self.enterContext(patch.object(h3, "_verify", side_effect=verify))

    def call(self, **kwargs):
        return h3.run_h3(
            self.runtime,
            self.pin,
            GPU,
            "job",
            self.request,
            self.state,
            self.output,
            sample=lambda: self.report,
            **kwargs,
        )

    def test_preview_no_worker_or_state(self):
        result = self.call()
        self.assertEqual(result["state"], "preview")
        self.assertEqual(list(self.state.iterdir()), [])
        self.assertEqual(self.calls, [])

    def test_apply_then_resume_never_relaunches(self):
        first = self.call(apply=True)
        self.assertEqual(first["state"], "verified")
        self.assertTrue(first["started"])
        self.assertEqual(first["admission"], "not_assessed")
        self.assertFalse(first["reserved"])
        second = self.call(resume=True)
        self.assertEqual(second["state"], "verified")
        self.assertFalse(second["started"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(
            (self.output / self.row["output_filename"]).stat().st_mode & 0o777, 0o600
        )
        self.assertNotIn("private synthetic text", json.dumps(first))
        self.assertNotIn(str(self.root), json.dumps(first))
        self.assertNotIn(GPU, json.dumps(first))

    def test_lost_terminal_receipt_fences_and_never_replays(self):
        original = h3.create_private

        def fail_receipt(guard, name, body):
            if name.endswith(".terminal.json"):
                raise OSError("synthetic")
            return original(guard, name, body)

        with patch.object(h3, "create_private", side_effect=fail_receipt):
            self.assertEqual(self.call(apply=True)["state"], "uncertain")
        for mode in (dict(apply=True), dict(resume=True), {}):
            self.assertEqual(self.call(**mode)["state"], "uncertain")
        self.assertEqual(len(self.calls), 1)
        self.assertFalse((self.output / self.row["output_filename"]).exists())

    def test_unknown_execution_does_not_publish_or_relaunch(self):
        self.observation = dict(state="uncertain", started=True)
        self.assertEqual(self.call(apply=True)["state"], "uncertain")
        self.assertEqual(self.call(resume=True)["state"], "uncertain")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_terminal_failure_is_not_success(self):
        self.observation = dict(state="failed", started=True)
        result = self.call(apply=True)
        self.assertEqual(result["state"], "failed")
        self.assertIn("error", result)
        self.assertEqual(self.call(resume=True)["state"], "failed")

    def test_rejection_is_not_success_and_never_replayed(self):
        self.observation = dict(state="rejected", started=False)
        self.assertEqual(self.call(apply=True)["state"], "rejected")
        self.assertEqual(self.call(resume=True)["state"], "rejected")
        self.assertEqual(len(self.calls), 1)

    def test_copied_state_cannot_settle_another_job(self):
        self.call(apply=True)
        for suffix in ("intent.json", "terminal.json", "work"):
            (self.state / f"job.{suffix}").rename(self.state / f"other.{suffix}")
        result = h3.run_h3(
            self.runtime,
            self.pin,
            GPU,
            "other",
            self.request,
            self.state,
            self.output,
            resume=True,
        )
        self.assertEqual(result["state"], "error")
        self.assertEqual(len(self.calls), 1)

    def test_receipt_cannot_claim_completion_without_launch(self):
        self.call(apply=True)
        path = self.state / "job.terminal.json"
        record = json.loads(path.read_text())
        record["started"] = False
        path.write_text(json.dumps(record))
        self.assertEqual(self.call(resume=True)["state"], "error")
        self.assertEqual(self.verify.call_count, 2)

    def test_same_id_request_drift_refuses_dispatch(self):
        self.observation = dict(state="uncertain", started=True)
        self.call(apply=True)
        self.row["seed"] += 1
        self.request.write_text(json.dumps(self.row))
        self.assertEqual(self.call(resume=True)["state"], "error")
        self.assertEqual(len(self.calls), 1)

    def test_busy_unknown_or_reserved_gpu_rejects_before_intent(self):
        for update in (dict(pids=[123]), dict(ticket="a" * 32), dict(free_mib=12000)):
            old = self.device.copy()
            self.device.update(update)
            self.assertEqual(self.call(apply=True)["state"], "unavailable")
            self.device.clear()
            self.device.update(old)
        self.report = {"error": "unknown"}
        self.assertEqual(self.call(apply=True)["state"], "unavailable")
        self.assertEqual(self.calls, [])
        self.assertEqual(list(self.state.iterdir()), [])

    def test_existing_output_not_overwritten(self):
        target = self.output / self.row["output_filename"]
        target.write_bytes(b"preserve")
        target.chmod(0o600)
        self.assertEqual(self.call(apply=True)["state"], "error")
        self.assertEqual(target.read_bytes(), b"preserve")
        self.assertEqual(self.calls, [])

    def test_changed_saved_artifact_rejects_resume(self):
        self.call(apply=True)
        (self.state / "job.work/output" / self.row["output_filename"]).write_bytes(
            b"corrupt"
        )
        self.assertEqual(self.call(resume=True)["state"], "error")
        self.assertEqual(len(self.calls), 1)

    def test_resume_saved_return_does_not_require_runtime(self):
        self.call(apply=True)
        (self.output / self.row["output_filename"]).unlink()
        (self.runtime / "wgp.py").unlink()
        self.assertEqual(self.call(resume=True)["state"], "verified")
        self.assertEqual(len(self.calls), 1)

    def test_same_job_concurrency_dispatches_once(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.call(apply=True), (1, 2)))
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(any(r["state"] == "verified" for r in results))

    def test_pin_drift_is_rejected_before_dispatch(self):
        (self.runtime / "wgp.py").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.call(apply=True)
        self.assertEqual(self.calls, [])

    def test_profile_rejects_paths_substitution_and_bad_bounds(self):
        for change in (
            dict(audio_guide="private.wav"),
            dict(model_type="other"),
            dict(config="int8,mt"),
            dict(video_length=True),
            dict(video_length=108),
            dict(seed=2**32),
            dict(num_inference_steps=21),
            dict(resolution="1024x768"),
            dict(output_filename="../escape.mp4"),
            dict(prompt_enhancer="cloud"),
            dict(prompt="one\n\ntwo"),
            dict(prompt="one\n#!PROMPT!:hidden"),
            dict(prompt="one\nQueue completed: 1/1 tasks in 1.0s"),
            dict(prompt="!enhanced!\nother"),
            dict(prompt="[/frames 124] one"),
            dict(prompt=" " * 4096 + "x"),
        ):
            self.request.write_text(json.dumps({**self.row, **change}))
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.call(apply=True)
        self.assertEqual(self.calls, [])

    def test_single_job_list_is_accepted_without_changing_snapshot(self):
        one, _ = h3.profile(self.request)
        self.request.write_text(json.dumps([self.row]))
        two, _ = h3.profile(self.request)
        self.assertEqual(one, two)

    def test_corrupted_terminal_receipt_rejected_without_relaunch(self):
        self.call(apply=True)
        p = self.state / "job.terminal.json"
        record = json.loads(p.read_text())
        record["version"] = True
        p.write_text(json.dumps(record))
        self.assertEqual(self.call(resume=True)["state"], "error")
        self.assertEqual(len(self.calls), 1)

    def test_publish_failure_can_resume_saved_result_without_relaunch(self):
        original = h3.create_private

        def fail_output(guard, name, data):
            if name.endswith(".mp4"):
                raise OSError("synthetic")
            return original(guard, name, data)

        with patch.object(h3, "create_private", side_effect=fail_output):
            self.assertEqual(self.call(apply=True)["state"], "error")
        self.assertTrue((self.state / "job.terminal.json").exists())
        self.assertEqual(self.call(resume=True)["state"], "verified")
        self.assertEqual(len(self.calls), 1)

    def test_execution_exception_does_not_claim_never_started(self):
        self.execute.side_effect = OSError("synthetic uncertain reply")
        result = self.call(apply=True)
        self.assertEqual(result["state"], "uncertain")
        self.assertIsNone(result["started"])
        self.assertEqual(self.call(resume=True)["state"], "uncertain")

    def test_cli_preview_is_offline_and_redacted(self):
        script = Path(__file__).parents[1] / "skills/cesar-hybrid/scripts/fleet.py"
        command = [
            sys.executable,
            "-B",
            str(script),
            "media",
            "h3-generate",
            "--runtime",
            str(self.runtime),
            "--script-sha256",
            self.pin,
            "--gpu",
            GPU,
            "--job",
            "job",
            "--request",
            str(self.request),
            "--state-dir",
            str(self.state),
            "--output-dir",
            str(self.output),
        ]
        result = subprocess.run(command, capture_output=True, text=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["state"], "preview")
        self.assertNotIn("private synthetic text", result.stdout)
        self.assertNotIn(str(self.root), result.stdout)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_invalid_mode_and_timeout(self):
        for mode in (
            dict(apply=True, resume=True),
            dict(timeout=True),
            dict(timeout=1801),
        ):
            with self.assertRaises(ValueError):
                self.call(**mode)


class NativeBoundary(unittest.TestCase):
    def test_real_verifier_checks_requested_frames_and_dimensions(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "output").mkdir(mode=0o700)
            row = json.loads(
                (Path(__file__).parent / "fixtures/fleet_h3_request.json").read_text()
            )[0]
            body = h3._encode([row])
            with PrivateDirectory(work) as guard:
                create_private(guard, "request.json", body)
            video = b"0000ftyp synthetic staged mp4 bytes"
            with PrivateDirectory(work / "output") as guard:
                create_private(guard, row["output_filename"], video)
            report = dict(
                streams=[
                    dict(
                        codec_type="video",
                        width=256,
                        height=256,
                        nb_frames="107",
                        nb_read_frames="107",
                    ),
                    dict(codec_type="audio", nb_read_frames="143"),
                ],
                format=dict(duration="4.558"),
            )

            def run(args, **kwargs):
                self.assertIn("mov", args)
                self.assertIn("-protocol_whitelist", args)
                if args[0].endswith("ffmpeg"):
                    self.assertIn("-xerror", args)
                else:
                    self.assertIn("-count_frames", args)
                return SimpleNamespace(
                    stdout=json.dumps(report).encode(), stderr=b"", returncode=0
                )

            with (
                patch.object(
                    h3.shutil,
                    "which",
                    side_effect=lambda tool, **kwargs: "/usr/bin/" + tool,
                ),
                patch.object(h3.subprocess, "run", side_effect=run) as backend,
            ):
                saved, artifact = h3._verify(
                    work, row["output_filename"], request_body=body
                )
                self.assertEqual(saved, video)
                self.assertEqual(artifact["sha256"], hashlib.sha256(video).hexdigest())
                self.assertEqual(backend.call_count, 2)
                for index, count in ((0, "106"), (1, "0")):
                    with (
                        patch.dict(report["streams"][index], nb_read_frames=count),
                        self.assertRaises(ValueError),
                    ):
                        h3._verify(work, row["output_filename"], request_body=body)
                report["streams"][0]["nb_frames"] = "106"
                with self.assertRaises(ValueError):
                    h3._verify(work, row["output_filename"], request_body=body)
                report["streams"] = []
                with self.assertRaises(ValueError):
                    h3._verify(work, row["output_filename"], request_body=body)

    def test_exact_single_summary_and_exit_must_agree(self):
        ok = "Queue completed: 1/1 tasks in 38.3s"
        for text in (
            ok + " (1 skipped)",
            ok + " extra",
            ok + "\n" + ok,
            "[ERROR] synthetic\n" + ok,
            ok + "\nQueue completed: 0/2 tasks",
            "Queue completed: 1/1 tasks",
        ):
            self.assertEqual(h3._terminal(0, text), "uncertain")
        self.assertEqual(h3._terminal(0, ok), "completed")
        self.assertEqual(
            h3._terminal(0, "Queue completed: 1/1 tasks in 2m 06s"), "completed"
        )
        self.assertEqual(h3._terminal(1, ok), "uncertain")
        self.assertEqual(h3._terminal(1, ok.replace("1/1", "0/1")), "failed")

    def test_low_memory_aborts_own_group_only_and_discards_marker(self):
        from unittest.mock import Mock

        proc = Mock(pid=123456, returncode=0)
        proc.poll.return_value = None
        proc.wait.side_effect = [subprocess.TimeoutExpired("worker", 20), 0]
        with (
            TemporaryDirectory() as tmp,
            patch.object(h3.subprocess, "Popen", return_value=proc),
            patch.object(h3, "_memory", return_value=11999),
            patch.object(h3.os, "killpg") as kill,
        ):
            _, text = h3._worker(["synthetic"], Path(tmp), {}, Path(tmp) / "log", 5)
            self.assertIsNone(text)
            self.assertEqual(
                [call.args for call in kill.call_args_list],
                [(proc.pid, h3.signal.SIGTERM), (proc.pid, h3.signal.SIGKILL)],
            )

    def test_fixed_command_env_and_false_exit_success(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name in ("config", "output"):
                (work / name).mkdir(mode=0o700)
            body = b"synthetic request"
            with PrivateDirectory(work) as guard:
                create_private(guard, "request.json", body)

            def popen(args, **kwargs):
                self.assertIn("--offline", args)
                self.assertNotIn("shell", kwargs)
                self.assertEqual(kwargs["env"]["CUDA_VISIBLE_DEVICES"], GPU)
                self.assertEqual(kwargs["env"]["_WANGP_LAUNCH_CHILD"], "initial")
                if "--dry-run" in args:
                    kwargs["stdout"].write(
                        b"[DRY-RUN] Validation complete. 1/1 task(s) valid."
                    )
                else:
                    kwargs["stdout"].write(b"No terminal evidence")
                self.assertTrue(kwargs["start_new_session"])
                return SimpleNamespace(pid=123456, poll=lambda: 0, returncode=0)

            sample = dict(
                gpus={
                    GPU: dict(
                        name="synthetic",
                        total_mib=16384,
                        free_mib=16000,
                        util_pct=0,
                        pids=[],
                        ticket=None,
                    )
                }
            )
            with (
                patch.object(h3, "_runtime") as runtime_check,
                patch.object(h3.subprocess, "Popen", side_effect=popen) as launch,
                patch.object(h3.node, "sample", return_value=sample),
                patch.object(h3, "_memory", return_value=60000),
            ):
                args = (Path("/synthetic/runtime"), work, GPU, 1, "pin", body)
                result = h3._execute(*args)
                self.assertEqual(result["state"], "uncertain")
                self.assertEqual(launch.call_count, 2)
                runtime_check.assert_called_once_with(args[0], "pin")
                with patch.object(
                    h3,
                    "_worker",
                    return_value=(
                        0,
                        "[DRY-RUN] Validation complete. 1/1 task(s) valid.",
                    ),
                ) as worker:
                    (work / "request.json").write_bytes(b"drift")
                    with self.assertRaises(ValueError):
                        h3._execute(*args)
                    worker.assert_called_once()
                    worker.reset_mock()
                    worker.return_value = (0, "1/1 task(s) valid.")
                    self.assertEqual(h3._execute(*args)["state"], "rejected")
                    worker.assert_called_once()


if __name__ == "__main__":
    unittest.main()

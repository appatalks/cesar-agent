"""Isolated project handoff, with an optional real project-code sandbox."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import test_fleet  # noqa: F401
import fleet_h3_project as bridge

GPU = "GPU-11111111-2222-3333-4444-555555555555"
SCRIPTS = Path(bridge.__file__).parent


class ProjectBridge(unittest.TestCase):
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
        self.state = self.root / "private"
        self.state.mkdir(mode=0o700)
        self.request = self.root / "request"
        self.row = dict(
            version=1,
            job="trial",
            gpu=GPU,
            song="demo",
            lock="lock.json",
            settings="queue.json",
            output="scratchpad/test",
            cpu_workers=1,
            config=str(self.song),
            lora_config=str(self.song / "lora.json"),
            previs_id="a" * 64,
            proof_manifest="proof.json",
            shot_cards="cards.json",
        )
        self.request.write_text(json.dumps(self.row))
        self.runner = self.root / "scripts/run_h3_queue.py"
        self.profile = self.enterContext(
            patch.object(
                bridge, "_profile", return_value=(self.runner, ("runtime", "python"))
            )
        )
        self.launch = self.enterContext(
            patch.object(
                bridge.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 0),
            )
        )
        self.device = dict(
            name="test",
            total_mib=16384,
            free_mib=15600,
            pids=[],
            ticket=None,
            util_pct=0,
        )
        self.sample = self.enterContext(
            patch.object(
                bridge.fleet_node, "sample", return_value=dict(gpus={GPU: self.device})
            )
        )

    def call(self, **kwargs):
        return bridge.project(self.root, self.request, self.state, **kwargs)

    def test_preview_and_inspection_do_not_run_project(self):
        self.assertEqual(bridge.project(self.root)["state"], "compatible")
        self.assertEqual(self.call()["state"], "preview")
        self.assertFalse(list(self.state.iterdir()))
        self.sample.assert_not_called()
        self.launch.assert_not_called()

    def test_passes_all_gates_to_project_once(self):
        pin = self.call()["request_digest"]
        result = self.call(apply=True, expect_sha256=pin)
        self.assertEqual(result["state"], "runner_returned")
        command = self.launch.call_args.args[0]
        self.assertEqual(command[3], str(self.runner))
        for flag in (
            "--lock",
            "--previs-id",
            "--proof-manifest",
            "--shot-cards",
            "--config",
            "--lora-config",
            "--cpu-workers",
        ):
            self.assertIn(flag, command)
        for flag in ("--validate-only", "--dry-run", "wgp.py"):
            self.assertNotIn(flag, command)
        self.assertEqual(
            self.launch.call_args.kwargs["env"]["CUDA_VISIBLE_DEVICES"], GPU
        )
        self.assertFalse(result["creative_approval"])
        self.assertNotIn(self.row["previs_id"], json.dumps(result))
        self.profile.side_effect = AssertionError(
            "resume cannot import or inspect project"
        )
        self.assertFalse(self.call(resume=True)["started"])
        with self.assertRaises(ValueError):
            self.call(apply=True, expect_sha256=pin)
        self.launch.assert_called_once()

    def test_lost_return_never_relaunches(self):
        self.launch.side_effect = OSError("private text")
        pin = self.call()["request_digest"]
        result = self.call(apply=True, expect_sha256=pin)
        self.assertIsNone(result["started"])
        self.assertNotIn("private text", json.dumps(result))
        self.assertEqual(self.call(resume=True)["state"], "uncertain")
        self.launch.assert_called_once()

    def test_drift_of_either_lock_cards_config_or_handoff_refuses_launch(self):
        for name in (
            "lock.json",
            "cards.json",
            "wgp_config.json",
            "scratchpad/cesar/state.json",
            "proof.json",
            "queue.json",
            "lora.json",
        ):
            pin = self.call()["request_digest"]
            (self.song / name).write_text("changed")
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.call(apply=True, expect_sha256=pin)
        self.launch.assert_not_called()

    def test_validation_before_and_after_intent(self):
        pin = self.call()["request_digest"]

        def drift():
            (self.song / "lock.json").write_bytes(b"different")
            return {"gpus": {GPU: self.device}}

        self.sample.side_effect = drift
        with self.assertRaises(ValueError):
            self.call(apply=True, expect_sha256=pin)
        self.assertEqual(self.call(resume=True)["state"], "uncertain")
        self.launch.assert_not_called()

    def test_busy_device_or_wrong_gpu_refused(self):
        pin = self.call()["request_digest"]
        for change in (dict(pids=[1]), dict(ticket="0" * 32), dict(free_mib=1000)):
            with patch.dict(self.device, change):
                self.assertEqual(
                    self.call(apply=True, expect_sha256=pin)["state"], "unavailable"
                )
        self.sample.return_value = {"gpus": {GPU[:-1] + "6": self.device}}
        self.assertEqual(
            self.call(apply=True, expect_sha256=pin)["state"], "unavailable"
        )
        self.assertFalse(list(self.state.iterdir()))
        self.launch.assert_not_called()

    def test_no_injected_flag_path_escape_or_unpinned_apply(self):
        with self.assertRaises(ValueError):
            self.call(apply=True)
        for change in (
            dict(validate_only=True),
            dict(output="scratchpad/../bad"),
            dict(output="outside"),
            dict(shot_cards="../cards"),
            dict(settings="/tmp/queue"),
            dict(cpu_workers=True),
            dict(previs_id="--validate-only"),
            dict(runner="other"),
        ):
            self.request.write_text(json.dumps({**self.row, **change}))
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.call()
        self.launch.assert_not_called()


@unittest.skipUnless(
    os.environ.get("CESAR_TEST_H3_PROJECT"), "opt-in project code sandbox"
)
class IsolatedSongProject(unittest.TestCase):
    def test_project_code_in_disposable_namespace(self):
        project = Path(os.environ["CESAR_TEST_H3_PROJECT"]).resolve(strict=True)
        _, (runtime, _) = bridge._profile(project)
        # Bind only source code, never the original state, media, environment,
        # interpreter, checkpoints or kit. No host fallback if isolation fails.
        sandbox = Path(self.enterContext(TemporaryDirectory()))

        def executable(name, script):
            path = sandbox / name
            path.write_text("#!/usr/bin/python3 -B\n" + script)
            path.chmod(0o700)
            return str(path)

        smi = executable(
            "inventory",
            f"""from pathlib import Path
import sys
if sys.argv[1].startswith('--query-gpu=uuid,name'):
    print('{GPU},test,16384,15968,0')
elif sys.argv[1].startswith('--query-compute-apps=pid,') and Path('/tmp/fixture-mode').read_text()=='busy':
    print('15, strata, 15500')
""",
        )
        worker = executable(
            "worker",
            """from pathlib import Path
import sys
assert sys.argv[1]=='wgp.py' and '--offline' in sys.argv
out=Path(sys.argv[sys.argv.index('--output-dir')+1]);dry='--dry-run' in sys.argv
with open('/tmp/fixture-calls','a') as f: print('dry' if dry else 'render',file=f)
if dry:
    print('1/1 task(s) valid.')
    if Path('/tmp/fixture-mode').read_text()=='drift':
        (out.parent/'queue.json').write_text('[]')
else:
    out.mkdir()
    (out/'S01-proof-0.mp4').write_bytes(b'synthetic placeholder, not media')
""",
        )
        cmd = [
            "bwrap",
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--clearenv",
            "--setenv",
            "HOME",
            "/tmp",
            "--setenv",
            "PATH",
            "/usr/bin:/bin",
            "--setenv",
            "CESAR_SANDBOX",
            "h3-gates",
            "--tmpfs",
            "/tmp",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--ro-bind",
            "/usr",
            "/usr",
            "--symlink",
            "usr/bin",
            "/bin",
            "--symlink",
            "usr/lib",
            "/lib",
            "--symlink",
            "usr/lib64",
            "/lib64",
            "--ro-bind",
            smi,
            "/usr/bin/nvidia-smi",
        ]

        def mount(source, target):
            cmd.extend(["--ro-bind", str(source), str(target)])

        # The upstream test helper imports studio, whose unused catalogs are
        # deliberately empty here. Do not mount any real project configuration.
        catalogs = sandbox / "catalog.json"
        catalogs.write_text('{"modes":{}}')
        mount(catalogs, "/reference/.cesar/production-modes.json")
        mount(catalogs, "/reference/voices/narration-profiles.json")
        for name in [*bridge.SCRIPTS, "film", "studio", "film_previs"]:
            mount(
                project / "scripts" / (name + ".py"),
                "/reference/scripts/" + name + ".py",
            )
        mount(
            project / "tests/test_film_lifecycle.py",
            "/reference/tests/test_film_lifecycle.py",
        )
        for path in SCRIPTS.glob("fleet*.py"):
            mount(path, "/fleet/" + path.name)
        mount(
            Path(__file__).parent / "fixtures/fleet_project_gates.py",
            "/fixture/gates.py",
        )
        # The reviewed project resolves an existing storage alias on this host.
        # Re-create just its logical path inside the sandbox, not the mount.
        queue = (project / "scripts/run_h3_queue.py").read_text()
        logical = Path(queue.split('WANGP = Path("', 1)[1].split('"', 1)[0])
        mount(worker, logical / ".venv/bin/python")
        for rel in ("wgp.py", "models/minimax_h3/minimax_h3_handler.py"):
            mount(Path(runtime) / rel, logical / rel)
        cmd.extend(["--chdir", "/tmp", "/usr/bin/python3", "-IB", "/fixture/gates.py"])
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr[-2500:])
        self.assertIn("Ran 6 tests", result.stderr)


if __name__ == "__main__":
    unittest.main()

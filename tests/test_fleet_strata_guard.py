"""No GPU access: real child hooks, cooperative locks, optional vendor source seam."""

import ast
from contextlib import redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import test_fleet as support
import fleet
from fleet_gateway import Gateway
from fleet_window_log import ManualWindow, WindowBlocked
import fleet_strata_guard as guard

GPU = support.GPU
STAGES = [
    "unload_intent",
    "unloaded",
    "media_intent",
    "media_terminal",
    "resources_free",
    "restore_intent",
    "restored",
]
SOURCE = Path(guard.__file__)


class Guard(unittest.TestCase):
    def setUp(self):
        support.Fleet.setUp(self)
        self.ledger = self.root / "windows"
        self.ledger.mkdir(mode=0o700)
        self.window = ManualWindow(self.ledger, GPU, "a" * 32, "c" * 64)

    def advance(self, stages):
        for stage in stages:
            self.window.record(
                stage, evidence="f" * 64 if stage == "media_terminal" else None
            )

    def hook(self):
        return subprocess.run(
            [
                sys.executable,
                "-B",
                str(SOURCE),
                "--state-dir",
                str(self.ledger),
                "--gpu",
                GPU,
            ],
            capture_output=True,
            timeout=5,
        ).returncode

    def test_default_deny_partial_windows_and_completed_baseline(self):
        self.assertNotEqual(self.hook(), 0)
        for stage in STAGES[:-1]:
            self.advance([stage])
            self.assertNotEqual(self.hook(), 0, stage)
        self.advance(["restored"])
        self.assertEqual(self.hook(), 0)

    def test_one_consumption_only_by_bound_parent_while_writer_alive(self):
        self.advance(STAGES[:-1])
        service = (os.getpid(), fleet.process_start(os.getpid()))
        with guard.permit_restore(self.window, service):
            self.assertEqual(self.hook(), 0)
            self.assertNotEqual(self.hook(), 0)
        self.assertNotEqual(self.hook(), 0)
        with self.assertRaises(FileExistsError):
            with guard.permit_restore(self.window, service):
                self.fail("permit recreated")

    def test_unconsumed_permit_expires_when_writer_exits_context(self):
        self.advance(STAGES[:-1])
        with guard.permit_restore(
            self.window, (os.getpid(), fleet.process_start(os.getpid()))
        ):
            pass
        self.assertNotEqual(self.hook(), 0)

    def test_process_death_keeps_permit_unusable(self):
        source = f"""import sys,os
sys.path.insert(0, {str(SOURCE.parent)!r})
from fleet_window_log import ManualWindow
from fleet_strata_guard import permit_restore
w=ManualWindow({str(self.ledger)!r},{GPU!r},'a'*32,'c'*64)
for stage in {STAGES[:-1]!r}:
 w.record(stage,evidence='f'*64 if stage=='media_terminal' else None)
with permit_restore(w,({os.getpid()},{fleet.process_start(os.getpid())})):
 os._exit(23)
"""
        result = subprocess.run(
            [sys.executable, "-IB", "-c", source], capture_output=True, timeout=5
        )
        self.assertEqual(result.returncode, 23)
        self.assertNotEqual(self.hook(), 0)

    def test_wrong_parent_cannot_use_restore_permit(self):
        self.advance(STAGES[:-1])
        with guard.permit_restore(
            self.window, (os.getpid(), fleet.process_start(os.getpid()) + 1)
        ):
            self.assertNotEqual(self.hook(), 0)

    def test_unknown_child_writer_cannot_recover_permit(self):
        self.advance(STAGES[:-1])
        with patch.object(self.window, "_writer", -1), self.assertRaises(WindowBlocked):
            with guard.permit_restore(self.window, (os.getpid(), 1)):
                self.fail("wrong writer")

    def test_gateway_admission_blocks_during_window_and_after_crash(self):
        self.advance(STAGES)
        with fleet.reserve(GPU, 0, window_dir=self.ledger):
            with self.assertRaises(fleet.Unavailable):
                with guard.exclusive_window(self.ledger, GPU):
                    self.fail("overlapped inference")
        with guard.exclusive_window(self.ledger, GPU):
            with self.assertRaises(fleet.Unavailable):
                with fleet.reserve(GPU, 0, window_dir=self.ledger):
                    self.fail("overlapped media")
            self.window = ManualWindow(self.ledger, GPU, "b" * 32, "c" * 64)
            self.advance(["unload_intent"])
        # OS lock has gone, but admission still refuses the durable fence.
        with self.assertRaises(fleet.Unavailable):
            with fleet.reserve(GPU, 0, window_dir=self.ledger):
                self.fail("resumed uncertain window")

    def test_guarded_gateway_tracks_rotated_worker_not_changed_service(self):
        self.advance(STAGES)
        self.apps[:] = [(GPU, "42")]
        self.enterContext(
            patch.dict(os.environ, CESAR_FLEET_TOKEN="synthetic-token-only")
        )
        identity = (("listener", 100), (1, 2, "strata"))
        with (
            patch.object(guard, "resident_identity", return_value=identity) as observed,
            patch.object(fleet, "process_start", return_value=123),
        ):
            gateway = Gateway(
                0, 43210, GPU, "model", 0, pid=42, strata_window_dir=self.ledger
            )
            self.addCleanup(gateway.server_close)
            self.apps[:] = [(GPU, "43")]
            with gateway.admit():
                self.assertIsNotNone(fleet.current(GPU)["ticket"])
            observed.assert_called_with(43210, [43])
            observed.return_value = (("replacement", 101), (1, 2, "strata"))
            with self.assertRaises(fleet.Unavailable):
                gateway.admit()

    def test_quiet_requires_same_instance_no_untracked_work(self):
        data = dict(
            instance=dict(id="a" * 32, state="ready"),
            work=dict(
                requests=[],
                requests_omitted=0,
                admission_reserved=0,
                active=0,
                queued=0,
                waiting=None,
            ),
        )
        self.assertEqual(guard.require_quiet(data), "a" * 32)
        for key, value in (
            ("admission_reserved", 1),
            ("requests_omitted", 1),
            ("active", True),
            ("requests", [{}]),
            ("waiting", 1),
            ("queued", None),
        ):
            with (
                patch.dict(data["work"], {key: value}),
                self.assertRaises(WindowBlocked),
            ):
                guard.require_quiet(data)
        with self.assertRaises(WindowBlocked):
            guard.require_quiet(data, "b" * 32)

    @unittest.skipUnless(
        os.getenv("CESAR_TEST_STRATA_SOURCE"),
        "opt-in installed source, no model or server imports",
    )
    def test_installed_strict_hook_blocks_restart_and_exposes_loaded_bypass(self):
        # Compile only the reviewed Service.ensure_loaded method. No vendor
        # imports, package startup, config, checkpoint reads or real engine.
        source = Path(os.environ["CESAR_TEST_STRATA_SOURCE"]).read_bytes()
        self.assertIn(
            hashlib.sha256(source).hexdigest(),
            {
                "c9625be61ee43e57b9abbdfba3d2d95963a37b98a0111017664880e57c282989",
                "b1a4af43f5704d7d85831040200b12002cca3ba42a39f511e756ec60ddea2a7e",
            },
        )
        service = next(
            n
            for n in ast.parse(source).body
            if isinstance(n, ast.ClassDef) and n.name == "Service"
        )
        method = next(
            n
            for n in service.body
            if isinstance(n, ast.FunctionDef) and n.name == "ensure_loaded"
        )

        class Busy(Exception):
            def __init__(self, *args, **kwargs):
                super().__init__(*args)

        scope = dict(
            subprocess=subprocess,
            sys=sys,
            GpuBusy=Busy,
            hook_echo=lambda *a: None,
            hook_reason=lambda *a, **k: None,
        )
        exec(
            compile(
                ast.Module(body=[method], type_ignores=[]),
                "vendor-ensure-loaded",
                "exec",
            ),
            scope,
        )
        engine = Mock(unloaded=True)
        svc = SimpleNamespace(
            loaded=lambda: False,
            _vision_down=lambda: False,
            before_load=[
                sys.executable,
                "-B",
                str(SOURCE),
                "--state-dir",
                str(self.ledger),
                "--gpu",
                GPU,
            ],
            before_load_timeout_s=5,
            before_load_strict=True,
            before_load_ignore_failure=False,
            min_free_vram_mib=0,
            engine=engine,
            restore_after_load=False,
            vram_reserve=None,
        )
        with redirect_stdout(io.StringIO()):
            self.advance(STAGES[:3])
            with self.assertRaises(Busy):
                scope["ensure_loaded"](svc)
            engine.restart.assert_not_called()
            svc.loaded = lambda: True
            scope["ensure_loaded"](svc)  # existing engine bypasses hook!
            engine.restart.assert_not_called()
            svc.loaded = lambda: False
            self.advance(STAGES[3:-1])
            with guard.permit_restore(
                self.window, (os.getpid(), fleet.process_start(os.getpid()))
            ):
                scope["ensure_loaded"](svc)
                engine.restart.assert_called_once()
                with self.assertRaises(Busy):
                    scope["ensure_loaded"](svc)
                engine.restart.assert_called_once()


if __name__ == "__main__":
    unittest.main()

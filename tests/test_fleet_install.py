"""Side-by-side upgrades exercise real source files but only temporary installs."""

from concurrent.futures import ThreadPoolExecutor
import ast
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import test_fleet  # noqa: F401
import install_fleet as installer

SCRIPTS = Path(installer.__file__).parent


class FleetInstall(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.target = self.root / "tools"
        self.target.mkdir(mode=0o700)

    def apply(self, **kwargs):
        preview = installer.install(self.target, **kwargs)
        return installer.install(
            self.target, apply=True, expect_sha256=preview["sha256"], **kwargs
        )

    def test_preview_lists_all_modules_and_never_writes(self):
        report = installer.install(self.target)
        self.assertEqual(
            set(installer.MODULES), {p.name for p in SCRIPTS.glob("fleet*.py")}
        )
        self.assertEqual(report["modules"], len(installer.MODULES))
        self.assertEqual(report["state"], "preview")
        self.assertFalse(report["activated"])
        for pin in (None, report["sha256"][:12], "0" * 64):
            with self.assertRaises(ValueError):
                installer.install(self.target, apply=True, expect_sha256=pin)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_upgrade_preserves_customizations_and_old_entry_point(self):
        custom = self.target / "engines.json"
        custom.write_bytes(b"custom project routing")
        old = self.apply()
        before = self.target / old["directory"]
        source = self.root / "new-source"
        shutil.copytree(before, source)
        (source / "fleet.py").write_bytes(
            (before / "fleet.py").read_bytes() + b"\n# new release\n"
        )
        (source / "fleet_unreviewed.py").write_bytes(b"raise AssertionError()")
        with self.assertRaises(ValueError):
            installer.install(
                self.target, source=source, apply=True, expect_sha256=old["sha256"]
            )
        new = self.apply(source=source)
        self.assertNotEqual(old["directory"], new["directory"])
        self.assertEqual(self.apply(source=source)["state"], "unchanged")
        for release in (new, old):
            version = self.target / release["directory"]
            self.assertFalse((version / "fleet_unreviewed.py").exists())
            for kind in (
                "ace-generate",
                "ace-wave",
                "h3-generate",
                "h3-project",
                "h3-window",
                "window-status",
            ):
                p = subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-B",
                        "-c",
                        "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('fleet',run_name='__main__')",
                        str(version),
                        "media",
                        kind,
                        "--help",
                    ],
                    cwd=self.root,
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertIn(kind, p.stdout)
        self.assertEqual(custom.read_bytes(), b"custom project routing")
        self.assertEqual(
            (before / "fleet.py").read_bytes(), (SCRIPTS / "fleet.py").read_bytes()
        )

    def test_old_experimental_modules_are_never_installed(self):
        source = self.root / "old-checkout"
        source.mkdir()
        for name in installer.MODULES:
            shutil.copy2(SCRIPTS / name, source / name)
        retired = (
            "ace_mock",
            "engine",
            "engine_store",
            "owner",
            "request",
            "request_adapter",
            "sim",
            "window",
        )
        for name in retired:
            (source / f"fleet_{name}.py").write_text(
                "raise RuntimeError('experiment must not execute')\n"
            )
        report = self.apply(source=source)
        installed = self.target / report["directory"]
        self.assertEqual({p.name for p in installed.iterdir()}, set(installer.MODULES))
        self.assertTrue(
            all(not (installed / f"fleet_{name}.py").exists() for name in retired)
        )

    def test_production_fleet_imports_are_all_in_snapshot(self):
        available = {name.removesuffix(".py") for name in installer.MODULES}
        for name in installer.MODULES:
            for node in ast.walk(ast.parse((SCRIPTS / name).read_text())):
                imports = []
                if isinstance(node, ast.Import):
                    imports = [item.name.split(".")[0] for item in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imports = [node.module.split(".")[0]]
                for dependency in imports:
                    if dependency == "fleet" or dependency.startswith("fleet_"):
                        self.assertIn(
                            dependency, available, f"{name} requires {dependency}"
                        )

    def test_changed_existing_snapshot_is_not_repaired_or_replaced(self):
        report = self.apply()
        target = self.target / report["directory"] / "fleet.py"
        target.write_bytes(b"local customization")
        with self.assertRaises(ValueError):
            installer.install(self.target, apply=True, expect_sha256=report["sha256"])
        self.assertEqual(target.read_bytes(), b"local customization")

    def test_staging_failure_never_publishes(self):
        with (
            patch.object(installer.os, "fsync", side_effect=OSError("synthetic")),
            self.assertRaises(OSError),
        ):
            self.apply()
        self.assertEqual(list(self.target.iterdir()), [])

    def test_concurrent_installs_do_not_replace_one_another(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            reports = list(pool.map(lambda _: self.apply(), range(2)))
        self.assertEqual(
            sorted(r["state"] for r in reports), ["installed", "unchanged"]
        )
        self.assertEqual(len(list(self.target.iterdir())), 1)

    def test_symlink_and_public_destination_refused(self):
        link = self.root / "linked"
        link.symlink_to(self.target, target_is_directory=True)
        with self.assertRaises(ValueError):
            installer.install(link)
        self.target.chmod(0o755)
        with self.assertRaises(RuntimeError):
            installer.install(self.target)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_cli_approved_install(self):
        cmd = [
            sys.executable,
            "-B",
            str(SCRIPTS / "install_fleet.py"),
            str(self.target),
        ]
        preview = json.loads(subprocess.check_output(cmd, timeout=10))
        result = json.loads(
            subprocess.check_output(
                [*cmd, "--apply", "--expect-sha256", preview["sha256"]], timeout=10
            )
        )
        self.assertEqual(result["state"], "installed")
        self.assertFalse(result["activated"])


if __name__ == "__main__":
    unittest.main()

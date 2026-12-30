"""Opt-in background Pi lifecycle. Never run detached children on the host."""

import os
from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
PI_MODULES = os.environ.get("CESAR_TEST_PI_MODULES")
EXTENSION = os.environ.get("CESAR_TEST_PI_SUBAGENTS")


@unittest.skipUnless(
    os.environ.get("CESAR_TEST_PI") == "1" and PI_MODULES,
    "requires explicit Pi runtime and Linux Bubblewrap",
)
class BackgroundPi(unittest.TestCase):
    @unittest.skipUnless(EXTENSION, "requires trusted pi-subagents")
    def test_background_resume(self):
        self.isolated("resume")

    @unittest.skipUnless(EXTENSION, "requires trusted pi-subagents")
    def test_background_stop(self):
        self.isolated("stop")

    def test_direct_sdk(self):
        self.isolated("direct")

    def isolated(self, scenario):
        # Only the trusted program trees, fixture sources and synthetic agent
        # templates are visible. Pi, runners AND both HTTP servers share a new
        # loopback-only network. Exiting the PID namespace reaps detached jobs
        # even on failure. No fallback to the host when isolation is unavailable.
        modules = Path(PI_MODULES)
        self.assertTrue(modules.is_absolute() and modules.name == "node_modules")
        self.assertTrue((modules / ".bin/pi").is_file())
        mounts = {
            "/usr": Path("/usr"),
            "/etc/ld.so.cache": Path("/etc/ld.so.cache"),
            "/pi/node_modules": modules,
        }
        if scenario == "direct":
            mounts["/src/tests/fixtures/pi_direct.mjs"] = (
                ROOT / "tests/fixtures/pi_direct.mjs"
            )
        else:
            entry = Path(EXTENSION)
            self.assertTrue(entry.is_absolute() and entry.is_file())
            self.assertEqual(
                entry.parts[-3:], ("node_modules", "pi-subagents", "index.js")
            )
            mounts["/plugins/node_modules"] = entry.parents[1]
        for path in (
            "tests/test_fleet.py",
            "tests/fixtures/pi_background.py",
            "skills/cesar-hybrid/scripts/fleet.py",
            "skills/cesar-hybrid/scripts/fleet_node.py",
            "skills/cesar-hybrid/scripts/fleet_gateway.py",
            "skills/cesar-hybrid/scripts/install.py",
            ".github/agents/supervisor.agent.md",
            ".github/agents/production.agent.md",
            ".github/agents/assurance.agent.md",
        ):
            mounts["/src/" + path] = ROOT / path
        command = [
            "/usr/bin/bwrap",
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--clearenv",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
        ]
        for dest, src in mounts.items():
            command.extend(["--ro-bind", str(src), dest])
        for name in ("bin", "lib", "lib64"):
            command.extend(["--symlink", "usr/" + name, "/" + name])
        for key, value in {
            "HOME": "/tmp",
            "TMPDIR": "/tmp",
            "PATH": "/pi/node_modules/.bin:/usr/bin:/bin",
            "PI_OFFLINE": "1",
            "PI_CODING_AGENT_DIR": "/tmp/agent",
            "PI_SUBAGENTS_TEMP_ROOT": "/tmp/runs",
            "CESAR_TEST_NETNS": os.readlink("/proc/self/ns/net"),
            "CESAR_TEST_PIDNS": os.readlink("/proc/self/ns/pid"),
        }.items():
            command.extend(["--setenv", key, value])
        command.extend(
            [
                "--chdir",
                "/tmp",
                "--",
                "/usr/bin/python3",
                "-BI",
                "/src/tests/fixtures/pi_background.py",
                "Lifecycle.test_" + scenario,
            ]
        )
        run = subprocess.run(
            command,
            env={},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=75,
        )
        self.assertEqual(run.returncode, 0, run.stderr[-1500:])
        self.assertIn("lifecycle-ok", run.stdout)

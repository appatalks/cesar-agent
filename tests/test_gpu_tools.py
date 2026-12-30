import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
import gpu_window  # noqa: E402
import model_router as mr  # noqa: E402


class RoutingScenarios(unittest.TestCase):
    """The recorded availability matrix: role -> lane preferences.

    supervisor: driving model, else promote local > 3080 > 2060
    production: local > 3080 > 2060
    assurance:  3080 > local > 2060
    backburner: 2060 > 3080 > local
    media:      the local render card, fixed by policy
    """

    P = {
        "strata-local-rtx5070": {"model_id": "loc"},
        "strata-remote-rtx3080": {"model_id": "p3080"},
        "strata-remote-rtx2060": {"model_id": "b2060"},
    }
    LOCAL, R3080, R2060 = ("strata-local-rtx5070",
                           "strata-remote-rtx3080", "strata-remote-rtx2060")

    def _route(self, up, driver="openai-codex"):
        status = {n: ("available" if n in up else "unreachable") for n in self.P}
        return mr.recommend(self.P, status, {"render_busy": False}, driver=driver)["routing"]

    def test_matrix(self):
        all3 = (self.LOCAL, self.R3080, self.R2060)
        # 1: Astra + all three GPUs.
        r = self._route(all3)
        self.assertEqual(r["supervisor"]["provider"], "openai-codex")
        self.assertEqual(r["production"]["provider"], self.LOCAL)
        self.assertEqual(r["assurance"]["provider"], self.R3080)
        self.assertEqual(r["backburner"]["provider"], self.R2060)
        # 2: no Astra, all GPUs: supervisor promoted to local.
        r = self._route(all3, driver="none")
        self.assertEqual(r["supervisor"]["provider"], self.LOCAL)
        self.assertTrue(r["supervisor"]["substituted"])
        # 3: no 2060: backburner stands in on 3080, disclosed.
        r = self._route((self.LOCAL, self.R3080))
        self.assertEqual(r["backburner"]["provider"], self.R3080)
        self.assertTrue(r["backburner"]["substituted"])
        # 4: local only: every role collapses onto the local card.
        r = self._route((self.LOCAL,))
        for role in ("production", "assurance", "backburner"):
            self.assertEqual(r[role]["provider"], self.LOCAL)
        # 5: local only, no driver: supervisor promoted to local.
        r = self._route((self.LOCAL,), driver="none")
        self.assertEqual(r["supervisor"]["provider"], self.LOCAL)
        # 6: 3080 only, no driver: everything on 3080; media stalled.
        r = self._route((self.R3080,), driver="none")
        for role in ("supervisor", "production", "assurance", "backburner"):
            self.assertEqual(r[role]["provider"], self.R3080)
        self.assertEqual(r["media"]["provider"], "local-rtx5070")
        # 7: 2060 only, no driver: everything on 2060.
        r = self._route((self.R2060,), driver="none")
        for role in ("supervisor", "production", "assurance", "backburner"):
            self.assertEqual(r[role]["provider"], self.R2060)


class SharedGpuTools(unittest.TestCase):
    def test_model_listing_checks_beyond_display_limit(self):
        models = [{"id": str(i)} for i in range(10)]
        status, shown = mr.classify(0, "200", json.dumps({"data": models}), "9")
        self.assertEqual(status, "available")
        self.assertEqual(len(shown), 8)

    def test_status_accepts_versioned_api(self):
        sample = dict(name="test", total_mib=100, used_mib=20, free_mib=80, util_pct=5)
        with (
            patch.object(gpu_window, "gpu_sample", return_value=sample),
            patch.object(gpu_window, "compute_apps", return_value=[]),
            patch.object(gpu_window, "http_json", return_value=(200, {})) as request,
        ):
            gpu_window.cmd_status(SimpleNamespace(api="http://host:8080/v1/"))
        request.assert_called_once_with("GET", "http://host:8080/v1/models", timeout=10)

    def test_api_root_strips_v1_suffix(self):
        self.assertEqual(gpu_window.api_root("http://host:8080/v1"), "http://host:8080")
        self.assertEqual(gpu_window.api_root("http://host:8080/v1/"), "http://host:8080")
        self.assertEqual(gpu_window.api_root("http://host:8080"), "http://host:8080")

    def test_scripts_parse(self):
        for name in ("gpu_window.py", "model_router.py"):
            run = subprocess.run(
                [sys.executable, str(SCRIPTS / name), "--help"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(run.returncode, 0, f"{name} --help failed: {run.stderr}")

    @unittest.skipUnless(shutil.which("nvidia-smi"), "nvidia-smi not on PATH")
    def test_gpu_sample_parses(self):
        sample = gpu_window.gpu_sample()
        for key in ("name", "total_mib", "free_mib", "used_mib", "util_pct"):
            self.assertIn(key, sample)
        self.assertGreater(sample["total_mib"], 0)


class RoutingPolicyTemplate(unittest.TestCase):
    def test_template_complete(self):
        path = (Path(__file__).resolve().parents[1] / ".github" / "templates"
                / "routing-policy" / "routing-policy.md")
        text = path.read_text(encoding="utf-8")
        for role in ("Supervisor:", "Production:", "Assurance:",
                     "Backburner:", "Media:"):
            self.assertIn(role, text)
        self.assertIn("<driving provider/model>", text)
        self.assertIn("--driver", text)
        self.assertIn("gpu-media-windows.md", text)


if __name__ == "__main__":
    unittest.main()
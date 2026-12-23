import shutil
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
import gpu_window  # noqa: E402


class SharedGpuTools(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
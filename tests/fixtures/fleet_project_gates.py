"""Inside the opt-in disposable project gate test only. Never run on a project."""

import json
import os
from pathlib import Path
import shutil
import sys
import unittest

if (
    Path(__file__) != Path("/fixture/gates.py")
    or os.environ.get("CESAR_SANDBOX") != "h3-gates"
):
    raise SystemExit("requires the isolated test harness")

sys.path[:0] = ["/fleet", "/reference/tests"]
import fleet_h3_project as bridge  # noqa: E402
import test_film_lifecycle as original  # noqa: E402

GPU = "GPU-11111111-2222-3333-4444-555555555555"


class Handoff(unittest.TestCase):
    def setUp(self):
        case = original.StagedLifecycleTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.case = case
        self.root = case.root
        shutil.copytree("/reference/scripts", self.root / "scripts")
        lock = case.lock("astra")
        case.step("stage", "1")
        case.step("stage", "2")
        case.step(
            "decide-previs",
            case.sealed_previs_set(),
            "B",
            "--review",
            "muted-read.json",
            "--rationale",
            "Fixture B",
            to="Astra",
            substage="2.previs",
        )
        case.step("stage", "3", "--evidence", f"keyframes={case.keyframes()}")
        kit = case.fixture_kit()
        _, frames = original.film_lifecycle.stage3_keyframes(
            case.project, case.project.read()
        )
        receipt = case.frame_receipt("S01", frames["shots"][0]["keyframe"], kit)
        self.jobs = case.proof_jobs(receipt=receipt)
        case.write("proof.json", json.dumps(case.batch_manifest()))
        case.write("scratchpad/queue.json", json.dumps(self.jobs))
        case.handoff()
        self.state = self.root / "private"
        self.state.mkdir(mode=0o700)
        self.request = self.root / "handoff.json"
        lora = self.root / "lora.json"
        lora.write_text("{}")
        self.row = dict(
            version=1,
            job="gate",
            song="sample",
            gpu=GPU,
            settings="scratchpad/queue.json",
            output="scratchpad/take",
            lock=str(lock.relative_to(case.song)),
            previs_id=original.digest(case.project.read()["previs_pick"]),
            config=str(self.root),
            lora_config=str(lora),
            cpu_workers=0,
            proof_manifest="proof.json",
        )
        self.calls = Path("/tmp/fixture-calls")
        self.calls.unlink(missing_ok=True)
        Path("/tmp/fixture-mode").write_text("normal")

    def invoke(self, **modes):
        return bridge.project(self.root, self.request, self.state, **modes)

    def run_job(self, expected, calls, mode="normal"):
        Path("/tmp/fixture-mode").write_text(mode)
        self.request.write_text(json.dumps(self.row))
        proposal = self.invoke()
        self.assertEqual(proposal["state"], "preview")
        self.assertFalse(self.calls.exists())
        self.assertFalse(list(self.state.iterdir()))
        result = self.invoke(apply=True, expect_sha256=proposal["request_digest"])
        log = (self.state / "gate.project-h3.log").read_text()
        self.assertEqual(result["state"], expected, log[-1000:])
        self.assertEqual(self.invoke(resume=True)["state"], expected)
        with self.assertRaises(ValueError):
            self.invoke(apply=True, expect_sha256=proposal["request_digest"])
        self.assertEqual(
            self.calls.read_text().splitlines() if self.calls.exists() else [],
            calls,
            log[-1000:],
        )
        self.assertEqual(result["backend_settlement"], "not_assessed")
        self.assertNotIn(self.row["previs_id"], json.dumps(result))
        self.assertNotIn(str(self.root), json.dumps(result))
        return log

    def test_end_to_end_with_project_gates(self):
        self.run_job("runner_returned", ["dry", "render"])
        engine = json.loads(
            (self.case.song / "scratchpad/logs/take-engine-settings.json").read_text()
        )[0]
        self.assertNotIn("identity", engine)
        self.assertTrue(engine["image_refs"])
        self.assertEqual(engine["audio_guide"], self.jobs[0]["audio_guide"])

    def test_stale_selection_stops_before_vendor(self):
        self.row["previs_id"] = "0" * 64
        self.assertIn("stale --previs-id", self.run_job("uncertain", []))

    def test_missing_proof_stops_before_vendor(self):
        del self.row["proof_manifest"]
        self.assertIn("--proof-manifest", self.run_job("uncertain", []))

    def test_bad_lock_stops_before_vendor(self):
        (self.case.song / self.row["lock"]).write_text('{"status":"not-locked"}')
        self.assertIn("audio-locked", self.run_job("uncertain", []))

    def test_ownership_rechecked_after_validation(self):
        self.assertIn("Another GPU worker", self.run_job("uncertain", ["dry"], "busy"))

    def test_drift_after_validation(self):
        self.assertIn("queue changed", self.run_job("uncertain", ["dry"], "drift"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

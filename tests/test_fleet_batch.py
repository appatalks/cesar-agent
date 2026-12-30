"""Parallel-placement preview; synthetic inventory and dedicated endpoints only."""

from copy import deepcopy
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_fleet as support
import fleet
from fleet_batch import plan_batch
from fleet_endpoint import bind


def job(name, capability, endpoints, model="model-a", minimum=0):
    return {
        "job_id": name,
        "capability": capability,
        "model": model,
        "min_free_mib": minimum,
        "endpoints": endpoints,
    }


class ParallelPlan(unittest.TestCase):
    def setUp(self):
        support.Fleet.setUp(self)
        self.enterContext(
            patch.dict(
                os.environ,
                MUSIC_A="http://host-a.invalid:1001",
                MUSIC_B="http://host-b.invalid:1002",
                VIDEO_A="http://host-a.invalid:1003",
                TEXT_A="http://host-a.invalid:1004",
                ALIAS_A="http://host-a.invalid:1005",
            )
        )
        for name, gpu in (
            ("card-a", support.GPU),
            ("card-b", support.OTHER),
            ("alias-a", support.GPU),
        ):
            fleet.register(name, None, gpu, ["ace-step", "h3", "inference"], True)
        for name, card, capability, env in (
            ("music-a", "card-a", "ace-step", "MUSIC_A"),
            ("music-b", "card-b", "ace-step", "MUSIC_B"),
            ("video-a", "card-a", "h3", "VIDEO_A"),
            ("text-a", "card-a", "inference", "TEXT_A"),
            ("alias-a", "alias-a", "h3", "ALIAS_A"),
        ):
            bind(
                name,
                card,
                fleet.read_node(card),
                capability,
                "model-a",
                env,
                apply=True,
            )
        self.path = self.root / "work.json"
        self.allowed = ["music-a", "music-b", "video-a", "text-a", "alias-a"]

    def manifest(self, jobs):
        self.path.write_text(
            json.dumps({"version": 1, "project": "demo", "jobs": jobs})
        )
        return self.path

    def plans(self, jobs, *, allowed=None, limit=4):
        return plan_batch(
            self.manifest(jobs), self.allowed if allowed is None else allowed, limit
        )

    def test_music_and_video_share_fleet_but_distinct_gpu_not_preference_greedy(self):
        jobs = [
            job("music", "ace-step", ["music-a", "music-b"]),
            job("video", "h3", ["video-a"]),
        ]
        with patch.object(fleet, "probe", wraps=fleet.probe) as probe:
            result = self.plans(jobs)
            self.assertEqual(probe.call_count, 1)  # one host snapshot for both cards
        self.assertEqual(result["planned"], 2)
        self.assertEqual(
            [j["recommended"] for j in result["jobs"]],
            [
                dict(endpoint="music-b", node="card-b"),
                dict(endpoint="video-a", node="card-a"),
            ],
        )
        self.assertFalse(result["reserved"])
        self.assertEqual(result["admission"], "not_assessed")
        self.assertNotIn(support.GPU, json.dumps(result))
        self.assertNotIn("host-a.invalid", json.dumps(result))
        self.assertEqual(self.apps, [])
        self.assertFalse(support.node.state_dir().exists())

    def test_busy_then_free_cards_and_memory_floor(self):
        jobs = [
            job("music", "ace-step", ["music-a", "music-b"], minimum=7000),
            job("video", "h3", ["video-a"]),
        ]
        self.apps.append((support.GPU, "77"))
        result = self.plans(jobs)
        self.assertEqual(result["planned"], 0)
        self.assertEqual(
            result["jobs"][0]["blockers"]["music-b"], "insufficient free VRAM"
        )
        self.assertEqual(
            result["jobs"][1]["blockers"]["video-a"], "occupied by compute process"
        )
        self.apps.clear()
        result = self.plans(jobs)
        self.assertEqual(result["planned"], 1)
        self.assertEqual(
            result["jobs"][1]["waiting_reason"], "GPU assigned to another job"
        )

    def test_same_uuid_through_multiple_endpoints_and_node_aliases_one_slot(self):
        result = self.plans(
            [
                job("v1", "h3", ["video-a"]),
                job("v2", "h3", ["alias-a"]),
                job("chat", "inference", ["text-a"]),
            ]
        )
        self.assertEqual(result["planned"], 1)
        self.assertEqual(result["waiting"], 2)
        self.assertTrue(
            all(
                j["waiting_reason"] == "GPU assigned to another job"
                for j in result["jobs"][1:]
            )
        )

    def test_allowlist_model_capability_and_unknown_check_before_host_probe(self):
        jobs = [
            job("no", "ace-step", ["music-a"], model="other"),
            job("unauthorized", "ace-step", ["music-b"]),
            job("unknown", "h3", ["not-there"]),
            job("wrongcap", "h3", ["text-a"]),
        ]
        with patch.object(fleet, "probe") as probe:
            result = self.plans(jobs, allowed=["music-a", "text-a", "not-there"])
            probe.assert_not_called()
        self.assertEqual(result["planned"], 0)
        self.assertEqual(
            [j["blockers"][j2["endpoints"][0]] for j, j2 in zip(result["jobs"], jobs)],
            [
                "capability or model mismatch",
                "endpoint not approved",
                "unknown or changed endpoint",
                "capability or model mismatch",
            ],
        )

    def test_approved_alternate_endpoint_is_used_without_changing_model(self):
        jobs = [job("track", "ace-step", ["music-a", "music-b"])]
        self.apps.append((support.GPU, "1"))
        result = self.plans(jobs, allowed=["music-b"])
        self.assertEqual(result["jobs"][0]["recommended"]["endpoint"], "music-b")
        self.assertEqual(result["jobs"][0]["model"], "model-a")
        self.assertEqual(
            result["jobs"][0]["blockers"]["music-a"], "endpoint not approved"
        )

    def test_parallel_limit_and_prioritized_input_order(self):
        jobs = [job("music", "ace-step", ["music-b"]), job("video", "h3", ["video-a"])]
        result = self.plans(jobs, limit=1)
        self.assertEqual(result["jobs"][0]["recommended"]["endpoint"], "music-b")
        self.assertEqual(result["jobs"][1]["waiting_reason"], "parallel limit")
        self.assertEqual(jobs[0]["endpoints"], ["music-b"])

    def test_wait_reason_identifies_contention_even_at_parallel_limit(self):
        jobs = [job("a", "ace-step", ["music-a"]), job("b", "h3", ["video-a"])]
        result = self.plans(jobs, limit=1)
        self.assertEqual(
            result["jobs"][1]["waiting_reason"], "GPU assigned to another job"
        )

    def test_invalid_manifest_and_bounds_rejected_without_probe(self):
        valid = {
            "version": 1,
            "project": "demo",
            "jobs": [job("track", "ace-step", ["music-a"])],
        }
        variants = [
            b"[]",
            b"{" * 70000,
            b'{"version":1,"version":1,"project":"demo","jobs":[]}',
            json.dumps({**valid, "version": True}).encode(),
            json.dumps({**valid, "prompt": "not accepted"}).encode(),
        ]
        for change in (
            {"jobs": valid["jobs"] * 2},
            {"jobs": []},
            {"jobs": [job("bad", "ace-step", ["music-a"], minimum=True)]},
            {"jobs": [job("bad", "ace-step", ["music-a", "music-a"])]},
            {"jobs": [{**valid["jobs"][0], "prompt": "private"}]},
            {"jobs": [job("bad", "ace-step", ["music-a"], model="http://private")]},
        ):
            variants.append(json.dumps({**deepcopy(valid), **change}).encode())
        with patch.object(fleet, "probe") as probe:
            for data in variants:
                self.path.write_bytes(data)
                with self.subTest(data=data[:80]), self.assertRaises(ValueError):
                    plan_batch(self.path, self.allowed)
            self.path.write_text(json.dumps(valid))
            for limit in (0, 33, True):
                with self.assertRaises(ValueError):
                    plan_batch(self.path, self.allowed, limit)
            probe.assert_not_called()

    def test_unknown_telemetry_and_alias_disagreement_fail_closed(self):
        # Endpoint aliases for the same device can have different observation paths.
        node_path = fleet.registry_path("alias-a")
        altered = fleet.read_node("alias-a")
        altered["ssh"] = "unreachable"
        node_path.write_text(json.dumps(altered))
        # Rebind in this isolated test, then use a valid old declaration via a fresh environment.
        (self.root / ".config/cesar-fleet/endpoints/alias-a.json").unlink()
        bind("alias-a", "alias-a", altered, "h3", "model-a", "ALIAS_A", apply=True)
        with patch.object(
            fleet,
            "probe",
            side_effect=lambda host: {"error": "unavailable"}
            if host
            else support.node.sample(),
        ):
            result = self.plans(
                [job("local", "h3", ["video-a"]), job("remote", "h3", ["alias-a"])]
            )
        self.assertEqual(result["planned"], 0)
        self.assertTrue(
            all(
                j["blockers"][next(iter(j["blockers"]))] == "GPU missing or unknown"
                for j in result["jobs"]
            )
        )

    def test_cli_is_preview_only_and_partial_plan_exit_is_nonzero(self):
        self.manifest(
            [job("music", "ace-step", ["music-a"]), job("video", "h3", ["video-a"])]
        )
        args = [
            sys.executable,
            "-B",
            str(support.SCRIPTS / "fleet.py"),
            "plan-batch",
            "--manifest",
            str(self.path),
            "--allow-endpoint",
            "music-a",
            "--allow-endpoint",
            "video-a",
        ]
        # Fixture subprocess injects synthetic inventory; no real nvidia-smi.
        code = (
            "import fleet; fleet.probe=lambda host:{'gpus':%r}; import sys; sys.argv=%r; raise SystemExit(fleet.main())"
            % (support.node.sample()["gpus"], args[2:])
        )
        result = subprocess.run(
            [sys.executable, "-B", "-c", code],
            cwd=support.SCRIPTS,
            env=dict(os.environ),
            capture_output=True,
            timeout=8,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(result.stdout)["waiting"], 1)
        self.assertFalse(support.node.state_dir().exists())


if __name__ == "__main__":
    unittest.main()

"""Private dedicated endpoint declarations and exact, no-fallback planning."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_fleet as support
import fleet
import fleet_endpoint as endpoints


class DedicatedEndpoints(unittest.TestCase):
    def setUp(self):
        support.Fleet.setUp(self)
        for name, gpu in (("first", support.GPU), ("second", support.OTHER)):
            fleet.register(name, None, gpu, ["inference", "ace-step"], True)
        self.enterContext(
            patch.dict(
                os.environ,
                FLEET_TEST_URL="https://private.example:443/v1/",
                OTHER_URL="http://example.invalid:8081",
            )
        )
        self.directory = self.root / ".config/cesar-fleet/endpoints"

    def bind(
        self,
        alias="chat",
        node="first",
        env="FLEET_TEST_URL",
        apply=True,
        capability="inference",
    ):
        return endpoints.bind(
            alias,
            node,
            fleet.read_node(node),
            capability,
            "test-model",
            env,
            apply=apply,
        )

    def plan(self, **overrides):
        params = dict(
            names=["first", "second"],
            capability="inference",
            minimum=0,
            endpoint="chat",
            model="test-model",
        )
        params.update(overrides)
        return fleet.plan(**params)

    def test_cli_preview_private_registration_and_idempotent_reapply(self):
        cli = [
            sys.executable,
            "-B",
            str(support.SCRIPTS / "fleet.py"),
            "bind-endpoint",
            "chat",
            "--node",
            "first",
            "--capability",
            "inference",
            "--model",
            "test-model",
            "--url-env",
            "FLEET_TEST_URL",
        ]
        for flags, action in (
            ([], "preview"),
            (["--apply"], "registered"),
            (["--apply"], "unchanged"),
        ):
            result = subprocess.run(
                cli + flags, capture_output=True, check=True, timeout=5
            )
            self.assertEqual(json.loads(result.stdout)["action"], action)
            self.assertNotIn(b"private.example", result.stdout)
            if not flags:
                self.assertFalse(self.directory.exists())
        path = self.directory / "chat.json"
        self.assertNotIn("private.example", path.read_text())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)

    def test_busy_pinned_card_cannot_fall_back_to_free_card(self):
        self.bind()
        self.assertEqual(self.plan()["recommended"], "first")
        self.apps.append((support.GPU, "1234"))
        result = self.plan()
        self.assertIsNone(result["recommended"])
        self.assertFalse(result["reserved"])
        self.assertEqual(result["admission"], "not_assessed")
        self.assertEqual(
            result["candidates"],
            [
                {
                    "node": "first",
                    "blocked": "occupied by compute process",
                    "remote": False,
                }
            ],
        )
        self.assertNotIn(support.GPU, json.dumps(result))
        self.assertNotIn("1234", json.dumps(result))

    def test_multiple_endpoints_share_the_same_device_fence(self):
        self.bind()
        self.bind("audio", env="OTHER_URL", capability="ace-step")
        with fleet.reserve(support.GPU, 0) as ticket:
            for result in (
                self.plan(),
                self.plan(endpoint="audio", capability="ace-step"),
            ):
                self.assertIsNone(result["recommended"])
                self.assertNotIn(ticket, json.dumps(result))
                self.assertIn("reserved", result["candidates"][0]["blocked"])

    def test_one_normalized_url_cannot_claim_two_devices(self):
        self.bind()
        os.environ["OTHER_URL"] = "https://PRIVATE.EXAMPLE/v1"
        with self.assertRaises(ValueError):
            self.bind("other", "second", "OTHER_URL")
        with self.assertRaises(ValueError):
            self.bind("chat", "second")
        self.assertFalse((self.directory / "other.json").exists())

    def test_concurrent_conflicting_declarations_have_one_winner(self):
        def attempt(node):
            try:
                return self.bind(node, node)["action"]
            except ValueError:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertCountEqual(
                workers.map(attempt, ["first", "second"]), ["registered", "conflict"]
            )

    def test_unapproved_node_or_changed_pin_url_capability_blocks_before_inventory(
        self,
    ):
        self.bind()
        with patch.object(fleet, "probe") as probe:
            for change in (
                dict(names=["second"]),
                dict(model="other"),
                dict(model=None),
                dict(endpoint=None),
                dict(capability="ace-step"),
                dict(endpoint="unknown"),
            ):
                with self.assertRaises(ValueError):
                    self.plan(**change)
            with patch.dict(os.environ, FLEET_TEST_URL="https://private.example/v2"):
                with self.assertRaises(ValueError):
                    self.plan()
            path = fleet.registry_path("first")
            record = fleet.read_node("first")
            for change in (
                dict(gpu=support.OTHER),
                dict(ssh="new-host"),
                dict(capabilities=["render"]),
            ):
                path.write_text(json.dumps({**record, **change}))
                with self.assertRaises(ValueError):
                    self.plan()
            probe.assert_not_called()

    def test_untrusted_url_forms_never_echo_or_write(self):
        for value in (
            "!do-not-run",
            "",
            "http://user:private@example.invalid",
            "http://example.invalid?private=1",
            "http://example.invalid/../v1",
            "file:///tmp/private",
            "http://example.invalid/abc%20private",
            "http://example.invalid/#private",
            "http://example.invalid:0",
        ):
            with (
                patch.dict(os.environ, FLEET_TEST_URL=value),
                self.assertRaises(ValueError) as failure,
            ):
                self.bind()
            self.assertNotIn("private", str(failure.exception))
        self.assertFalse(self.directory.exists())

    def test_unsafe_registry_metadata_rejected(self):
        self.bind()
        path = self.directory / "chat.json"
        before = path.read_bytes()
        for malformed in (
            b"{}",
            before.replace(b"{", b'{"model":"test-model",', 1),
            b"x" * 5000,
        ):
            path.write_bytes(malformed)
            with self.assertRaises(ValueError):
                self.plan()
        path.write_bytes(before)
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.plan()


if __name__ == "__main__":
    unittest.main()

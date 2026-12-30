"""Three independent loopback services; no GPU or production endpoint access."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import threading
import unittest

SPEC = importlib.util.spec_from_file_location(
    "three_inference_fixture",
    Path(__file__).parent / "fixtures/fleet_three_inference.py",
)
fixture = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixture)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, content_type="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/v1/models":
            data = {"data": [dict(id=self.server.model, status={"value": "loaded"})]}
        elif self.path == "/v1/telemetry":
            data = dict(
                instance=dict(
                    id="b" * 32
                    if self.server.drift and self.server.calls
                    else "a" * 32,
                    state="ready",
                ),
                work=dict(
                    admission_reserved=0,
                    requests_omitted=0,
                    active=0,
                    queued=0,
                    waiting=None,
                    requests=[],
                ),
            )
        else:
            raise AssertionError(self.path)
        self.reply(json.dumps(data).encode())

    def do_POST(self):
        assert self.path == "/v1/chat/completions"
        self.server.calls.append(
            json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        )
        self.server.barrier.wait(timeout=3)
        if self.server.drop:
            self.connection.close()
            return
        streaming = self.server.calls[-1]["stream"]
        choice = dict(
            index=0,
            finish_reason="stop",
            **{"delta" if streaming else "message": {"content": "READY"}},
        )
        data = json.dumps(dict(model=self.server.model, choices=[choice])).encode()
        if streaming:
            self.reply(b"data: " + data + b"\n\ndata: [DONE]\n\n", "text/event-stream")
        else:
            self.reply(data)


class Three(unittest.TestCase):
    def setUp(self):
        barrier = threading.Barrier(3)
        self.providers = {}
        self.servers = []
        for index, name in enumerate(fixture.NAMES):
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            server.model = "pin-" + str(index)
            server.calls = []
            server.barrier = barrier
            server.drop = False
            server.drift = False
            thread = threading.Thread(
                target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
            )
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(thread.join, 2)
            self.addCleanup(server.shutdown)
            self.providers[name] = dict(
                model_id=server.model,
                api_key="private-token",
                base_url=f"http://127.0.0.1:{server.server_port}/v1",
            )
            self.servers.append(server)

    def test_two_concurrent_waves_exact_pin_and_no_private_output(self):
        result = fixture.qualify(self.providers)
        self.assertEqual(result["state"], "passed", result)
        self.assertTrue(
            all(row["all_requests_in_flight_overlap"] for row in result["rounds"])
        )
        self.assertNotIn("127.0.0.1", json.dumps(result))
        self.assertNotIn("private-token", json.dumps(result))
        for server in self.servers:
            self.assertEqual(len(server.calls), 2)
            self.assertEqual([c["stream"] for c in server.calls], [False, True])
            self.assertTrue(
                all(
                    c["max_tokens"] == 32 and c["model"] == server.model
                    for c in server.calls
                )
            )

    @unittest.skipUnless(
        os.getenv("CESAR_TEST_PI") == "1" and os.getenv("CESAR_TEST_PI_MODULES"),
        "opt-in installed Pi SDK",
    )
    def test_three_sdk_pins_without_retries(self):
        script = Path(__file__).parent / "fixtures/fleet_three_sdk.mjs"
        result = subprocess.run(
            ["node", str(script), "--apply-authorized-three-route-test"],
            input=json.dumps(self.providers),
            text=True,
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["state"], "passed", report)
        self.assertTrue(all(r["callbacks"] == 1 for r in report["reports"]))
        self.assertTrue(
            all(
                len(s.calls) == 1 and s.calls[0]["max_tokens"] == 32
                for s in self.servers
            )
        )
        self.assertNotIn("private-token", result.stdout)

    def test_preflight_pin_mismatch_stops_entire_wave(self):
        self.servers[1].model = "wrong"
        self.assertEqual(fixture.qualify(self.providers)["state"], "blocked")
        self.assertFalse(any(s.calls for s in self.servers))

    def test_unknown_reply_never_retried_and_no_second_wave(self):
        self.servers[1].drop = True
        result = fixture.qualify(self.providers)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(len(result["rounds"]), 1)
        self.assertTrue(all(len(s.calls) == 1 for s in self.servers))
        self.assertEqual(result["rounds"][0]["jobs"][1]["state"], "uncertain")

    def test_changed_service_blocks_followup_round(self):
        self.servers[2].drift = True
        result = fixture.qualify(self.providers)
        self.assertEqual(result["state"], "failed")
        self.assertFalse(result["rounds"][0]["postflight_same_instances_idle"])
        self.assertTrue(all(len(s.calls) == 1 for s in self.servers))


if __name__ == "__main__":
    unittest.main()

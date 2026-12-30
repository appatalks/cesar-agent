from contextlib import contextmanager
import fcntl
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
import fleet  # noqa: E402
from fleet_gateway import Gateway, Handler  # noqa: E402
import fleet_node as node  # noqa: E402
from install import install  # noqa: E402

GPU = "GPU-00000000-0000-0000-0000-000000000001"
OTHER = GPU[:-1] + "2"
TOKEN = "test-only-gateway-token"
SUBAGENTS = os.getenv("CESAR_TEST_PI_SUBAGENTS")
native_pi = unittest.skipUnless(
    os.getenv("CESAR_TEST_PI") == "1" and SUBAGENTS,
    "opt-in trusted local pi-subagents entry point",
)


class Fleet(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.dict(os.environ, HOME=temp.name))
        os.environ.pop("CUDA_VISIBLE_DEVICES", None)
        self.apps = []
        self.devices = [
            (GPU, "card", "16000", "14000", "0"),
            (OTHER, "card", "8000", "6000", "0"),
        ]
        self.enterContext(
            patch.object(
                node,
                "query",
                side_effect=lambda fields: self.devices
                if fields.startswith("gpu=")
                else self.apps,
            )
        )

    def test_preview_busy_and_vram_fallback(self):
        fleet.register("first", None, GPU, ["render"], False)
        self.assertFalse(fleet.registry_path("first").exists())
        fleet.register("first", None, GPU, ["render"], True)
        fleet.register("second", None, OTHER, ["render", "audio"], True)
        self.apps.append((GPU, "123"))
        names = ["first", "second"]
        self.assertEqual(fleet.plan(names, "render", 5000)["recommended"], "second")
        self.assertIsNone(fleet.plan(names, "render", 7000)["recommended"])
        self.apps.clear()
        self.assertEqual(fleet.plan(names, "audio", 5000)["recommended"], "second")
        with self.assertRaises(ValueError):
            fleet.register("first", None, OTHER, ["render"], True)
        with fleet.reserve(GPU, 0):
            self.assertEqual(fleet.plan(names, "render", 5000)["recommended"], "second")
        self.assertEqual(fleet.plan(names, "render", 5000)["recommended"], "first")

    def test_bad_telemetry_and_unknown_remote_do_not_admit(self):
        self.apps.append((GPU, "N/A"))
        with self.assertRaises(fleet.Unavailable), fleet.reserve(GPU, 0):
            self.fail("malformed occupancy admitted")
        self.apps.clear()
        with patch.object(fleet, "probe", return_value=node.sample()):
            fleet.register("remote", "test-box", GPU, ["render"], True)
        with patch.object(
            subprocess, "run", side_effect=subprocess.TimeoutExpired("ssh", 1)
        ):
            self.assertIsNone(fleet.plan(["remote"], "render", 0)["recommended"])
        with self.assertRaisesRegex(ValueError, "inventory only"):
            fleet.run("remote", "render", 0, ["must-not-launch"])
        with self.assertRaises(ValueError):
            fleet.probe("-option")

    def test_inventory_rejects_incomplete_remote_sample(self):
        report = node.sample()
        del report["gpus"][GPU]["pids"]
        result = subprocess.CompletedProcess([], 0, stdout=json.dumps(report))
        with patch.object(subprocess, "run", return_value=result):
            self.assertIn("error", fleet.probe("test-box"))

    def test_remote_inventory_rejects_mixed_or_unexpected_fields(self):
        devices = node.sample()["gpus"]
        for report in (
            {"error": "unexpected remote diagnostic"},
            {"error": node.DRIVER_MISMATCH, "gpus": []},
            {"gpus": {}},
            {"gpus": {GPU: dict(devices[GPU], extra="unexpected")}},
        ):
            result = subprocess.CompletedProcess([], 0, stdout=json.dumps(report))
            with (
                self.subTest(report=report),
                patch.object(subprocess, "run", return_value=result),
            ):
                self.assertEqual(
                    fleet.probe("test-box"), {"error": "SSH inventory unavailable"}
                )

    def test_live_lock_blocks_other_checkout_and_reconciliation(self):
        fleet.register("alias", None, GPU, ["render"], True)
        with fleet.reserve(GPU, 0) as ticket:
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(SCRIPTS / "fleet.py"),
                    "run",
                    "--node",
                    "alias",
                    "--capability",
                    "render",
                    "--min-free-mib",
                    "0",
                    "--",
                    "must-not-launch",
                ],
                cwd=self.root,
                env={"HOME": str(self.root), "PATH": str(self.root)},
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("already reserved", result.stderr)
            with self.assertRaises(fleet.Unavailable):
                fleet.reconcile(GPU, ticket)
            with fleet.reserve(OTHER, 0):
                self.assertTrue(fleet.current(OTHER)["ticket"])

    def test_crash_needs_matching_idle_reconciliation(self):
        code = f"""
import os, sys
sys.path.insert(0, {str(SCRIPTS)!r})
import fleet
fleet.node.query = lambda f: {self.devices!r} if f.startswith('gpu=') else []
with fleet.reserve({GPU!r}, 0):
    os._exit(7)
"""
        result = subprocess.run(
            [sys.executable, "-B", "-c", code], cwd=self.root, timeout=10
        )
        self.assertEqual(result.returncode, 7)
        ticket = fleet.current(GPU)["ticket"]
        with self.assertRaises(fleet.Unavailable), fleet.reserve(GPU, 0):
            self.fail("abandoned reservation was reused")
        with self.assertRaises(fleet.Unavailable):
            fleet.reconcile(GPU, "unrelated")
        self.apps.append((GPU, "321"))
        with self.assertRaises(fleet.Unavailable):
            fleet.reconcile(GPU, ticket)
        self.apps.clear()
        fleet.reconcile(GPU, ticket)
        self.assertIsNone(fleet.current(GPU)["ticket"])

    def test_managed_markers_preserve_tickets_even_without_a_running_owner(self):
        root = node.state_dir()
        root.mkdir(parents=True, mode=0o700)
        ticket = "a" * 32
        (root / GPU).write_text(ticket)
        for marker in ("owner.lock", "owner-journal"):
            with self.subTest(marker=marker):
                path = root / marker
                path.write_bytes(b"synthetic retained owner state")
                with self.assertRaises(fleet.Unavailable), fleet.reserve(GPU, 0):
                    self.fail("legacy reservation bypassed managed state")
                with self.assertRaises(fleet.Unavailable):
                    fleet.reconcile(GPU, ticket)
                self.assertEqual((root / GPU).read_text(), ticket)
                self.assertEqual(path.read_bytes(), b"synthetic retained owner state")
                path.unlink()  # This test owns only a disposable fixture.

    def test_directory_migration_lock_blocks_legacy_ticket_changes(self):
        root = node.state_dir()
        root.mkdir(parents=True, mode=0o700)
        ticket = "b" * 32
        (root / GPU).write_text(ticket)
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(fleet.Unavailable), fleet.reserve(GPU, 0):
                self.fail("legacy reservation raced migration")
            with self.assertRaises(fleet.Unavailable):
                fleet.reconcile(GPU, ticket)
            self.assertEqual((root / GPU).read_text(), ticket)
        finally:
            os.close(fd)
        self.assertEqual((root / GPU).read_text(), ticket)

    def test_legacy_reservation_holds_shared_directory_migration_lock(self):
        with fleet.reserve(GPU, 0):
            fd = os.open(node.state_dir(), os.O_RDONLY | os.O_DIRECTORY)
            try:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(fd)
        fd = os.open(node.state_dir(), os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)

    def test_command_sees_only_reserved_gpu_and_returns_exit_code(self):
        fleet.register("second", None, OTHER, ["render"], True)
        code = f"""
import os, pathlib
assert os.environ["CUDA_VISIBLE_DEVICES"] == {OTHER!r}
assert pathlib.Path({str(node.state_dir() / OTHER)!r}).is_file()
raise SystemExit(3)
"""
        self.assertEqual(
            fleet.run("second", "render", 1000, [sys.executable, "-c", code]), 3
        )
        self.assertIsNone(fleet.current(OTHER)["ticket"])
        self.apps.append((OTHER, "123"))
        with self.assertRaises(fleet.Unavailable):
            fleet.run("second", "render", 1000, ["must-not-launch"])


class GatewayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(
            patch.dict(
                os.environ,
                HOME=temp.name,
                CESAR_FLEET_TOKEN=TOKEN,
                CESAR_LOCAL_API_KEY="upstream-only",
            )
        )
        self.apps = []
        self.enterContext(
            patch.object(
                node,
                "query",
                side_effect=lambda f: [(GPU, "test", "8000", "2000", "1")]
                if f.startswith("gpu=")
                else self.apps,
            )
        )
        self.finish = threading.Event()
        self.calls = []
        self.delta = (
            b'data: {"model":"worker","choices":[{"index":0,"delta":'
            b'{"role":"assistant","content":"fixture-reply"},"finish_reason":null}]}\n\n'
        )
        self.terminal = b'data: {"model":"worker","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
        self.stream_prefix = lambda payload: self.delta + self.terminal
        self.respond = None
        self.tail = b"data: [DONE]\n\n"
        self.stream_tail = lambda payload: self.tail if self.finish.wait(5) else b""
        self.short_by = 0
        self.nonstream = {
            "model": "worker",
            "choices": [
                {"index": 0, "message": {"content": "ok"}, "finish_reason": "stop"}
            ],
        }
        test = self

        class Endpoint(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(
                    self.rfile.read(int(self.headers["Content-Length"]))
                )
                test.calls.append((self.headers.get("Authorization"), payload))
                if test.respond:
                    test.respond(self)
                    return
                self.send_response(200)
                if payload.get("stream"):
                    self.send_header("Content-Type", "text/event-stream")
                    prefix = test.stream_prefix(payload)
                    if test.short_by:
                        size = len(prefix + test.tail) + test.short_by
                        self.send_header("Content-Length", str(size))
                    self.end_headers()
                    self.wfile.write(prefix)
                    self.wfile.write(test.stream_tail(payload))
                else:
                    self.end_headers()
                    self.wfile.write(json.dumps(test.nonstream).encode())

        upstream = self.start(ThreadingHTTPServer(("127.0.0.1", 0), Endpoint))
        self.gateway = self.start(Gateway(0, upstream.server_port, GPU, "worker", 0))
        self.addCleanup(self.finish.set)

    def start(self, server):
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server

    def request(self, token=TOKEN, **payload):
        client = http.client.HTTPConnection(
            "127.0.0.1", self.gateway.server_port, timeout=5
        )
        self.addCleanup(client.close)
        client.request(
            "POST",
            "/v1/chat/completions",
            json.dumps(payload),
            {"Authorization": "Bearer " + token},
        )
        return client.getresponse()

    def test_pinned_route_and_no_forwarding_of_client_credentials(self):
        self.assertEqual(self.request(token="wrong", model="worker").status, 401)
        self.assertEqual(self.request(model="other").status, 400)
        self.assertEqual(self.request(model="worker", n=2).status, 400)
        with fleet.reserve(GPU, 0):
            self.assertEqual(self.request(model="worker").status, 409)
        self.assertEqual(self.calls, [])
        response = self.request(model="worker", messages=[])
        self.assertEqual(json.loads(response.read())["model"], "worker")
        self.assertEqual(
            self.calls, [("Bearer upstream-only", {"model": "worker", "messages": []})]
        )

    def test_stream_holds_gpu_until_completion(self):
        response = self.request(model="worker", stream=True)
        self.assertTrue(response.readline().startswith(b"data:"))
        with self.assertRaises(fleet.Unavailable), fleet.reserve(GPU, 0):
            self.fail("media overlapped inference")
        self.assertEqual(self.request(model="worker").status, 409)
        self.finish.set()
        self.assertIn(b"[DONE]", response.read())
        self.assertIsNone(fleet.current(GPU)["ticket"])
        self.assertEqual(len(self.calls), 1)

    def test_saturation_and_aborted_input_never_dispatch(self):
        self.gateway = self.start(
            Gateway(
                0,
                self.gateway.upstream,
                GPU,
                "worker",
                0,
                max_clients=1,
                read_seconds=0.5,
            )
        )
        with socket.create_connection(
            ("127.0.0.1", self.gateway.server_port), 3
        ) as slow:
            slow.sendall(b"POST /v1/chat/completions HTTP/1.0\r\n")
            # Overload is rejected at accept, before reading any request.
            # Don't race a POST upload against the closing connection.
            with socket.create_connection(slow.getpeername(), 3) as excess:
                with http.client.HTTPResponse(excess) as busy:
                    busy.begin()
                    self.assertEqual(busy.status, 503)
                    self.assertEqual(busy.getheader("x-should-retry"), "false")
            self.assertEqual(slow.recv(1), b"")
        self.assertEqual(self.calls, [])
        self.assertIsNone(fleet.current(GPU)["ticket"])
        # Synchronize with the worker's finally block, not a timing guess.
        self.assertTrue(self.gateway.slots.acquire(timeout=2))
        self.gateway.slots.release()
        self.assertEqual(self.request(model="worker").status, 200)

    def test_upstream_timeout_after_done_is_not_an_eof_receipt(self):
        def hang(endpoint):
            endpoint.send_response(200)
            endpoint.send_header("Content-Type", "text/event-stream")
            endpoint.end_headers()
            endpoint.wfile.write(self.delta + self.terminal + self.tail)
            self.finish.wait(5)

        self.respond = hang
        self.gateway = self.start(
            Gateway(0, self.gateway.upstream, GPU, "worker", 0, upstream_seconds=0.5)
        )
        body = self.request(model="worker", stream=True).read()
        self.finish.set()
        self.assertIn(b"fixture-reply", body)
        self.assertIn(b"upstream uncertain", body)
        self.assertNotIn(b"[DONE]", body)
        self.assertTrue(fleet.current(GPU)["ticket"])
        self.assertEqual(self.request(model="worker").status, 409)
        self.assertEqual(len(self.calls), 1)

    def test_disconnected_client_does_not_free_an_inflight_request(self):
        response = self.request(model="worker", stream=True)
        self.assertTrue(response.readline().startswith(b"data:"))
        response.close()
        self.assertEqual(self.request(model="worker").status, 409)
        self.assertTrue(fleet.current(GPU)["ticket"])
        self.assertEqual(len(self.calls), 1)
        self.finish.set()

    def test_second_delta_write_failure_keeps_fence(self):
        self.finish.set()
        self.stream_prefix = lambda payload: self.delta * 2 + self.terminal
        original = Handler.setup

        def fail_second(handler):
            original(handler)
            write = handler.wfile.write
            deltas = 0

            def simulate_abort(data):
                nonlocal deltas
                if data == self.delta:
                    deltas += 1
                    if deltas == 2:
                        raise BrokenPipeError
                return write(data)

            handler.wfile.write = simulate_abort

        with patch.object(Handler, "setup", fail_second):
            body = self.request(model="worker", stream=True).read()
        self.assertEqual(body.count(b"fixture-reply"), 1)
        self.assertNotIn(b"[DONE]", body)
        self.assertTrue(fleet.current(GPU)["ticket"])
        self.assertEqual(self.request(model="worker").status, 409)
        self.assertEqual(len(self.calls), 1)

    def test_gateway_process_dies_after_submit_before_reading_receipt(self):
        code = f"""
import http.client, os, sys, threading
sys.path.insert(0, {str(SCRIPTS)!r})
from fleet_gateway import Gateway, Handler, fleet
fleet.node.query = lambda f: [({GPU!r}, 'test', '8000', '2000', '1')] if f.startswith('gpu=') else []
Handler.receive = lambda *args: os._exit(7)
server = Gateway(0, {self.gateway.upstream}, {GPU!r}, 'worker', 0)
threading.Thread(target=server.serve_forever, daemon=True).start()
client = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
client.request('POST', '/v1/chat/completions', '{{"model":"worker"}}',
               {{'Authorization': 'Bearer ' + os.environ['CESAR_FLEET_TOKEN']}})
client.getresponse()
"""
        result = subprocess.run(
            [sys.executable, "-B", "-c", code],
            env={"HOME": str(Path.home()), "CESAR_FLEET_TOKEN": TOKEN},
            cwd=Path.home(),
            timeout=10,
        )
        self.assertEqual(result.returncode, 7)
        self.assertTrue(fleet.current(GPU)["ticket"])
        self.assertEqual(self.request(model="worker").status, 409)
        self.assertEqual(len(self.calls), 1)

    def test_header_defects_cannot_hide_a_truncated_body(self):
        body = json.dumps(self.nonstream).encode()
        for headers in (
            b"malformed\r\nContent-Length: 9999",
            b"X-Test: value\r\n Content-Length: 9999",
            b"X-Test:\r\n Content-Length: 9999",
            b"X-Test: value\r\r\nContent-Length: 9999",
            b"Content-Length: " + b"9" * 5000,
        ):
            with self.subTest(prefix=headers[:20]):
                raw = b"HTTP/1.1 200 OK\r\n" + headers + b"\r\n\r\n" + body
                self.respond = lambda endpoint: endpoint.wfile.write(raw)
                response = self.request(model="worker")
                self.assertEqual(response.status, 502)
                ticket = fleet.current(GPU)["ticket"]
                self.assertTrue(ticket)
                fleet.reconcile(GPU, ticket)

    def test_chunked_stream_needs_complete_http_termination(self):
        header = (
            b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
            b"Transfer-Encoding: chunked\r\n"
        )

        def chunk(data):
            return b"%x\r\n" % len(data) + data + b"\r\n"

        wire = chunk(self.delta[:8]) + chunk(self.delta[8:] + self.terminal + self.tail)
        good = wire + b"0\r\n\r\n"
        for name, extra, body in (
            ("ok", b"", good),
            ("missing zero", b"", wire),
            ("size overflow", b"", wire + b"FFFFFFFFFFFFFFFF\r\n"),
            ("partial zero", b"", wire + b"0\r\n"),
            ("bad delimiter", b"", wire[:-2] + b"xx0\r\n\r\n"),
            ("ambiguous length", b"Content-Length: 42\r\n", good),
        ):
            with self.subTest(name=name):
                raw = header + extra + b"\r\n" + body
                self.respond = lambda endpoint: endpoint.wfile.write(raw)
                result = self.request(model="worker", stream=True).read()
                ticket = fleet.current(GPU)["ticket"]
                if name == "ok":
                    self.assertTrue(result.endswith(self.tail))
                    self.assertIsNone(ticket)
                else:
                    self.assertNotIn(b"[DONE]", result)
                    self.assertIn(b"upstream uncertain", result)
                    self.assertTrue(ticket)
                    fleet.reconcile(GPU, ticket)

    def test_connect_failure_vs_engine_specific_rejection(self):
        with socket.socket() as closed_port:
            closed_port.bind(("127.0.0.1", 0))  # deliberately not listening
            with patch.object(self.gateway, "upstream", closed_port.getsockname()[1]):
                self.assertEqual(self.request(model="worker").status, 503)
        self.assertIsNone(fleet.current(GPU)["ticket"])
        self.respond = lambda endpoint: endpoint.send_error(429)
        self.assertEqual(self.request(model="worker").status, 502)
        ticket = fleet.current(GPU)["ticket"]
        self.assertTrue(ticket)
        fleet.reconcile(GPU, ticket)
        self.gateway = self.start(
            Gateway(0, self.gateway.upstream, GPU, "worker", 0, rejected_statuses=[429])
        )
        self.assertEqual(self.request(model="worker").status, 429)
        self.assertIsNone(fleet.current(GPU)["ticket"])
        with self.assertRaises(ValueError):
            Gateway(0, self.gateway.upstream, GPU, "worker", 0, rejected_statuses=[500])

    def test_stream_with_usage_comments_and_crlf(self):
        self.finish.set()
        self.delta = b": heartbeat\r\n\r\n" + self.delta.replace(b"\n", b"\r\n")
        self.tail = b'data: {"model":"worker","choices":[],"usage":{}}\n\n' + self.tail
        body = self.request(model="worker", stream=True).read()
        self.assertTrue(body.endswith(self.terminal + self.tail))
        self.assertIsNone(fleet.current(GPU)["ticket"])

    def test_uncertain_streams_fence_followup_and_withhold_success(self):
        self.finish.set()
        done, terminal = self.tail, self.terminal
        for label, self.terminal, self.tail, self.short_by in (
            ("missing marker", terminal, b"", 0),
            ("unterminated marker", terminal, done.rstrip(), 0),
            ("no frame boundary", terminal, done[:-1], 0),
            ("duplicate", terminal, done * 2, 0),
            ("late event", terminal, done + self.delta, 0),
            ("short HTTP body", terminal, done, 1),
            ("missing finish", b"", done, 0),
            ("nonfinite", terminal.replace(b'"index":0', b'"x":NaN'), done, 0),
            ("overflow", terminal.replace(b'"index":0', b'"x":1e999'), done, 0),
            (
                "duplicate key",
                terminal.replace(b'{"model"', b'{"model":"x","model"'),
                done,
                0,
            ),
            ("missing model", terminal.replace(b'"model":"worker",', b""), done, 0),
            ("wrong model", terminal.replace(b"worker", b"wrong"), done, 0),
            ("error", b'data: {"model":"worker","error":"private"}\n\n', done, 0),
        ):
            with self.subTest(label=label):
                before = len(self.calls)
                body = self.request(model="worker", stream=True).read()
                self.assertIn(b'"error"', body)
                self.assertNotIn(b"private", body)
                self.assertNotIn(b"[DONE]", body)
                self.assertNotIn(b'"stop"', body)
                ticket = fleet.current(GPU)["ticket"]
                self.assertTrue(ticket)
                blocked = self.request(model="worker")
                self.assertEqual(blocked.status, 409)
                self.assertEqual(blocked.getheader("x-should-retry"), "false")
                self.assertEqual(len(self.calls), before + 1)
                fleet.reconcile(GPU, ticket)

    def test_nonstream_missing_finish_is_not_a_receipt(self):
        self.nonstream["choices"][0].pop("finish_reason")
        response = self.request(model="worker")
        self.assertEqual(response.status, 502)
        self.assertEqual(response.getheader("x-should-retry"), "false")
        self.assertTrue(fleet.current(GPU)["ticket"])

    def test_resident_exception_does_not_admit_media_or_other_processes(self):
        pid = os.getpid()
        with self.assertRaisesRegex(ValueError, "not observed"):
            Gateway(0, self.gateway.upstream, GPU, "worker", 0, pid)
        self.apps.append((GPU, str(pid)))
        self.gateway = self.start(
            Gateway(0, self.gateway.upstream, GPU, "worker", 0, pid)
        )
        self.assertEqual(self.request(model="worker").status, 200)
        with self.assertRaises(fleet.Unavailable), fleet.reserve(GPU, 0):
            self.fail("media overlapped a resident inference process")
        self.apps.append((GPU, str(pid + 1)))
        self.assertEqual(self.request(model="worker").status, 409)
        self.apps.clear()
        self.assertEqual(self.request(model="worker").status, 409)
        self.apps.append((GPU, str(pid)))
        with patch.object(fleet, "process_start", return_value=self.gateway.start + 1):
            self.assertEqual(self.request(model="worker").status, 409)
        self.assertIsNone(fleet.current(GPU)["ticket"])
        self.assertEqual(len(self.calls), 1)

    def pi_client(
        self,
        parent="worker",
        extension=None,
        *,
        preview=None,
        settings=None,
        trusted=True,
        cancel=None,
    ):
        # The controlled-cancellation caller owns self.finish; the default
        # path completes the backend immediately.
        if cancel is None:
            self.finish.set()
        home = Path(tempfile.mkdtemp(dir=Path.home()))
        project = home / "project"
        project.mkdir()
        routes = {"worker": self.gateway}
        options = ["--no-tools", "--no-prompt-templates"]
        prompt = "Synthetic test"
        if extension:
            self.assertTrue(Path(extension).is_absolute() and Path(extension).is_file())
            options = ["--tools", "subagent", "--extension", extension]
            options.append("--approve" if trusted else "--no-approve")
            prompt = "/cesar Synthetic test"
            if preview is not None:
                options.extend(["--extension", str(SCRIPTS / "fleet_pi.ts")])
                prompt = ("/cesar-routes " + preview).rstrip()
            for model in (parent, "reviewer"):
                routes[model] = self.start(
                    Gateway(0, self.gateway.upstream, GPU, model, 0)
                )
            install(
                project,
                True,
                host="pi",
                worker_model="fleet-worker/worker",
                assurance_model="fleet-reviewer/reviewer",
            )
        providers = {
            "fleet-" + model: dict(
                baseUrl=f"http://127.0.0.1:{gateway.server_port}/v1",
                api="openai-completions",
                apiKey="$CESAR_FLEET_TOKEN",
                models=[{"id": model}],
            )
            for model, gateway in routes.items()
        }
        (home / "models.json").write_text(json.dumps({"providers": providers}))
        if settings:
            (project / ".pi/settings.json").write_text(
                json.dumps({"subagents": settings})
            )

        def snapshot():
            return {
                path: path.read_bytes()
                for path in [home / "models.json", *project.rglob("*")]
                if path.is_file()
            }

        before = snapshot()
        run = self.pi_run(
            home, project, parent, options, prompt, extension or "", cancel
        )
        if preview is not None:
            self.assertEqual(before, snapshot())
        return run

    def pi_run(self, home, project, parent, options, prompt, subagents, cancel=None):
        argv = [
            "pi",
            "--offline",
            "--no-mcp",
            "--no-extensions",
            "--no-skills",
            "--no-context-files",
            "--no-session",
            *options,
            "--provider",
            "fleet-" + parent,
            "--model",
            parent,
            "-p",
            prompt,
        ]
        env = dict(
            HOME=str(home),
            TMPDIR=str(home),
            PI_CODING_AGENT_DIR=str(home),
            PATH=os.environ["PATH"],
            CESAR_FLEET_TOKEN=TOKEN,
            CESAR_PI_SUBAGENTS=subagents,
        )
        if cancel is None:
            return subprocess.run(
                argv,
                cwd=project,
                env=env,
                text=True,
                capture_output=True,
                timeout=30,
            )
        with subprocess.Popen(
            argv,
            cwd=project,
            env=env,
            text=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as proc:
            try:
                cancel(proc)
                out, err = proc.communicate(timeout=30)
                return subprocess.CompletedProcess(argv, proc.returncode, out, err)
            finally:
                # The context manager reaps the child and closes both pipes.
                if proc.poll() is None:
                    proc.kill()

    @unittest.skipUnless(os.getenv("CESAR_TEST_PI") == "1", "opt-in local Pi CLI")
    def test_pi_does_not_retry_busy_gateway(self):
        with (
            fleet.reserve(GPU, 0),
            patch.object(
                Handler, "do_POST", autospec=True, side_effect=Handler.do_POST
            ) as post,
        ):
            run = self.pi_client()
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("409", run.stderr)
            self.assertEqual(post.call_count, 1)
            self.assertFalse(self.calls)

    @unittest.skipUnless(os.getenv("CESAR_TEST_PI") == "1", "opt-in local Pi CLI")
    def test_pi_rejects_truncation_after_finish_reason(self):
        self.tail = b""
        run = self.pi_client()
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("upstream uncertain", run.stderr)
        self.assertTrue(fleet.current(GPU)["ticket"])
        self.assertEqual(len(self.calls), 1)

    @unittest.skipUnless(os.getenv("CESAR_TEST_PI") == "1", "opt-in local Pi CLI")
    def test_pi_rejects_terminal_chunk_from_different_model(self):
        self.terminal = self.terminal.replace(b'"worker"', b'"other"', 1)
        with patch.object(
            Handler, "do_POST", autospec=True, side_effect=Handler.do_POST
        ) as post:
            run = self.pi_client()
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("upstream uncertain", run.stderr)
        self.assertNotIn("unexpected completion", run.stderr)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][1]["model"], "worker")
        self.assertTrue(fleet.current(GPU)["ticket"])

    @unittest.skipUnless(os.getenv("CESAR_TEST_PI") == "1", "opt-in local Pi CLI")
    def test_pi_client_streams_through_gateway(self):
        run = self.pi_client()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("fixture-reply", run.stdout)
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.calls[0][1]["stream"])

    @unittest.skipUnless(os.getenv("CESAR_TEST_PI") == "1", "opt-in local Pi CLI")
    def test_pi_cancellation_keeps_fence_until_backend_settles(self):
        # The upstream fixture holds [DONE] behind self.finish. Observe the
        # first delta after the gateway delivered it, terminate only this
        # isolated Pi child, then let the backend complete.
        delivered = threading.Event()
        settled = threading.Event()
        original_stream = Handler.stream

        def delivered_stream(handler, response):
            write = handler.wfile.write

            def record(data):
                result = write(data)
                if b"fixture-reply" in data:
                    delivered.set()
                return result

            handler.wfile.write = record
            return original_stream(handler, response)

        original_reserve = fleet.reserve

        @contextmanager
        def observed_reserve(*args, **kwargs):
            # Mark settlement once the reservation context exits cleanly.
            with original_reserve(*args, **kwargs) as ticket:
                yield ticket
            settled.set()

        def cancel(proc):
            nonlocal ticket
            self.assertTrue(delivered.wait(10), "gateway never delivered a delta")
            ticket = fleet.current(GPU)["ticket"]
            self.assertTrue(ticket)
            self.assertIsNone(proc.poll())
            proc.terminate()

        ticket = None

        with (
            patch.object(Handler, "stream", delivered_stream),
            patch.object(fleet, "reserve", observed_reserve),
        ):
            run = self.pi_client(cancel=cancel)
        try:
            self.assertNotEqual(run.returncode, 0)
            # The dead client must not free the in-flight request.
            self.assertEqual(self.request(model="worker").status, 409)
            self.assertEqual(fleet.current(GPU)["ticket"], ticket)
            self.assertEqual(len(self.calls), 1)
        finally:
            self.finish.set()
        # The gateway settles the held upstream response and releases the
        # ticket even though its client is gone; a follow-up then succeeds.
        self.assertTrue(settled.wait(10), "gateway never settled the request")
        self.assertIsNone(fleet.current(GPU)["ticket"])
        self.assertEqual(self.request(model="worker").status, 200)
        self.assertEqual(len(self.calls), 2)

    def route_report(self, args="", **kwargs):
        with (
            patch.object(
                Handler, "do_POST", autospec=True, side_effect=Handler.do_POST
            ) as post,
            patch.object(
                Handler, "do_GET", autospec=True, side_effect=Handler.do_GET
            ) as get,
        ):
            run = self.pi_client("director", SUBAGENTS, preview=args, **kwargs)
            post.assert_not_called()
            get.assert_not_called()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertFalse(self.calls, "preview attempted inference")
        # Pi 1.10 redirects extension console output to stderr in print mode.
        output = run.stdout + run.stderr
        self.assertNotIn(TOKEN, output)
        self.assertNotIn("127.0.0.1", output)
        self.assertNotIn(str(Path.home()), output)
        reports = [line for line in output.splitlines() if line.startswith('{"ok":')]
        self.assertEqual(len(reports), 1, output)
        return json.loads(reports[0])

    @native_pi
    def test_native_route_preview(self):
        report = self.route_report()
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["parent"]["model"], "fleet-director/director")
        self.assertEqual(report["production"]["model"], "fleet-worker/worker")
        self.assertEqual(report["assurance"]["model"], "fleet-reviewer/reviewer")
        self.assertIn("bash", report["production"]["tools"])
        self.assertNotIn("bash", report["assurance"]["tools"])
        self.assertGreater(report["assurance"]["contextWindow"], 0)

    @native_pi
    def test_native_route_rejects_untrusted_project_and_fuzzy_pins(self):
        report = self.route_report(trusted=False)
        self.assertEqual(report, {"ok": False, "error": "project_not_trusted"})
        report = self.route_report("production=fleet-worker/WORKER")
        self.assertFalse(report["ok"])
        self.assertEqual(report["production"]["error"], "pin_not_available")
        self.assertTrue(report["assurance"]["ok"])

    @native_pi
    def test_native_route_flags_expanded_assurance_tools(self):
        report = self.route_report(
            settings={
                "agentOverrides": {
                    "assurance": {"tools": ["read", "grep", "find", "ls", "bash"]}
                }
            }
        )
        self.assertFalse(report["ok"])
        self.assertTrue(report["production"]["ok"])
        self.assertIn("bash", report["assurance"]["tools"])
        self.assertIn("review_tools", report["assurance"]["issues"])

    @native_pi
    def test_native_override_precedence_matches_launch(self):
        settings = {
            "agentOverrides": {"production": {"model": "fleet-reviewer/reviewer"}},
            "agentOverridesByProvider": {
                "fleet-director": {"production": {"model": "fleet-director/director"}}
            },
        }
        report = self.route_report(settings=settings)
        self.assertEqual(report["production"]["model"], "fleet-director/director")
        override = "fleet-worker/worker"
        report = self.route_report("production=" + override, settings=settings)
        self.assertTrue(report["ok"], report)
        self.assertTrue(report["production"]["override"])
        self.assertEqual(report["production"]["model"], override)
        run = self.delegation({1: "production"}, settings, override)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(
            [req["model"] for _, req in self.calls], ["director", "worker", "director"]
        )

    @native_pi
    def test_native_strict_scope_blocks_inherited_pin(self):
        settings = {
            "modelScope": {
                "enforce": True,
                "strict": True,
                "allow": ["fleet-reviewer/reviewer"],
            }
        }
        report = self.route_report(settings=settings)
        self.assertEqual(report["production"]["error"], "model_scope")
        self.assertTrue(report["assurance"]["ok"])
        run = self.delegation({1: "production"}, settings)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(
            [req["model"] for _, req in self.calls], ["director", "director"]
        )
        self.assertIn("model scope", json.dumps(self.calls[-1][1]["messages"][-1]))

    @native_pi
    def test_native_strict_model_scope_prevents_dispatch(self):
        settings = {
            "modelScope": {
                "enforce": True,
                "strict": True,
                "allow": ["fleet-*/*"],
                "agents": {"production": {"allow": ["fleet-worker/worker"]}},
            }
        }
        override = "fleet-reviewer/reviewer"
        report = self.route_report("production=" + override, settings=settings)
        self.assertFalse(report["ok"])
        self.assertEqual(report["production"]["error"], "model_scope")
        self.assertTrue(report["assurance"]["ok"])
        run = self.delegation({1: "production"}, settings, override)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(
            [req["model"] for _, req in self.calls], ["director", "director"]
        )
        result = self.calls[-1][1]["messages"][-1]
        self.assertEqual(result["role"], "tool")
        self.assertIn("model scope", json.dumps(result))
        self.assertIsNone(fleet.current(GPU)["ticket"])

    def delegation(self, roles, settings=None, override=None):
        # Script foreground tool calls. All replies come from this fixture;
        # no model, user agent directory or ambient extensions.
        def scripted(payload):
            model = payload["model"]
            role = roles.get(len(self.calls))
            delta = {"role": "assistant", "content": model + "-reply"}
            finish = "stop"
            if model == "director" and role:
                args = {
                    "agent": role,
                    "task": "Return the synthetic fixture reply.",
                    "async": False,
                    "context": "fresh",
                    "options": {"agentScope": "project"},
                }
                if override:
                    args["model"] = override
                call = {
                    "index": 0,
                    "id": "call_" + role,
                    "type": "function",
                    "function": {"name": "subagent", "arguments": json.dumps(args)},
                }
                delta = {"role": "assistant", "tool_calls": [call]}
                finish = "tool_calls"

            def frame(chunk, reason):
                choice = dict(index=0, delta=chunk, finish_reason=reason)
                data = json.dumps(dict(model=model, choices=[choice]))
                return f"data: {data}\n\n".encode()

            return frame(delta, None) + frame({}, finish)

        self.stream_prefix = scripted
        return self.pi_client("director", SUBAGENTS, settings=settings)

    @native_pi
    def test_native_pi_parent_and_workers_share_one_gpu(self):
        run = self.delegation({1: "production", 3: "assurance"})
        self.assertEqual(run.returncode, 0, run.stderr)
        requests = [payload for _, payload in self.calls]
        self.assertEqual(
            [p["model"] for p in requests],
            ["director", "worker", "director", "reviewer", "director"],
        )
        worker_tools = {t["function"]["name"] for t in requests[1]["tools"]}
        reviewer_tools = {t["function"]["name"] for t in requests[3]["tools"]}
        self.assertTrue({"bash", "edit", "write"} <= worker_tools)
        self.assertIn("read", reviewer_tools)
        self.assertTrue(
            reviewer_tools <= {"read", "grep", "find", "ls", "contact_supervisor"}
        )
        self.assertIn("CESAR Supervisor", json.dumps(requests[0]["messages"]))
        self.assertIn("worker-reply", json.dumps(requests[2]["messages"]))
        self.assertNotIn("worker-reply", json.dumps(requests[3]["messages"]))
        self.assertIn("reviewer-reply", json.dumps(requests[4]["messages"]))
        self.assertIn("director-reply", run.stdout)
        self.assertIsNone(fleet.current(GPU)["ticket"])

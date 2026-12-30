"""Disposable HTTP admission, drain and control tokens; no GPU or service edits."""

import ast
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock

import test_fleet  # noqa: F401
from fleet_strata_native import Gate, NativeWindow
from fleet_window_log import ManualWindow, WindowBlocked
from fleet_strata_patch import patch_source

GPU = "GPU-11111111-2222-3333-4444-555555555555"
STAGES = [
    "unload_intent",
    "unloaded",
    "media_intent",
    "media_terminal",
    "resources_free",
    "restore_intent",
    "restored",
]


class Native(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        baseline = ManualWindow(self.root, GPU, "b" * 32, "c" * 64)
        for stage in STAGES:
            baseline.record(
                stage, evidence="d" * 64 if stage == "media_terminal" else None
            )
        self.gate = Gate(self.root, GPU)
        self.gate.startup()
        self.gate.ready()
        self.calls = []
        self.started = threading.Event()
        self.finish = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, code, data, headers=None):
                body = json.dumps(data).encode()
                self.send_response(code)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _authorized(self):
                if self.headers.get("Authorization") == "Bearer synthetic":
                    return True
                self._json(401, {"error": "unauthorized"})
                return False

            def do_GET(self):
                with outer.gate.request(self, "GET") as allowed:
                    if allowed:
                        self._json(200, {"read_only": True})

            def do_POST(self):
                with outer.gate.request(self, "POST") as allowed:
                    if allowed:
                        outer.calls.append(self.path)
                        if self.path == "/slow":
                            outer.started.set()
                            outer.finish.wait(3)
                        outer.gate.ensure_load_allowed()
                        self._json(200, {"accepted": True})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.02},
            daemon=True,
        )
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join, 4)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.finish.set)
        self.window = NativeWindow(
            self.root, GPU, "a" * 32, "c" * 64, self.gate.instance
        )
        self.addCleanup(self.window.close)

    def post(self, path, token=None, auth=True, method="POST"):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            headers = {"Authorization": "Bearer synthetic" if auth else "wrong"}
            if token is not None:
                headers["X-Cesar-Window"] = token
            c.request(method, path, headers=headers)
            r = c.getresponse()
            r.read()
            return r.status
        finally:
            c.close()

    def restoration(self):
        for stage in STAGES[1:-1]:
            self.window.record(
                stage, evidence="d" * 64 if stage == "media_terminal" else None
            )

    def test_native_gate_rejects_all_write_paths_and_direct_aliases(self):
        self.assertEqual(self.post("/v1/chat/completions"), 200)
        self.window.begin()
        for path in (
            "/v1/chat/completions",
            "/v1/messages",
            "/v1/v1/messages",
            "/v1/responses",
            "/completion",
            "/v1/images/generations",
            "/settings",
            "/config",
            "/load",
            "/v1/load",
            "/v1/unload",
            "/unload?wait=10",
            "/v1/vram",
            "/slots/0?action=restore",
        ):
            self.assertEqual(self.post(path), 503, path)
        self.assertEqual(self.post("/mcp", method="GET"), 503)
        self.assertEqual(self.post("/v1/telemetry", method="GET"), 200)
        self.assertEqual(self.calls, ["/v1/chat/completions"])
        with self.assertRaises(WindowBlocked):
            self.gate.ensure_load_allowed()

    def test_drain_allows_earlier_request_but_refuses_later_ones(self):
        with ThreadPoolExecutor(2) as pool:
            slow = pool.submit(self.post, "/slow")
            self.assertTrue(self.started.wait(2))
            drain = pool.submit(self.window.begin)
            deadline = time.monotonic() + 2
            while (
                self.gate.status()["stage"] == "restored"
                and time.monotonic() < deadline
            ):
                time.sleep(0.01)
            self.assertEqual(self.gate.status()["stage"], "unload_intent")
            self.assertFalse(drain.done())
            self.assertEqual(self.post("/v1/chat/completions"), 503)
            self.finish.set()
            self.assertEqual(slow.result(timeout=3), 200)
            drain.result(timeout=3)

    def test_no_capability_before_existing_request_drains(self):
        def control():
            with self.window.permit("unload") as token:
                return self.post("/unload?wait=10", token)

        with ThreadPoolExecutor(3) as pool:
            slow = pool.submit(self.post, "/slow")
            self.assertTrue(self.started.wait(2))
            drain = pool.submit(self.window.begin)
            deadline = time.monotonic() + 2
            while (
                self.gate.status()["stage"] == "restored"
                and time.monotonic() < deadline
            ):
                time.sleep(0.01)
            self.assertEqual(self.gate.status()["stage"], "unload_intent")
            self.assertIsNone(self.window.fd)
            pending = pool.submit(control)
            self.assertFalse(pending.done())
            self.assertEqual(self.calls, ["/slow"])
            self.finish.set()
            self.assertEqual(slow.result(timeout=3), 200)
            drain.result(timeout=3)
            self.assertEqual(pending.result(timeout=3), 200)
            self.assertEqual(self.calls, ["/slow", "/unload?wait=10"])

    def test_controller_capabilities_are_authenticated_exact_path_and_one_use(self):
        self.window.begin()
        with self.window.permit("unload") as token:
            self.assertEqual(self.post("/unload?wait=10", token, auth=False), 401)
            self.assertEqual(self.post("/load", token), 503)
            self.assertEqual(self.post("/unload?wait=10", token), 200)
            self.assertEqual(self.post("/unload?wait=10", token), 503)
        self.restoration()
        with self.window.permit("load") as token:
            self.assertEqual(self.post("/load", token), 200)
            self.assertEqual(self.post("/v1/chat/completions", token), 503)
        self.window.record("restored")
        self.window.close()
        self.assertEqual(self.post("/v1/chat/completions"), 200)

    def test_writer_loss_does_not_reopen_or_allow_stale_token(self):
        self.window.begin()
        with self.window.permit("unload") as token:
            pass
        self.window.close()
        self.assertEqual(self.post("/unload?wait=10", token), 503)
        self.assertEqual(self.post("/v1/chat/completions"), 503)
        with self.assertRaises(WindowBlocked):
            Gate(self.root, GPU).startup()

    def test_close_revokes_still_open_capability_context(self):
        self.window.begin()
        with self.window.permit("unload") as token:
            self.window.close()
            self.assertEqual(self.post("/unload?wait=10", token), 503)
        self.assertEqual(self.calls, [])

    def test_unleased_reload_is_refused_even_before_window_intent(self):
        with self.assertRaises(WindowBlocked):
            self.gate.ensure_load_allowed()
        self.window.begin()
        with self.assertRaises(WindowBlocked):
            self.gate.ensure_load_allowed()

    def test_startup_shared_lease_prevents_window_from_draining_early(self):
        second = Gate(self.root, GPU)
        second.startup()
        with self.assertRaises(WindowBlocked):
            self.window.begin(timeout=0.01)
        second.ready()
        self.assertEqual(self.post("/v1/chat/completions"), 503)

    def test_changed_gate_instance_rejects_old_permit(self):
        self.window.instance = "f" * 32
        self.window.begin()
        with self.window.permit("unload") as token:
            self.assertEqual(self.post("/unload?wait=10", token), 503)

    @unittest.skipUnless(
        os.environ.get("CESAR_TEST_NATIVE_STRATA_SOURCE"),
        "opt-in exact active service source",
    )
    def test_exact_patch_compiles_and_cannot_be_applied_twice(self):
        source = Path(os.environ["CESAR_TEST_NATIVE_STRATA_SOURCE"]).read_bytes()
        patched = patch_source(source)
        compile(patched, "guarded-server.py", "exec")
        self.assertIn(b"cesar_gate.startup()", patched)
        self.assertIn(b'with cesar_gate.request(self, "POST")', patched)
        self.assertIn(b'with cesar_gate.request(self, "GET")', patched)
        with self.assertRaises(ValueError):
            patch_source(patched)
        with self.assertRaises(ValueError):
            patch_source(source + b"\n")
        # Execute the exact patched wrappers and vendor load method, but never
        # import the vendor module or create an actual engine or service.
        tree = ast.parse(patched)
        service = next(
            n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Service"
        )
        methods = [
            n
            for n in service.body
            if isinstance(n, ast.FunctionDef)
            and n.name in ("ensure_loaded", "_cesar_ensure_loaded")
        ]
        fake = ast.ClassDef(
            name="Double", bases=[], keywords=[], body=methods, decorator_list=[]
        )
        main = next(
            n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"
        )

        class Busy(RuntimeError):
            def __init__(self, message, **kwargs):
                super().__init__(message)

        scope = {"cesar_gate": self.gate, "GpuBusy": Busy}
        exec(
            compile(
                ast.fix_missing_locations(
                    ast.Module(body=[fake, main], type_ignores=[])
                ),
                "isolated-patched-wrappers",
                "exec",
            ),
            scope,
        )
        model = scope["Double"]()
        model.engine = Mock(unloaded=True)
        model.loaded = lambda: False
        model._vision_down = lambda: False
        model.before_load = None
        model.min_free_vram_mib = 0
        model.restore_after_load = False
        model.vram_reserve = None
        with self.assertRaises(RuntimeError):
            model.ensure_loaded()
        model.engine.restart.assert_not_called()
        calls = []

        def startup_double(*args, **kwargs):
            calls.append("engine-construction")
            model.ensure_loaded()
            self.gate.ready()
            return 42

        scope["_cesar_main"] = startup_double
        self.assertEqual(scope["main"]([]), 42)
        model.engine.restart.assert_called_once()
        self.assertIsNone(self.gate._startup)
        self.window.begin()
        with self.assertRaises(WindowBlocked):
            scope["main"]([])
        self.assertEqual(calls, ["engine-construction"])
        # Execute the actual patched HTTP wrappers, retaining original auth
        # in the delegated path and proving it is not called when fenced.
        make_handler = next(
            n
            for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name == "make_handler"
        )
        handler_class = next(
            n for n in make_handler.body if isinstance(n, ast.ClassDef)
        )
        methods = [
            n
            for n in handler_class.body
            if isinstance(n, ast.FunctionDef)
            and n.name in ("do_GET", "do_POST", "_cesar_post")
        ]
        fake_http = ast.ClassDef(
            name="HttpDouble", bases=[], keywords=[], body=methods, decorator_list=[]
        )
        scope["BadBody"] = type("BadBody", (Exception,), {})
        exec(
            compile(
                ast.fix_missing_locations(
                    ast.Module(body=[fake_http], type_ignores=[])
                ),
                "isolated-patched-http",
                "exec",
            ),
            scope,
        )
        from email.message import Message

        handler = scope["HttpDouble"]()
        handler.path = "/v1/chat/completions"
        handler.headers = Message()
        handler._authorized = lambda: True
        handler._post = Mock()
        handler._json = Mock()
        handler.do_POST()
        handler._post.assert_not_called()
        self.assertEqual(handler._json.call_args.args[0], 503)
        with self.window.permit("unload") as token:
            handler.path = "/unload?wait=10"
            handler.headers["X-Cesar-Window"] = token
            handler.do_POST()
            handler._post.assert_called_once()
        self.restoration()
        self.window.record("restored")
        self.window.close()
        del handler.headers["X-Cesar-Window"]
        handler.path = "/v1/chat/completions"
        handler.do_POST()
        self.assertEqual(handler._post.call_count, 2)
        handler._authorized = lambda: False
        handler.do_POST()
        self.assertEqual(handler._post.call_count, 2)


if __name__ == "__main__":
    unittest.main()

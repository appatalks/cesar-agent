"""Run only within test_fleet_background.py's isolated namespaces."""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch


def require_isolation():
    for namespace in ("net", "pid"):
        original = os.environ.get(f"CESAR_TEST_{namespace.upper()}NS")
        if not original or os.readlink(f"/proc/self/ns/{namespace}") == original:
            raise RuntimeError("requires isolated PID and network namespaces")


require_isolation()
sys.path.insert(0, "/src/tests")
import test_fleet as fixture  # noqa: E402


ROOT = Path("/tmp/runs/async-subagent-runs")


class Script:
    """Scripted director and child responses; never invoke a real model."""

    def __init__(self):
        self.director = 0
        self.worker = 0

    def __call__(self, payload):
        model = payload["model"]
        if model != "director":
            self.worker += 1
            text = "worker-one" if self.worker == 1 else "worker-two"
            return self.sse(model, {"role": "assistant", "content": text}, "stop")
        self.director += 1
        if self.director == 1:
            # Override the project Assurance route, but not its read-only tools.
            return self.tool(
                "subagent",
                {
                    "agent": "assurance",
                    "context": "fresh",
                    "async": True,
                    "options": {"agentScope": "project"},
                    "timeoutMs": 15000,
                    "model": "fleet-worker/worker",
                    "task": "first-fixture",
                },
            )
        return self.follow_up(model)

    def follow_up(self, model):
        if self.director in (2, 5):
            return self.tool("subagent_wait", {"all": True})
        if self.director in (3, 4):
            # Use the documented lifecycle artifact, not human status text.
            first = list(ROOT.glob("*/status.json"))
            if len(first) == 1:
                args = {"id": first[0].parent.name, "message": "second-fixture"}
                if self.director == 3:
                    args.update(
                        message="prohibited-resume",
                        options={"model": "fleet-reviewer/reviewer"},
                    )
                return self.tool("subagent_resume", args)
        return self.sse(
            model, {"role": "assistant", "content": "director-finished"}, "stop"
        )

    def tool(self, name, arguments):
        call = {
            "index": 0,
            "id": f"call_{self.director}",
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)},
        }
        return self.sse(
            "director", {"role": "assistant", "tool_calls": [call]}, "tool_calls"
        )

    @staticmethod
    def sse(model, delta, finish):
        def frame(chunk, reason):
            choice = dict(index=0, delta=chunk, finish_reason=reason)
            data = json.dumps(dict(model=model, choices=[choice]))
            return f"data: {data}\n\n".encode()

        return frame(delta, None) + (frame({}, finish) if finish else b"")


class StopScript(Script):
    """Hold the worker stream open across native stop, then truncate it."""

    def __init__(self):
        super().__init__()
        self.active = threading.Event()
        self.release = threading.Event()
        self.ticket = None

    def __call__(self, payload):
        if payload["model"] == "worker":
            return self.sse("worker", {"role": "assistant", "content": "partial"}, None)
        return super().__call__(payload)

    def tail(self, payload):
        if payload["model"] == "worker":
            self.ticket = fixture.fleet.current(fixture.GPU)["ticket"]
            self.active.set()
            self.release.wait(65)
            return b""  # No [DONE] receipt, even after the child has exited.
        return b"data: [DONE]\n\n"

    def follow_up(self, model):
        if self.director == 3:
            return self.tool("subagent_wait", {"all": True, "timeoutMs": 10000})
        if self.director == 4:
            # The parent publishes proof on runner close. Keep it alive after
            # the stop acknowledgement instead of exiting on logical status.
            (proof,) = ROOT.glob("*/process-terminal.json")
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if json.loads(proof.read_text())["state"] != "pending":
                    break
                time.sleep(0.05)
        if self.director == 2 and self.active.wait(10):
            (status,) = ROOT.glob("*/status.json")
            return self.tool("subagent_stop", {"ids": [status.parent.name]})
        return self.sse(
            model, {"role": "assistant", "content": "director-finished"}, "stop"
        )


class Lifecycle(unittest.TestCase):
    def setUp(self):
        fx = self.fx = fixture.GatewayTests()
        self.addCleanup(fx.doCleanups)
        fx.setUp()
        fx.finish.set()
        self.processed = threading.Event()
        original = fixture.Handler.do_POST

        def record(handler):
            try:
                return original(handler)
            finally:
                if handler.server is fx.gateway and getattr(handler, "started", False):
                    self.processed.set()

        # Count attempted routes too: a rejected fallback would never appear
        # in the upstream request log.
        self.posts = self.enterContext(
            patch.object(fixture.Handler, "do_POST", autospec=True, side_effect=record)
        )
        self.ports = [fx.gateway.upstream, fx.gateway.server_port]

    def background(self, script):
        fx = self.fx
        fx.stream_prefix = script
        # Background workers may overlap parent inference. Separate synthetic
        # devices keep transport contention out of the lifecycle experiment.
        devices = [
            (gpu, "mock", "8192", "4096", "0") for gpu in (fixture.GPU, fixture.OTHER)
        ]
        self.enterContext(
            patch.object(
                fixture.node,
                "query",
                side_effect=lambda f: devices if f.startswith("gpu=") else [],
            )
        )
        home = Path.home()
        project = home / "project"
        project.mkdir()
        fixture.install(
            project,
            True,
            host="pi",
            worker_model="fleet-worker/worker",
            assurance_model="fleet-reviewer/reviewer",
        )
        agent = Path(os.environ["PI_CODING_AGENT_DIR"])
        agent.mkdir()
        routes = {"worker": fx.gateway}
        for model in ("director", "reviewer"):
            routes[model] = fx.start(
                fixture.Gateway(0, fx.gateway.upstream, fixture.OTHER, model, 0)
            )
            self.ports.append(routes[model].server_port)
        providers = {
            "fleet-" + model: dict(
                baseUrl=f"http://127.0.0.1:{gateway.server_port}/v1",
                api="openai-completions",
                apiKey="$CESAR_FLEET_TOKEN",
                models=[{"id": model}],
            )
            for model, gateway in routes.items()
        }
        (agent / "models.json").write_text(json.dumps({"providers": providers}))
        env = dict(os.environ)
        env.pop("CESAR_LOCAL_API_KEY")

        # A private PID namespace lets us detect even a runner that detached
        # into a new process group, without relying on plugin PID bookkeeping.
        def processes():
            return {p.name for p in Path("/proc").iterdir() if p.name.isdigit()}

        baseline = processes()
        run = subprocess.run(
            [
                "pi",
                "--offline",
                "--no-mcp",
                "--no-extensions",
                "--no-skills",
                "--no-context-files",
                "--no-prompt-templates",
                "--approve",
                "--extension",
                "/plugins/node_modules/pi-subagents/index.js",
                "--tools",
                "subagent,subagent_wait,subagent_resume,subagent_stop",
                "--provider",
                "fleet-director",
                "--model",
                "director",
                "-p",
                "Synthetic lifecycle test",
            ],
            cwd=project,
            env=env,
            stdin=subprocess.DEVNULL,
            text=True,
            capture_output=True,
            timeout=55,
        )
        self.assertEqual(run.returncode, 0, run.stderr[-500:])
        deadline = time.monotonic() + 3
        while processes() - baseline and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(processes() - baseline, "detached Pi processes remain")
        calls = [payload for _, payload in fx.calls]
        self.assertEqual(self.posts.call_count, len(calls))
        self.assertEqual(calls[-1]["model"], "director")
        self.assertIn("director-finished", run.stdout)
        self.assertIsNone(fixture.fleet.current(fixture.OTHER)["ticket"])
        workers = [p for p in calls if p["model"] != "director"]
        director = [p for p in calls if p["model"] == "director"]
        return workers, director

    def test_stop(self):
        script = StopScript()
        self.fx.addCleanup(script.release.set)
        self.fx.stream_tail = script.tail
        workers, director = self.background(script)
        self.assertEqual([p["model"] for p in workers], ["worker"])
        self.assertTrue(script.active.is_set() and script.ticket)
        (path,) = ROOT.glob("*/status.json")
        status = json.loads(path.read_text())
        proof = json.loads(path.with_name("process-terminal.json").read_text())
        self.assertEqual(status["state"], "stopped")
        self.assertEqual(proof["runId"], path.parent.name)
        self.assertEqual(proof["state"], "observed")
        stop = next(
            m for m in director[-1]["messages"] if m.get("tool_call_id") == "call_2"
        )
        self.assertIn(
            f"Stop requested for async run {path.parent.name}", stop["content"]
        )
        self.assertFalse(self.processed.is_set())
        for truncated in (False, True):
            if truncated:
                script.release.set()
                self.assertTrue(self.processed.wait(5))
            self.assertEqual(self.fx.request(model="worker").status, 409)
            self.assertEqual(
                fixture.fleet.current(fixture.GPU)["ticket"], script.ticket
            )
        self.assertEqual(len(self.fx.calls), len(director) + 1)

    def test_direct(self):
        fx = self.fx

        def direct(mode):
            before = self.posts.call_count
            env = dict(os.environ)
            env.pop("CESAR_LOCAL_API_KEY")
            run = subprocess.run(
                [
                    "/usr/bin/node",
                    "/src/tests/fixtures/pi_direct.mjs",
                    str(fx.gateway.server_port),
                    mode,
                ],
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=12,
            )
            self.assertEqual(run.returncode, 0, run.stderr[-700:])
            self.assertEqual(run.stdout.strip(), f"direct-{mode}-ok")
            self.assertEqual(self.posts.call_count, before + 1)

        with fixture.fleet.reserve(fixture.GPU, 0):
            direct("busy")
            self.assertFalse(fx.calls)
        direct("success")
        self.assertEqual(len(fx.calls), 1)
        self.assertIsNone(fixture.fleet.current(fixture.GPU)["ticket"])
        fx.tail = b""
        direct("uncertain")
        ticket = fixture.fleet.current(fixture.GPU)["ticket"]
        self.assertTrue(ticket)
        direct("busy")
        self.assertEqual(fixture.fleet.current(fixture.GPU)["ticket"], ticket)
        self.assertEqual(len(fx.calls), 2)
        for auth, payload in fx.calls:
            self.assertEqual(auth, "Bearer upstream-only")
            self.assertEqual(payload["model"], "worker")
            self.assertTrue(payload["stream"])

    def test_resume(self):
        workers, director = self.background(Script())
        agent = Path(os.environ["PI_CODING_AGENT_DIR"])
        self.assertEqual([p["model"] for p in workers], ["worker", "worker"])
        denial = next(
            m
            for m in director[3]["messages"]
            if m.get("role") == "tool" and m.get("tool_call_id") == "call_3"
        )
        self.assertIn("does not accept a model override", denial["content"])
        self.assertIn("worker-two", json.dumps(director[-1]["messages"]))
        for worker in workers:
            tools = {item["function"]["name"] for item in worker["tools"]}
            self.assertIn("read", tools)
            self.assertTrue(
                tools <= {"read", "grep", "find", "ls", "contact_supervisor"}
            )
            self.assertNotIn("prohibited-resume", json.dumps(worker["messages"]))
        self.assertIn("first-fixture", json.dumps(workers[0]["messages"]))
        self.assertIn("worker-one", json.dumps(workers[1]["messages"]))
        self.assertIn("second-fixture", json.dumps(workers[1]["messages"]))
        runs = list(ROOT.glob("*/status.json"))
        self.assertEqual(len(runs), 2)
        for path in runs:
            status = json.loads(path.read_text())
            proof = json.loads(path.with_name("process-terminal.json").read_text())
            self.assertEqual(status["state"], "complete")
            session = Path(status["sessionFile"])
            self.assertTrue(session.resolve().is_relative_to(agent))
            messages = [
                json.loads(line).get("message", {})
                for line in session.read_text().splitlines()
            ]
            observed = [
                (msg.get("provider"), msg.get("model"))
                for msg in messages
                if msg.get("role") == "assistant"
            ]
            self.assertEqual(set(observed), {("fleet-worker", "worker")})
            self.assertEqual(proof["runId"], path.parent.name)
            self.assertEqual(proof["state"], "observed")
        self.assertIsNone(fixture.fleet.current(fixture.GPU)["ticket"])

    def tearDown(self):
        self.assertTrue(self.fx.doCleanups())
        for port in self.ports:
            with self.assertRaises(ConnectionRefusedError):
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    self.fail(f"listener on {port} survived teardown")


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=0).result
    if not result.wasSuccessful():
        sys.exit(1)
    print("lifecycle-ok")

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SKILL = Path(__file__).resolve().parents[1] / "skills/cesar-hybrid"
RUNTIME = SKILL.parents[1] / ".github/cesar"
FIXTURE = Path(__file__).resolve().parent / "fixtures/marker.json"
sys.path.insert(0, str(RUNTIME))
sys.path.insert(0, str(SKILL / "scripts"))
import cesar  # noqa: E402
import providers as api  # noqa: E402
from install import install, media_summary  # noqa: E402


class Hybrid(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.queue = self.root / "queue.db"
        self.db = sqlite3.connect(self.root / "run.db")
        self.addCleanup(self.db.close)
        self.spec = json.loads(FIXTURE.read_text())

    def run_state(self):
        return cesar.Run(self.db, api.config("mock"), self.spec, self.queue)

    def test_accept_resume_and_stale(self):
        run = self.run_state()
        run.execute(self.spec)
        task = run.tasks["marker"]
        self.assertEqual((task["state"], task["attempt"]), ("ACCEPTED", 2))
        self.assertEqual(task["results"], {"T1": True})
        self.assertTrue(task["review"]["approve"] and task["decision"]["approve"])
        metrics = [
            json.loads(row[0])
            for row in self.db.execute(
                "SELECT data FROM events WHERE event='metric' ORDER BY seq"
            )
        ]
        self.assertEqual(
            [x["role"] for x in metrics],
            [
                "supervisor",
                "production",
                "assurance",
                "production",
                "assurance",
                "supervisor",
            ],
        )
        self.assertTrue(all(x["mock"] and x["usage"] is None for x in metrics))
        before = self.db.total_changes
        self.run_state().execute(self.spec)
        self.assertEqual(before, self.db.total_changes)
        task["text"] = "changed"
        run.log("marker", "checkpoint", task)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.run_state().execute(self.spec)

    def test_restored_evidence(self):
        run = self.run_state()
        run.execute(self.spec)
        task = run.tasks["marker"]
        for changes in [
            dict(review=None),
            dict(results=None, state="DECISION"),
            dict(review=dict(task["review"], confidence="low"), state="DECISION"),
            dict(review=dict(task["review"], findings={"T1": "ok"})),
            dict(decision=dict(task["decision"], revision="obsolete")),
        ]:
            run.log("marker", "checkpoint", dict(task, **changes))
            with self.assertRaises(ValueError):
                self.run_state()

    def test_remote_pause_and_resume(self):
        self.spec.extend(
            [
                dict(self.spec[0], id="dependent", depends=["marker"], priority=10),
                dict(self.spec[0], id="other"),
            ]
        )
        mock = cesar.mock

        def unavailable(role, data):
            if role == "supervisor" and "tasks" not in data:
                raise api.Unavailable("allowance exhausted")
            return mock(role, data)

        run = self.run_state()
        with patch.object(cesar, "mock", unavailable):
            run.execute(self.spec)
        self.assertEqual(
            [t["state"] for t in run.tasks.values()],
            ["DECISION", "PENDING", "DECISION"],
        )
        resumed = self.run_state()
        resumed.execute(self.spec)
        self.assertTrue(
            all(
                t["state"] == "ACCEPTED" and t["attempt"] == 2
                for t in resumed.tasks.values()
            )
        )

    def test_scope_and_escalation(self):
        with self.assertRaises(ValueError):
            cesar.validate([dict(self.spec[0], id="../x")])
        with self.assertRaises(ValueError):
            cesar.validate([dict(self.spec[0], depends=["marker"])])
        with patch.dict(os.environ, CESAR_LOCAL_ENDPOINT="https://example.org/v1"):
            with self.assertRaises(ValueError):
                api.config("hybrid")
        run = self.run_state()
        mock = cesar.mock
        with patch.object(
            cesar,
            "mock",
            lambda role, data: {"text": "ready", "tool": "spawn"}
            if role == "production"
            else mock(role, data),
        ):
            run.execute(self.spec)
        self.assertEqual(run.tasks["marker"]["state"], "ESCALATED")
        run.execute(self.spec)
        self.assertEqual(run.tasks["marker"]["state"], "BLOCKED")

    def test_stalled_corrections_escalate(self):
        run = self.run_state()
        mock = cesar.mock
        with patch.object(
            cesar,
            "mock",
            lambda role, data: {"text": "draft"}
            if role == "production"
            else mock(role, data),
        ):
            run.execute(self.spec)
        self.assertEqual(run.tasks["marker"]["attempt"], 3)
        self.assertEqual(run.tasks["marker"]["stalls"], 2)
        self.assertEqual(run.tasks["marker"]["state"], "BLOCKED")

    def test_changing_findings_still_hit_attempt_limit(self):
        run = self.run_state()
        original = cesar.mock

        def changing(role, data):
            if role == "production":
                return {"text": f"ready candidate {data['attempt']}"}
            result = original(role, data)
            if role == "assurance":
                result["findings"]["T1"] = data["artifact"] + " requires correction"
            return result

        with patch.object(cesar, "mock", changing):
            run.execute(self.spec)
        self.assertEqual(run.budget["production"]["marker"], 4)
        self.assertEqual(run.tasks["marker"]["state"], "BLOCKED")

    def test_budget_pause_and_explicit_grant(self):
        self.spec = [dict(self.spec[0], id=f"t{i}") for i in range(6)]
        run = cesar.Run(
            self.db, api.config("mock"), self.spec, self.queue, "conservative"
        )
        run.execute(self.spec)
        self.assertEqual(run.budget["used"], 30)
        self.assertEqual(run.tasks["t5"]["state"], "DECISION")
        resumed = self.run_state()
        resumed.execute(self.spec)
        self.assertEqual(resumed.budget["used"], 30)
        self.assertEqual(resumed.budget["pause"], "invocation limit reached")
        resumed.extend("conservative")
        final = self.run_state()
        final.execute(self.spec)
        self.assertEqual(final.budget["used"], 31)
        self.assertEqual(final.tasks["t5"]["state"], "ACCEPTED")
        with self.assertRaises(ValueError):
            final.extend("balanced")

    def test_deadline_survives_restart(self):
        run = self.run_state()
        with patch.object(cesar.time, "time", return_value=run.budget["deadline"]):
            self.run_state().execute(self.spec)
        restored = self.run_state()
        self.assertEqual(restored.budget["pause"], "run deadline reached")
        self.assertEqual(restored.budget["used"], 0)

    def test_deadline_interrupts_inflight_call(self):
        run = self.run_state()
        run.budget["deadline"] = time.time() + 0.1
        with patch.object(cesar, "mock", side_effect=lambda *_: time.sleep(1)):
            run.execute(self.spec)
        restored = self.run_state()
        self.assertEqual(restored.budget["pause"], "run deadline reached")
        self.assertEqual(restored.budget["used"], 1)
        self.assertEqual(restored.tasks["marker"]["state"], "PENDING")

    def test_failed_supervisor_dispatches_are_charged(self):
        original = cesar.mock

        def unavailable(role, data):
            if data.get("event") == "DECISION":
                raise api.Unavailable("transport")
            return original(role, data)

        with patch.object(cesar, "mock", unavailable):
            for _ in range(4):
                run = self.run_state()
                run.execute(self.spec)
        self.assertEqual(run.budget["supervisor"]["marker"], 3)
        self.assertEqual(run.tasks["marker"]["state"], "BLOCKED")

    def test_pi_no_fallback(self):
        with patch.object(api, "pi", return_value='{"authType":"api_key"}') as pi:
            with self.assertRaises(api.Unavailable):
                api.check_pi()
            pi.assert_called_once()
        wrong_model = dict(
            type="message_end",
            message=dict(
                role="assistant",
                provider=api.CODEX,
                model="different",
                stopReason="stop",
                content=[],
            ),
        )
        with patch.object(
            api,
            "pi",
            side_effect=[
                '{"authType":"oauth","status":"ready","provider":"openai-codex"}',
                json.dumps(wrong_model),
            ],
        ):
            with self.assertRaises(ValueError):
                api.executive("test", {"requested": "standard"})

    def test_private_endpoint_auth(self):
        with (
            patch.dict(
                os.environ,
                CESAR_LOCAL_ENDPOINT="http://10.20.30.40:8080/v1",
                CESAR_LOCAL_API_KEY="fixture-key",
            ),
            patch.object(api.http.client, "HTTPConnection") as client,
        ):
            settings = api.config("hybrid")
            self.assertNotIn("fixture-key", json.dumps(settings))
            response = client.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b"{}"
            api.request(settings)
            client.assert_called_once_with("10.20.30.40", 8080, timeout=api.TIMEOUT)
            self.assertEqual(
                client.return_value.request.call_args.kwargs["headers"][
                    "Authorization"
                ],
                "Bearer fixture-key",
            )
            response.status = 401
            with self.assertRaisesRegex(api.Unavailable, "CESAR_LOCAL_API_KEY"):
                api.request(settings, {"model": settings["model"]})
            self.assertEqual(
                client.return_value.request.call_args.args[3]["Authorization"],
                "Bearer fixture-key",
            )
        for host in ("8.8.8.8", "169.254.169.254", "172.32.0.1", "user@10.0.0.1"):
            with self.assertRaises(ValueError):
                api.local_address(f"http://{host}:8080/v1")

    def test_adapter_contracts(self):
        settings = api.config("hybrid")
        metric = {"requested": "high", "effective": None}
        packet = json.dumps(dict(approve=True, reason="verified marker"))
        event = dict(
            type="message_end",
            message=dict(
                role="assistant",
                model=api.ASTRA,
                provider=api.CODEX,
                stopReason="stop",
                content=[dict(type="text", text=packet)],
                usage=dict(input=33, output=9),
            ),
        )
        with patch.object(
            api,
            "pi",
            side_effect=[
                '{"authType":"oauth","status":"ready","provider":"openai-codex"}',
                json.dumps(event),
            ],
        ) as pi:
            result = api.invoke(settings, self.queue, "supervisor", {}, metric)
            self.assertTrue(result["approve"])
            self.assertIn("--no-tools", pi.call_args.args)
            args = pi.call_args.args
            self.assertEqual(args[args.index("--provider") + 1], "openai-codex")
            self.assertEqual(args[args.index("--model") + 1], "gpt-6.3-astra")
            self.assertEqual(metric["usage"]["input"], 33)
            self.assertIsNone(metric["effective"])

        response = dict(
            model=settings["model"],
            choices=[
                dict(finish_reason="stop", message=dict(content='{"text":"ready"}'))
            ],
            usage=dict(completion_tokens=4),
        )
        with patch.object(api, "request", return_value=response) as backend:
            metric = {}
            self.assertEqual(
                api.invoke(settings, self.queue, "production", {}, metric),
                {"text": "ready"},
            )
            self.assertEqual(metric["usage"], {"completion_tokens": 4})
            self.assertNotIn("tools", backend.call_args.args[1])
            backend.side_effect = api.Unavailable("transport")
            with self.assertRaises(api.Unavailable):
                api.invoke(settings, self.queue, "assurance", {}, metric)
            with self.assertRaises(api.Unavailable), api.permit(self.queue, 0.05):
                self.fail("transport failure must quarantine permit")

    def test_process_serialization_and_crash(self):
        code = """import sys,time,os,providers
with providers.permit(sys.argv[1],2):
    print('entered',flush=True)
    if sys.argv[2]=='crash':
        os._exit(7)
    time.sleep(.15)
"""

        def child(mode):
            return subprocess.Popen(
                [sys.executable, "-B", "-c", code, str(self.queue), mode],
                cwd=RUNTIME,
                stdout=subprocess.PIPE,
            )

        with child("hold") as first:
            self.assertEqual(first.stdout.readline(), b"entered\n")
            start = time.monotonic()
            with api.permit(self.queue, 2):
                self.assertGreater(time.monotonic() - start, 0.10)
            self.assertEqual(first.wait(), 0)
        with child("crash") as failed:
            self.assertEqual(failed.wait(), 7)
        with self.assertRaises(api.Unavailable), api.permit(self.queue, 0.06):
            self.fail("uncertain request released")
        api.reconcile(self.queue, 3)
        with api.permit(self.queue, 1):
            pass

    def test_media_discovery_distinguishes_tools_from_direct_access(self):
        with patch(
            "install.shutil.which", side_effect={"whisper": "/private/whisper"}.get
        ) as lookup:
            managed = "\n".join(media_summary("managed"))
            lookup.assert_not_called()
            self.assertIn("text only", managed)
            native = "\n".join(media_summary("native"))
            pi = "\n".join(media_summary("native", "pi"))
        self.assertIn("Speech recognition: whisper", native)
        self.assertIn("Speech synthesis: not detected", native)
        self.assertNotIn("/private/", native)
        self.assertIn("unverified", native)
        self.assertIn("attach images to /cesar with an image-capable parent model", pi)
        self.assertIn("Setup does not verify vision", pi)
        self.assertIn("Workers view image files with read", native)
        self.assertNotIn("/cesar", native)

    def test_project_tool_discovery_and_curated_routes(self):
        (self.root / "AGENTS.md").write_text("Use ComfyUI. Old: FFmpeg. Private notes.")
        (self.root / "requirements.txt").write_text("faster-whisper==1.2.0\n")
        (self.root / "README.md").symlink_to(self.root / "AGENTS.md")
        path = self.root / ".cesar/engines.json"
        install(self.root)
        self.assertFalse(path.exists())
        install(self.root, True)
        registry = json.loads(path.read_text())
        self.assertEqual(
            set(registry["engines"]), {"comfyui", "ffmpeg", "faster-whisper"}
        )
        self.assertEqual(registry["engines"]["ffmpeg"]["sources"], ["AGENTS.md"])
        self.assertNotIn("Private notes", path.read_text())
        self.assertEqual(registry["routes"], {})
        registry["engines"]["studio"] = {"lessons": ["prefer small batches"]}
        registry["routes"]["video"] = ["studio", "comfyui"]
        saved = json.dumps(registry)
        path.write_text(saved)
        (self.root / "Makefile").write_text("studio: ffprobe\n")
        install(self.root, True)
        self.assertEqual(path.read_text(), saved)
        registry["routes"]["video"] = ["missing"]
        path.write_text(json.dumps(registry))
        with self.assertRaisesRegex(ValueError, "known engine"):
            install(self.root)

    def test_native_installs_only_host_roles(self):
        install(
            self.root,
            True,
            worker_model="Local (host)",
            supervisor_model="Executive (host)",
        )
        agents = self.root / ".github/agents"
        self.assertEqual(len(list(self.root.rglob("*.md"))), 3)
        self.assertIn(
            'model: "Local (host)"', (agents / "production.agent.md").read_text()
        )
        self.assertIn(
            'model: "Executive (host)"', (agents / "supervisor.agent.md").read_text()
        )
        self.assertFalse((self.root / ".github/cesar").exists())
        pi = self.root / "project"
        pi.mkdir()
        with self.assertRaises(ValueError):
            install(pi, True, host="pi")
        for _ in range(2):
            install(pi, True, host="pi", worker_model="local/worker")
        self.assertFalse((pi / ".github").exists())
        prompt = (pi / ".pi/prompts/cesar.md").read_text()
        self.assertIn("User objective: $ARGUMENTS", prompt)
        self.assertIn('options: { agentScope: "project" }', prompt)
        self.assertIn('context: "fresh", async: false', prompt)
        self.assertIn("Use images attached to this Pi turn as direct evidence", prompt)
        self.assertIn("missing or cannot be inspected, report the limitation", prompt)
        self.assertIn("pass its workspace file path", prompt)
        children = pi / ".pi/agents"
        for role in ("production", "assurance"):
            self.assertIn("with your read tool", (children / f"{role}.md").read_text())
        self.assertEqual(
            {p.stem for p in children.iterdir()}, {"production", "assurance"}
        )
        self.assertIn('model: "local/worker"', (children / "production.md").read_text())
        self.assertIn(
            "tools: read, grep, find, ls\n", (children / "assurance.md").read_text()
        )

    def test_separate_pi_reviewer_preserves_parent_and_worker(self):
        options = dict(host="pi", worker_model="fleet-a/builder")
        with self.assertRaises(ValueError):
            install(self.root, True, assurance_model="ambiguous", **options)
        install(self.root, True, assurance_model="fleet-b/reviewer", **options)
        pi = self.root / ".pi"
        self.assertIn(
            'model: "fleet-a/builder"', (pi / "agents/production.md").read_text()
        )
        self.assertIn(
            'model: "fleet-b/reviewer"', (pi / "agents/assurance.md").read_text()
        )
        self.assertNotIn("fleet-", (pi / "prompts/cesar.md").read_text())

    def test_native_web_is_optional_and_preserves_role_boundaries(self):
        with self.assertRaises(ValueError):
            install(self.root, True, mode="managed", web=True)
        install(self.root, True, web=True)
        agents = self.root / ".github/agents"
        for role in ("supervisor", "production", "assurance"):
            header = (agents / f"{role}.agent.md").read_text().split("\n---\n")[0]
            tools = next(
                line for line in header.splitlines() if line.startswith("tools:")
            )
            self.assertIn("web", tools)
            self.assertEqual("agent" in tools, role == "supervisor")
            self.assertEqual("execute" in tools, role == "production")
        pi = self.root / "pi"
        pi.mkdir()
        install(pi, True, host="pi", worker_model="local/worker", web=True)
        for role in ("production", "assurance"):
            header = (pi / f".pi/agents/{role}.md").read_text().split("\n---\n")[0]
            self.assertIn(
                "web_search, fetch_content, get_search_content, source_check", header
            )
            self.assertNotIn("subagent", header)
            self.assertEqual("bash" in header, role == "production")

    def test_correct_without_reset_or_disclosure(self):
        run = self.run_state()
        original = cesar.mock

        def reject(role, data):
            if data.get("event") == "DECISION":
                self.assertNotIn("candidate", data)
                return dict(approve=False, reason="clarify marker")
            return original(role, data)

        with patch.object(cesar, "mock", reject):
            run.execute(self.spec)
        self.assertEqual(run.tasks["marker"]["state"], "BLOCKED")
        self.run_state().reopen("marker")
        resumed = self.run_state()
        resumed.share_candidate = True
        with patch.object(cesar, "mock", wraps=original) as dispatch:
            resumed.execute(self.spec)
        self.assertEqual(
            dispatch.call_args_list[0].args[1]["executive_feedback"], "clarify marker"
        )
        self.assertEqual(dispatch.call_args.args[1]["candidate"], "ready")
        self.assertEqual(resumed.budget["used"], 9)
        self.assertEqual(resumed.tasks["marker"]["state"], "ACCEPTED")
        with self.assertRaises(ValueError):
            resumed.reopen("marker")

    def test_reasoning_and_exact_checks(self):
        wrapped = 'Answer: ```json\n{"text":"a } b"}\n```'
        self.assertEqual(api.parse_packet(wrapped, True), {"text": "a } b"})
        with self.assertRaises(ValueError):
            api.parse_packet(wrapped)
        for bad in ("", '{"text":"a"} {"text":"b"}', '{"text":'):
            with self.assertRaises(ValueError):
                api.parse_packet(bad, True)
        checks = {"a": "equals:ready", "b": "contains:ready"}
        cesar.validate([dict(self.spec[0], checks=checks)])
        self.assertEqual(cesar.verify("not ready", checks), {"a": False, "b": True})
        with patch.dict(os.environ, CESAR_BACKEND_PROFILE="reasoning"):
            settings = api.config("local-only")
        choice = dict(finish_reason="stop", message=dict(content=wrapped))
        with patch.object(
            api, "request", return_value=dict(model=settings["model"], choices=[choice])
        ) as req:
            self.assertEqual(
                api.invoke(settings, self.queue, "production", {}, {}),
                {"text": "a } b"},
            )
            self.assertEqual(req.call_args.args[1]["max_tokens"], 12288)
            choice["finish_reason"] = "length"
            with self.assertRaisesRegex(ValueError, "truncated"):
                api.invoke(settings, self.queue, "production", {}, {})

    def test_preview_install_conflict(self):
        memory = self.root / ".agent-memory"
        memory.mkdir()
        (memory / "record.md").write_text("retain")
        (self.root / "AGENTS.md").write_text("local")
        install(self.root, mode="managed")
        self.assertFalse((self.root / ".github").exists())
        install(self.root, True, mode="managed")
        install(self.root, True, mode="managed")
        dest = self.root / ".github/skills/cesar-hybrid"
        self.assertFalse((dest / "example.json").exists())
        self.assertFalse((self.root / "tests").exists())
        subprocess.run(
            [
                sys.executable,
                "-B",
                str(self.root / ".github/cesar/cesar.py"),
                "run",
                "--profile",
                "mock",
                "--spec",
                str(FIXTURE),
            ],
            cwd=self.root,
            env=dict(os.environ, HOME=str(self.root)),
            check=True,
            capture_output=True,
        )
        (dest / "SKILL.md").write_text("local edits")
        with self.assertRaises(ValueError):
            install(self.root, True, mode="managed")
        self.assertEqual((self.root / "AGENTS.md").read_text(), "local")
        self.assertEqual((memory / "record.md").read_text(), "retain")

    def test_delegation_boundaries(self):
        run = self.run_state()
        for role in ("specialist", "assurance", "production"):
            with self.assertRaisesRegex(ValueError, "unauthorized delegation"):
                run.call("", role, {}, {})
        with patch.object(
            cesar,
            "mock",
            return_value={
                "assignments": {"marker": "draft", "extra": "start another worker"}
            },
        ):
            with self.assertRaises(ValueError):
                run.execute(self.spec)
        self.assertEqual(run.tasks["marker"]["state"], "PENDING")

    def test_installed_dispatch_over_http(self):
        install(self.root, True, mode="managed")
        github = self.root / ".github"
        agents = github / "agents"
        for agent in agents.glob("*.agent.md"):
            with agent.open("a") as out:
                out.write(f"\nDomain: {agent.stem}\n")
        traces = []
        active = peak = 0
        lock = threading.Lock()
        model = "qwen4-local"

        class Endpoint(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send_json(self, value):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(value).encode())

            def do_GET(self):
                self.send_json({"data": [{"id": model}]})

            def do_POST(self):
                nonlocal active, peak
                request = json.loads(
                    self.rfile.read(int(self.headers["Content-Length"]))
                )
                prompt = request["messages"][0]["content"]
                role = prompt.split(".")[0].split()[-1]
                data = json.loads(prompt.splitlines()[-1])
                with lock:
                    active += 1
                    peak = max(active, peak)
                    traces.append((role, prompt, data))
                time.sleep(0.04)
                response = cesar.mock(role, data)
                with lock:
                    active -= 1
                self.send_json(
                    dict(
                        model=model,
                        choices=[
                            dict(
                                finish_reason="stop",
                                message=dict(content=json.dumps(response)),
                            )
                        ],
                    )
                )

        with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                env = dict(
                    os.environ,
                    HOME=str(self.root),
                    CESAR_LOCAL_MODEL=model,
                    CESAR_LOCAL_API_KEY="",
                    CESAR_LOCAL_ENDPOINT=f"http://127.0.0.1:{server.server_port}/v1",
                )
                cmd = [
                    sys.executable,
                    "-B",
                    str(github / "cesar/cesar.py"),
                    "run",
                    "--profile",
                    "local-only",
                    "--spec",
                    str(FIXTURE),
                    "--id",
                ]
                jobs = [
                    subprocess.Popen(
                        cmd + [name],
                        cwd=self.root,
                        env=env,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                    for name in ("one", "two")
                ]
                for job in jobs:
                    out, err = job.communicate(timeout=10)
                    self.assertEqual(job.returncode, 0, err)
                    self.assertEqual(
                        json.loads(out)["tasks"]["marker"]["state"], "ACCEPTED"
                    )
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(peak, 1)
        self.assertEqual(len(traces), 12)
        self.assertEqual(
            {role for role, _, _ in traces}, {"supervisor", "production", "assurance"}
        )
        for role, prompt, data in traces:
            self.assertIn(f"Domain: {role}.agent", prompt)
            if role == "production":
                self.assertEqual(data["assignment"], "produce ready marker")
                if data["attempt"] == 2:
                    self.assertFalse(data["feedback"]["approve"])
            if role == "assurance":
                self.assertNotIn("feedback", data)
                self.assertNotIn("assignment", data)

"""CESAR Hybrid: three role-scoped agents with an append-only checkpoint journal."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import sys
import time
from contextlib import closing, contextmanager

import providers as api
from providers import require

HOME = Path.home() / ".local/state/cesar-hybrid"
NAME = r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}"
BUDGETS = {
    "conservative": (30, 3600),
    "balanced": (100, 14400),
    "extended": (300, 43200),
}


class BudgetPause(RuntimeError):
    pass


@contextmanager
def deadline_guard(deadline):
    def expired(*_):
        raise BudgetPause("run deadline reached")

    remaining = deadline - time.time()
    if remaining <= 0:
        expired()
    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, remaining)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def clean(value, limit=1000):
    require(isinstance(value, str) and value.strip() and len(value) <= limit)
    require(
        not re.search(
            r"(?i)bearer\s|sk-[\w-]{12}|gh[pousr]_|-----BEGIN .*PRIVATE KEY|(?:password|secret|token|api.key)\s*[:=]",
            value,
        ),
        "possible sensitive data",
    )
    value.encode()
    return value


def validate(spec):
    require(isinstance(spec, list) and 0 < len(spec) <= 32)
    seen = set()
    for item in spec:
        require(
            isinstance(item, dict)
            and set(item) == {"id", "objective", "depends", "checks", "priority"}
        )
        name = clean(item["id"])
        require(re.fullmatch(NAME, name) and name not in seen)
        clean(item["objective"], 16000)
        require(type(item["priority"]) is int)
        require(
            isinstance(item["depends"], list) and set(item["depends"]) <= seen,
            "dependencies must refer to earlier tasks",
        )
        checks = item["checks"]
        require(isinstance(checks, dict) and 0 < len(checks) <= 16)
        for key, rule in checks.items():
            require(re.fullmatch(NAME, key))
            require(
                clean(rule, 256) in ("python", "json")
                or (rule.startswith("contains:") and rule[9:].strip())
                or (rule.startswith("equals:") and rule[7:].strip())
            )
        seen.add(name)
    return spec


def verify(text, checks):
    results = {}
    for key, rule in checks.items():
        try:
            if rule == "python":
                compile(text, "<artifact>", "exec")
            elif rule == "json":
                json.loads(text)
            elif rule.startswith("equals:"):
                results[key] = text == rule[7:]
                continue
            elif rule[9:] not in text:
                results[key] = False
                continue
            results[key] = True
        except (ValueError, SyntaxError, OverflowError, RecursionError):
            results[key] = False
    return results


def validate_findings(findings, checks):
    require(
        isinstance(findings, dict) and findings.keys() == checks.keys(),
        "missing criterion evidence",
    )
    for observation in findings.values():
        require(
            len(clean(observation, 512).split()) >= 3,
            "expected concrete criterion observations",
        )


def validate_checkpoint(task, item):
    require(
        isinstance(task, dict)
        and type(task.get("attempt")) is int
        and task.get("state")
        in (
            "PENDING",
            "READY",
            "RUNNING",
            "VALIDATING",
            "REVIEWING",
            "CORRECTION_REQUIRED",
            "DECISION",
            "ESCALATED",
            "ACCEPTED",
            "BLOCKED",
            "CANCELLED",
        ),
        "invalid checkpoint",
    )
    if "text" in task or task["state"] in (
        "VALIDATING",
        "REVIEWING",
        "DECISION",
        "ACCEPTED",
    ):
        require(
            task.get("revision") == digest(clean(task.get("text"), 16000)),
            "stale artifact",
        )
    if task["state"] not in ("DECISION", "ACCEPTED"):
        return
    review = task.get("review")
    checks = item["checks"]
    results = task.get("results")
    require(
        isinstance(results, dict)
        and results.keys() == checks.keys()
        and all(v is True for v in results.values())
        and results == verify(task["text"], checks),
        "invalid validation results",
    )
    require(
        isinstance(review, dict)
        and review.get("approve") is True
        and review.get("severity") == "none"
        and review.get("confidence") in ("medium", "high")
        and review.get("revision") == task["revision"]
        and review.get("attempt") == task["attempt"],
        "invalid assurance checkpoint",
    )
    clean(review.get("reason"), 16000)
    validate_findings(review.get("findings"), checks)
    if task["state"] == "ACCEPTED":
        decision = task.get("decision")
        require(
            isinstance(decision, dict)
            and decision.get("approve") is True
            and decision.get("revision") == task["revision"]
            and decision.get("attempt") == task["attempt"],
            "invalid executive checkpoint",
        )
        clean(decision.get("reason"), 16000)


def mock(role, data):
    if role == "production":
        return {"text": "draft" if data["attempt"] == 1 else "ready"}
    if role == "assurance":
        ok = data["artifact"] == "ready"
        return dict(
            approve=ok,
            reason="ready marker checked",
            findings={
                key: "ready marker present" if ok else "ready marker missing"
                for key in data["checks"]
            },
            severity="none" if ok else "major",
            confidence="high",
        )
    if "tasks" in data:
        return dict(
            assignments={item["id"]: "produce ready marker" for item in data["tasks"]}
        )
    if data["event"] == "ESCALATED":
        return dict(reason="inspect failed criteria")
    return dict(approve=True, reason="mock checks verified")


class Run:
    def __init__(self, db, settings, spec, queue, budget=None):
        self.db, self.settings, self.queue = db, settings, queue
        self.offline = False
        self.share_candidate = False
        db.execute(
            "CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, at REAL, task TEXT, event TEXT, data TEXT)"
        )
        record = db.execute("SELECT data FROM events WHERE seq=1").fetchone()
        initial = dict(settings=settings, spec=validate(spec), project=str(Path.cwd()))
        if record:
            saved = json.loads(record[0])
            selected = saved.pop("budget", "balanced")
            require(
                saved == initial and budget in (None, selected),
                "run belongs to another project, spec or profile",
            )
        else:
            selected = budget or "balanced"
            self.log("", "created", dict(initial, budget=selected))
        calls, seconds = BUDGETS[selected]
        created = db.execute("SELECT at FROM events WHERE seq=1").fetchone()[0]
        self.budget = dict(
            profile=selected,
            limit=calls,
            deadline=created + seconds,
            used=0,
            supervisor={},
            production={},
            pause=None,
        )
        for name, event, data in db.execute(
            "SELECT task,event,data FROM events WHERE event IN ('dispatch','budget_pause','extension') ORDER BY seq"
        ):
            entry = json.loads(data)
            if event == "dispatch":
                self.count(name, entry["role"])
            elif event == "extension":
                self.budget.update(entry)
            else:
                self.budget["pause"] = entry
        self.tasks = {}
        for item in spec:
            name = item["id"]
            row = db.execute(
                "SELECT data FROM events WHERE task=? AND event='checkpoint' ORDER BY seq DESC LIMIT 1",
                (name,),
            ).fetchone()
            self.tasks[name] = (
                json.loads(row[0]) if row else dict(state="PENDING", attempt=0)
            )
            validate_checkpoint(self.tasks[name], item)
            if self.tasks[name]["state"] not in ("PENDING", "CANCELLED"):
                require(
                    all(self.tasks[d]["state"] == "ACCEPTED" for d in item["depends"]),
                    "missing accepted prerequisite",
                )

    def log(self, name, event, data):
        with self.db:
            self.db.execute(
                "INSERT INTO events(at,task,event,data) VALUES (?,?,?,?)",
                (time.time(), name, event, json.dumps(data)),
            )

    def save(self, name, state, **details):
        task = self.tasks[name]
        task.update(details, state=state)
        self.log(name, "checkpoint", task)

    def count(self, name, role):
        self.budget["used"] += 1
        if name and role in ("production", "supervisor"):
            counts = self.budget[role]
            counts[name] = counts.get(name, 0) + 1

    def reopen(self, name):
        task = self.tasks.get(name)
        require(
            task
            and task["state"] == "BLOCKED"
            and task.get("decision", {}).get("approve") is False
            and task["decision"].get("revision") == task.get("revision")
            and task.get("review", {}).get("approve") is True,
            "only an executive rejection of a reviewed candidate can be corrected",
        )
        self.check_budget()
        require(
            not self.budget["pause"]
            and self.budget["production"].get(name, 0) < 1 + self.settings["retries"]
            and self.budget["supervisor"].get(name, 0) < 3,
            "correction budget exhausted",
        )
        self.save(
            name,
            "CORRECTION_REQUIRED",
            executive_feedback=task["decision"]["reason"],
            decision=None,
        )

    def extend(self, profile):
        require(self.budget["pause"] is not None, "only paused budgets can be extended")
        calls, seconds = BUDGETS[profile]
        grant = dict(
            limit=self.budget["limit"] + calls,
            deadline=max(time.time(), self.budget["deadline"]) + seconds,
            pause=None,
        )
        self.log("", "extension", grant)
        self.budget.update(grant)

    def check_budget(self):
        if self.budget["used"] >= self.budget["limit"]:
            raise BudgetPause("invocation limit reached")
        if time.time() >= self.budget["deadline"]:
            raise BudgetPause("run deadline reached")

    def call(self, name, role, payload, shape, effort=None):
        state = self.tasks[name]["state"] if name else "PLANNING"
        owner = {
            "PLANNING": "supervisor",
            "RUNNING": "production",
            "REVIEWING": "assurance",
            "DECISION": "supervisor",
            "ESCALATED": "supervisor",
        }
        require(
            role in api.ROLES and owner.get(state) == role, "unauthorized delegation"
        )
        self.check_budget()
        payload = dict(payload, response_shape=shape)
        start = time.monotonic()
        metric = dict(
            role=role,
            definition=self.settings["agents"][role],
            requested=effort,
            effective=None,
            usage=None,
            mock=self.settings["profile"] == "mock",
            status="interrupted",
            attempt=self.tasks.get(name, {}).get("attempt", 0),
        )
        self.log(name, "dispatch", dict(metric, pid=os.getpid()))
        self.count(name, role)
        try:
            with deadline_guard(self.budget["deadline"]):
                result = (
                    mock(role, payload)
                    if metric["mock"]
                    else api.invoke(self.settings, self.queue, role, payload, metric)
                )
            require(isinstance(result, dict) and result.keys() == shape.keys())
            for key, value in result.items():
                if key == "approve":
                    require(type(value) is bool)
                elif key == "assignments":
                    require(
                        isinstance(value, dict) and value.keys() == shape[key].keys(),
                        "missing or unexpected assignment",
                    )
                    for brief in value.values():
                        clean(brief, 16000)
                elif key == "findings":
                    validate_findings(value, payload["checks"])
                else:
                    clean(value, 16000 if key in ("text", "reason") else 1000)
            metric["status"] = "ok"
            return result
        except BudgetPause:
            metric["status"] = "deadline reached"
            raise
        except api.Unavailable as error:
            metric["status"] = str(error)
            if role == "supervisor":
                self.offline = True
            raise
        except (TypeError, ValueError, IndexError, KeyError, RecursionError):
            metric["status"] = "invalid packet"
            raise ValueError("invalid packet") from None
        finally:
            metric["seconds"] = time.monotonic() - start
            self.log(name, "metric", metric)

    def advance(self, item, plan):
        name = item["id"]
        task = self.tasks[name]
        checks = item["checks"]
        while task["state"] not in ("ACCEPTED", "BLOCKED", "CANCELLED"):
            state = task["state"]
            if state in ("PENDING", "CORRECTION_REQUIRED"):
                self.save(name, "READY")
            elif state == "READY":
                self.save(name, "RUNNING", attempt=task["attempt"] + 1)
            elif state == "RUNNING":
                if (
                    self.budget["production"].get(name, 0)
                    >= 1 + self.settings["retries"]
                ):
                    self.save(
                        name, "ESCALATED", error="production dispatch limit reached"
                    )
                    continue
                inputs = {dep: self.tasks[dep]["text"] for dep in item["depends"]}
                result = self.call(
                    name,
                    "production",
                    dict(
                        **item,
                        attempt=task["attempt"],
                        assignment=plan["assignments"][name],
                        inputs=inputs,
                        previous=task.get("text"),
                        feedback=task.get("review"),
                        executive_feedback=task.get("executive_feedback"),
                        results=task.get("results"),
                    ),
                    {"text": "complete artifact"},
                )
                self.save(
                    name,
                    "VALIDATING",
                    text=result["text"],
                    revision=digest(result["text"]),
                    review=None,
                )
            elif state == "VALIDATING":
                self.save(name, "REVIEWING", results=verify(task["text"], checks))
            elif state == "REVIEWING":
                review = self.call(
                    name,
                    "assurance",
                    dict(
                        **item,
                        artifact=task["text"],
                        inputs={
                            dep: self.tasks[dep]["text"] for dep in item["depends"]
                        },
                    ),
                    dict(
                        approve=True,
                        reason="finding and evidence",
                        findings={
                            key: "specific observation, at least three words"
                            for key in checks
                        },
                        severity="none|minor|major|critical",
                        confidence="low|medium|high",
                    ),
                )
                require(
                    review["confidence"] in ("low", "medium", "high")
                    and review["severity"] in ("none", "minor", "major", "critical")
                )
                review.update(revision=task["revision"], attempt=task["attempt"])
                passed = all(verify(task["text"], checks).values())
                failed = sorted(k for k, v in task["results"].items() if not v)
                previous = task.get("last_failure")
                repeated = previous and (
                    previous["revision"] == task["revision"]
                    or (failed and failed == previous["failed"])
                    or (
                        failed == previous["failed"]
                        and review["findings"] == previous["findings"]
                    )
                )
                stalls = task.get("stalls", 0) + 1 if repeated else 0
                details = {}
                if (
                    review["approve"]
                    and passed
                    and review["severity"] == "none"
                    and review["confidence"] != "low"
                ):
                    target = "DECISION"
                elif stalls >= 2:
                    target = "ESCALATED"
                    details["error"] = "two consecutive corrections without progress"
                elif (
                    review["approve"]
                    or review["severity"] == "critical"
                    or task["attempt"] > self.settings["retries"]
                ):
                    target = "ESCALATED"
                else:
                    target = "CORRECTION_REQUIRED"
                if target == "CORRECTION_REQUIRED":
                    details["last_failure"] = dict(
                        revision=task["revision"],
                        failed=failed,
                        findings=review["findings"],
                    )
                self.save(name, target, review=review, stalls=stalls, **details)
            elif state in ("DECISION", "ESCALATED"):
                if self.offline:
                    return
                if self.budget["supervisor"].get(name, 0) >= 3:
                    self.save(
                        name, "BLOCKED", error="supervisor intervention limit reached"
                    )
                    return
                packet = dict(
                    **item,
                    attempt=task["attempt"],
                    revision=task.get("revision"),
                    results=task.get("results"),
                    review=task.get("review"),
                    event=state,
                )
                if "text" in task and (
                    self.share_candidate or self.settings["profile"] == "local-only"
                ):
                    packet["candidate"] = task["text"]
                    self.log(name, "candidate_authorized", task["revision"])
                if state == "DECISION":
                    validate_checkpoint(task, item)
                    decision = self.call(
                        name,
                        "supervisor",
                        packet,
                        dict(approve=True, reason="accept or block"),
                        "high",
                    )
                else:
                    decision = self.call(
                        name,
                        "supervisor",
                        dict(packet, error=task.get("error")),
                        dict(reason="explain blocker and next steps"),
                        "maximum",
                    )
                decision.update(revision=task.get("revision"), attempt=task["attempt"])
                self.save(
                    name,
                    "ACCEPTED" if decision.get("approve") else "BLOCKED",
                    decision=decision,
                )
            else:
                raise ValueError("invalid checkpoint")

    def execute(self, spec):
        if all(
            t["state"] in ("CANCELLED", "BLOCKED", "ACCEPTED")
            for t in self.tasks.values()
        ):
            return
        if self.budget["pause"]:
            return
        try:
            self.check_budget()
            if self.settings["profile"] != "mock":
                with deadline_guard(self.budget["deadline"]):
                    api.check_local(self.settings)
            self.schedule(spec)
        except BudgetPause as error:
            self.budget["pause"] = str(error)
            self.log("", "budget_pause", str(error))

    def schedule(self, spec):
        row = self.db.execute("SELECT data FROM events WHERE event='plan'").fetchone()
        if row:
            plan = json.loads(row[0])
        else:
            plan = self.call(
                "",
                "supervisor",
                dict(tasks=spec),
                dict(
                    assignments={
                        item["id"]: "implementation brief for Production"
                        for item in spec
                    }
                ),
                "standard",
            )
            self.log("", "plan", plan)
        pending = sorted(spec, key=lambda x: -x["priority"])
        while pending:
            item = next(
                (
                    x
                    for x in pending
                    if all(self.tasks[d]["state"] == "ACCEPTED" for d in x["depends"])
                ),
                None,
            )
            if not item:
                break
            pending.remove(item)
            name = item["id"]
            try:
                self.advance(item, plan)
            except api.Unavailable as error:
                self.log(name, "paused", str(error))
                print(name, "paused:", error, file=sys.stderr)
            except ValueError:
                if self.tasks[name]["state"] == "ESCALATED":
                    self.save(name, "BLOCKED", error="invalid escalation response")
                else:
                    self.save(
                        name,
                        "ESCALATED",
                        error="invalid packet; resume for executive review",
                    )


def doctor(settings):
    ok = True
    for key, check in [
        ("Pi", api.check_pi),
        ("local", lambda: api.check_local(settings)),
    ]:
        if settings["profile"] == "mock" or (
            key == "Pi" and "supervisor" not in settings
        ):
            continue
        try:
            print(key, check())
        except api.Unavailable as error:
            print(key, error)
            ok = False
    return ok


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=[
            "doctor",
            "run",
            "status",
            "cancel",
            "queue",
            "reconcile",
            "extend",
            "reopen",
        ],
    )
    parser.add_argument("--budget", choices=BUDGETS)
    parser.add_argument("--profile", default="hybrid")
    parser.add_argument("--spec", type=Path)
    parser.add_argument("--id")
    parser.add_argument("--task")
    parser.add_argument("--share-candidate", action="store_true")
    parser.add_argument("--confirmed-idle-ticket", type=int)
    args = parser.parse_args()
    if args.action == "reopen" and not (args.id and args.task):
        parser.error("reopen requires --id and --task")
    if args.share_candidate and args.action != "run":
        parser.error("--share-candidate requires run")
    if args.action == "extend" and (not args.budget or not args.id):
        parser.error("extend requires --id NAME and --budget PROFILE")
    if args.id is None:
        args.id = "demo"
    if args.budget and args.action not in ("run", "extend"):
        parser.error("--budget requires run or extend")
    settings = api.config(args.profile)
    if args.action == "doctor":
        return doctor(settings)
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    queue = HOME / "inference.sqlite"
    if args.action == "queue":
        if queue.exists():
            with closing(sqlite3.connect(queue)) as db:
                print(
                    db.execute("SELECT id,pid,active FROM queue ORDER BY id").fetchall()
                )
        return True
    if args.action == "reconcile":
        api.reconcile(queue, args.confirmed_idle_ticket)
        return True
    require(re.fullmatch(NAME, args.id), "invalid run ID")
    folder = HOME / digest(str(Path.cwd()))[:24]
    folder.mkdir(exist_ok=True)
    path = folder / (args.id + ".sqlite")
    if args.action == "run":
        require(
            args.spec and args.spec.stat().st_size < 65536, "supply --spec under 64 KiB"
        )
        spec = validate(json.loads(args.spec.read_text()))
    else:
        require(path.exists(), "unknown run")
    with (
        path.with_suffix(".lock").open("a") as lock,
        closing(sqlite3.connect(path)) as db,
    ):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action != "run":
            initial = json.loads(
                db.execute("SELECT data FROM events WHERE seq=1").fetchone()[0]
            )
            spec, settings = initial["spec"], initial["settings"]
        run = Run(
            db, settings, spec, queue, args.budget if args.action == "run" else None
        )
        if args.action == "reopen":
            run.reopen(args.task)
        elif args.action == "extend":
            run.extend(args.budget)
        elif args.action == "cancel":
            for name, t in run.tasks.items():
                if t["state"] != "ACCEPTED":
                    run.save(name, "CANCELLED")
        elif args.action == "run":
            run.share_candidate = args.share_candidate
            run.execute(spec)
        print(
            json.dumps(
                dict(
                    database=str(path),
                    profile=settings["profile"],
                    budget=run.budget,
                    tasks=run.tasks,
                ),
                indent=2,
            )
        )
        return args.action != "run" or all(
            t["state"] == "ACCEPTED" for t in run.tasks.values()
        )


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(0 if main() else 1)
    except (
        api.Unavailable,
        ValueError,
        OSError,
        sqlite3.Error,
        TypeError,
        RecursionError,
    ) as error:
        sys.exit(
            str(error)
            if type(error) in (ValueError, api.Unavailable)
            else type(error).__name__
        )

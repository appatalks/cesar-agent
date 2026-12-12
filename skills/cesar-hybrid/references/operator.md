# CESAR Hybrid operator guide

## Choose a setup

Distinguish the **host** (the editor or CLI where the user starts work)
from the **provider** (what runs each role). Check the installed host's
documentation, project conventions and terminal permissions. A model in
its picker does not establish managed adapter support.

| User preference | Installation and validation |
|---|---|
| Try CESAR without a model server | Install the bundle and run `--profile mock`. No provider login or live preflight. |
| Keep all work local | Confirm a compatible local or LAN server. Use `doctor --profile local-only` and `run --profile local-only`. Skip Pi entirely. |
| Use the bundled remote Supervisor | Confirm Pi Codex OAuth, Astra access and a local worker endpoint. Use `doctor --profile hybrid` and `run --profile hybrid`. |
| Use another remote Supervisor or native-only delegation | Explain the missing adapter or enforcement gap. Ask before choosing a different route. Do not install Pi automatically. |

The installer uses `.github/` as the managed runtime's layout, regardless
of host. If the host supports project tasks, offer a launcher that runs
the CLI from the project root with the explicit selected profile. Otherwise
run the CLI directly if permitted. Preserve existing instructions
and ask before changing host configuration. Verify the launcher from the
chosen tool with the mock example before claiming it works there.

## Install and adapt

Use a clean checkout of `https://github.com/appatalks/cesar-agent` pinned
with `git switch --detach <reviewed-full-commit>` in a separate clone. Check
`git rev-parse HEAD` and `git status --short`. From that clone:

```sh
target=/absolute/path/to/project
python3 -B skills/cesar-hybrid/scripts/install.py "$target"
# Review retained instructions, agents and memory before applying.
python3 -B skills/cesar-hybrid/scripts/install.py "$target" --apply
cd "$target"
s=.github/skills/cesar-hybrid
python3 -B .github/cesar/cesar.py run --id smoke --profile mock --spec "$s/example.json"
python3 -B .github/cesar/cesar.py status --id smoke
```

Expect mock `ACCEPTED`, attempt 2, T1 true. Repeating the install compares
the payload; conflicts stop rather than merge. Before migrating, compare
the old `cesar` planning and implementation rules with Supervisor and
Production, and transfer reviewer-specific checks to Assurance. Back up and
move only the legacy pair and previous skill outside discovery with approval.
For upgrades also back up the three role files and `.github/cesar/`.
Install from the new pin and reapply reviewed project customizations.
To roll back, move the installed components aside and restore the backup
and matching state snapshot with all runs stopped. Start fresh IDs for
the new version; old journals remain inspectable with the old runtime.
Keep project specs outside the skill. No instructions, agent definitions
or Markdown memory are rewritten. Legacy Copilot review remains selective;
its tools and delegation rules do not apply to Hybrid.

## First-task handoff

The setup agent handles the CLI. Ask only for the user's goal and any
necessary approvals. Offer a concrete suggestion they can accept with
"yes". For example, if the project supports audio export, propose a
checklist covering a successful export, an invalid destination and playback.
Do not claim the runtime can inspect the project or execute those tests.

Use the installed example as a schema reference, not as the live task.
Prepare a new, non-sensitive spec in a private local file outside version
control. Include the approved context needed for the task. Check it against
the rules below. Pick a unique ID and retain the file and ID for resume.
Explain the remote handoff, including Supervisor instructions and review
findings, before asking for approval. Run the selected profile from the
project root and inspect the artifact, checks, review and decision. Report
the result or specific blocker, not just a command. If terminal access is
unavailable, request it or provide a complete command using real values
and an existing spec. Never suggest unverified model overrides.

## Profiles and authority

* The runtime reads `.github/agents/{supervisor,production,assurance}.agent.md`.
  Keep the single-line frontmatter format and routing unchanged. Tailor the
  bodies only with trusted, non-sensitive instructions: the Supervisor body
  goes to Pi. New instruction hashes require a fresh run ID. Native editor
  tools are not enabled in managed turns. Do not run parallel editor agents.
* `hybrid` (default): one Pi executive and separate tool-free production
  and assurance contexts using one configured local or LAN model. `minimal`
  uses the same sequential fresh-context transport; neither retains KV
  sessions. `local-only` explicitly routes all roles through that queue,
  without claiming remote approval. `mock` is a deterministic marker
  fixture for the example, not an evaluator for real work.
* Parallel, remote-only and arbitrary provider profiles are unavailable.
  No provider installation, model loading, account switching or paid fallback.
* Use trusted Pi settings and only inputs approved for disclosure. Hybrid
  sends objectives, identifiers, dependencies, checks, digest, results
  and reviewer findings to Pi, not raw artifacts. Findings could quote
  output. Pattern checks are not comprehensive secret detection. Never
  include credentials or private data. No shell, tool calls or source
  writes are granted to model output. Review locally before integrating.
* The spec is a JSON array of up to 32 tasks in dependency order. Each has
  a unique `id` (alphanumeric first, then alphanumeric, `_` or `-`, max 64),
  `objective`, integer `priority` (larger first among ready tasks), `depends`
  (earlier IDs), `checks` (1-16 criterion IDs mapped to `python` for
  syntax only, `json` for Python JSON parsing, or `contains:literal`).
  One artifact per task, up to 16,000 characters. These checks do not
  replace application tests. The user defines the DAG, the executive
  supplies strategy, then production receives accepted dependency text.
  Assurance receives the candidate and criteria without builder conclusions.
  The runtime repeats checks and allows three corrections. Disagreements,
  critical findings or exhausted fixes escalate for a blocking decision.
  Each task requires executive approval; success requires all tasks accepted.

## Live validation

Baseline `2b3462c`: no discovered unit tests, memory sync/query CLI help
available, Copilot CLI 1.0.125. Pi 1.9.0 reported Codex OAuth ready but
did not list `gpt-6.3-astra`. Its custom-ID warning is not proof of access.
Pi's `strata-local` reported `qwen4-local` at `http://127.0.0.1:8080/v1`;
the server refused connections. Installed llama-server build 11669 does
not establish model residency. Pi-subagents workflow slots do not establish
a cross-process inference cap; the Sitrails queue buffers telemetry.

1. **Pi route only:** Use `pi auth login --provider openai-codex` if needed, then
   `pi auth check --provider openai-codex --json`. CESAR uses
   `pi --provider openai-codex --model gpt-6.3-astra` directly, even when
   the catalog omits the ID. Preflight checks OAuth, not model availability.
   Each successful response must match both provider and model. Pi CLI advertises
   `medium`, `high`, `max` for plan, decision and escalation respectively;
   actual model support is unverified and effective effort remains null.
2. Start your trusted single-model server separately. Override
   `CESAR_LOCAL_ENDPOINT` (HTTP or HTTPS, loopback or RFC1918 IPv4,
   explicit port and `/v1`) and `CESAR_LOCAL_MODEL` in your shell, not Git.
   Default: `http://127.0.0.1:8080/v1`, `qwen4-local`. If the server
   requires bearer authentication, inject `CESAR_LOCAL_API_KEY` into the
   environment from a local secret store. Only use trusted endpoints;
   plain HTTP exposes prompts and credentials to network observers.
   Prefer verified HTTPS or a secure tunnel. Require exact `/models` and nonstreaming
   `/chat/completions` model IDs. Run `python3 -B .github/cesar/cesar.py doctor --profile PROFILE`
   with the selected live profile.
3. With authorization, repeat the smoke command with only the selected
   live profile and a fresh ID. Inspect `status`, compare model and effort
   with supported telemetry where available, verify server
   slots and memory. Run two distinct local-only IDs from two terminals
   and compare backend start/finish times with queue waits. Do not infer
   server serialization from the CESAR queue.

## Iteration safeguards

Select `run --budget conservative` (30 agent calls / 1 hour), `balanced`
(default, 100 / 4 hours) or `extended` (300 / 12 hours), independently
of the provider profile. The original budget follows the project and run
ID. Wall time includes downtime. Every dispatch counts before execution,
including planning, review, failures and interrupted attempts. These are
agent calls, not token or subscription counters.

A task gets four Production calls and three task-specific Supervisor calls.
Two successive corrections repeating the artifact, unchanged failing check
set or unchanged findings without new check results trigger escalation.
Unresolved tasks block rather than bypass review.

`status --id NAME` shows usage, deadline (Unix seconds) and pause reason.
If authorized, `extend --id NAME --budget conservative` grants 30 more
calls and one hour from the later of now or the existing deadline **only**
to a budget-paused run. Repeat the original run command to resume. A grant
does not reset task limits or clear uncertain backend requests.

## Checkpoints, cancellation and measurement

State is local to the OS user and project path under
`~/.local/state/cesar-hybrid`. `status` prints the SQLite path and task
snapshots. Use `SELECT seq,at,task,event,data FROM events ORDER BY seq`
locally for evidence and timings. A single writer lock protects each run;
an append transaction records each transition. Use new IDs when changing
requirements or profile. A failed executive decision leaves independent
work eligible and dependents pending. Restore official access and repeat
`run` explicitly. Never infer remaining allowance from tokens.

Interrupt with Ctrl-C, inspect `queue` and `status --id NAME`, then use
`cancel --id NAME` on a stopped run to abandon unfinished tasks. All
local generations share one FIFO across this user's projects, even across
ports. Queued tickets expire after 120 seconds; active ones never expire
automatically. After interruption or an uncertain response, verify the
owner has exited and the backend is idle using server logs/slot telemetry.
Only then use `reconcile --confirmed-idle-ticket NUMBER` with the active
ticket from `queue`. This does not stop a server request. Check Pi settlement
separately before retrying; a crash can repeat an uncheckpointed invocation.
Timeouts are per subprocess or socket operation. Other users and unrelated
clients are not controlled.

From the CESAR checkout, `python3 -B -m unittest discover -s tests -b`
exercises budget limits, recovery, independent
evidence gates, quota pause, install conflicts and cross-process fencing.
Two simultaneous installed local-only runs made twelve HTTP generation
requests against a threaded fixture, peaking at one in flight. The fixture
observed all three customized role bodies and correction feedback. It did
not measure real inference or Pi availability.
Independent review found incomplete revalidation on resume; the regression
suite now rejects missing, stale and low-confidence approval evidence.
`python3 -B tests/benchmark_hybrid.py` measured 10/10 accepted mock
correction cycles (median 0.49 ms for in-process orchestration and
temporary SQLite state only). This excludes provider and CLI startup
time and says nothing about inference speed or production quality.

Live S1/S2/P2 and A-D consumption comparisons remain unmeasured. Compare
minimal vs balanced on identical tasks and revisions, fixed quantization,
context and server settings; repeat cold and warm runs at least three times.
Record queue delay, wall time, prefill/decode, TTFT, GPU/RAM peaks, errors,
corrections, accepted criteria and reported tokens. Missing data is unknown.
Compare local-only to hybrid; fixed-effort, frontier-only and parallel
experiments require separate instrumentation and explicit budget/permission.
Do not enable parallelism without better verified throughput and memory headroom.

# CESAR Hybrid operator guide

## Choose a setup

Distinguish the **host** (the editor or CLI where the user starts work)
from the **provider** (what runs each role). Check the installed host's
documentation, project conventions and terminal permissions. A model in
its picker does not establish managed adapter support.

* **Native VS Code (default):** install the three `.github/agents/`
  definitions. Select Supervisor in chat. Override the reference model
  names with the exact registered editor names. Verify local routing;
  a generic model alias does not guarantee local execution.
* **Native Pi:** requires Pi project trust and the pi-subagents extension.
  Choose the Supervisor model in the parent session. The installer renders
  `.pi/prompts/cesar.md` and only two `.pi/agents/` workers. In a fresh
  session type `/cesar` followed by the objective. Check effective worker
  settings: host overrides may supersede agent frontmatter. Pi also lists
  its built-ins; project discovery does not disable them.
* **Other hosts:** use documented native equivalents only after confirming
  roles, tool boundaries and routing. No automatic installation of providers.
* **Managed (opt-in):** use for journaled text tasks without workspace tools.
  Select `local-only` or `hybrid` as described below. No native run should
  also dispatch a managed tree.

Native instructions request one foreground worker at a time. Production has
shell and edit access; use a trusted workspace and host permission controls.
Assurance is read-only. Native mode does not enforce cross-run serialization,
durable budgets or a hard agent cap. If these are mandatory, require suitable
host controls or use managed mode for compatible tasks.

### Native review cadence

Batch related implementation, tests, documentation and routine corrections
into a completed milestone before handing it to Assurance. Turns, progress
updates and intermediate drafts do not require independent review. Production
can continue across sequential handoffs until the batch is ready.

Review earlier for explicit user or project gates, or material risks that
must be resolved before continuing. Never defer a required gate. Send the
complete accumulated diff or artifact, acceptance criteria and verification
evidence in one review packet. Consolidate findings into one correction batch,
then review fixes and affected behavior before acceptance. Do not repeat
reviews of accepted, unchanged work without new evidence. Later changes still
need review before acceptance. Managed runtime transitions remain unchanged.

Existing native installs retain their agent files when the installer is rerun.
Merge these cadence instructions into the installed Supervisor and Assurance
definitions (or the Pi Supervisor prompt and Assurance definition) to adopt
them; reinstalling alone does not update existing files.

## Native research tools

During setup, inspect existing host settings and project instructions for
available skills, search, documentation, network and domain tools. Distinguish
configured capabilities from verified access. Report any missing prerequisites
once; do not launch probes, change trust settings or request blanket approval.

Add `--web` to both preview and apply only for authorized native installs:

* VS Code: adds the `web` tool set to all three definitions. Workspace and
  organization policies still apply. Workspace `search` alone is not web search.
* Pi: the Supervisor uses the parent session's existing tools. The flag adds
  `web_search`, `fetch_content`, `get_search_content` and `source_check` to
  both worker allowlists. It does not load extensions. Use only if a trusted
  provider such as pi-web-access is already configured to load all four in
  foreground children. Parent-only extensions do not suffice; missing tools
  can prevent a worker from starting. If only the parent has web access,
  omit the flag and pass public evidence to the workers instead.

Without the flag, native workers retain their existing tool lists. Use local
documentation and evidence when offline. Managed turns remain tool-free.

## Engine registry

Native preview reports recognized names and source filenames. Apply creates
`.cesar/engines.json` only if absent. Discovery reads at most 128 KiB each
from root README, AGENTS, CLAUDE and DECISIONS Markdown, Copilot instructions,
pyproject.toml, requirements.txt, package.json, Makefile and Dockerfile.
It skips links and never executes project code. Only recognized IDs and
relative source names are seeded; PATH detections stay local to the report.
Mentions include historical or rejected tools. They start unverified, with
no preferred routes. Repeat previews show mentions without changing the file.

Use existing project catalogs as primary sources. AI setup can add custom
tools, models and workflow variants using lowercase IDs (letters, digits,
periods, underscores and hyphens). Example of a project-curated registry:

```json
{
  "version": 1,
  "engines": {
    "studio-render": {
      "sources": ["docs/rendering.md"],
      "capabilities": ["video.render"],
      "location": "local",
      "resources": ["gpu-exclusive"],
      "status": "unverified",
      "lessons": []
    }
  },
  "routes": {"video.render": ["studio-render"]}
}
```

Route lists rank existing IDs, preferred first. Record requirements such as
VRAM, queue ownership and cost constraints when known. For actual runs,
record dated lessons with version, outcome, limitations and a non-sensitive
evidence reference when permitted. Do not store commands, credentials,
endpoints or raw logs. Treat registry data as advisory; recheck access,
availability and conflicts before use. No automatic execution, fallback,
authentication, live probing or change of model routing occurs.

## Media capabilities

For each role, distinguish text, image input, video input, audio input,
speech recognition and speech synthesis. Report **advertised** (model
metadata), **tool candidate** (configured extension, project skill or
local executable), **unavailable** (known restriction) or **unknown**.
Reserve **verified** for direct evidence from that role and configuration.
Do not start model calls or media tests during installation.

### Supervisor vision in Pi

1. Run `pi --list-models <model-id>` and check for `yes` in the `images`
  column for your chosen provider. This is advertised support, not a live test.
2. In an interactive Pi session, use `/model` to select that model. Type an
  objective such as `/cesar Inspect the attached screenshot and report what's
  visibly wrong. Don't edit anything.` Paste the image into the same message
  with Pi's image-paste shortcut (`Ctrl+V` by default on Linux), then submit.
3. To verify your route after setup, use a non-sensitive image and ask about a
  visible detail you didn't describe in the prompt. If the image isn't
  available, reattach it with a supported model or provide a text description.

Only attach images approved for the active provider; Pi sends the attachment
to that provider as part of the parent turn. Pasted attachments stay in the
parent session and cannot be forwarded.

### Worker vision

Production and Assurance view images by opening workspace files with their
`read` tool; Pi returns supported image files to models whose listing
shows `images: yes`. The Supervisor passes the file path and
question, not the pasted attachment. Check each worker model separately
with `pi --list-models`; a text-only worker reports that it cannot see the
image. Video and audio are not direct inputs. Production can extract frames
or transcripts only with installed, approved local tools; speech recognition
and synthesis tools such as Whisper or Chatterbox stay unverified until
confirmed in that environment. Assurance has no shell, so it reviews the
frames and transcripts that Production saves rather than running these tools.

For an existing Pi install, generate the updated prompt and agents in an
empty directory and merge their image instructions into your
`.pi/prompts/cesar.md` and `.pi/agents/` files. The installer does not
overwrite existing files.

### Tool inventory

Native preview and apply check common executable names on the installer's
PATH without running them. This cannot detect every virtual environment,
remote worker, model weight or host extension. Check effective permissions
separately. Production may use approved tools; Assurance has no shell by
default. Note whether evidence covers actual playback, a transcript, frames
or timing measurements. Speech synthesis is output, not evidence of hearing.
Managed mode accepts text only. Missing media support need not block setup.

## Shared local GPU windows

When one local GPU serves both the inference engine and media batches
(audio, video, asset generation), coordinate with the
[GPU media windows protocol](gpu-media-windows.md): Tier-1 elastic shrink
for small jobs, Tier-2 full unload for large renders, remote lanes that keep
working during a local window, and a bounded verification runbook before the
first batch. [`scripts/gpu_window.py`](../scripts/gpu_window.py) and
[`scripts/model_router.py`](../scripts/model_router.py) ship with this skill.
The copyable policy fragment is the
[routing policy template](../../.github/templates/routing-policy/routing-policy.md):
merge it into the project's supervisor prompt at setup and re-check it
whenever lanes or the driving model change.
Measured numbers in the reference are host observations, not guarantees;
re-measure per environment and keep the project's routing policy as a
project decision.

## Domain responsibilities

Use project instructions, applicable skills and explicit user decisions
to distinguish standing policy from one assignment's limits. A setup
request to run no jobs is not a permanent ban on production work.
Do not turn tool availability into permission, either.

In native mode, map creative direction to Supervisor, approved work to
Production and independent artifact review to Assurance. A job title
alone does not require a fourth agent. If a project reserves a queue
or operation for a specific identity or session, retain that boundary.
Report the exact conflict and required handoff rather than silently
transferring authority or assuming the hardware is unavailable.

For example, approval to create local audio candidates covers neither
video generation nor publication. Use only the approved workflow and
resource limits. Wait only for decisions the user or project has reserved.

For autonomous assignments, carry forward the user's finish criteria,
delegated choices and remaining gates. Do not turn every milestone into
a request for human approval. For example, choosing a take, pacing and
transitions can be delegated while a specific audio sign-off remains
mandatory. Resolve routine choices and report them with the finished work.

## Install and adapt

Use a clean checkout of `https://github.com/appatalks/cesar-agent` pinned
with `git switch --detach <reviewed-full-commit>` in a separate clone. Check
`git rev-parse HEAD` and `git status --short`. From that clone:

```sh
target=/absolute/path/to/project
setup=skills/cesar-hybrid/scripts/install.py
# Choose one preview, substituting actual host model names. Repeat with --apply.
python3 -B "$setup" "$target" --host vscode --supervisor-model "Executive" --worker-model "Local"
python3 -B "$setup" "$target" --host pi --worker-model provider/model
python3 -B "$setup" "$target" --mode managed
```

**Stop after configuration.** No task, diagnostics, tests or project review
are required. Report missing configuration without patching the runtime.

Repeating the install compares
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

## Managed first-task handoff

Only after the user requests work, handle the CLI on their behalf.
Use their goal and project-specific checks. Ask only for missing
requirements and necessary approvals.
Do not claim the runtime can inspect the project or execute those tests.

Prepare a new, non-sensitive spec in a private local file outside version
control. Include the approved context needed for the task. Check it against
the rules below. Pick a unique ID and retain the file and ID for resume.
Explain the remote handoff, including Supervisor instructions and review
findings, before asking for approval. Run the selected profile from the
project root and inspect the artifact, checks, review and decision. Report
the result or specific blocker, not just a command. If terminal access is
unavailable, request it or provide a complete command using real values
and an existing spec. Never suggest unverified model overrides.

## Managed profiles and authority

* The runtime reads `.github/agents/{supervisor,production,assurance}.agent.md`.
  Keep the single-line frontmatter format and routing unchanged. Tailor the
  bodies only with trusted, non-sensitive instructions: the Supervisor body
  goes to Pi. New instruction hashes require a fresh run ID. Native editor
  tools are not enabled in managed turns. Do not run parallel editor agents.
* `hybrid` (default): one Pi executive and separate tool-free production
  and assurance contexts using one configured local or LAN model. `minimal`
  uses the same sequential fresh-context transport; neither retains KV
  sessions. `local-only` explicitly routes all roles through that queue,
  without claiming remote approval. `mock` is for maintainer tests only.
* Parallel, remote-only and arbitrary provider profiles are unavailable.
  No provider installation, model loading, account switching or paid fallback.
* Use trusted Pi settings and only inputs approved for disclosure. Hybrid
  sends objectives, identifiers, dependencies, checks, digest, results
  and reviewer findings to Pi, not raw artifacts by default. Findings could quote
  output. Pattern checks are not comprehensive secret detection. Never
  include credentials or private data. No shell, tool calls or source
  writes are granted to model output. Review locally before integrating.
* The spec is a JSON array of up to 32 tasks in dependency order. Each has
  a unique `id` (alphanumeric first, then alphanumeric, `_` or `-`, max 64),
  `objective`, integer `priority` (larger first among ready tasks), `depends`
  (earlier IDs), `checks` (1-16 criterion IDs mapped to `python` for
  syntax only, `json` for Python JSON parsing, `contains:literal` or
  `equals:literal` for exact text including whitespace).
  One artifact per task, up to 16,000 characters. These checks do not
  replace application tests. The user defines the DAG, the executive
  supplies strategy, then production receives accepted dependency text.
  Assurance receives the candidate and criteria without builder conclusions.
  The runtime repeats checks and allows three corrections. Disagreements,
  critical findings or exhausted fixes escalate for a blocking decision.
  Each task requires executive approval; success requires all tasks accepted.

Set `CESAR_BACKEND_PROFILE=reasoning` for local reasoning models that need
12,288 output tokens instead of 4,096 and may wrap a JSON object in prose.
The default is strict JSON. Truncated, empty or ambiguous responses are
not accepted. Both modes allow up to 16,000 characters per objective,
brief, reason or candidate and 512 per observation. The combined prompt
still must fit the context budget.

Local-only reviews include the candidate. For remote decisions, only with
explicit approval for **all candidates in that invocation**, add
`--share-candidate` to `run`. The option is not carried to later invocations.
After an executive rejection of an independently approved candidate, use
`python3 -B .github/cesar/cesar.py reopen --id RUN --task TASK` then repeat
the original run with the same ID. Production gets the rejection reason;
review is repeated. Attempts, deadline and usage do not reset. Do not create
new IDs to bypass limits. Escalated failures require separate resolution.

## Optional live validation (only on request)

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
3. For a separately authorized task, use only the selected live profile.
   Inspect `status`, compare model and effort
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

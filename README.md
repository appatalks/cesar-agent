<p align="center">
	<img src="assets/cesar-agent.png" alt="CESAR and reviewer workflow" width="100%">
</p>

# CESAR Agent

**Collaborative Engineering Surface for Agentic Refinement**

**CESAR uses your coding tool's native agents by default.** Describe the
outcome in chat. The Supervisor delegates to Production, then Assurance
independently checks the result. No task files or run IDs are needed.

| Agent | Reference configuration | Authority |
|---|---|---|
| [Supervisor](.github/agents/supervisor.agent.md) | Astra 6.3 via Pi Codex OAuth | Assign work, escalate, accept or block with adaptive reasoning |
| [Production](.github/agents/production.agent.md) | Local Qwen4 | Research, implement, document and correct |
| [Assurance](.github/agents/assurance.agent.md) | Same local Qwen4, fresh context | Independently review completed milestone batches and fixes |

Start with [AI Setup](#ai-setup). The reference models are not required
for native use. After setup, select **supervisor** in VS Code or use
`/cesar` in Pi. For example:

> Review this project's documentation against the code. Recommend three
> improvements with file references. Don't edit anything.

## Install

From a pinned checkout with Python 3.11+, preview **one** installation
below. Repeat the chosen command with `--apply` after review. Setup does
not start a task, run tests or change your login.

```sh
setup=skills/cesar-hybrid/scripts/install.py
# Native VS Code: use the exact model names registered in your editor.
python3 -B "$setup" /path/to/project --host vscode --supervisor-model "Supervisor model" --worker-model "Worker model"
# Native Pi with pi-subagents: the current session is Supervisor.
python3 -B "$setup" /path/to/project --host pi --worker-model provider/model
# Optional managed runtime for audited text artifacts (Linux).
python3 -B "$setup" /path/to/project --mode managed
```

See the [operator guide](skills/cesar-hybrid/references/operator.md) for
migration, configuration, verification and recovery. The original Copilot
pair is preserved as [inactive templates](.github/templates/legacy).
For legacy-only use, restore both without the `.example` suffix in a
separate checkout's `.github/agents/` instead of the Hybrid definitions.

## AI Setup

Open your project in your preferred coding tool and paste this prompt.
If you're unsure which setup to use, ask the agent to recommend one.

```text
Install and configure CESAR Hybrid in this project, then stop.

Briefly inspect project instructions and configuration for my coding tool,
conventions and model preferences. Prefer native delegation in my existing
tool. Use --host vscode with registered model names or --host pi with
the configured provider/model for both workers. If my host or model is
unsupported, explain the gap. Ask about essential choices in one message.
Do not switch to --mode managed unless I choose it.

Use a separate pinned checkout of https://github.com/appatalks/cesar-agent.
Follow skills/cesar-hybrid/SKILL.md. Preview the installer, then apply if
conflict-free. Preserve my work, instructions and memory. Adapt the three
roles to the project's actual workflows, not just coding. Map domain
direction to Supervisor, authorized execution to Production and artifact
review to Assurance. Preserve existing permissions, routing, resource
ownership and approval gates. Don't invent blanket restrictions or turn
a one-task approval into standing access. Report conflicts explicitly.
Check configured tools separately for the Supervisor and workers. Include
--web only when web research is permitted and supported by the native
host and workers. Don't install extensions or broaden access automatically.
Report any capability gaps together without blocking unrelated setup.
Use existing project skills, scripts, manifests and decisions to identify
known tools and preferred workflows. Review the native engine registry
scaffold, include custom tools and preserve existing routing preferences.
Never assume a tool is approved or available just because it's mentioned.
For media projects, summarize each role's advertised vision, video, audio,
speech recognition and speech synthesis capabilities. Separate direct
model support from local tools and mark unverified capabilities clearly.
Keep secrets and machine settings out of Git.

Do not run diagnostics, tests, models, project reviews or sample tasks.
Do not create task specs, patch the runtime, substitute providers, commit
or push. If blocked, report the issue rather than retrying. Summarize what
was installed and any missing configuration. Wait for my next request.
```

## Workflow

The Supervisor can look up current techniques and delegate deeper research,
experiments and implementation to Production. Assurance checks the evidence.
See [native research tools](skills/cesar-hybrid/references/operator.md#native-research-tools)
for optional web access and offline behavior.

For [media projects](skills/cesar-hybrid/references/operator.md#media-capabilities),
the native installer lists local tool candidates without running them.
Having a transcription tool does not mean an agent can hear audio directly.
In Pi, attach a screenshot to the same message as `/cesar <objective>`
to let an image-capable Supervisor inspect it directly. Production and
Assurance view image files with their `read` tool when their model accepts
images. Managed runs remain text only.

Native installs seed `.cesar/engines.json` from project references. The
[engine registry](skills/cesar-hybrid/references/operator.md#engine-registry)
records preferred tools by task, resource needs and lessons learned. It
guides the three roles without launching engines or adding more agents.

**Native:** Production can inspect files, edit within scope and run approved
commands. Assurance has read-only tools and reports checks it cannot perform.
The Supervisor batches related work and verification into a completed
milestone before requesting independent review, not after every turn.
Required gates and material risks can trigger earlier review. Findings are
returned together for correction and a focused follow-up review before
acceptance. These are host policies, not a global queue or sandbox. Check host
model overrides, permissions and backend limits before sharing data or running
multiple jobs.

**Managed (optional):** The [runtime](.github/cesar/cesar.py) trades workspace
tools for a persistent journal, enforced role transitions and serialized local
requests across managed runs. It accepts structured tasks and returns text
artifacts. The default [budget](skills/cesar-hybrid/references/operator.md#iteration-safeguards)
is 100 calls or four hours. It does not govern native agents.

## Context And Memory

Every material handoff uses a compact context packet: goal, decision, direct evidence, current state, assumptions and gaps, confidence, scope, and retrieval provenance. The receiving agent treats summaries and memory retrieval as leads to verify, not as ground truth.

Start new projects with versioned Markdown records. When retrieval needs grow, choose the smallest useful layer:

| Need | Recommended option |
|---|---|
| Small or new project | Files in `.agent-memory/records/` |
| Local full-text search | Optional [SQLite FTS5 index](.github/templates/agent-memory/sqlite) |
| Vocabulary mismatch | Vector retrieval with record and source IDs |
| Repeated multi-hop questions | Graph retrieval derived from the same records and relationships |

Markdown records remain authoritative. Indexes, vectors, and graph stores are derived retrieval layers that must return source references, query details, freshness, conflicts, omissions, and failures.

## Customize

Adapt the instruction bodies for your domain, keeping routing and permissions
intact. Use a new run ID after changes. Do not add specialist agents.

| Role | Production and Assurance emphasis |
|---|---|
| Teacher | Readable examples, clear naming, and pedagogical fit. |
| Security Researcher | Threat modeling, exploitability, and adversarial test coverage. |
| Accountant | Data integrity, auditability, decimal precision, and financial edge cases. |
| Microsoft Support | Compatibility, diagnostics, supportability, and actionable error messages. |
| GitHub Sales | Demo readiness, customer-facing polish, and presentation risk. |

Any role or domain works; use the language your team already uses.

## License

Released under the [MIT License](LICENSE).

---

## Built With Eva-Agent

This project was created with technology developed in [Eva-Agent](https://github.com/appatalks/eva-agent/).

<p align="center">
	<a href="https://github.com/appatalks/eva-agent/"><img src="assets/Built_with_Eva-Agent.png" alt="Built with Eva-Agent technology" width="72%"></a>
</p>

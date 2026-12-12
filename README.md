<p align="center">
	<img src="assets/cesar-agent.png" alt="CESAR and reviewer workflow" width="100%">
</p>

# CESAR Agent

**Collaborative Engineering Surface for Agentic Refinement**

**CESAR Hybrid is the recommended architecture.** The [runtime](.github/cesar/cesar.py)
loads three agent definitions and pins their instructions for each run.

| Agent | Reference configuration | Authority |
|---|---|---|
| [Supervisor](.github/agents/supervisor.agent.md) | Astra 6.3 via Pi Codex OAuth | Assign work, escalate, accept or block with adaptive reasoning |
| [Production](.github/agents/production.agent.md) | Local Qwen4 | Research, implement, document and correct |
| [Assurance](.github/agents/assurance.agent.md) | Same local Qwen4, fresh context | Independently test and review each revision |

Start with [AI Setup](#ai-setup) in the coding tool you already use. That
tool can launch CESAR's CLI without being the model provider. Pi is the
current managed **remote Supervisor** adapter, not a prerequisite for
local-only operation or the offline demo.

## Quick start (Linux, Python 3.11+)

```sh
skill=skills/cesar-hybrid
python3 -B .github/cesar/cesar.py run --id smoke --profile mock --spec "$skill/example.json"
python3 -B -m unittest discover -s tests
```

The mock demonstrates a failed draft, correction and acceptance. For live
use, choose `local-only` (one compatible local model for all roles) or
`hybrid` (Pi Codex Supervisor and local workers). Run `doctor --profile`
with your choice, then use the same profile and a fresh ID for `run`.
Get approval before remote disclosure. Model availability and reasoning support must be
verified on your installation. Managed turns produce isolated text artifacts;
they do not autonomously edit repositories or run arbitrary test commands.

Runs default to **100 agent calls or four hours**, whichever comes first.
Choose `--budget conservative` or `--budget extended` at creation. Restarting
does not reset usage. See [iteration safeguards](skills/cesar-hybrid/references/operator.md#iteration-safeguards)
for escalation rules and explicit extensions.

## Install

Use the [installation skill](skills/cesar-hybrid/SKILL.md) from a pinned
checkout to install the definitions, runtime and setup guidance together:

```sh
python3 -B skills/cesar-hybrid/scripts/install.py /path/to/project
# Inspect the preview, then repeat with --apply.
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
Install and configure CESAR Hybrid in the current project. Do the setup,
not just a walkthrough. Infer what you can from the project and ask me
only about missing settings or decisions you can't safely make.

1. First identify my coding tool (for example Copilot, Claude Code, Codex
   CLI or Pi), available models and project conventions. Don't assume the
   tool running setup is the one I want to use afterward. If unclear, ask
   in one short message which tool I use, whether I want local-only or
   remote supervision, and what models or local server I already have.
   If I'm unsure, recommend the simplest compatible option and explain why.

2. Read the project's instructions, README, build files, CI workflows,
   tests and representative code. Identify its architecture, conventions,
   preferred tools and definition of done. Preserve existing work, agent
   customizations and memory.

3. In a separate checkout of https://github.com/appatalks/cesar-agent,
   pin and record the commit you use. Follow skills/cesar-hybrid/SKILL.md
   and its operator guide. Match my choices to supported profiles before
   installing. Verify how my tool loads project instructions and runs the
   CLI. Don't assume it reads .github/agents or requires Pi. If my preferred
   provider isn't supported, explain the gap and ask before substituting.
   Preview the installer against this project's
   root, then apply it if there are no conflicts. Ask before replacing or
   moving existing files. Install the three agents, runtime and setup skill.

4. Tailor the agent instructions to this project without changing their
   routing or permissions. Give Supervisor the project's priorities and
   acceptance criteria, Production its coding patterns and build commands,
   and Assurance its independent test and review checklist. Use the managed
   runtime with the balanced budget, three roles and one local request at
   a time.

5. Configure only the selected profile. Use my tool's documented project
   conventions to expose the managed CLI, without duplicating agents.
   Check the shared local endpoint and model for live use. Check Pi Codex
   OAuth only for the Pi route. Keep machine settings and secrets out of Git.
   If credentials are missing, explain how to set them locally; never ask
   me to paste secrets into chat. Don't switch models or enable paid APIs.

6. Run the installed mock example with a fresh run ID. For live setup,
   run doctor with the selected --profile, not an implicit default.
   Verify that the corrected example was independently reviewed and
   accepted. Ask before sending project data remotely. Distinguish mock
   success from live readiness. Tell me what worked and what is blocked.

7. Make my first task conversational. Suggest one small, useful task
   based on this project, such as drafting a test checklist for a feature.
   Ask whether to run it or use a different goal in my own words. You
   write and validate the task spec, choose a fresh run ID and handle
   commands and status checks. Never ask me to write JSON, fill in
   placeholders or guess model settings. Before remote use, explain what
   would be shared and get approval. After the run, show me the result
   and what was verified in plain English. Don't commit or push.
```

Already installed? In your project's coding chat, try:

> Use CESAR to draft a short manual test checklist for one important
> feature in this project. Pick the feature, prepare the task yourself,
> and show me what you'd send before running it.

## Workflow

Supervisor assigns one brief per approved task. Production receives its
brief and accepted dependencies. Assurance receives the candidate and
criteria, not the builder's conclusions. Failed reviews return to Production;
passing checks and independent approval are required before executive acceptance.

Use the managed CLI for enforcement. It restricts dispatch by stage, allows
only these three roles, disables nested tools and serializes local generation
across runs. [Editor frontmatter](.github/templates/agent-frontmatter/README.md)
alone cannot enforce a backend queue or guarantee provider availability.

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

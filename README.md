<p align="center">
  <img src="assets/cesar-agent.png" alt="CESAR Supervisor, Production and Assurance workflow" width="100%">
</p>

# CESAR Agent

**Collaborative Engineering Surface for Agentic Refinement**

CESAR coordinates your coding tool's native agents for software and media
production. Describe the outcome in chat; a supervisor delegates the work and
an independent reviewer checks the result.

| Role | Responsibility |
| --- | --- |
| [Supervisor](.github/agents/supervisor.agent.md) | Plan, delegate, resolve blockers and accept milestones. |
| [Production](.github/agents/production.agent.md) | Research, implement, test and correct within the approved scope. |
| [Assurance](.github/agents/assurance.agent.md) | Independently review completed milestones in a fresh context. |

Use your approved models and tools. Existing project instructions, permissions,
routing and approval gates remain authoritative; CESAR does not grant new authority.

## Install

From a reviewed, pinned checkout with **Python 3.11+**, preview one setup:

```sh
setup=skills/cesar-hybrid/scripts/install.py

# VS Code: use model names registered in your editor.
python3 -B "$setup" /path/to/project --host vscode \
  --supervisor-model "Supervisor model" --worker-model "Worker model"

# Pi with pi-subagents: the current parent session is Supervisor.
python3 -B "$setup" /path/to/project --host pi --worker-model provider/model
```

Review the preview, then repeat with `--apply`. Existing conflicting files are
not overwritten. Setup does not launch jobs, install providers or change logins.
See the [operator guide](skills/cesar-hybrid/references/operator.md) for separate
worker/reviewer pins, upgrades and the optional managed text-only runtime.

### AI-assisted setup

Alternatively, open the target project and give your agent this instruction:

> Install CESAR using a separate pinned checkout of
> https://github.com/appatalks/cesar-agent. Follow
> `skills/cesar-hybrid/SKILL.md`, prefer my tool's native agents, and preview before
> applying. Preserve existing work, customizations, permissions and approval
> gates. Ask about missing model choices. Do not run jobs, tests, commit or push.
> Summarize the setup and stop.

## Use

In VS Code, select **supervisor**. In Pi, choose your supervisor model and use
`/cesar`:

```text
/cesar Review this project's documentation against the code. Recommend three
improvements with file references. Don't edit anything.
```

For ongoing work, identify the saved checkpoint and next approved objective.
Production completes a coherent milestone before Assurance reviews it, unless
a project gate requires earlier review. Keep durable project memory in
versioned Markdown; treat retrieved summaries as evidence to verify.

## Optional: CESAR Fleet

Fleet adds Linux/NVIDIA tooling for:

- Pinned inference endpoints, GPU discovery and placement previews.
- ACE-Step music generation and concurrent jobs on approved endpoints.
- Restricted H3 video generation and handoff to a project's existing gated runner.
- Verified artifact return, local WAV inspection and saved-result resume.
- Native Strata admission and H3 model windows on the exact reviewed integration.

Fleet is installed separately. Preview is the default; execution requires
explicit approval. Unknown work is not automatically replayed, and a service
gate does not control arbitrary GPU programs or replace creative approvals.
Inference-only endpoints do not require SSH.

## Documentation

- [Operator guide](skills/cesar-hybrid/references/operator.md) — setup, routing, permissions and recovery.
- [Fleet guide](docs/fleet.md) — commands, installation and regression tests.
- [Project handoff and parallel music](docs/fleet-project-and-admission.md).
- [Native Strata integration](docs/fleet-native-maintenance.md).
- [Release checklist and limits](docs/fleet-release-checklist.md).
- [Optional memory index](.github/templates/agent-memory/sqlite) and [legacy agent templates](.github/templates/legacy).

## License and credits

Released under the [MIT License](LICENSE).
Built with technology developed in [Eva-Agent](https://github.com/appatalks/eva-agent/).

<p align="center">
  <a href="https://github.com/appatalks/eva-agent/"><img src="assets/Built_with_Eva-Agent.png" alt="Built with Eva-Agent technology" width="72%"></a>
</p>

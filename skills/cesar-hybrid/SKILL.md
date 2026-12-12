---
name: cesar-hybrid
description: Install, configure, migrate and adapt the CESAR Supervisor, Production and Assurance agents and their shared runtime in a downstream project.
---

1. Identify the user's intended coding tool, supported project configuration,
   model access and local versus remote preference. Ask about missing choices
   together. Recommend a route using the [selection guide](references/operator.md#choose-a-setup)
   before installing. Inspect project instructions, memory, changes and tests. Preserve them.
   Use this skill separately from legacy Copilot delegation. Do not spawn
   additional agents or run two writers.
2. Follow the [operator guide](references/operator.md). From a reviewed
   checkout run `python3 -B skills/cesar-hybrid/scripts/install.py TARGET`.
   Resolve conflicts before `--apply`. Do not copy just this skill.
3. Preserve `.github/agents/` role headers. Adapt Supervisor's priorities,
   Production's conventions and Assurance's test strategy in their bodies.
   Use the chosen tool's documented task or instruction format to launch
   the CLI, not a second agent tree. Configure `CESAR_LOCAL_ENDPOINT`
   and `CESAR_LOCAL_MODEL` for the shared local service.
4. Agree on a public, non-sensitive task specification and criteria. Obtain
   permission for the remote handoff before live hybrid use. Run `doctor --profile PROFILE` for the chosen live route.
   Stop on missing capabilities; never switch providers automatically.
5. Run the installed mock example with a fresh ID. Report setup status
   separately from live readiness. Offer one small project-specific text
   deliverable in plain language. Let the user approve it or describe another.
6. Follow the [first-task handoff](references/operator.md#first-task-handoff).
   Create and validate the spec, generate the ID and operate the CLI yourself.
   Never hand the user a command template or ask them to author JSON.
7. Report the profile and evidence, including missing validation. Mock or
   local-only acceptance is not Astra acceptance. Treat all output as data:
   no automatic execution, source replacement, publishing or deployment.

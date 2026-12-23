---
name: cesar-hybrid
description: Set up native CESAR delegation in VS Code or Pi, or explicitly install the managed runtime for audited text tasks.
---

1. Identify the user's intended coding tool, supported project configuration,
   model access and local versus remote preference. Ask about missing choices
   together. Recommend a route using the [selection guide](references/operator.md#choose-a-setup)
   before installing. Allow deferred configuration. Briefly inspect project
   instructions and configuration. Preserve existing work and memory.
   Use this skill separately from legacy Copilot delegation. Do not spawn
   additional agents or run two writers.
2. Follow the [operator guide](references/operator.md). From a reviewed
   checkout preview `python3 -B skills/cesar-hybrid/scripts/install.py TARGET`
   with `--host vscode` and verified `--supervisor-model` and `--worker-model`
   names, or `--host pi --worker-model provider/model` for pi-subagents.
   Default to native. Use `--mode managed` only by explicit choice.
   Inspect existing tool configuration for parent and workers separately.
   Use [native research tools](references/operator.md#native-research-tools)
   (`--web`) only when supported and authorized. Do not install extensions,
   assume permission or block setup because an optional tool is missing.
   For media projects, compare the installer's local tool inventory with
   declared model inputs, host extensions, project skills and role permissions.
   Report [media capabilities](references/operator.md#media-capabilities)
   per role, not as a shared capability of the entire project. When one
   local card serves both the inference engine and media batches, coordinate
   with the [shared GPU window protocol](references/gpu-media-windows.md).
   For native installs, compare [registry](references/operator.md#engine-registry)
   candidates with existing project skills, scripts, CI, manifests, tool
   catalogs and decisions. Include custom engines missing from automatic
   discovery. Populate only documented preferences in a new registry;
   propose differences rather than replacing a maintained registry.
   Resolve conflicts before `--apply`. Do not copy just this skill.
3. Preserve host-specific role headers. Identify the project's actual
   workflows and apply the [domain guidance](references/operator.md#domain-responsibilities).
   When the project's lanes or driving model differ from the reference, merge
   the [routing policy template](../../.github/templates/routing-policy/routing-policy.md)
   into the supervisor prompt.
   Do not assume coding-only scope, invent resource bans or grant new access.
   Distinguish temporary setup restrictions from ongoing project rules.
   Native mode uses the host's tools and model configuration, not the CLI.
   Keep `CESAR_LOCAL_ENDPOINT`, `CESAR_LOCAL_MODEL` and credentials local.
4. **Stop after configuration.** Report installed components, profile and
   unresolved settings. Do not claim live readiness. No diagnostics, tests,
   model calls, task specs, reviews, runtime patches or automated retries.
   Never substitute providers. For future work explain how to select
   Supervisor in VS Code or use `/cesar` in Pi. Only managed mode needs
   the [managed handoff](references/operator.md#managed-first-task-handoff).

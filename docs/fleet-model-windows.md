# Fleet model-management windows: qualification boundary

**Status: native 3080 H3 windows are live-qualified; generic management and
uncertain-work recovery remain experimental.** See [native deployment evidence](fleet-native-live.json).
The historical manual qualification below is separate. A user-authorized
manual 3080 qualification has now unloaded/restored Strata around one real
synthetic ACE-Step job; see [live evidence](fleet-ace-live-2026-12-29.json).
The direct ACE submission/retrieval CLI is separate from the synthetic Fleet
owner and does not enforce exclusive admission or automatically switch models.
[Direct H3 generation and resume](fleet-h3-staging-2026-12-29.json) also passed
in a manual window. Neither that trial nor the direct command integrates the
production project gates or establishes GPU ownership. This document describes the intended
automated integration and its unmet requirements; it is not a production
runbook or an authorization to change a service. Existing project-specific
workflows remain authoritative.

## Existing behavior to preserve

The read-only production reference `../music-ai-1/scripts/gpu_window.py`
provides explicit Strata `/unload`, `/load` and, when configured, elastic
`/v1/vram` shrink/restore controls. The project documents an authorized media
window and never kills the Strata process for one. A generation request can
also trigger an automatic reload; merely receiving an unload acknowledgement
or observing free VRAM does not block another request.

`../music-ai-1/scripts/run_h3_queue.py` rechecks the project's audio lock,
selection, stage/shot and identity gates and the GPU ownership gate before
rendering. Resident Strata is a blocker even if a cache shrink frees enough
VRAM. The limited `--validate-only` path is **not** equivalent to a live
launch authorization: it can create preflight files and invoke the vendor dry
run, and its gate checks differ. Do not call it on production data as a
read-only health check. The reference project is not modified by Fleet.

ACE-Step may keep its model resident after an individual task completes. Its
project workflow assigns stopping that server to the session that started it.
Task completion alone is not evidence that its process and GPU resources were
released. Fleet must never stop a server or process owned by an unrelated
session merely to make a window fit. In the pinned ACE-Step source
(`6d467e4b5081ccb0abf1ec1bf4fdf9051a2d34b0`), `/query_result` can report
status 2 for a cached task merely because its age exceeded a timeout; a
missing task can appear pending. Thus neither status alone proves that backend
execution has settled, and a lost `/release_task` reply cannot safely be
replayed as a new submission.

## Intended window lifecycle

For a GPU whose owner has explicitly approved model management:

1. Establish a host authority that can **enforce** the exclusive window
   against all relevant clients, including direct inference requests and
   independent schedulers. An endpoint-to-GPU declaration, idle telemetry or
   an SSH login alone is not this authority. Prevent new admissions and drain
   existing requests before touching a model.
2. Record the exact pre-window model identity and loaded/unloaded state under
   that authority. For a loaded model, request the approved unload and verify
   the intended model is actually unloaded. Leave an originally unloaded model
   unloaded. For an eligible non-H3 workflow, elastic shrinking is a separate
   capability and must satisfy that workflow's actual ownership policy; a
   successful shrink does not grant the H3 ownership exception.
3. Verify the current GPU identity, project ownership gate and required free
   VRAM. Preserve project permissions, selected inputs and immutable locks.
   Launch the approved media request **once**, under a durable execution
   identity, only after these checks. H3's full authorization and rechecks
   remain in force, not replaced by a Fleet preview or dry run.
4. Obtain matching terminal evidence from the actual backend, and separately
   establish that its relevant GPU resources have been released. A client
   disconnect, stop acknowledgement, process exit, timeout, a free-memory
   sample or a successful artifact download alone is not terminal execution
   evidence. Unknown work stays fenced; do not replay it on another GPU.
5. If the original model was loaded, restore **that exact model** using the
   authorized control and verify readiness. If it was unloaded, do not load
   it as a side effect. Only after the original permitted state is verified
   may the authority release the window and admit other clients.

The control plane must persist its window and in-flight operation identities
before external side effects. After a crash or lost response, it must reconcile
using matching, sufficiently strong evidence rather than replaying an
uncertain unload, media launch or restore. Conflicting, missing, stale or
untrusted evidence keeps the fence. Recovery before launch also needs proof
that no side effect remains in flight and the prior state is intact.

## What is tested now

`fleet_window.py` is an isolated in-memory **simulation**, not a service or
hardware controller. It accepts invented observations and cannot authenticate
them, persist them, prevent another process using a GPU or survive a crash.
Its tests exercise the lifecycle ordering, matching window/GPU/execution IDs,
loaded and originally unloaded model pins, rejected premature restores,
ambiguous launches, terminal reports, separate resource release, a fresh
post-media gate and restored readiness. Distinct pre/post labels reject accidental
reuse, but caller-supplied observations cannot prove freshness or authenticity.
The gate is intentionally conservative:
the synthetic post-media floor is the same configured floor used before
launch, not a measurement of a real model's reload requirement. The simulator
is not wired into Fleet's owner, planner, or production scripts.

## Manual test window log and recovery boundary

`fleet_window_log.py` is separate from the simulation. The H3 direct live test
now records one append-only log per physical GPU in a stable private directory.
Each window binds the original loaded pin, service, execution, request and
runtime digests. Each operation is identified by its window and unique stage.
The supervisor syncs intent before unloading, submitting and restoring; records
the terminal receipt digest separately from GPU release; and records `restored`
only after checking the pinned model, readiness and worker identity. A positive
non-submission is distinct from unknown submission. Failure to sync, malformed
records or interruption blocks progress rather than retrying an operation.

[Read-only inspection](../skills/cesar-hybrid/references/operator.md#inspect-a-manual-qualification-window)
reports the latest stage. Process-exit tests at all three intents and simultaneous
same-GPU starts verify that a new cooperating writer cannot take over a pending
window. This uses advisory locking, a trusted private directory and honest
writers. It cannot detect removal, rollback to a valid prefix or deliberate
rewriting, authenticate a backend, prevent unrelated GPU access or guarantee
power-loss recovery. Neither the direct adapters nor other schedulers consult
this qualification-only log by default.

The [two-step live trial](fleet-window-v2-qualification.json) completed and
returned the video, but its supervisor stopped at `restore_intent` because
Strata rotated the worker PID. The operator approved reconciliation for this
window only. The sole GPU child started between the restore intent and the
supervisor result; its parent listener predated the window. The exact model
was loaded and idle, the queue empty, and both video copies matched the
terminal receipt. A separate private receipt records the manual decision and
binds the original and closed log digests. Appending `restored` cleared the
test fence without another load or render. The original failed result and
six log entries remain intact. This does not qualify automatic recovery or
the new pre-unload listener check.

## Latest listener and admission progress

The [fresh listener-bound trial](fleet-listener-qualification.json) succeeded:
three-step H3 generation, verified return, no-launch resume, reload capacity,
rotated worker identity and exact-model readiness all passed. The supervisor
closed its own log; the earlier reconciled window was not reused.

[Admission research and guard tests](fleet-project-and-admission.md#strata-admission-research-and-experimental-guards)
now cover the installed Strata `ensure_loaded` method, a strict before-load hook,
a single-use restore permit and cooperating gateway blocking. These are not
installed service controls. The source proves the hook alone cannot block
already-loaded inference, so ingress enforcement remains mandatory.

## Native 3080 service window

The subsequent approved native deployment wraps the actual Strata HTTP listener,
including loaded inference and model-control routes. The coordinator records
intent before closing admission, drains existing request leases, uses one-use
unload/restore capabilities, executes a private approved H3 snapshot, and only
reopens after matching terminal, release and original-model evidence. Startup
is also fenced before GPU engine construction. Late inference and unpermitted
reloads were refused during a real render, followed by verified restoration and
normal JSON/SSE responses. See [operator usage](../skills/cesar-hybrid/references/operator.md#native-gated-h3-window-on-the-approved-3080).

This is service-level protection under one trusted UID, not a hostile-user or
all-process GPU authority. The original model must be loaded for this initial
profile. Unknown outcomes require inspection, not automatic recovery. The
generic mock owner still cannot be deployed, and project queues retain their
own independent approvals and ownership checks.

## Remaining qualification work

- A real, host-wide authority and enforced admission barrier covering direct
  clients, automatic reload, legacy windows and other schedulers. The existing
  Fleet owner is synthetic and its service startup remains disabled.
- Durable, identity-bound control-plane and backend receipts for drain,
  unload, launch, terminal execution, resource release and restore. The
  current process-crash mock tests do not prove power-loss durability.
- Explicit policy and credentials for which service/model can be managed on
  each GPU; protect unrelated users and processes. Endpoint inference must
  remain usable without requiring SSH.
- Connect the real direct ACE-Step and H3 adapters to managed admission and
  preserve each project's creative and authorization gates. No silent
  model substitution or automatic transfer of sensitive inputs.
- Qualification against disposable services and synthetic assets before
  requesting approval for any production window. The local 5070 Ti is not a
  development inference target.

Until those requirements are met, the multi-GPU batch planner remains advisory:
a resident model blocks a proposed exclusive placement and the planner does not
unload it to create capacity. The live qualification fixture is an explicitly
invoked test supervisor, not a general production model-management service.

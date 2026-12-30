# Approved 3080 native-admission maintenance candidate

The user authorized a controlled 3080 maintenance change and conditionally
keeping, committing and pushing it **if qualification passes**. This document
records the implementation plan; staging alone is not activation or success.
**Outcome:** the takeover and guarded H3 window subsequently passed; see
[native live evidence](fleet-native-live.json). The guarded runtime was retained.

## Exact boundary and changes

The observed listener runs the user-installed Strata control package **0.1.75.2**,
not the older 0.1.69 source used in a prior seam test. The reviewed active
`serve/server.py` SHA-256 is
`3559e37576da8673cf409883c93104aff7f7448d03d005bec919cb1482bc6474`.
The existing process is launched from an interactive shell in a transient user
unit. Do not stop that unit or shell: it is not a dedicated CESAR service.

- Keep the existing API address, port, API key, saved profile and exact model.
- Stage a separate versioned copy of the active control source. Do not overwrite
  the original package, interpreter, dependencies, engine or model files.
- Load the pinned CESAR native gate into that copy. The exact-version transformer
  refuses unknown or already-patched source. Bind one private ledger and GPU.
- Wrap all HTTP POST handlers and non-observation GET handlers. While a window
  is closed, reject new inference, image, slot, settings and model-control
  requests at this service's own listener—not at an optional alternate proxy.
- Existing requests retain shared leases through handler completion. The writer
  records a durable closed intent before draining those leases exclusively.
- Only the live window writer can issue one-use unload/load capabilities. They
  are bound to the ledger head and gate instance and still require the existing
  Strata API authentication. Closing the writer revokes outstanding permits.
- Startup checks the ledger before constructing a GPU engine. Unleased automatic
  reloads are refused. The startup lease lasts until the HTTP listener starts.
- No credential rotation, new public listener, provider rewrite, firewall change,
  boot activation or unrelated process termination is part of this change.

This enforces admission at **this Strata HTTP service**. It is not a claim that
arbitrary processes, other services or hostile users cannot use the GPU.

## Validation before takeover

Astra found and the parent corrected three native-gate races: unleased
check-then-load, permits outliving writer closure, and permits issued before
exclusive drain completed. Deterministic concurrent HTTP tests cover each.
The exact patched startup/load and HTTP wrapper code is exercised with doubles.
A disposable copy of the active vendor server passed real HTTP tests using its
CPU MockEngine: normal chat before/after, eleven blocked POST routes,
authentication and single-use controls. No production service was changed by
those tests. An initial standalone-import placement error failed before startup;
it was corrected and retested in a new disposable directory.

Astra also found an input-binding gap in the new H3 window coordinator. The
coordinator now snapshots the exact approved canonical request before draining
and uses that snapshot for backend preview, apply and resume. A regression edits
the original during unload and verifies the edited request is never submitted.

## Takeover and rollback conditions

Before touching the live process, privately record its exact launch arguments,
interpreter, cwd, PID/start identity, listener/model/GPU identities and source
pins. Credentials must remain in the existing profile or in memory, not copied
to committed artifacts. Recheck readiness and zero admitted work immediately
before an authorized graceful stop. Never stop the parent interactive shell.

The replacement must report the native gate at the unchanged endpoint and the
same exact loaded model. Check normal pinned inference, unauthorized requests,
closed-window rejection, bounded drain, a real one-shot synthetic H3 window,
verified artifact, separate GPU release, exact-model restore and reopened
inference. Missing or ambiguous evidence means **do not commit/push or call it
production-ready**.

If the replacement exits during startup qualification, verify that its listener
and GPU resources are gone before restoring the original pinned launch. If the
replacement is still alive but fails readiness, retain it for explicit admission
and settlement reconciliation: this fixture cannot infer that no other client
submitted work. Never turn a permission or parse error while inspecting the
original process into proof that it stopped. If media or a control operation is
uncertain, preserve the fence and inspect; do not restart the original over
unknown GPU work. The original package and launch remain available for rollback.
Automatic reboot/restart behavior needs
separate qualification and must not bypass the ledger.

## Managed H3 command

`media h3-window` is a loaded-model-only, owning-host command for this native
service integration. It is not a replacement for a production project's gated
queue runner. It uses loopback URL/API-key environment variables, a private
state/output directory, approved request digest, exact model and script pins,
and an explicit native ledger. Preview is offline; apply manages one window;
resume verifies saved evidence without service calls, restoration or replay.
An originally unloaded model is refused by this first profile, not loaded as a
side effect. Project media continues to require its own existing approvals.

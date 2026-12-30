# Fleet release gate — current development snapshot

**Bounded Fleet release; not universal autonomous GPU management.** Real ACE
and H3 media, two-GPU music concurrency, three inference routes and native-gated
H3 orchestration on the 3080 have passed qualification. The user approved
keeping the tested 3080 change and committing/pushing after verification.
Existing production projects remain unchanged; their gates and custom profiles
are not replaced. See [native live evidence](fleet-native-live.json) and the
[production continuation prompt](continue-production-video.md).

## Usable now

- Read-only GPU discovery, dedicated endpoint declarations and advisory
  multi-GPU batch placement; no automatic reservations or fallback.
- Local WAV inspection and the opt-in bounded CPU silence workflow.
- Real direct ACE-Step generation with an exact loaded-model inventory check,
  private immutable submission intent and saved task receipt. Resume never
  submits again. Explicit retrieval validates complete WAV batches and refuses
  overwrite. This requires an independently prepared, approved endpoint/GPU.
- [Direct local H3 generation](../skills/cesar-hybrid/references/operator.md#run-a-restricted-direct-local-h3-job)
  for one approved text-only job on an independently cleared GPU. Preview is
  offline. Apply records intent before launch. Resume only verifies and publishes
  an existing recorded result; it never runs WanGP or manages inference.
- [Project-preserving H3 handoff and direct ACE waves](fleet-project-and-admission.md).
  The project adapter invokes the existing gated runner, never an ungated vendor
  replacement. Concurrent ACE jobs keep fixed declared routes and separate
  submission records. Neither path grants exclusive admission.
- **Native-gated H3 windows on the 3080:** `media h3-window` previews offline,
  requires an approved digest, snapshots the request, drains this Strata service,
  unloads, executes once, verifies terminal/release evidence, restores the same
  model and reopens admission. Unknown outcomes remain fenced. Resume makes no
  service calls or new submissions. The loaded-model, text-only profile is not
  the project's production queue adapter.
- Opt-in Pi route previews and pinned inference-only routes, without requiring
  SSH for ordinary inference.

See [operator commands](../skills/cesar-hybrid/references/operator.md#submit-an-approved-direct-ace-step-request-once)
and [live ACE evidence](fleet-ace-live-2026-12-29.json).

An isolated tools snapshot is installed on the approved 3080 at
`~/.local/share/cesar-fleet/tools-af822e50a96b`, with 32 Fleet Python modules.
Its [content snapshot](fleet-native-live.json) SHA-256 is
`af822e50a96b22dee0dc8bd30b08955aaa7cf566c473b7a54270ff40bb9cfcbe`.
The running native service binds the separately retained `tools-1cea1b2c527f`
snapshot. The final snapshot only reformats the exact-version transformer;
its generated server bytes match the deployed version.
The [side-by-side installer](../skills/cesar-hybrid/references/operator.md#install-or-upgrade-fleet-tools-separately)
passed approved apply and reapply without changes. Six media CLI help checks
and installed saved-result resume with HTTP calls disabled passed. Previous
snapshots remain intact. The tools installer itself starts no services. A
separately approved [3080 takeover](fleet-native-live.json) activated the native
service guard at the unchanged endpoint; the original package/launch is retained. The pinned ACE-Step runtime and public weights
are separately installed in `~/.local/share/cesar-fleet/ace-step-1.5-6d467e4b`.

## Completed live checks

- Real ACE API pending-task check with GPU access disabled.
- Real ACE API seeded synthetic two-WAV retrieval with matching hashes.
- Authorized Strata unload/reload, including the distinction between `idle`
  and `unloaded` state. No service restart or model substitution.
- Real 10-second music generation, matching actual job-store terminal evidence,
  verified WAV retrieval, own server reaping, and same inference model restore.
- A second successful real job against the final internal-inventory route,
  with a pending initial poll and no-resubmission resume.
- Synthetic WAV returned over SSH, locally inspected and digest verified.
- Separate H3/WanGP source, Python and upstream dependencies installed; all six
  public checkpoint hashes verified, and GPU-visible CLI help passed.
- Real H3 synthetic technical render: exact payload dry-run passed, one 107-frame
  256×256 clip with audio generated, full video decoding checked remotely and
  locally, SSH return digest matched, and the same Strata model restored.
- A separate [direct H3 adapter trial](fleet-h3-staging-2026-12-29.json) verified
  one generation, a no-launch resume, SSH return, local full decode and same-model
  restoration. The stricter parser and decoder subsequently passed against the
  saved worker log and MP4 without another render. Both H3 trials used one
  denoising step: technical evidence only, not a creative-quality proof.
- [Job-bound H3 v2](fleet-window-v2-qualification.json) passed a fresh two-step
  render, saved-result resume, SSH return and strict audio/video decode. The
  supervisor **did not pass restoration verification**. Same-model reload was
  observed, but the worker PID changed. Operator-approved reconciliation
  subsequently closed that window without replay or a second load. The
  original supervisor failure is preserved.
- A [fresh three-step trial](fleet-listener-qualification.json) passed with the
  corrected listener and worker-binary checks. Strata rotated the worker PID;
  restoration still verified and the window closed without intervention. The
  returned MP4, no-launch resume and strict decoding passed.

## Current verification

[558 Python tests and 6 Node tests passed](fleet-release-verification.json),
including the sandboxed project-code integration and installed Strata method
seams. Scoped independent reviews found no blocker in direct H3 resume,
project handoff, ACE wave dispatch or experimental guard contracts. These are
not a substitute for final deployment review.

A [new user-approved 5070 Ti + 3080 trial](fleet-parallel-live.json) passed
concurrent real music generation, collection and no-launch resume. Both exact
Strata models were restored and Herdr preserved. The 5070 was used only after
the user paused other workloads and explicitly approved it.

All three [pinned inference routes passed concurrently](fleet-three-route-live.json):
raw JSON, SSE and installed Pi SDK, nine bounded synthetic requests, no retries
or model controls. The 2060 is reachable again; its service reports 6 GiB VRAM,
so the current 13,000 MiB H3 profile remains ineligible there.

Astra's earlier release-boundary review required admission and recovery work.
Subsequent native-gate, coordinator and takeover reviews found races that were
fixed and regression-tested before activation. Targeted rechecks passed; the
native service then passed a real managed window and reopened JSON/SSE inference.
This closes the scoped 3080 admission/window gate, not universal recovery or
production-profile approval. See [maintenance scope](fleet-native-maintenance.md).

These are operator-controlled windows. They do not establish exclusion of
independent clients, a production settlement API, power-loss durability or
creative acceptance.

## Remaining limits and deployment gates

1. The native guard covers the 3080 Strata HTTP service. Arbitrary GPU programs,
   other services and the other hosts are not silently governed by it. The older
   optional proxy and strict `before_load` prototype are not the deployed barrier.
2. No automatic recovery from uncertain jobs or power-loss guarantee. Live
   concurrent success is not proof of destructive cancellation/crash recovery.
   Keep missing/conflicting execution evidence fenced; do not force a rollback.
3. The current production video still needs its own selected profile and normal
   creative/identity/lock/proof/ownership approvals. No production asset or custom
   VAE profile was changed or live-qualified by these synthetic tests.
4. No boot-time restart policy was installed. Use the retained guarded launch,
   not the unguarded original, for future approved starts. A closed ledger blocks
   startup. Broader deployment and project updates still need their own review.

Inference-only endpoints remain usable independently of those managed-host
requirements. Astra review was explicitly authorized; no automatic paid fallback
was used.

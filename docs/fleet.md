# CESAR Fleet — development handoff and roadmap

**2026-12-29 · Linux/NVIDIA preview, not qualified for production.** Start with
`git status --short --untracked-files=all` and `git diff`; read untracked
files too. At takeover, HEAD was `f9ef1e1`. Phase 1 was uncommitted, including
`fleet.py`, `fleet_node.py`, `fleet_gateway.py` and `tests/test_fleet.py` as
new files. Preserve the working tree. No commit, push or rollout authorized.
See the [operator guide](../skills/cesar-hybrid/references/operator.md#gpu-fleet-preview)
for commands and recovery. This file records design intent, not permissions.

## Operating boundary

Use isolated temporary homes, simulated telemetry, loopback fixtures and
read-only discovery first. Do not disturb other sessions, change Pi providers,
credentials or existing services, load/unload models or reboot. The operator
now authorizes end-to-end development, SSH-accessible hosts for media and
on-demand installation of missing tools. Inspect first; prefer isolated,
versioned installs only when a concrete workflow needs them. This is not
permission to replace system dependencies/drivers, interrupt workloads, expose
an unqualified owner service, transfer sensitive assets or incur paid usage.
Inference-only endpoints remain supported without SSH. `../music-ai-1/` is a
read-only reference, not a test workspace; keep the local 5070 Ti available.
Use pinned 3080 implementation and 2060 review where practical, narrow context
and bounded tests, with no automatic cloud fallback. Keep addresses, UUIDs,
tickets, credentials, prompts and project assets out of tracked evidence.
An old inventory snapshot grants no capacity or managed-host authority.

## What exists and what it means

Paths are relative to `skills/cesar-hybrid/scripts/` unless noted.

* `fleet_node.py` samples NVIDIA UUID, memory, utilization, compute PIDs and
  local tickets. `fleet.py discover` runs locally or sends that helper over
  a previously trusted SSH alias. Missing/invalid telemetry is not idle.
  `add` previews one GPU record; `--apply` creates a per-user declaration
  under `~/.config/cesar-fleet/`. Multiple records may refer to one GPU.
  `plan` probes relevant hosts once per alias and selects the first approved,
  declared, unoccupied fit. It does not verify engines, authorize a project,
  reserve, schedule, rank by speed or dispatch remotely.
* `fleet.py run` and `fleet_gateway.py` coordinate by **physical UUID**, not
  model, port, role or project. Nonblocking `flock` protects a fresh sample
  and ticket under `~/.local/state/cesar-fleet/`. Only cooperating processes
  sharing an account and local state participate. A normal foreground exit
  settles the wrapper, not detached descendants. A controller crash or
  uncertain backend result leaves a ticket. Never clear by age, disconnect,
  absence of PIDs alone or a new SSH login. Inspect the original job and
  backend before matching-ticket reconciliation. This is not a durable job
  ledger, power-loss guarantee, multi-user lock, sandbox or GPU isolation.
* The loopback gateway is a **pinned transport**, not a model manager.
  `/v1/models` advertises the configured ID even when the backend is down.
  Resident PID/start-time checks reduce mistakes but cannot bind a port to a
  process or prevent direct clients. JSON and SSE use a strict single-choice
  subset. Per-gateway connection and time limits now apply (see operator
  guide). All non-200 statuses fence unless explicitly configured as verified
  pre-dispatch rejections. No live request deduplication or queue. Client
  disconnect is not cancellation. The gateway must be on the GPU host; an
  approved tunnel is transport only. The strict chunk decoder overrides
  CPython HTTPResponse internals; re-run wire tests on Python upgrades.
* Keep `model_router.py` as legacy advisory Strata policy, **not** the new
  scheduler. Provider substrings and first-card telemetry cannot identify a
  physical device; a warning about a busy GPU doesn't exclude it from routes.
  `gpu_window.py` uses device 0 and unscoped compute rows; lifecycle verbs
  are outside Fleet admission. Do not combine those verbs with live work by
  assumption. `.github/cesar/providers.py` has a separate managed FIFO across
  ports, not a Fleet reservation. Don't nest independent schedulers or remove
  non-Fleet behavior. `install.py` renders native agents, not a Fleet service.

## Integration findings

**Pi 1.10.0** (`docs/models-configuration.md`, `extensions.md`,
`virtual-models.md` in the installed Pi package): use a distinct, approved
`models.json` provider with `openai-completions` and environment-backed key
for fixed routes. The selected parent remains in Pi's `/model` picker; cloud
parents do not consume a local GPU by default. A parent selected on a Fleet
route must use the same host admission path as a child. Account per inference
request, **not** for an entire agent turn: holding the GPU across delegation
can deadlock the child. Use `pi.registerProvider` only when configuration is
insufficient. Consider `pi.registerVirtualModel` for a separately selected,
policy-authorized dynamic route; preserve actual model attribution, restrict
continuations/retries/direct calls, and test resume if the virtual route is
missing (Pi can restore the last physical model). Never rewrite an existing
selection. Read `ctx.model` on `session_start` and observe `model_select`;
`before_provider_request`, `after_provider_response` (headers before body),
`turn_end`, `agent_settled` and `session_shutdown` are not GPU receipts.

**pi-subagents 0.91.0** (`docs/models.md`, `tool-reference.md`,
`extension-api.md`): a per-run `model` wins over parent-provider role override,
role override, frontmatter, default and inheritance. Use exact `provider/id`.
Inspect effective tools and models, not just installed text. Prefer native
foreground `subagent`, project scope in `options`, explicit fresh context and
`async: false`. Foreground children inherit registered providers, not all
ambient extensions. Background and machine launches need separate tests.
Use `pi-subagents/preflight` for contract projection, consider
`pi-subagents/delegation` for foreground work and versioned RPC for async runs.
Do not conflate subagent slots, inference routes and Pi process placement.

**Route preview (2a):** the optional `fleet_pi.ts` command `/cesar-routes`
loads the public preflight export from the trusted package supplied by
`CESAR_PI_SUBAGENTS`. Load under Pi, not as a standalone Node extension:
Pi supplies package peers. `fleet_pi_report.mjs` projects the in-memory
parent, available/scoped model snapshots, known providers, trust and native
fresh project-role contracts into a local advisory summary. It does not
resolve credentials, dispatch, write policy or change a selection. See
[operator instructions](../skills/cesar-hybrid/references/operator.md#preview-native-pi-routes-without-dispatch).

* Default output is the **effective** selection; compare against approved
  pins. Proposed per-run overrides require exact available IDs; native Pi
  can otherwise resolve some names fuzzily. Never assume the effective
  model equals frontmatter. `subagents.modelScope` needs both `enforce`
  and `strict` plus reviewed allowlists to reject inherited violations.
  Project scope can replace user scope. Do not automatically write either.
* `ok` means the checked snapshot resolved within the conservative tool
  baseline, **not** admission or authorization. Extra tools (including web)
  require review. No proof of active machine placement, backend readiness,
  budget, real tool execution, future provider selection or physical GPU.
  Virtual workers aren't treated as fixed pins. Pi may report default limits.
* Preflight v3 in 0.91.0 can throw for model resolution/scope instead of
  returning a diagnostic code. Report only fixed error labels, not exception
  text or contract paths. The no-session path diagnostic is informational.
  Revalidate on version changes. Test paths use temporary homes, not user
  settings; `CESAR_TEST_PI_SUBAGENTS` opts into running trusted package code.

**Herdr**: installed legacy `herdr` 0.9.5 and `hc`/`herdr-core` 0.1.23;
App binary present, GUI version and live compatibility untested. Installed
pi-subagents `docs/agents.md`, `docs/extension-api.md` and
`src/runs/shared/herdr-machine.js` distinguish legacy pane metadata/inspector
(`HERDR_ENV`, `HERDR_PANE_ID`) and Core terminal placement
(`HC_TERMINAL_ID`, `HC_TERMINAL_SOCKET`). Legacy can win ambiguous lookups.
A remote Pi child needs its own compatible install, checkout, trust, config
and credentials; placement has restrictions on tools, extensions and context.
Feature-detect each backend independently. Prefer local Pi plus a remote
inference route when only GPU compute should move. A pane, SSH session or
busy indicator is never a reservation, artifact channel or settlement signal.

**Production reference** (`../music-ai-1/`, no changes):

* `scripts/gpu_window.py` and `scripts/check_strata_rtx2060.py`: distinguish
  listing, residency, VRAM and ownership. Project-specific Herdr/Sitrails
  exceptions require process evidence and aggregate limits; do not globalize.
* `src/music_ai/ace_step.py` and `tests/test_ace_step.py`: submit, poll by
  engine ID and retrieve the whole batch. Timeout isn't cancellation; don't
  reuse unrestricted result URLs or direct overwrite as Fleet transfers.
* `scripts/run_h3_queue.py` and `scripts/film_gates.py`: keep WanGP/MiniMax H3
  local initially. Preserve selection, audio lock, identity/input provenance,
  queue ownership, dry-run and immediate pre-submit revalidation. A receipt is
  not artistic approval. `scripts/film_overlap.py` and `overlap_resources.py`
  budget optional CPU work independently, including pressure, interruption,
  quarantine and revision checks. Don't copy machine-specific thresholds.

## Supported access levels: inference routes are not GPU owners

An endpoint without SSH is a supported inference resource, not a failed host.
The operator explicitly confirmed that some machines, including the 2060,
may remain inference-only. Keep route availability and host control separate:

| Access level | What is established | What is permitted |
|---|---|---|
| Inference-only endpoint | Approved API route, exact model pin and observed completion behavior | Submit authorized inference through that route; respect its service limits. No SSH requirement. |
| Observed host | Inventory/telemetry through an authorized channel, possibly SSH | Read host state. Observation alone grants no admission, model management or recovery authority. |
| Managed GPU host | Verified device/engine mapping, authenticated host-owner protocol, admission and settlement evidence | Only the operations explicitly granted by host and project policy. The current owner prototype is not deployable. |

Do not infer an access level from provider names. No SSH result may disqualify
an inference-only route or turn it into a controlled GPU. Conversely, successful
inference or SSH login is not a reservation. Endpoint-only routes cannot satisfy
jobs requiring Fleet-controlled exclusivity, verified VRAM or GPU cancellation;
normal pinned inference may still be eligible. A future managed-host protocol
need not use SSH: an authenticated owner agent could provide control instead.
No automatic server installation, SSH repair or promotion between these levels.

`/cesar-routes` does not probe or classify host control. Valid model summaries
explicitly carry `admission: "not_assessed"`; the formatted report states that
SSH is not needed for inference and host control/admission are not assessed.
An endpoint-only model remains selectable without host metadata. Strict model,
project trust and tool restrictions are unchanged. The pinned 3080 implemented
this advisory/test change and pinned 2060 review approved it; the regression
asserts exact allowed metadata keys rather than guessing capabilities by name.

## Operator-declared dedicated endpoint mapping

The operator assigns dedicated endpoints to GPUs. This supplies the intended
endpoint-to-device relationship independently of listener/worker PID ancestry.
`fleet.py bind-endpoint` pins the canonical base URL fingerprint, exact model,
capability and registered node snapshot. No provider files are modified. One
normalized base cannot map to two UUIDs in the same registry. Multiple service
bases on the same GPU share the same capacity. URL aliases and reverse-proxy
routing require operator review, not automatic discovery. See the
[operator commands](../skills/cesar-hybrid/references/operator.md#dedicated-gpu-endpoints).

The approved 3080 check used its existing provider base URL and exact model in
a disposable registry. The binding matched the GPU in SSH inventory. The pinned
plan correctly declined the occupied device without fallback, reservation,
inference dispatch or changes to permanent configuration. The configured
relationship does not prove runtime dispatch, admission or backend settlement.
No 2060 host-control or GPU registration is required for inference.

## Current release gate

The [release checklist](fleet-release-checklist.md) distinguishes live-qualified
operator workflows from the remaining H3 and autonomous GPU-management gates.
The approved 3080 has isolated pinned ACE-Step and WanGP installations; the
[H3 record](fleet-h3-staging-2026-12-29.json) now includes a real bounded
synthetic video with verified artifact return and restored Strata. It is
technical qualification, not project integration or creative acceptance. No production project was modified, committed or pushed.

## Model-management windows

The intended safe drain → media → restore sequence, existing H3-specific gates,
and prerequisites for controlling a real model service are described in
[model-management windows](fleet-model-windows.md). This is experimental;
The newer [native 3080 H3 window](fleet-native-live.json) can explicitly drain,
unload and restore that service under its installed admission gate. The batch
planner and endpoint declarations do not do so. A declared endpoint or a
free-memory sample does not establish an exclusive window.

## Multi-GPU adapter placement

One capability can have multiple operator-declared endpoint/GPU bindings. A
single GPU can also expose several different adapter endpoints without gaining
extra capacity. `fleet.py plan-batch` accepts a bounded JSON manifest of
independent, unstarted job labels, exact capabilities/model pins, memory floors
and permitted endpoint lists. The operator separately approves endpoint aliases
at invocation. See [usage and limitations](../skills/cesar-hybrid/references/operator.md#preview-a-multi-gpu-wave).

The planner intersects permissions and pins before inventory, samples each
eligible host once, rejects any unknown/busy/conflicting GPU view and groups
routes by physical UUID. A deterministic augmenting-path match can move an
earlier flexible job to another allowed card to leave the sole compatible card
for a constrained job. It maximizes the proposed wave up to the configured
parallel limit, preferring earlier jobs. This is not model substitution,
performance prediction, a reservation or live dispatch. H3 and real ACE-Step
remain unconnected. A project label in this preview is not a policy grant.

Isolated tests exhaustively compared all 512 three-job/three-GPU eligibility
graphs with brute-force optimum. A separate synthetic owner test simultaneously
admitted two mock ACE-Step tasks on different UUIDs and verified that settling
one left the other's fence untouched; a waiting task used the released card. The pinned
3080 implemented the matcher; the 2060 reviewed the placement boundary without
finding a blocker.
The approved 3080 read-only preview placed zero of two jobs while its resident
compute process occupied the one known card. Temporary records were removed;
no engine requests or Fleet reservations were made.

## Real H3 technical qualification · 2026-12-29

An isolated pinned WanGP runtime on the approved 3080 generated a real synthetic
107-frame, 256×256 clip with audio using the Ref2VA INT8 ConvRot model, 32B INT8
text encoder, official FP16 video VAE and one denoising step. The exact payload
passed vendor dry-run first. The worker reported 1/1 completed, exited, and the
MP4 passed bounded full decoding remotely and locally after SSH return. The
same Strata model was restored. The synthetic result is **not** creative-quality
qualification, and no production inputs, selections or custom VAE profiles were
changed. See [sanitized evidence](fleet-h3-staging-2026-12-29.json).

The qualification supervisor rejects an unauthorized or non-isolated invocation,
disables vendor automatic restarts, checks GPU occupancy and host RAM, and
refuses inference restore if render completion is unknown. Seven isolated mock-I/O
tests cover restore ordering and prevent a passing dry run from masking a failed
render. The fixture is not an enforceable host-wide authority.

The separate [direct H3 CLI](../skills/cesar-hybrid/references/operator.md#run-a-restricted-direct-local-h3-job)
now supports offline preview, explicit one-shot execution on a prepared host
and no-launch resume. A second 3080 trial exercised the adapter itself: it
verified a 655,340-byte MP4, resumed from the receipt without relaunch, and
returned matching bytes over SSH. A manual supervisor restored Strata. The
current stricter summary parser and decoder also passed on the saved log and
artifact. A [fresh two-step job](fleet-window-v2-qualification.json) qualified
job-bound intent v2, the launch guards, resume and full return verification.
The original model was observed loaded and idle again but its worker PID
changed, initially blocking the test window at `restore_intent`. After the
replacement worker was attributed to the persistent listener, operator-approved
reconciliation closed that window without another load or render. The failed
supervisor result remains separate from the manual resolution.
See [window recovery limits](fleet-model-windows.md#manual-test-window-log-and-recovery-boundary).
A [new listener-bound trial](fleet-listener-qualification.json) passed with a
rotated worker PID and no intervention. [Project handoff and parallel ACE
submission](fleet-project-and-admission.md) now have isolated integration tests
and scoped independent reviews. A [live 5070 Ti + 3080 wave](fleet-parallel-live.json)
subsequently passed with two verified 30-second WAVs and both models restored.
All three [pinned inference routes](fleet-three-route-live.json) also passed
concurrent raw JSON, SSE and Pi SDK requests without retries or model changes.
Astra's independent release review retained the production block; see the
[remaining test and approval plan](fleet-production-test-plan.md).

## Bounded SSH media smoke · 2026-12-29

The approved `rtx-3080` host has Python 3.10, ffmpeg, ffprobe, git, gcc and
pkg-config; uv/cmake were absent but not needed, so nothing was installed.
Its GPU was occupied in the one inventory sample. That does not prevent a
tiny CPU-only check, but it still blocks ordinary exclusive GPU admission.

Using existing tools, a bounded SSH command generated **0.1 seconds of synthetic
mono PCM silence at 16 kHz**, with one-thread CPU ffmpeg processing in a private
temporary directory. ffprobe and stdlib `wave` independently checked codec,
channels, sample rate and frame count; decoded samples were silent. The 3,278
byte temporary artifact was then removed. No GPU was used, assets uploaded,
provider settings changed or services restarted. Sanitized evidence:
[`fleet-media-2026-12-29.json`](fleet-media-2026-12-29.json).

This proves one small remote tool-execution/output-verification path, not a
Fleet media adapter, artifact-transfer protocol, capacity benchmark or managed
host authority. Next media work must still restrict capability, input/output
paths, budgets and transfers. Do not infer permission for arbitrary remote shell
from this specific test or install unused dependencies merely because absent.

## Restricted synthetic media/artifact prototype

`fleet_media.py` defines a separate **CPU-only synthetic-silence** request, not
a GPU-owner adapter. Job/project identity and 100–1,000 ms duration are bound
in immutable canonical request bytes. The worker accepts no input paths, URLs,
user command fragments, model selection or arbitrary ffmpeg options. It uses
existing ffmpeg with fixed, one-thread CPU arguments and a five-second tool
timeout; raw PCM is held in an automatically closed private temporary file.
No dependency installation or persistent remote worker service is required.

A result packet is at most 64 KiB and contains one embedded WAV, its size/hash
and the request digest. Verification checks strict fields/encoding and the
**exact canonical WAV expected for that synthetic request**, not just a hash
supplied alongside untrusted bytes. This deliberately supports neither
arbitrary audio nor production model-generated assets yet.

`fleet_media_transport.py` runs that fixed worker locally or streams its trusted
source to an explicitly allowed SSH alias using existing host-key checks and
noninteractive authentication. It bounds request/response bytes and deadlines,
requires EOF plus successful worker exit, suppresses raw remote diagnostics and
never retries. A lost connection is uncertain; terminating the local SSH
process is not proof that the remote process stopped. SSH control remains
separate from inference routing and does not qualify GPU authority.

`fleet_artifact.py` verifies the complete result before staging in an existing
private directory. It writes/fsyncs a private exclusive temporary file, then
publishes with a no-replacement hard link and directory fsync. A conflicting
file or symlink is never overwritten. A failure after publication can leave a
complete artifact while returning an error: do not blindly retry execution or
delete the destination. The receipt binds request, job/project, basename,
size and hash; it is **not** a durable engine receipt or project acceptance.

Local and approved `rtx-3080` SSH round trips passed, including after hardening
with Python assertions disabled. Each returned a **3,244-byte** synthetic file
(44-byte canonical WAV header plus 3,200 bytes of PCM, unlike the original
ffmpeg-generated 3,278-byte smoke file). The fixture verified the request,
contents, private mode, refusal to overwrite and controller cleanup. See
[`fleet-media-2026-12-29.json`](fleet-media-2026-12-29.json). No model, GPU
reservation, production asset or tool installation was involved.

The 31 media/artifact tests cover framing and identity, malformed and oversized
PCM, producer failures, local transport deadlines, concurrent publication,
staging failures, lost publication replies and directory replacement. Set
`CESAR_TEST_MEDIA=1` to include real local CPU ffmpeg cases. The explicit SSH
fixture is never run by test discovery.

This is a one-shot bounded transfer, not resumable large-media transport,
durable remote deduplication, CPU resource admission or a filesystem sandbox.
The existing directory guard's hostile-same-UID/ancestor-path caveats still
apply. Real media inputs, retention, workflow recovery and production approval
remain separate gates.

### Operator workflow: preview, apply and offline resume

`fleet.py media silence` now exposes the CPU path directly from the checkout.
See the [operator example](../skills/cesar-hybrid/references/operator.md#restricted-synthetic-audio-and-artifact-return).
`fleet_workflow.py` uses the same private no-overwrite publication primitive for
intent, the verified return packet and the final WAV. It holds the directory
open throughout. The default is read-only; only a fresh `--apply` can start a
worker. `--resume` checks the original request, output basename and SSH target,
re-verifies the stored packet and restores or checks the WAV without dispatch.
A missing return after intent stays uncertain. Conflicts, malformed records or
unsafe files fail closed. Files left with extra hard links during interrupted
publication need operator inspection; this is not power-loss qualification.

Nine workflow tests include four simultaneous applies, controller exits during
dispatch, after saving the result and after publication, and real local CPU
execution. An approved CLI trial applied once over SSH on `rtx-3080`. After
removing only the disposable WAV, a fresh CLI process with an empty `PATH`
restored identical bytes and the same receipt from the saved return. This is
local recovery within one retained output directory, not global deduplication,
remote job reconciliation or authenticated proof of artifact origin.

### Read-only media checks and the path to an engine adapter

`fleet.py media inspect-wav --input FILE` checks an operator-selected local WAV,
including files from tools outside Fleet. This command has no dispatch, remote
input, approval or write mode. It streams a single bounded WAV, checks file
identity, includes metadata in the file digest without displaying it, and
reports per-channel sample peak/RMS, digital silence and full-scale counts.
Optional signal, full-scale and receipt-hash checks can reject an output.
See [supported formats and limitations](../skills/cesar-hybrid/references/operator.md#local-wav-checks).
Local qualification used the CPU workflow's 100 ms WAV and FFmpeg-generated
stereo 48 kHz silence in PCM16/24/32 and float32. No project assets were used.

An engine adapter is distinct from the resource owner. The adapter translates
one approved capability into the engine's native API. The **mock** ACE-Step
adapter now simulates `/release_task`, a persistent `task_id` and single-task
`/query_result` polls. The synthetic API uses the independent durable mock
store; it does not call a live server. It validates exact model and batch size,
accepts pending/failed or a complete ordered set of 1–4 unique synthetic WAV
references, and checks the result against the engine observation. These are
labels only: no network, audio generation or downloads. A real adapter must
still validate the origin, bytes, provenance and complete batch. Poll timeout does not authorize another submit.
If the submit reply disappears before the ID is recorded, keep work uncertain
unless the engine can reconcile it independently. For WAV results, run the
local checks after transfer. A file result is neither a GPU release signal nor
creative approval. Opt-in [`media ace-generate`](../skills/cesar-hybrid/references/operator.md#submit-an-approved-direct-ace-step-request-once)
now supports a restricted real direct-endpoint submission profile. It stores a
private immutable intent before its single POST, saves the task receipt and
never replays an uncertain submission. It does **not** provide managed GPU
admission or automatic model switching. `--resume` only queries/retrieves the
saved task. The separate `ace-status` and `ace-fetch` tools handle already-known
tasks. Retrieval verifies WAV structure and records local SHA-256 digests;
publication is no-replace per file, not atomic across a batch.

A user-authorized isolated 3080 test unloaded the existing Strata model,
generated one real synthetic 10-second ACE-Step WAV, retrieved it, observed
matching completion in the real ACE job store, reaped the test-owned server
and reloaded the same Strata model. The first WAV returned over SSH and its digest
matched locally. The final guarded version also passed a new live job after
checking the vendor's `/v1/model_inventory` route; `--resume` retrieved that
saved task without submitting again. This was a manual window, not automatic host-wide exclusion;
the qualification status route is not a shipped production settlement
contract. See [sanitized evidence](fleet-ace-live-2026-12-29.json).

## Design decisions for the next implementation

1. Separate **machine truth** (stable host ID, GPU UUIDs, engine versions,
   health, verified capabilities and endpoint-to-device bindings), **fleet
   policy** (trust, allowed principals, routes, capacity, priorities) and
   **project policy** (permitted logical routes, inputs, destinations, quality,
   and approval gates). Keep secrets and physical configuration out of projects.
   `.cesar/engines.json` is a useful advisory catalog, not authority. Evaluate
   the intersection at submission and again at dispatch. Unknown is not yes.
2. Use one admission authority **per managed host**, deciding independently
   per GPU UUID. For example, two projects may see the same free GPU at once;
   only one can receive an exclusive grant. Different GPUs can run concurrently.
   An existing engine scheduler can serve this role if it covers every relevant
   client and supplies the required evidence. Otherwise direct clients must be
   restricted or treated as unmanaged occupancy. Do not stack two independent
   queues. Inference-only endpoints and local CPU checks need no such service.
   Controllers recommend; the host atomically admits or refuses. Default exclusive;
   allow sharing only with measured compatible profiles and hard limits.
   Do not make Pi, Herdr, a shared filesystem or project code dependencies.
3. Persist principal/project, job ID, immutable request digest, attempt,
   admission generation, device, engine request ID and transition receipts.
   Same ID and digest returns existing status; conflicting reuse fails.
   `queued → admitted → running → settled` is distinct from `artifact verified`
   and `project accepted`. Persist intent **before** side effects. Crashes
   between submission and acknowledgement require reconciliation, not replay.
   Unclear ownership stays fenced across restart or partition. Never re-place
   a possibly running job elsewhere. Cancellation is a request until confirmed.
   No promise of exactly-once execution from an arbitrary external API.
4. Filter before ranking: policy, privacy, quality, pin, engine readiness,
   host health, freshness, ownership, resources and data locality. Start with
   deterministic preference. Once measured, compare queue wait + staging +
   model load/eviction + runtime + verified return; include uncertainty and
   cold vs warm state. Optimize accepted work and production makespan, not
   utilization alone. Do not use a polling retry storm as a queue.

## Offline scheduling experiment (milestone 3a)

`fleet_sim.py` implements a local SQLite journal **only for simulation**. It
never probes a device, executes a job, starts a listener, edits user state or
interacts with Phase 1 reservations. Use a disposable local path and synthetic
identifiers. `tests/test_fleet_sim.py` contains executable lifecycle examples.

* Explicitly initialize `Journal(path, host, create=True)` once. Reopen without
  `create`. Missing files, host/version mismatch and replacement of an open
  journal fail closed. Job ID is unique within this host journal, with a single
  attempt and immutable submission fields, including a caller-supplied digest.
  Re-submission returns current status, never permission to start again.
* A simulated `Offer` supplies the intersection of permitted and verified
  `(principal, project, capability)` routes, canonical GPU UUID, occupancy and
  free memory. Submission can queue on busy cards. `claim` checks for a fresh
  (≤5 seconds, host monotonic clock) idle sample, route and memory fit. Only
  a **new claim** authorizes a simulated start. `BEGIN IMMEDIATE`, an exclusive
  active-owner index per UUID and an event recorded in the same transaction
  prevent simultaneous grants. No locks are held over execution.
* Priority 0–3 ages one level per intervening grant on that card, capped at 3.
  Ties favor the longest wait since arrival or last tenant grant, then FIFO.
  This is grant fairness, not equal GPU time, a wall-time SLA or protection
  against untrusted clients choosing their own priorities or identities.
* `acknowledge` binds the engine ID. `cancel` is terminal only while queued;
  in flight it records intent. Controller loss leaves admission intact. `lost`
  marks uncertainty without releasing. `settle` checks generation and engine
  identity. Manual `reconcile` requires uncertainty, matching generation,
  explicit independent idle confirmation and a receipt; it records failure,
  never success. No time-based reclaim. Simulation inputs and receipts are
  trusted assertions, not authenticated evidence. No claim of exactly-once
  execution, power-loss testing, network coordination or real engine safety.

Before connecting a live client, design a single host authority with enforced
principal identity, policy, trustworthy telemetry, engine-specific settlement,
restart identity and a migration path that cannot bypass an older active fence.
Do **not** let independent scheduler databases compete for the same GPU.

## Prioritized milestones and acceptance gates

| Order | Scope | Exit evidence |
|---|---|---|
| 1a · done in working tree | Harden admission, pinned JSON/SSE settlement and Pi prompt; isolated failure and delegation tests | See measurements below. No live readiness claim. |
| 1b · isolated tests passed | Connection and time limits, client abort and chunked failures, crash points, explicit rejection contract | Keep real engine contracts unverified until live trials. |
| 2a · isolated tests passed | Opt-in native route preview; verify foreground overrides, tool boundaries, trust and scope rejection. | Installed Pi and pi-subagents, synthetic inference only. No enforcement by the preview itself. |
| 2b · isolated tests passed | Native launch, resume, Pi client cancellation, explicit background stop and direct pi-ai SDK requests. | Mock requests preserved pins and refused model-changing resume. Stop, process exit and inference settlement are distinct. No virtual placement. Native lifecycle remains mock-qualified; live route smoke results below. |
| 3a · isolated tests passed | Local journal and exclusive simulator, developed independently of Pi | Tested competing claims, duplicate submissions, aging, cancellation and crash recovery. |
| 3b · synthetic prototype in progress | Local peer-credential protocol, journal binding, mock engine evidence and interrupted-file tests; service startup disabled. Real execution adapters remain separate. | Qualify trusted receipts, physical-host singleton, fence migration, bounded waits and crash recovery before deployment. Test authorized sharing separately. |
| 4 · distributed workers | Authenticated host discovery, versioned submit/status/cancel/receipt protocol, restricted capability adapters, no arbitrary remote shell. | Simulate lost replies, partitions, duplicate IDs, stale generations and controller/worker crashes. Reconnect by job ID, no speculative reruns. Review identity and permissions before exposing a listener. |
| 5 · media and artifacts | Mock ACE-Step direct API first; later restricted H3 and image/video/transcription/TTS adapters. Only approved input manifests and origins. Stage resumable chunks privately; verify size and hashes, publish atomically without overwrite, bind provenance and receipt to job and production owner. | Corruption, path escape, redirect, collision, partial batch and restart tests. No implicit transfer, shared storage or approval; preserve CPU overlap and review gates. |
| 6 · node onboarding | Discover hardware and disk, preview dependencies for inference-only, media-only, selected or all compatible capabilities. Require approval; isolate versioned environments. | Idempotent preview, failed install/rollback, readiness tests; register only verified capabilities. No idle-node installation by discovery. |
| 7 · project onboarding | Preview policy and logical route bindings against existing fleet, preserve conflicts and non-Fleet projects. | A new project needs no physical endpoint copies or credential edits. Adding hardware does not rewrite agents. |
| 8 · adaptive placement | Replay synthetic traces, then authorized measurements; compare against deterministic baseline under fairness and quality constraints. Monetary cost ranking is out of scope. | Report queue delay, TTFT, cold/warm load, transfer, wall time, memory peaks, errors, retries and accepted output. No unauthorized substitutions or automatic paid fallback. |
| 9 · Herdr and visibility | Emit redacted structured outcomes from milestone 3 onward. Optional read-only App/Core and legacy views, status, receipts and operator recovery links. | No Herdr dependency; unsupported versions degrade cleanly, no sensitive payloads, lost sessions never release hardware. |

## Evidence and resume checklist

* Read-only snapshot: `rtx-3080` loaded and installed NVIDIA **580.196.11**,
  `nvidia-smi` operational, 272 MiB free of 16,384 at 0% utilization. Local
  3,306 MiB free of 16,303 at 100%. These illustrate why idle percentage is
  insufficient. Hardened `fleet.probe` also validated one GPU inventory per
  host. No readiness probe of the 2060 or inference engines.
* Python 3.13.5: original 42 tests passed in 2.005 s with `CESAR_TEST_PI=1`.
  Reproduced Pi reporting success after a finish chunk without `[DONE]`.
  Now withhold terminal events until complete framing; stream failure reports
  a sanitized error and leaves a fence. Stale/absent resident PID and malformed
  SSH reports fail closed. A busy Pi request hit the gateway once, backend zero.
* Independent review caught the stream issue and stale resident admission;
  follow-up found no blocker in the scoped fixes. Also rejected duplicate JSON
  keys and non-finite numbers and isolated the contention subprocess PATH.
* Expanded suite **48 passed in 5.069 s** with the explicit extension below
  (47 passed, one opt-in skipped in 2.820 s without its path).
  Real Pi and pi-subagents, synthetic replies: Director → Production → Director
  → Assurance → Director through three pinned gateways on one simulated UUID.
  Confirmed fresh review context and no shell/write/edit on Assurance. This
  tests transport and tool declarations, not model judgment or isolation from
  malicious code. No live throughput measurements. The full suite includes
  a read-only `nvidia-smi` parse check when available.

```sh
CESAR_TEST_PI=1 python3 -B -m unittest discover -s tests -b
# Optional: only with this trusted installed package or its reviewed equivalent.
CESAR_TEST_PI=1 CESAR_TEST_PI_SUBAGENTS="$HOME/.pi/agent/npm/node_modules/pi-subagents/index.js" \
  python3 -B -m unittest discover -s tests -b
```

The first command skips the explicit extension test. To run Fleet tests only,
add `-p 'test_fleet*.py'`.

### 2026-12-29 · transport and simulator follow-up

* Revalidated 48 tests before changes. Expanded suite: **68 passed in 6.463 s**
  with the trusted extension; **67 passed, one opt-in skipped** without it.
  Repeated isolated Fleet checks three times. Tests include a dying gateway
  after submission, malformed physical headers, missing/invalid HTTP chunk
  boundaries, deadline after `[DONE]`, client abort and intermediate write
  failure. Overload is tested at accept, not by racing a POST upload against
  an intentionally closed socket.
* Six processes raced duplicate submissions across two synthetic GPUs;
  four raced competing projects. One admission per UUID; losers stayed queued.
  Process exits before commit, after admission and after engine acknowledgement
  demonstrated rollback or persistent fencing as appropriate.
* `python3 -B tests/benchmark_fleet.py`: 256 synthetic jobs, one simulated GPU,
  eight projects, four priority levels. Each received 16 of the first 128
  grants; one run measured 0.342 ms median claim and 0.218 s journal time.
  This measures SQLite and Python on temporary storage, not inference speed.

### 2026-12-29 · native route preview (2a)

* Baseline 68 tests revalidated. With the explicitly supplied installed
  pi-subagents entry point: **74 passed in 21.545 s**. With `CESAR_TEST_PI=1`
  alone: 67 passed and **seven** extension cases skipped. Node 24.22.3:
  `node --test tests/test_fleet_pi.mjs` passed five additional standalone
  report tests. Pi loads TypeScript; `node --check` alone is a JavaScript
  parser here, not a TypeScript check. No standalone TypeScript typecheck.
* Isolated print-mode route previews made zero gateway GET/POST requests,
  preserved project files and temporary provider configuration, reported
  advertised limits, flagged an Assurance shell override and rejected
  untrusted project discovery and inexact proposed pins. Pi redirects
  extension console output to stderr in this print-mode version. TUI text
  formatting was tested separately, not in a live interactive session.
* Verified parent-provider role override precedence and an exact per-run
  pin against a native foreground launch. Strict model scope denied both a
  configured worker route and a proposed explicit override. Each denied
  run made exactly two synthetic director requests (tool call and follow-up),
  no worker request or fallback. Independent review requested checking for
  attempts rejected at the gateway too; preview tests now assert both layers.

## Phase 2b isolated results

The new mismatched terminal model regression passed: the Pi CLI fails with a
sanitized error, one gateway POST, one pinned-model upstream call, and the
fence retained. The supervisor verified 75 tests with opt-in Pi and
pi-subagents; no retries occurred in this case. Session-only direction: Astra
directs and checks quality, pinned remote 3080 subagents implement, and 2060
advises review, with no automatic fallback and no permanent settings changes.
Direct Strata routes and Fleet admission remain distinct mechanisms.

### Native background and resume experiment

`tests/test_fleet_background.py` launches `tests/fixtures/pi_background.py`
only in a disposable Linux Bubblewrap PID/network namespace. Pi, detached
runners, both simulated GPUs and all loopback components are inside. Host
provider settings and sessions are not mounted. This is opt-in: supply both
previous test variables plus `CESAR_TEST_PI_MODULES` pointing at the trusted
Pi release `node_modules` containing `.bin/pi`. See the [operator guide](../skills/cesar-hybrid/references/operator.md#isolated-background-and-resume-test).
No unsandboxed fallback. For this development install:

```sh
CESAR_TEST_PI=1 CESAR_TEST_PI_SUBAGENTS="$HOME/.pi/agent/npm/node_modules/pi-subagents/index.js" \
  CESAR_TEST_PI_MODULES="$HOME/.pi/agent/install/releases/1.10.0/node_modules" \
  python3 -B -m unittest discover -s tests -p test_fleet_background.py -b
```

Three consecutive isolated trials passed. The director overrides Assurance's
configured model on the first native async launch. A subsequent attempt to
replace that pin on resume is refused. The valid resume retains prior context,
read-only tools and the first dispatch identity; exactly two worker calls
reach the mock backend. Check actual assistant message provider/model pairs,
not just requested pins. Both runs must have `status.json` state `complete`
and matching `process-terminal.json` state `observed`. Neither proves GPU
settlement: check tickets separately. These are pi-subagents 0.91.0 artifact
contracts, not a durable Fleet job journal. Revalidate when upgrading.
The harness also compares gateway POST count to backend calls, checks for
extra processes across the entire private PID namespace after Pi exits and
requires connection refusal on all four loopback ports after teardown.

### Streaming client cancellation

`test_pi_cancellation_keeps_fence_until_backend_settles` terminates only the
disposable Pi client after a gateway delta write, while the synthetic backend
withholds `[DONE]`. After client exit the same ticket must remain, a second
request must receive 409 and only one inference may have started. After a
valid upstream completion the ticket clears and the next request gets 200.
This distinguishes client exit from backend settlement; it does not prove
that a remote engine accepts cancellation. Truncation remains fenced.

### Native stop and direct SDK

`subagent_stop` acknowledges the request before the runner exits. In an
initial experiment even `status.json` state `stopped` plus `subagent_wait`
could leave `process-terminal.json` pending if the director exited immediately.
The test now keeps the director alive for up to five seconds for independent
runner-close evidence, then checks for surviving processes. Missing evidence
is a failure, not a timeout-based assumption of success. Three consecutive
stop trials passed. While the worker stream was open **and** after it ended
without a terminal receipt, another request got HTTP 409, the same ticket
remained and no second worker inference reached the mock backend.

`tests/fixtures/pi_direct.mjs` calls `pi-ai/compat` `completeSimple` with an
explicit synthetic model and retries disabled, without the CLI, agent loop or
plugin mount. Four calls produced exactly four gateway POSTs: busy, success,
truncated stream, busy. Only the middle two reached inference. A valid reply
retained the provider/model and freed the GPU; truncation returned an explicit
uncertainty error and left the ticket intact. This tests the pinned gateway,
not interception of callers that choose another endpoint.

Verification with all three opt-in variables above: 79 Python tests passed
(`python3 -B -m unittest discover -s tests -b`), five Node report tests
passed, Fleet Ruff checks and `git diff --check` clean. No live GPU trial.

## Live route smoke tests · 2026-12-29

The user authorized live testing on the 3080 and 2060. Four tiny real requests
completed against the existing resident Strata routes: one raw SSE and one
installed Pi SDK call per provider. Each had a 32-output-token ceiling, a
45-second deadline, explicit model pins and synthetic prompts only. SDK retries
were disabled. No model loads/unloads, service restarts, provider-setting edits,
remote installs or local production-GPU inference were performed.

| Route | Raw first content | Raw total | SDK total | Completion evidence |
|---|---:|---:|---:|---|
| RTX 3080 | 0.336 s | 0.363 s | 0.191 s | Pinned model, `stop`, `[DONE]`, expected short answer, post-idle |
| RTX 2060 | 1.035 s | 1.075 s | 1.117 s | Pinned model, `stop`, `[DONE]`, expected short answer, post-idle |

The raw tests reused Fleet's strict HTTP/SSE/completion parsers, but **no Fleet
gateway or owner was deployed**. SDK tests used `pi-ai/compat` `completeSimple`
in disposable HOME/cwd with no Pi sessions, tools or plugins. Fresh metrics
showed idle/zero queue immediately before and after each request. These are
single route-compatibility observations, not speed benchmarks, atomic
reservations or real cancellation/recovery qualification.

Read-only SSH and Fleet inventory observed the 3080: RTX 3080 Laptop GPU,
16 GiB, driver 580.196.11, about 212 MiB free with the resident model loaded,
one compute process and no Fleet ticket. Ordinary exclusive admission correctly
would refuse this occupied card. Follow-up process inspection found a stable
`strata` GPU resident, but the HTTP listener is a different process and the
resident argv did not carry the exact pinned model alias. Follow-up inspection
established that the listener is an ancestor of this stable native GPU process,
and endpoint metrics report the pinned model. This is consistent with a native
worker architecture, not a fault. Ancestry/model agreement alone does not
establish the per-request device/admission binding. A live
gateway trial needs verified resident PID/start/model binding, not a bypass
of occupancy checks. The 2060 model route
worked, but SSH remained unavailable; host-side GPU/fence identity is unverified.
No credentials or private endpoints were written to the evidence record:
[`fleet-live-2026-12-29.json`](fleet-live-2026-12-29.json).

A subsequent read-only check confirmed that `/v1/models` still listed the pin
and `/metrics` exposed engine, model, GPU name, request, slot and queue fields.
Neither observation established a per-request GPU UUID binding, exclusive
admission or terminal receipt. The GPU still had one compute process and 212
MiB free. This is a limit of the evidence inspected, not proof that an engine
integration cannot provide a stronger contract elsewhere.

Next live gate: verify the resident-engine binding and bounded gateway behavior
on one reachable host. Do not enable the experimental owner, launch contention
or cancellation tests, or infer physical-host authority from this smoke test.
The 2060 remains a valid inference-only endpoint without SSH. No host-control
trial is required to keep using that route. If Fleet-managed reservations are
ever requested there, an authorized owner/control protocol must first exist;
SSH specifically is not a prerequisite for such a protocol. Current live
qualification is inference-route-only on both machines.

## Phase 3b: synthetic owner protocol (not deployable)

`fleet_owner.py` and `tests/test_fleet_owner.py` exercise a Unix socket
protocol using temporary HOME/state and injected synthetic telemetry. The
`serve` CLI deliberately refuses startup. No gateway, Pi provider, foreground
command or real engine has been connected to it. Explicit journal creation is
required; reopening missing or replaced state fails rather than recreating
an apparently idle host. This prototype has its own experimental schema v8
(execution ID, recovery audits, pinned engine-store identity, bound request,
fence root, engine-owned admission and endpoint identity), not a migration from the scheduling simulator or
previous prototype journals. Old versions fail closed; use disposable state.

* Linux `SO_PEERCRED` supplies uid, not a client-provided uid. Policy selects
  logical principals, project/capability/GPU grants and trusted operators.
  A submitter cannot settle its own job unless explicitly an operator.
  Logical names sharing a uid are not a security boundary from each other.
* A state-directory lock rejects competing services before touching the
  socket. Directory and journal are bound in both directions. Socket mode is
  0600; stale sockets are never implicitly unlinked. The default fixture is
  per-user, while explicit-root qualification is described below. Neither
  mode grants physical control over independent schedulers or other users.
* Mutating protocol operations serialize. Six concurrent starts of one job
  produce exactly one `dispatch: true`; duplicate starts return its recorded
  state with `dispatch: false`. Status, submission retry and lost replies
  must not be treated as new dispatch permission. No execution occurs here.
* Legacy tickets block admission and may be recorded as uncertain jobs.
  Invalid settlement state or generation does not remove a ticket. Terminal
  state commits before unlink: interrupted cleanup leaves a conservative
  stranded fence, not an apparently free GPU. In-flight cancellation is intent.
* Spawned owners are killed via `os._exit` after admission and after terminal
  commit but before unlink. Restart retains the ticket in both cases. The
  former becomes uncertain; the latter remains terminal but fenced. Legacy
  `fleet.reserve` cannot bypass either ticket. These are process-crash tests,
  not power-loss durability tests. Stranded terminal fences are not auto-cleared.
* The socket has bounded framing, connection slots, read timeouts and waits.
  Operator reconciliation also checks synthetic occupancy; an idle boolean
  alone cannot override an observed process. In the admission-only fixture,
  operator receipt identifiers remain trusted assertions, not engine evidence.
  Attaching the mock adapter disables caller-driven settlement entirely.

24 owner tests pass, including race, ownership, policy, legacy adoption,
missing/replaced journal, bounded wait, malformed request and crash cases.
Run `python3 -B -m unittest discover -s tests -p test_fleet_owner.py -b`.
The initial scoped 2060 review found no blockers in these prototype checks.
Explicit, evidence-bound recovery is described below; unknown work remains fenced.

### One admission decision across cooperating controllers

A synthetic owner can now take a trusted, pre-existing absolute `authority_root`,
a fixed `owner.sqlite` there and an explicit opaque 32-hex host identity. The
host ID and root are checked against the journal, not chosen by an incoming
request. Changing a controller's HOME does not select another set of fences.
The explicit fixture also binds a **non-listening** Linux abstract Unix socket
name for the configured host ID. It prevents another concurrent service for
that ID in the same network namespace, even at a different root. It is not
a durable lock, authenticated machine identity or cross-namespace enforcement.
Restart must use the original state, never a fresh root to bypass uncertainty.

The owner takes an exclusive directory lock before adopting any tickets. The
updated legacy reservation and reconciliation paths hold a shared directory lock
and refuse owner-marked state even after shutdown. This closes a path where
`fleet.py reconcile` could previously clear an owner ticket based on the right
ticket string and an empty GPU sample. Reopening without an adapter also cannot
turn an engine-owned admission into operator-asserted settlement. An owner
without the service lock cannot run startup adoption.

Ten authority tests and three project-contention tests cover a second controller
process with a different HOME, competing roots and sockets, restart, lock-file
replacement, stale telemetry, migration races, adapter downgrade and two
projects competing for one device. Stop acknowledgement does not release
capacity; the waiting project can start only after terminal evidence is
collected. Separate UUIDs can each hold work concurrently. These results use
synthetic GPUs and same-UID cooperating clients. A trusted machine identity,
consistent configuration across reboots, mandatory routing of competing
clients and a real engine contract remain required for live deployment.

### Dedicated services sharing an owner

`EndpointAdapters` routes by the authorized GPU UUID and capability, not a
client-supplied URL. Ambiguous registrations for the same pair are rejected.
The trusted adapter's endpoint identity is persisted at submission and checked
before admission, launch and evidence collection. A changed target cannot settle
old work. Tests run synthetic chat and ACE-Step against separate mock stores
on the same UUID: an unsupported cancellation leaves chat blocked until the
original media task settles. Different model pins, changed batches, missing or
mismatched results, timeouts and false completion claims do not grant capacity.

### Host-owned mock adapter evidence

`fleet_engine.py` is a host-injected, thread-safe **in-memory simulation**,
not an external engine or authentication protocol. Its immutable binding
includes journal ID, job ID, admission generation, GPU UUID, request digest
and ticket. Actual engine execution IDs are separate from fence tickets and
are recorded in job/event rows. Only the mock engine can issue terminal
observations from its stored execution records.

With an adapter attached, use `execute` then `collect`. Caller `start`,
`acknowledge`, `settle` and `reconcile` operations are refused, even for
operators. `execute` records admission intent before calling the adapter;
`launched` describes what the host did, not permission for the caller to
execute something. Six concurrent requests call the adapter exactly once.
A lost launch reply leaves uncertainty; retries never relaunch. `collect`
looks up the full immutable binding; supplied receipt/outcome fields cannot
cause settlement. Missing evidence, active evidence and mismatched binding
or execution ID all retain the ticket. Valid terminal evidence may settle
an uncertain job, without guessing from an empty GPU sample.

Owner restart with surviving mock-engine records can collect a completion.
Restart with lost engine memory stays unknown and fenced. This models engine
independence in the original in-memory adapter. The separate durable mock-store
experiment below extends storage/restart testing, not real engine verification.
No real model request body, remote identity or engine cancellation contract is
verified.
Ten owner/adapter integration tests plus seven engine unit tests pass.

### Independent durable mock-engine store

The storage-only mock adapter uses a separate SQLite database for engine-owned
execution/evidence records, not the owner journal. The owner pins its persistent
store UUID at admission and records that identity in events. This matters when a
launch reply is lost: the owner may not yet know an execution ID, so matching
only job/generation fields would not distinguish a replacement engine store.
A different store must not resolve old uncertain work. Missing or unreadable
engine evidence yields an unavailable result and retains the reservation; the
owner never implicitly creates an empty engine store during recovery.

`fleet_engine_store.py` explicitly creates a private SQLite store once and
reopens it without implicit recreation. Exact duplicate launches return their
stored execution ID, including after completion; conflicting reuse of a
journal/job/generation fails. Launch and terminal observation commits precede
replies. Store file identity, permissions and persisted UUID are checked for
each transaction. The engine database is separate from the owner database;
there is no authenticated network service or shared production authority here.

Eight store tests and six owner/store integration tests pass. Integration
children commit simulated engine state then `os._exit(7)`; a fresh process and
restarted owner collect the same completion. A second crash point exits before
the launch transaction commits: no execution evidence appears, uncertainty
remains and no re-dispatch is granted. Other cases cover missing store,
replacement-store rejection before lookup, active evidence after process death,
and terminal-ticket cleanup after reopen. These are process-crash experiments,
not power-loss tests.

```sh
python3 -B -m unittest discover -s tests -p test_fleet_engine_store.py -b
python3 -B -m unittest discover -s tests -p test_fleet_owner_durable.py -b
```

This is still synthetic evidence, not a durable real-engine receipt protocol.
Only simulated execution records are persisted. No GPU commands, inference
endpoints or arbitrary command launches are attached to this adapter. Pinned
3080 implementation and focused 2060 review completed; review found no blockers.

### Immutable, verified mock requests

`fleet_request.py` snapshots a strictly bounded synthetic chat request as
canonical UTF-8 JSON and computes its standard SHA-256 digest. The exact model,
message ordering/content, token limit, temperature and streaming flag are
bound together. Unknown fields, duplicate JSON keys, nonfinite numbers,
noncanonical encodings, model substitution and digest mismatch are rejected.
Limits are 16 KiB encoded body, 32 messages and 128 output tokens. This schema
is intentionally narrower than real provider APIs: no URLs, headers, tools or
arbitrary dispatch options are accepted.

The opt-in `BoundMockAdapter` accepts only mock engines and requires the
`inference` capability plus a host-configured model pin. The owner checks policy
before processing request content, persists canonical bytes/model with the
immutable job identity, then re-verifies before admission and again before
launch. The adapter independently verifies those exact bytes before recording
simulated execution. `execute` cannot replace the submitted request. Switching
to an unbound adapter or changing the model pin cannot dispatch bound work;
digest-only legacy jobs cannot silently upgrade into request-bound execution.

Canonical bytes survive owner/store reopen and are omitted from all protocol
status/list/acknowledgement responses. This is **private-file storage, not
encrypted storage**; request retention/deletion is not implemented. Tests use
synthetic prompts only. Do not connect private assets or production requests
without an explicit retention and access policy.

Eleven request-format tests and ten owner/adapter integration tests cover input
mutation, immutable job retries, exact adapter bytes, independent adapter
verification, queued corruption rejection, corruption after admission retaining
the fence, model/capability mismatch, wire duplicate keys and restart recovery.
These tests establish a mock request/evidence boundary, not delivery of those
bytes to a real inference engine or proof of per-request device ownership.

```sh
python3 -B -m unittest discover -s tests -p test_fleet_request.py -b
python3 -B -m unittest discover -s tests -p test_fleet_owner_request.py -b
```

### Mock stop acknowledgement is not backend settlement

Both mock engines implement `request_stop(binding)` and
`acknowledge_stop(execution_id)` with a separate immutable `StopObservation`.
The first active stop request records one stable stop ID; retries return it,
and acknowledgement only changes its acknowledgement flag. Neither operation
starts work, changes the execution outcome or creates terminal evidence.
The durable engine store is now experimental **version 2**; older stores fail
closed with no automatic migration. The separate owner journal is now version 8.

`cancel` commits intent before requesting an engine stop. It checks the pinned
store identity, full binding and execution identity first. Unsupported/unknown
stop capability retains the reservation. Lost replies can be retried because
the mock stop contract is idempotent, not because arbitrary real APIs are safe
to replay. Queued work can be cancelled without contacting the engine.

Even a matching stop acknowledgement leaves running/uncertain work fenced.
`collect` alone may settle from matching terminal engine evidence; completion
racing cancellation can legitimately remain `completed` or `failed`. `cancel`
never unlinks a ticket, including when it observes terminal evidence. Fourteen
owner integration tests and nine engine stop tests cover these boundaries,
including acknowledgement committed in a spawned engine process followed by
`os._exit(7)` and owner restart. This qualifies mock bookkeeping, not real
engine cancellation or process termination.

### Interrupted file publication

Tickets and the journal binding are published via a complete private temporary
file, file `fsync`, no-replacement hard link and directory `fsync`. Deletion
also syncs the directory, after terminal state commits. Five fault-injection
tests check failed links, interrupted directory sync, no overwrite, private
file mode and retried binding publication. Failure after linking a ticket
never returns admission: it strands a conservative fence. These tests exercise
Python/syscall failure points, **not power-loss durability** or hostile
same-user filesystem replacement. No automatic stranded-fence recovery.

### Explicit recovery and filesystem identity

The synthetic `recover` operation can clean up a stranded terminal ticket only
for the job owner, with a fresh lookup matching the journal's full binding,
execution ID, terminal outcome and receipt. A caller assertion of idle or a
receipt string is insufficient. Legacy/unbound jobs, active work and lost or
conflicting engine evidence are rejected. Cleanup compares the exact ticket
under the GPU lock; a newer ticket is never removed. Recovery intent commits
before unlink, and completion is separately audited. Retry after a lost reply
repeats evidence/cleanup checks but never execution. Normal status/collection
does not silently clean stranded terminal fences.

Stale socket recovery is an explicit trusted `Service` construction option
with an expected device/inode pair, not a startup default or client command.
It must acquire the authority lock, verify the same journal binding, verify
that the path is an owned socket and receive connection refusal. Live/unknown
listeners, changed inode, regular files and symlinks are not unlinked. Shutdown
also refuses to unlink a replacement path. Process-crash tests now use this
recovery path instead of the fixture blindly deleting the stale socket.

`fleet_state.py` holds a directory descriptor and checks uid, private mode and
device/inode identity. Sensitive lock/binding/ticket opens are directory-relative,
non-following, nonblocking and checked for regular-file status, private ownership
and a single hard link. Renamed/replaced directories or changed permissions
block requests; unsafe state is not automatically chmod'd or overwritten.
The journal is explicitly created private and checked for file identity,
symlinks, links and permissions around transactions. This is not isolation
against a hostile process sharing the service uid, nor a full adversarial
ancestor-path or SQLite-VFS race proof.

98 owner tests, 10 authority tests and 11 directory-guard tests pass. Full opt-in
verification: **558 Python tests and six Node tests passed** (including ten
native-gate tests, eight managed-window tests, eight takeover tests, five
three-route raw/SDK tests, four
parallel-host supervisor tests, 16
H3 qualification-supervisor tests, 26 direct H3 tests, eight project handoff tests
including six nested real-gate sandbox cases, seven ACE wave tests, ten Strata
guard tests, nine manual-window log tests, seven side-by-side installer tests,
nine direct ACE generation tests,
10 ACE retrieval tests, 76 synthetic model-window
tests, seven ACE status tests, 10 multi-GPU preview tests, 18 matching tests,
eight endpoint registry tests, 14 ACE-Step protocol tests and 15 local WAV
inspection tests); Fleet Ruff
lint/format and `git diff --check` clean. Pinned 2060 review found no critical
recovery blocker. Both cleanup caveats have regression tests: all guards close
even if a lock close raises, and startup cannot unlink a socket whose identity
was never captured. Those owner tests did not start or install a production
service. A separate user-approved [native service takeover](fleet-native-live.json)
subsequently passed on the 3080; it does not enable the generic mock owner.

Fleet v1 scope: keep existing pinned routes and operator CPU workflows usable
independently. Next managed-GPU gate: establish whether the engine provides a
supported admission and per-request device/settlement interface beyond model
listing and aggregate metrics. Until verified, keep the resident route on
ordinary inference only. Next media gate: verify a complete synthetic artifact
batch and recover interrupted transfers without replaying an engine task.
Before any live service: establish one actual host authority, immutable host
identity, complete state-path protection, independently durable engine receipts,
power-loss qualification and policy reload semantics.
Never let independent scheduler databases compete for one GPU. Keep detached
Pi tests isolated. The live route trials below do not authorize deploying the
owner or treating direct Strata requests as Fleet reservations.

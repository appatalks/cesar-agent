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
  session type `/cesar` followed by the objective. Both workers default to
  `--worker-model provider/model`; optionally pin the reviewer separately
  with `--assurance-model provider/model`. Check effective worker
  settings: host overrides may supersede agent frontmatter. Pi also lists
  its built-ins; project discovery does not disable them. With pi-subagents
  0.91.0 the `subagent` tool takes `options: { agentScope: "project" }`,
  `context: "fresh"` and `async: false`. Check older installed prompts for
  a top-level `agentScope`; merge changes manually after review.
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

## GPU fleet preview

Use a reviewed CESAR checkout on each participating Linux/NVIDIA host.
This is separate from the installer, managed FIFO and advisory Strata router.
It does not edit Pi, connect existing clients, install engines, grant
permissions, change models or unload anything. Keep project rules for
approved nodes, data, engines, writers and review gates. Resolve conflicting
rules before dispatch. Use one account and a common local home directory per
node: other users, containers with separate homes, direct endpoints and
unwrapped jobs are **not** serialized.

### Install or upgrade Fleet tools separately

Optional on Linux. From a trusted pinned checkout, choose an existing private
(0700), owner-controlled local directory outside the project. Use a reviewed
Python interpreter. This installer only copies the listed Fleet Python modules;
it does not update native agents, Pi extensions, project gates, routing,
credentials, drivers, engines or services.

```sh
setup=skills/cesar-hybrid/scripts/install_fleet.py
store="$HOME/.local/share/cesar-fleet"
python3 -B "$setup" "$store"                    # preview only
# Compare the full sha256 to the approved checkout or release record first.
python3 -B "$setup" "$store" --apply --expect-sha256 "$approved_sha256"
# Use the exact directory returned by the installer, not a latest-version glob.
tools="$store/$reviewed_directory"
python3 -B "$tools/fleet.py" media h3-generate --help
python3 -B "$tools/fleet.py" media ace-generate --help
```

The digest covers a sorted, compact JSON map of module names to UTF-8 source
text, not the installer or external runtime. It is a content check, not a
signature. Reapplying the same snapshot checks all files; unexpected, missing,
linked or locally edited modules block rather than being overwritten. Keep
`-B` to avoid adding bytecode files. Staging and publication use one filesystem
and a cooperative directory lock. A crash may leave private staging debris;
never select that directory. To roll back, explicitly select the previously
verified tools path. Preserve each job's original state, tool version and
request; do not mix receipt versions or start a new job to recover an old one.

### Inspect a manual qualification window

Only the direct H3 qualification supervisor currently participates. Use the
same host, private log directory and full physical GPU UUID as the supervisor:

```sh
python3 -B "$tools/fleet.py" media window-status \
  --state-dir "$store/wangp-f4cfc125/manual-windows" --gpu "$gpu_uuid"
```

This only reads local evidence. An unfinished or invalid record returns nonzero.
Do not retry an unload, render or restore, change state directories, delete the
log, or force a pass. Preserve the run and ask the operator to reconcile the
service, backend receipt and resource observations. `no_record` and `restored`
are **not** GPU admission. There is no override or automatic recovery command.
This log cannot stop direct requests, independent clients or older supervisors.

### Native-gated H3 window on the approved 3080

The 3080's existing Strata endpoint now runs the reviewed native admission
adapter. Other services are unchanged. This guards the service's actual HTTP
paths, including already-loaded inference and model-control aliases; it does
not control arbitrary GPU programs. [Live evidence](../../../docs/fleet-native-live.json)
records blocked late requests, one-shot H3 execution, restoration and reopened
inference. The older optional gateway/load-hook prototype is a different path.

On the owning host, use `~/.local/share/cesar-fleet/tools-af822e50a96b` for CLI
work. The running server uses its retained, pinned service snapshot. Privately
supply `CESAR_STRATA_URL` with the existing **loopback** origin and
`CESAR_STRATA_KEY` through the existing credential mechanism; do not print or
save the key. Use the exact ledger configured in the native runtime—currently
`~/.local/share/cesar-fleet/ace-step-1.5-6d467e4b/parallel-windows`—not a new
state root to bypass a fence.

```sh
python3 -B "$tools/fleet.py" media h3-window \
  --runtime "$HOME/.local/share/cesar-fleet/wangp-f4cfc125/src" \
  --script-sha256 47442e8ab41660552b856377e76669afe09070c0491bd1e0560ae6642beac1dc \
  --gpu "$approved_gpu_uuid" --model "$exact_loaded_strata_model" \
  --job new-h3-job --request "$approved_text_only_request" \
  --state-dir "$private_state" --output-dir "$private_output" \
  --ledger "$configured_native_ledger"
# After review: repeat with --apply --expect-sha256 "$request_digest"
# --resume verifies saved evidence only; no model control or new submission.
```

Preview is offline. The first profile requires a loaded prior model, one GPU
and a 15,640 MiB restore floor. It refuses an originally unloaded model instead
of silently loading it. The approved request is privately snapshotted before
controls. Failed or uncertain unload, launch or restore is not retried. Only
matching terminal, resource-release and exact-model readiness observations can
finish a window. If admission is blocked, preserve its state and inspect; do
not send an unguarded reload or retry on another endpoint.

This remains a **restricted text-only** workflow. For an existing film, keep
its project runner, inputs and gates; do not feed a production queue into this
command as a bypass. The [continuation prompt](../../../docs/continue-production-video.md)
keeps that distinction explicit.

No automatic service restart or boot policy was installed. Private original and
replacement launch records are retained under the approved maintenance directory.
Future starts must use the guarded runtime/recorded interpreter and profile, not
the unguarded original. Rollback is not permission to start an inference model
over uncertain media. See [maintenance and rollback conditions](../../../docs/fleet-native-maintenance.md).

### Project handoff and concurrent direct music

See [project, wave and admission runbook](../../../docs/fleet-project-and-admission.md)
for `media h3-project`, `media ace-wave`, their exact preview/apply/resume
contracts, and the experimental Strata guard. Project compatibility preview
reads pinned code only; it does not invoke the project's `--validate-only` path.
ACE wave preview is offline; apply needs its reviewed digest and independently
prepared endpoints. Neither command establishes managed GPU admission.

### Inference-only endpoints are supported

A provider may remain an inference endpoint with no SSH or host agent. Keep
using its approved exact model pin; lack of SSH is not a route-health failure.
For example, the 2060 can remain an inference-only lane. The agent's tools run
on the controller; only inference uses that endpoint. Do not assume a remote
model also has remote shell or project-file access.

`/cesar-routes` reports `admission: "not_assessed"` and explicitly separates
inference from host control. Provider names do not establish access rights.
An observed host is not automatically managed, and endpoint availability is not
an exclusive GPU reservation. Jobs requiring verified VRAM, device ownership or
GPU cancellation need a separate authorized host-owner protocol. That protocol
could use a host agent rather than SSH; do not install one or repair SSH merely
to keep inference working.

The commands below register GPU inventory, not arbitrary inference endpoints.
Do not manufacture a GPU UUID or host-control record for an inference-only lane.

### Discover and register

From the checkout, outside active setup or production runs:

```sh
tools=skills/cesar-hybrid/scripts
python3 -B "$tools/fleet.py" discover
python3 -B "$tools/fleet.py" discover --ssh render-box
python3 -B "$tools/fleet.py" add studio --capability inference:my-model --capability render
python3 -B "$tools/fleet.py" add remote --ssh render-box --capability render
```

Replace sample names, capabilities and model IDs. Pick one or more
`--capability` values per card; specify `--gpu GPU-...` with the full reported
UUID on multi-GPU nodes. Repeat a reviewed `add` with `--apply` to save a
local record in `~/.config/cesar-fleet/NAME.json`. Existing differing
records are not overwritten. Capabilities are declarations, **not** engine
readiness checks. Keep these records and inventory output private.

SSH is optional. Use only a trusted, previously verified OpenSSH alias.
Discovery sends the read-only `fleet_node.py` helper to `python3 -B -`
over SSH, with no remote installation, agent forwarding or interactive
login. It reads NVIDIA telemetry and reservation tickets for the remote
login account. Failed queries, including a driver mismatch, are not idle.

```sh
python3 -B "$tools/fleet.py" plan --allow studio --allow remote --capability render --min-free-mib 13000
```

Supply only approved names, in preference order. The first matching GPU
with sufficient headroom, no reservation and no compute clients is suggested;
exit 1 means no candidate or an error. Utilization is informational. This is
a snapshot, not a reservation or a throughput prediction. Even a resident
inference server counts as occupied here. Choose the floor for the actual job.

### Dedicated GPU endpoints

For a service configured to use a particular GPU, you can declare that
relationship once instead of inferring it from a provider name or PID. Use a
registered node with the correct UUID and declared capability. This is optional:
keep using inference-only routes directly if there is no verified inventory.
Do not invent a GPU record or require SSH for those routes.

Example for an existing `studio` node declaring `inference`. Supply the actual
base URL privately in `STUDIO_CHAT_BASE` (not a token or a shell command), and
replace `example-model` with the exact model ID. Run from the checkout:

```bash
tools=skills/cesar-hybrid/scripts
binding=(python3 -B "$tools/fleet.py" bind-endpoint studio-chat --node studio
         --capability inference --model example-model --url-env STUDIO_CHAT_BASE)
"${binding[@]}"         # preview only, no HTTP/SSH or registry write
"${binding[@]}" --apply # persist the reviewed declaration locally
python3 -B "$tools/fleet.py" plan --allow studio --endpoint studio-chat \
  --model example-model --capability inference --min-free-mib 1024
```

`bind-endpoint` stores the URL variable name and a fingerprint of its normalized
HTTP(S) base, **not the URL or credentials**, under the private directory
`~/.config/cesar-fleet/endpoints/`. Keep that directory private. The same
variable must be set for planning. Credentials, queries and fragments are not
allowed in the base URL. Alias, node, SSH target, GPU, capability and model are
pinned; changed declarations are refused, not automatically rewritten. Use
one canonical base consistently: DNS aliases, reverse proxies and path rewrites
cannot be discovered by comparing URL strings. Never reassign a live endpoint
while jobs are in flight.

Several endpoints (e.g. `studio-chat` and `studio-audio`) can share one GPU;
they do not create extra capacity. The same normalized base cannot be assigned
to different GPUs in one registry. With `--endpoint`, `plan` checks only the
pinned node, still requires `--allow`, and returns no recommendation if that
GPU is occupied. A model, URL or node mismatch fails before the host probe.
The result is `operator_declared` and `admission: not_assessed`: this establishes
the intended device, not an exclusive grant, backend readiness, runtime routing
or a completion receipt. The command does not redirect existing Pi providers.

### Observe an existing ACE-Step task

If you already have an ACE-Step task ID and an operator-declared `ace-step`
endpoint with the exact model pin, Fleet can ask that endpoint for the task's
status. This does **not** start, retry, stop, reserve or manage any job:

```sh
python3 -B "$tools/fleet.py" media ace-status --endpoint music-a \
  --model ace-model --task-id EXISTING_TASK_ID --batch-size 2
# Add --apply to send one status query to the declared endpoint.
```

The default is an offline preview. `--apply` makes one POST to the configured
ACE-Step `/query_result` route, with no redirects, proxies, retries or artifact
downloads. Provide the original batch size (currently 1–4). The response
contains only the reported status and file count, not the endpoint URL, task ID
or remote artifact paths. The task ID is nevertheless visible to other local
processes in command-line arguments; don't use this command if that is
unacceptable. The current tool does not add credentials. HTTPS uses standard
certificate validation; plain HTTP exposes the task ID to the network.

A completed or failed status is **a backend report, not Fleet terminal proof**
and never releases a GPU ticket. An unreachable endpoint, malformed reply or
incompatible result format reports `unknown`; it never submits a replacement.
The loopback fixture tests do not establish compatibility with your live server.

To explicitly retrieve the complete WAV batch from a known task, choose an
existing private output directory and an unused, non-sensitive stem:

```sh
python3 -B "$tools/fleet.py" media ace-fetch --endpoint music-a \
  --model ace-model --task-id EXISTING_TASK_ID --batch-size 2 \
  --output-dir "$HOME/private-audio" --stem candidate-001
# Add --apply only when you approve downloading these files to this machine.
```

Preview performs no network I/O. With `--apply`, Fleet queries once, validates
the exact batch, fetches only same-origin WAV references and checks each WAV
locally before publishing new private files. It never submits a job, follows a
redirect, uploads assets or overwrites output. The SHA-256 values are **local
checksums**, not comparison to a server-provided digest, and audio inspection is
not creative approval. HTTP does not protect audio in transit; choose an
appropriately secured endpoint. If publication is interrupted or collides, a
`partial` response names already-published files; preserve and inspect them
rather than assuming atomic batch publication or retrying generation. The same
path and data-protection restrictions as above apply.

### Submit an approved direct ACE-Step request once

`media ace-generate` is an **operator-controlled direct endpoint workflow**,
not an exclusive GPU scheduler or automatic model window. Prepare the actual
ACE server and GPU using its existing approved workflow first. Do not run it
against an occupied card expecting Fleet to unload the inference model.

The current bounded request profile is literal text-to-music, 8 inference steps,
WAV output and a deterministic seed, with formatting/LM caption rewriting off.
It intentionally excludes reference/source asset uploads, LoRA changes and
other project-specific generation modes. An example **synthetic** request is:

```json
{"model":"acestep-v15-turbo","prompt":"A quiet instrumental synth melody",
 "lyrics":"[Instrumental]","audio_duration":10,"batch_size":1,"seed":12345}
```

Create separate existing private (mode 0700) state and output directories,
review your request file and endpoint, then preview:

```sh
python3 -B "$tools/fleet.py" media ace-generate --endpoint music-a \
  --model acestep-v15-turbo --job new-job-001 --request approved.json \
  --state-dir "$HOME/private-ace-state" --output-dir "$HOME/private-audio" \
  --stem candidate-001
# --apply submits once, then polls once; --resume only polls/retrieves the saved task.
```

The job label binds the exact endpoint declaration, canonical request and
output destination. Before any new submission, the actual ACE `/v1/model_inventory`
inventory must report the exact requested model loaded; otherwise Fleet refuses
submission instead of allowing the vendor API's unknown-model fallback or lazy
load. This is a point-in-time check, not proof against concurrent server changes.
Before submission, an immutable private intent is saved
and synced. The returned task ID is saved privately. If the intent has no task
receipt, execution is `uncertain`: **never resubmit that job or reassign it**.
A pending task may be checked later with the same command plus `--resume`.
Changing the request, model, endpoint or output rejects resume. Completed
retrieval is no-overwrite per file, with the same limits and partial-publication
rules as `ace-fetch`. This does not bypass project permissions or creative gates.

The intent stores the approved prompt/lyrics **unencrypted**, mode 0600, with
no automatic retention deletion. Treat both directories as private project
state and back them up appropriately. Credentials are not supplied by this
command; use a suitably secured supported endpoint. A task's reported failure
may be an API timeout rather than actual GPU settlement, so status alone must
never trigger a model reload or GPU release.

### Run a restricted direct local H3 job

`media h3-generate` is a **standalone, operator-approved text-only workflow**.
It is not a replacement for an existing project's gated `run_h3_queue.py`.
Do not use it to bypass song locks, selected frames, identity or creative stage
approval. The first profile intentionally excludes project assets, reference
images/audio/video, LoRAs and custom VAE selections.

Run it on the host with the GPU and an already prepared, trusted isolated
WanGP runtime. Its `wgp.py` and all runtime dependencies/checkpoints must be
operator-approved; the main-script SHA-256 is a drift check, not authentication
of the entire runtime. The runtime needs `.venv/bin/python` and `ckpts`, and
must not carry a persistent `wgp_config.json`. Fleet gives each new job a fresh
vendor config and uses offline mode, INT8 Ref2VA/32B text encoding and the
explicit official FP16 video VAE. It installs nothing and never unloads models.

```json
{
  "model_type": "minimax_h3_ref2va", "config": "int8,bf16",
  "prompt": "A red sphere moves slowly beside a blue cube in a fixed studio shot.",
  "seed": 12345, "resolution": "256x256", "video_length": 107,
  "num_inference_steps": 1, "output_filename": "new-candidate.mp4"
}
```

One object or a one-object list is accepted. Use literal text (up to 4,096
characters), without blank lines, comment lines, command blocks, enhanced
prompt markers or queue summaries. Frames must be 107 or 124;
resolution is 128–512 per dimension in multiples of 32; steps are 1–20. These
are technical bounds, **not creative-quality approval**. The live test used
one step. Create separate existing private state/output directories and preview:

```sh
python3 -B "$tools/fleet.py" media h3-generate \
  --runtime "$HOME/prepared-wangp" --script-sha256 APPROVED_WGP_SHA256 \
  --gpu GPU-EXACT-UUID --job new-h3-001 --request approved-h3.json \
  --state-dir "$HOME/private-h3-state" --output-dir "$HOME/private-video"
# --apply validates and dispatches once; --resume never dispatches.
```

For the approved 3080 only, the installed tools directory is
`~/.local/share/cesar-fleet/tools-af822e50a96b` and the runtime directory is
`~/.local/share/cesar-fleet/wangp-f4cfc125/src`. The qualified `wgp.py` pin is
`47442e8ab41660552b856377e76669afe09070c0491bd1e0560ae6642beac1dc`.
Do not derive a new approved pin from an unexpected file on disk.

Default preview is offline and does not probe the GPU or run WanGP. `--apply`
requires valid free-GPU telemetry (at least 13,000 MiB), no compute process or
reservation, and at least 45,000 MiB available host RAM. It records an immutable
private intent before any worker, validates the payload with a supervised vendor
dry run, then rechecks resources, script pin, staged request and empty output
before starting one fixed offline render. Vendor automatic
restarts are disabled. A timeout, RAM/log guard or missing/conflicting terminal
result remains uncertain and **never authorizes replay or GPU/model release**.
This is not enforceable admission against independent clients: `reserved` stays
false and `admission` stays `not_assessed`.

Success requires the single-job completion marker, normal worker exit and a
stable single MP4 with the exact dimensions/frame count, an audio stream and
full decode verification. The artifact and intent digest are saved in a private
terminal receipt before no-overwrite publication. `--resume` can verify/publish
that saved result without the runtime present; it still needs the approved
request file and local ffmpeg/ffprobe. An intent without a terminal receipt
stays uncertain. Do not delete it and reuse the job ID to force a retry.
Job IDs are scoped to the original state directory. Do not switch directories
or hosts to retry. Intent v2 binds the job label; earlier trial state fails
closed. Keep the original isolated tools for verifying those prior receipts.

Approved request text, staging files and receipts are retained **unencrypted**
in private directories with no automatic retention cleanup. Nothing is uploaded
or transferred remotely by this command. When using another host, explicitly
approve and perform any input/output transfer; inference-only routes remain
independent and need no SSH.

### Preview a multi-GPU wave

A workflow may approve several endpoints for the **same exact capability and
model**. For example, music can use either card, while video can be restricted
to the one that has H3. Each endpoint still belongs to one declared GPU. If
music and video choose distinct free cards, the preview can place both in the
same wave. Multiple endpoints on one UUID count as **one slot**, not extra
GPUs; same-GPU sharing remains unqualified.

First register each GPU and its genuinely available capabilities, then bind the
respective endpoints as above. Use matching model pins only when the engines
and outputs are actually compatible; declaration is not verification. Prepare
an operator-reviewed JSON file with **new, not-yet-submitted** independent jobs:

```json
{
  "version": 1,
  "project": "demo",
  "jobs": [
    {"job_id": "music-1", "capability": "ace-step", "model": "ace-model",
     "min_free_mib": 8000, "endpoints": ["music-a", "music-b"]},
    {"job_id": "video-1", "capability": "h3", "model": "h3-model",
     "min_free_mib": 12000, "endpoints": ["video-a"]}
  ]
}
```

```sh
python3 -B "$tools/fleet.py" plan-batch --manifest wave.json \
  --allow-endpoint music-a --allow-endpoint music-b --allow-endpoint video-a \
  --max-parallel 2
```

The command intersects each job's endpoints with the operator allowlist,
checks exact model/capability and current endpoint binding, then samples only
eligible hosts once each. It returns a proposed first wave in manifest priority
order. It may place an earlier flexible job on another permitted GPU so a later
constrained job can run too. Busy, unknown, insufficient-memory and conflicting
views block; it never substitutes a different model or falls back to an
unapproved endpoint. Only non-sensitive labels belong in a manifest; prompts,
asset paths, credentials and raw URLs are not accepted.

A resident model still blocks this preview. Automatic drain/unload/restore is
not connected; see [model-management windows](../../../docs/fleet-model-windows.md).
The project's existing H3 ownership gate and media-window rules remain in force.

This is a **preview, not an execution queue or reservation**. Exit 0 means all
jobs received a proposal; exit 1 includes partial or no placement. `waiting`
means no placement in this wave, not that Fleet submitted a job to a queue.
Resource state may change immediately. Check project permissions and quality
requirements independently; the `project` label is not authorization. Never
use the preview to retry a job that may already have started elsewhere. H3 and
real ACE-Step execution are not connected to this planner yet.

### Reserve for one foreground job

On the GPU host, with a **local** registration (no `--ssh`), wrap only
an already authorized, synchronous, single-GPU command:

```sh
python3 -B "$tools/fleet.py" run --node studio --capability render --min-free-mib 13000 -- ./approved-render
```

The wrapper locks by UUID, samples again, sets `CUDA_VISIBLE_DEVICES` to that
UUID and waits for command exit. It refuses conflicting CUDA masks. This is
not a sandbox: the command must honor the device and wait for all its work.
Do not wrap detached jobs or a client that just submits to a server. Keep
existing workflow checks. All compute PIDs block, even idle apps; no project
exceptions are inherited. A busy GPU fails immediately without retry or
substitution. No direct Strata or media client is intercepted.

### Pin a Pi route

For a trusted OpenAI-compatible backend already bound to the same GPU and
loopback interface, set a private high-entropy `CESAR_FLEET_TOKEN` in both
the gateway and Pi environments. If needed, supply `CESAR_LOCAL_API_KEY` to
the gateway only for upstream authentication. Do not commit either value.
Start one foreground gateway per model route on the GPU host, for example:

```sh
python3 -B "$tools/fleet_gateway.py" --node studio --model my-model --upstream-port 8080 --port 8181 --min-free-mib 512
```

Choose the actual headroom needed for this model. With a resident engine,
add `--resident-pid PID` for its verified GPU process. The same process must
still appear on that GPU, with no other compute PIDs, at admission. Its Linux
start time is checked after sampling. This is not proof of port ownership,
engine idleness or exclusive use. Without it, even a model loaded
by a previous request blocks new calls while resident. Restart the gateway
after a server process change. Verify the backend really uses that card:
the gateway does not bind or reconfigure the backend. Never point one gateway
at another. For remote inference use a separately approved secure tunnel
to the remote gateway's loopback port; SSH inventory does not set one up.

Merge the provider into the existing Pi `~/.pi/agent/models.json` only after
review, using the actual model ID, port and verified model limits:

```json
{
  "providers": {
    "fleet-studio": {
      "baseUrl": "http://127.0.0.1:8181/v1",
      "api": "openai-completions",
      "apiKey": "$CESAR_FLEET_TOKEN",
      "models": [{"id": "my-model"}]
    }
  }
}
```

Leave Astra or another cloud parent selected in Pi and use
`--host pi --worker-model fleet-studio/my-model` in the normal installer
preview. Or select that route in Pi for the parent too. All requests through
these gateways share the local UUID reservations with `fleet.py run`.
The gateway lists its configured pin at `GET /v1/models` (not readiness)
and accepts only `POST /v1/chat/completions` for that model. Verify your
backend against this deliberately narrow contract before rollout:

* One choice (`n=1`), exact model ID, `message` and a supported finish reason
  for JSON. Streaming uses one `data:` line per blank-line-delimited SSE event,
  `delta` chunks with exact model ID, one finish, optional final usage chunk
  with empty choices and exact model ID, then one `[DONE]` and HTTP body end.
  Limit: 16 MiB per request, non-stream response or SSE line. Use direct
  HTTP/1.0 or 1.1 responses with CRLF headers (64 KiB total), no interim
  responses or folded fields. Plain chunked bodies require complete delimiters
  and a final zero chunk; chunk extensions and trailers are unsupported.
* Streamed text is provisional. The gateway withholds the finish and `[DONE]`
  until validated settlement. A malformed or interrupted backend response
  fences the GPU and returns HTTP 502 or a sanitized SSE error if streaming
  already started and the client is still connected. Do not act on partial
  text or tool calls. A finish reason such as `length` is **not** acceptance.
* A busy GPU returns HTTP 409. The gateway limits active client handlers
  (`--max-clients`, default 16, range 1–256). Excess connections close before
  the upload is read; HTTP 503 is best effort. A client may see a broken pipe.
  Request headers and body must arrive within 30 seconds. Upstream connect
  is limited to 5 seconds; `--upstream-seconds` (default 900, maximum 86400)
  bounds the full upstream exchange, including streaming. Deadline expiry
  after submission is **uncertain**, not cancellation. A failed initial
  connection returns 503 without leaving a ticket.
* **Changed from the first preview:** every non-200 upstream status now
  fences by default. Only after verifying an engine rejects a particular
  status **before starting work**, pass `--rejected-status CODE` for it
  (repeatable; 400/401/403/404/409/422/429 only). An explicitly allowed
  rejection releases the GPU and returns that status, not the backend body.
  JSON errors ask clients not to retry; clients can ignore this. There is no
  paid fallback, automatic queue or load balancing. The scheduling simulator
  is offline only and does not coordinate actual work.

### Preview native Pi routes without dispatch

Optional for trusted native Pi projects. Requires an existing Pi installation
with pi-subagents enabled and a project already containing CESAR's Production
and Assurance definitions. This command is **not** auto-installed. From the
project, start a new interactive session only when appropriate, using your
reviewed absolute paths (the environment variable points to executable code):

```sh
CESAR_PI_SUBAGENTS=/absolute/path/to/pi-subagents/index.js \
  pi --extension /absolute/path/to/cesar-agent/skills/cesar-hybrid/scripts/fleet_pi.ts
```

Use the same trusted package that supplies this session's `subagent` tool.
Keep `fleet_pi_report.mjs` beside the extension. No provider edits, settings
changes, persistent trust grants or dependency installation are required by
this adapter. Pi startup and other installed extensions retain their own
behavior. Check that `/cesar-routes` appears in command completion **before**
using it; an unregistered slash command can become ordinary model input.
Select the parent normally with `/model`. Example commands inside Pi:

```text
/cesar-routes
/cesar-routes production=fleet-studio/my-model assurance=fleet-review/other-model
```

The first shows effective selections, not necessarily agent frontmatter.
The second **simulates** per-run overrides; it does not apply them. Only
exact available `provider/id` strings are accepted for the proposed pins.
Use logical model IDs only, never credentials, prompts or addresses. Check
that the parent, both workers and tool lists match your project policy.
`review_tools` means the effective list differs from the conservative native
baseline (including additional web or MCP tools); review it rather than
assuming authorization. Unknown tool names are counted, not echoed.

This is a local advisory report, **not a launch gate**. It reads Pi's current
registry snapshot and asks the installed `pi-subagents/preflight` v3 API for
fresh project contexts. It does not request keys, contact gateways, send a
prompt, create a child, reserve hardware, or prove engine readiness. Limits
are advertised registry values, sometimes defaults. A virtual parent is
labeled, not resolved. Virtual workers, arbitrary machine placement and
background/resume contracts are not verified by this command. A clear preview is not proof
of dispatch identity, policy compliance, or absence of runtime extensions.
Actual runs resolve again. Compare `/subagents-models` when disk settings
and the running extension may differ.

For policy enforcement, review pi-subagents' `subagents.modelScope`: an
explicit override wins over provider-specific and role settings, frontmatter,
defaults and inheritance. `enforce: true` with `strict: true` and reviewed
allowlists rejects out-of-scope inherited pins as well as explicit overrides.
Without strict mode inherited violations can be warnings. Trusted project
scope settings **replace** user scope settings, so do not automatically add a
project scope or treat it as machine-wide access control. CESAR never writes
these settings. A `model_scope` failure is a stop, not permission to substitute.

### Recovery and rollout

Run `discover` on the owning host. A ticket in `~/.local/state/cesar-fleet`
can indicate live work **or** an interrupted invocation. No timeout clears
it. Check the original job, server logs, outstanding requests and outputs
before retrying. After the owner and all work are confirmed stopped and the
GPU has no compute clients, run locally:

```sh
python3 -B "$tools/fleet.py" reconcile --gpu GPU-... --confirmed-idle-ticket TICKET
```

This command is **only for legacy per-user reservations**. It refuses an active
lock, a changed ticket, an occupied card or an owner-managed state directory.
Do not delete `owner.lock` or `owner-journal` to bypass recovery, even when the
service is stopped. An empty GPU sample is not engine settlement. It does not
stop processes. Before production use, qualify one idle node with authorized
small requests, then simultaneous sessions and separate cards. Verify model
identity, stream completion, headroom and contention. A remote render adapter
and verified artifact transfers are separate work, not part of this preview.

For an offline check from the CESAR checkout, run
`CESAR_TEST_PI=1 python3 -B -m unittest discover -s tests -p test_fleet.py -b`.
This uses the installed Pi CLI with a temporary home, synthetic GPU samples
and a loopback fixture, not your Pi settings or real model endpoints.
To additionally test native foreground delegation and route preview, set
`CESAR_TEST_PI_SUBAGENTS` to the absolute path of a **trusted, installed**
pi-subagents `index.js` for that command. This executes that extension with
`--approve` only in a generated temporary project, plus `--no-approve` for
the trust-denial case. No trust or provider changes are needed in your regular
Pi environment. `node --test tests/test_fleet_pi.mjs` tests the report logic
alone with in-memory fixtures and no Pi installation.

### Isolated background and resume test

This opt-in test runs synthetic inference and the real Pi/extension inside
Linux `/usr/bin/bwrap` with an isolated network and PID namespace, using
ephemeral state and no fallback to the host. It requires a trusted installed
Pi runtime `node_modules` containing `.bin/pi`, an installed
`pi-subagents/index.js`, `/usr/bin/node`, `/usr/bin/python3`, and enabled
user namespaces.

```sh
CESAR_TEST_PI=1 CESAR_TEST_PI_MODULES=/absolute/pi/node_modules CESAR_TEST_PI_SUBAGENTS=/absolute/plugins/node_modules/pi-subagents/index.js python3 -B -m unittest discover -s tests -p test_fleet_background.py -b
```

The resume test checks retained model, read-only tools and observed process
exit. The stop test holds inference open while Pi stops a child. A stop
acknowledgement is not proof of process exit, and process exit is not proof
that the backend has settled. A truncated stream must leave the ticket in
place. Never clear a real ticket on a Pi status alone.

To run only the direct pi-ai SDK test, omit `CESAR_TEST_PI_SUBAGENTS` and
append `-k direct_sdk` to the command. It checks a pinned synthetic request,
HTTP 409 and interrupted inference without mounting the plugin tree. These
checks do not establish production readiness.

### Live route qualification

The authorized 2026-12-29 trial completed four tiny requests on the existing
3080/2060 Strata routes: raw SSE and installed Pi SDK, each pinned and capped
at 32 output tokens. Both routes returned correct completion framing/model
identity and post-request idle metrics. See the sanitized
[live evidence](../../../docs/fleet-live-2026-12-29.json) and
[scope/limitations](../../../docs/fleet.md#live-route-smoke-tests--2026-12-29).
These were direct inference requests, **not Fleet reservations**. The 3080's
loaded resident correctly blocks ordinary exclusive admission; the endpoint's
binding to that GPU process is still unverified. The 2060 inference-only route
works without SSH; host-side ownership is not claimed. Do not bypass occupancy
checks or deploy the
experimental owner based on route success alone.

### Experimental host-owner protocol

`fleet_owner.py` is a synthetic Phase 3b prototype, not an installable GPU
owner. CLI service startup is disabled. Run its disposable protocol tests with:

```sh
python3 -B -m unittest discover -s tests -p test_fleet_owner.py -b
python3 -B -m unittest discover -s tests -p test_fleet_authority.py -b
python3 -B -m unittest discover -s tests -p test_fleet_owner_contention.py -b
```

The explicit-root tests use one private state directory, a fixed host ID and
one service for all cooperating projects. Two controllers with different home
directories can use that service without independent admission decisions.
The same-host claim covers one Linux network namespace while the service runs;
it cannot prevent unrelated direct clients, old binaries or an independently
configured host from using the GPU. The experimental owner journal is v8,
with no automatic migration. Use only disposable state for these tests.

They use temporary HOME/state, synthetic occupancy and Unix peer credentials.
They check duplicate-start races, legacy tickets, operator-only settlement,
journal identity and recovery after a killed owner. No real inference starts.
The mock engine adapter is tested separately:

```sh
python3 -B -m unittest discover -s tests -p 'test_fleet_owner*.py' -b
python3 -B -m unittest discover -s tests -p 'test_fleet_engine*.py' -b
python3 -B -m unittest discover -s tests -p test_fleet_request.py -b
```

`EndpointAdapters` can attach separate synthetic inference and ACE-Step adapters
to one owner, with one route per GPU/capability. The mock ACE-Step task protocol
checks task ID, status and complete batch references (1–4 WAV labels). These
labels are not opened or downloaded; no live media generation is enabled.
The owner rechecks the pinned endpoint at submission, dispatch and collection.

With that adapter attached, `execute` launches only the host-owned simulation
and `collect` looks up its recorded evidence; callers cannot claim completion
by supplying a receipt string. Missing engine memory leaves the GPU fenced.
The additional `DurableMockEngine` stores simulated execution records in a
separate private SQLite database and survives process restarts. The owner pins
its store UUID: a replacement or missing store cannot settle old uncertain
work, even if a launch reply was lost. These are storage/process-crash tests,
not a real model endpoint, authenticated receipt service or power-loss proof.

The opt-in `BoundMockAdapter` adds an inference-capability/model-pinned request
snapshot: canonical body bytes and their digest are checked at submission,
admission and the mock engine boundary. Dispatch cannot override submitted
work. Body bytes persist privately in the owner database but are never included
in protocol status/list replies. Storage is not encrypted and no retention
policy exists yet: synthetic prompts only, not production secrets/assets.
There is still no real endpoint/device/request binding or live execution.

A terminal journal row can still have a stranded ticket after a crash; never
clear it from status alone. Synthetic `recover` requires matching engine-owned
terminal evidence and the exact ticket, and audits intent and cleanup separately.
Unknown work stays fenced; retry never relaunches execution.

Mock `cancel` now commits intent and may request a stop from the registered
adapter. A separate stable stop ID and acknowledgement are informational:
neither is terminal engine evidence. Even after acknowledgement, `collect`
reports active work and retains the ticket until a matching terminal outcome.
Unsupported/unknown stop capability stays fenced; cancellation racing normal
completion must not rewrite that completion as cancelled. The durable mock
engine uses experimental store version 2 (no automatic old-store migration).
This is not a real engine cancellation implementation.

Socket cleanup is also explicit: the fixture supplies the expected device/inode,
then startup must hold the owner lock, match the journal and prove connection
refusal. Do not remove sockets based only on age or a missing PID. Private state
checks reject symlinked/linked sensitive files, changed directory identity and
unsafe permissions rather than silently repairing them.

These recovery paths are tested through the Python prototype, not a live CLI.
Host-wide authority and durable engine receipt verification are prerequisites
for connecting live adapters, not features of this preview.

### SSH media development scope

SSH-accessible hosts are approved candidates for media development and missing
tools may be installed on demand. Inspect first and prefer isolated, versioned
environments; do not replace system packages/drivers, disrupt loaded models or
existing services, transfer sensitive assets or incur paid usage by assumption.
No SSH is required for inference-only routes. The local 5070 Ti stays available
for production, not development inference.

A bounded CPU-only synthetic audio check passed on the 3080 using existing
ffmpeg/ffprobe; its private temporary artifact was verified and removed. No
installation, GPU job or project-asset transfer occurred. This is not managed
GPU admission or a general-purpose remote execution permission. See
[`docs/fleet-media-2026-12-29.json`](../../../docs/fleet-media-2026-12-29.json).

### Local WAV checks

Use `inspect-wav` on an approved local file, including an existing workflow's
output. It reads the file in blocks, does not edit it, does not write a report
to disk and never sends its contents to an agent, service or SSH host. It does
not need FFmpeg, a GPU or a project installation. Run from the CESAR checkout:

```sh
tools=skills/cesar-hybrid/scripts
python3 -B "$tools/fleet.py" media inspect-wav --input mix.wav
# Optional technical gates for an output that should contain a signal:
python3 -B "$tools/fleet.py" media inspect-wav --input mix.wav \
  --require-signal --reject-full-scale
```

To compare against a trusted file receipt, add `--expect-sha256 HEX` using the
lowercase **artifact** hash, not the submission digest. The hash includes WAV
metadata. The JSON report contains no filename, embedded tags or samples. A
valid inspection exits 0. An unreadable or unsupported file or a failed
explicit check exits nonzero with an `error` field. `inspected` is not artistic
approval. Review the report locally before sharing its metadata or digest.

* Supports one mono/stereo RIFF/WAVE stream: 16/24/32-bit integer PCM or
  32-bit IEEE float, including full-width extensible variants. Limits: 256 MiB,
  30 minutes, 384 kHz and 4,096 chunks. Use a regular file, not a symlink.
* `per_channel` reports sample peak and RMS in dBFS (`null` for zero), not
  true peak or integrated loudness. `--require-signal` rejects only exact
  digital silence across **all** channels. Check per-channel silence separately.
* `--reject-full-scale` rejects either integer endpoint or floating samples
  with magnitude at least 1. A full-scale sample can warrant review but does
  not prove audible clipping. Without the flag it is reported, not rejected.

### Restricted synthetic audio and artifact return

From a trusted CESAR checkout, use the same CLI as GPU discovery. This is a
standalone CPU command, not a Pi extension or a service. Example in Bash:

```bash
out=$(mktemp -d)
job=(python3 -B skills/cesar-hybrid/scripts/fleet.py media silence
     --project demo --job gap-1 --duration-ms 100 --output "$out/gap.wav")
# Optional before preview: job+=(--ssh rtx-3080 --allow-host rtx-3080)
"${job[@]}"           # preview only: no contact, install, reservation or write
"${job[@]}" --apply   # one dispatch; keep the output and both private records
"${job[@]}" --resume  # verify the WAV, or restore it locally if missing
```

Use an existing owner-only directory and a new `.wav` basename. Pick the
worker before preview. SSH needs both an explicit target and a matching
operator allowlist; there is no local fallback. Only non-sensitive job and
project labels should be used. The worker needs Python 3.10+ and ffmpeg.

The job ID is unique **within the output directory**. Preserve the private
`.cesar-JOB.intent.json` and `.cesar-JOB.return.json` files alongside the WAV.
The first binds the request, target and filename before dispatch. The second
contains the verified result, including its bytes. Running the same command
without flags reports `preview`, `returned` or `verified`. `--resume` requires
the original arguments (including SSH selection) but never contacts the worker.
It refuses changed output or corrupt records. If only intent survives, the
command reports `uncertain` and refuses replay. Inspect the original job;
do not bypass that protection by deleting records or changing IDs/directories.
These files stay local until intentionally removed; they are not encrypted.
`verified` means matching content, not project approval or GPU admission.

`fleet_media.py` accepts only canonical synthetic-silence requests (100–1,000 ms,
mono 16 kHz PCM). It cannot accept project files, URLs or arbitrary ffmpeg
arguments. `fleet_media_transport.py` runs this fixed worker locally or on a
separately allowlisted SSH alias, using existing tools without installation.
The result is byte-bounded and checked against the exact expected synthetic
WAV, request identity, size and hash before `fleet_artifact.py` publishes it in
an existing private output directory without overwriting any destination.

Transport timeouts/disconnects are uncertain, not proof of remote termination;
there are no automatic retries or durable remote job deduplication. A failed
directory sync after publication can leave a complete artifact despite an
error. Inspect it rather than deleting or blindly re-running. This is a CPU
media experiment, not a GPU-owner adapter or a general artifact service.

Isolated unit checks (the extra environment flag opts into real local CPU
ffmpeg as well as mocked failures):

```sh
CESAR_TEST_MEDIA=1 python3 -B -m unittest discover -s tests -p 'test_fleet_media*.py' -b
python3 -B -m unittest discover -s tests -p 'test_fleet_artifact*.py' -b
CESAR_TEST_MEDIA=1 python3 -B -m unittest discover -s tests -p test_fleet_workflow.py -b
```

Both the local and `rtx-3080` checks returned and verified a 3,244-byte WAV.
For an explicitly approved host, the disposable round-trip fixture streams
trusted worker source and a synthetic request, returns/verifies a small WAV,
checks overwrite refusal and removes the controller's temporary output. It
performs no installation or production-asset staging. Example for the already
approved host; do not treat this as permission to contact other aliases:

```sh
python3 -B tests/fixtures/fleet_media_roundtrip.py --ssh rtx-3080 --allow-host rtx-3080
```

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

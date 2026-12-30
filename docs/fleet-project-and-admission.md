# Fleet project handoff, concurrent media and admission boundary

## Project integration without replacing project gates

`fleet.py media h3-project --project-root /absolute/project` checks only the
reviewed script set, runtime script and custom H3 VAE handler. It does not
import the project, read production assets, probe a GPU or run `--validate-only`.
The compatibility check passed against the read-only `music-ai-1` reference.
The supported gate bundle is
`b2d5533d2182c3501f9d9c0ddaab60b98dcba6a9b238425bfb0ec14c6620048d`.
The supported custom handler is
`dbe5698db0a1bb7c4848499e65acace90913c73050267d2de3bcedc7c5bc3bc6`.
These are reviewed local-code pins, not a guarantee for other projects or future
upstream revisions. The mount alias resolves to an exact target in the launch
digest; the project still selects its own runtime. No silent `mt` VAE replacement.

An explicit **local motion** handoff has this shape:

```json
{
  "version": 1, "job": "new-motion-001", "song": "approved-song",
  "gpu": "GPU-EXACT-UUID", "settings": "scratchpad/approved-queue.json",
  "output": "scratchpad/new-output", "lock": "scratchpad/cesar/audio-lock-1.json",
  "previs_id": "CURRENT_APPROVED_64_CHARACTER_SELECTION_DIGEST",
  "config": "/absolute/existing/vendor-config-directory",
  "lora_config": "/absolute/existing/lora.json", "cpu_workers": 0,
  "proof_manifest": "scratchpad/approved-proof.json",
  "shot_cards": "scratchpad/approved-cards.json"
}
```

All queue, lock, proof, cards and output paths are relative to the named song.
Proof/cards are optional at the wrapper boundary, but mandatory whenever the
project gate requires them. Selection, proof and identity decisions must already
exist; Fleet must not manufacture them. Use an existing private state directory:

```sh
python3 -B "$tools/fleet.py" media h3-project --project-root "$project" \
  --request "$handoff" --state-dir "$private_state"
# After project approval, on its independently cleared GPU only:
# repeat with --apply --expect-sha256 "$reviewed_request_digest"
# --resume reads the saved runner return only, never launches.
```

The approved digest binds the handoff, gate/runtime pins, resolved runtime,
interpreter, queue, lock, production state, optional proof/cards and configuration
files. A private intent precedes one call to the project's actual
`run_h3_queue.py`. The runner retains lock, selection, handoff, stage, shot,
identity, output, proof/scale, ownership and post-dry-run rechecks. Fleet never
calls WanGP directly on this path and never unloads models. The initial bridge
requires one observed free GPU; it is not a multi-GPU project adapter.

A zero return is labelled **`runner_returned`**, never settled or creatively
approved. The vendor queue can fail in ways the project wrapper does not report
as a nonzero exit: examine project logs, receipts and outputs. Missing or failed
returns remain uncertain. No automatic retry, failover, timeout cancellation,
output relocation or original-state deletion. The foreground caller must remain
available until the project exits; if interrupted, do not kill unrelated work or
assume its child stopped. Logs retain potentially sensitive text privately.

### Tests

Seven isolated wrapper tests cover preview, no replay, lost return, changed
inputs, pin confirmation, GPU occupancy and exact gate argument forwarding.
An opt-in Bubblewrap fixture uses copies of the real reviewed project scripts,
not the production state. It exposes no network, host GPU devices, private home,
checkpoints or creative assets. Six subprocess cases exercise actual project
lock/selection/proof/identity gates and the post-validation ownership and queue
drift rechecks. Only the inventory and vendor runtime are synthetic. This is
an integration test, **not** a production profile or creative qualification.

```sh
CESAR_TEST_H3_PROJECT=/absolute/read-only/reference \
  python3 -B -m unittest discover -s tests -p test_fleet_h3_project.py -b
```

## Parallel direct ACE dispatch

`fleet.py media ace-wave` dispatches at most four independent approved jobs to
fixed, distinct operator-declared GPU routes. It is not automatic placement or
exclusive admission: the operator prepares each endpoint independently first.
Each endpoint's exact loaded-model inventory is checked by `ace-generate`.
No model controls, SSH transfers, queue reshuffling or paid fallback are added.

```json
{
  "version": 1, "wave": "new-music-wave",
  "jobs": [
    {"job": "left", "endpoint": "approved-a", "model": "exact-model"},
    {"job": "right", "endpoint": "approved-b", "model": "exact-model"}
  ]
}
```

Place `left.json` and `right.json` next to the manifest, each in the existing
restricted ACE generation format. Use distinct job names in the chosen state
and output directories. Preview is offline:

```sh
python3 -B "$tools/fleet.py" media ace-wave --manifest "$manifest" \
  --allow-endpoint approved-a --allow-endpoint approved-b \
  --state-dir "$private_state" --output-dir "$private_outputs"
# --apply --expect-sha256 "$reviewed_request_digest" submits each at most once.
# --resume verifies saved local files or collects known tasks; never submits.
```

The wave digest pins the endpoint identities, request bodies, job names and
output directory. Each leg rechecks its pin at dispatch and uses its own
write-ahead submission intent. A failed leg does not cancel, replay or replace
another. If the controller dies before a leg is submitted, resume does not
submit it. Completed file receipts allow local-only resume; existing or partially
published files without a matching wave receipt require manual review. Preserve
them rather than replacing or resubmitting. Output hashes are local integrity,
not backend terminal or GPU-release evidence.

A two-server loopback barrier test proves that submissions actually overlap and
that collection/resume preserves independent outcomes. It does **not** prove
physical GPU concurrency by itself. After the user paused other workloads and
explicitly approved the 5070 Ti, a [real two-GPU trial](fleet-parallel-live.json)
passed on 5070 Ti and 3080: fourteen overlapping running-task observations with
each server PID on its pinned GPU, two verified 30-second WAVs, no-replay resume,
own-server cleanup and restoration of both original inference models. Herdr was
preserved. This is a manual test window, not blanket permission to interrupt
future production workloads. The 2060 remains inference-only.

## Strata admission research and experimental guards

Read-only `/v1/telemetry` on the 3080 reports a stable instance ID and admission
counts. The installed 3080 server source is version 0.1.69, SHA-256
`b1a4af43f5704d7d85831040200b12002cca3ba42a39f511e756ec60ddea2a7e`.
The local 0.1.90 reference server source is
`c9625be61ee43e57b9abbdfba3d2d95963a37b98a0111017664880e57c282989`.
Source inspection is not attestation that a running process imported those bytes.

`Service.ensure_loaded()` provides `before_load` with `before_load_strict` and
`before_load_ignore_failure`. With strict true and ignore-failure false, a hook
refusal prevents engine restart. But **an already loaded engine bypasses the
hook**. Source-level tests compile only this method against synthetic engine
objects and run the real Fleet hook subprocess. Both installed source revisions
passed refusal, single-use restore and loaded-bypass tests. No Strata package
was imported, service restarted or configuration changed by these tests.

`fleet_strata_guard.py` is an **undeployed prototype**:

- `exclusive_window` holds the same cooperative GPU lock as the gateway, refuses
  existing tickets and keeps the private ledger separate from legacy state.
- Optional gateway `--strata-window-dir` checks `restored` under the admission
  lock, rejecting partial windows even after the supervising process dies.
  It permits a rotated worker only under the originally pinned listener/binary.
- The strict load hook rejects missing, partial or uncertain window state.
  An active original writer at `restore_intent` can create a single-use permit
  bound to the log head and service PID/start ticks. It expires with the writer's
  fd lock and cannot be recreated after a consumed or abandoned attempt.
- `require_quiet` checks the instance, no omitted requests, no admissions and
  no queued/active work. Strata may report optional waiting count as null; this
  does not replace the explicit zero admissions and empty request list.

These pieces are not connected to a deployed window manager. They do not block
raw direct requests to an already-loaded Strata endpoint, other accounts,
other schedulers, or another GPU process. The hook does not hold a lease through
the full reload; ingress exclusion and backend settlement remain indispensable.
A valid same-UID attacker can rewrite logs; rollback/power-loss protection is
not qualified. No automatic recovery or blanket media authorization exists.

### Native service admission: subsequent approved deployment

The user approved 3080 service maintenance after the prototype work above.
A separate **native** adapter, not the optional proxy or load hook, now wraps
the existing Strata HTTP handlers and engine-start path. It covers loaded
inference, model-control aliases and startup while preserving the endpoint,
key, model and original package. [Live native evidence](fleet-native-live.json)
records a complete managed H3 window, refused late inference/reload requests,
artifact verification, exact restoration and reopened inference. The review
found several races before activation; fixes have deterministic regressions.

`media h3-window` uses one-use capabilities held by its live window writer and
snapshots its approved text-only request before control operations. Resume reads
saved evidence only. It is not a production queue adapter or a replacement for
this project's custom VAE, source locks or identity/stage/shot gates.

### Remaining operational decisions

1. Keep the native 3080 service deployment within its reviewed scope. It covers
   that listener, not arbitrary GPU processes, other services or other hosts.
   Extending enforcement or changing credentials/firewall/boot policies still
   requires explicit review; an additive proxy alone is not exclusive authority.
2. Concurrent success is now live-qualified on 5070 Ti and 3080. Any destructive
   cancellation/crash tests or deployment must have a separately reviewed plan
   using disposable services and explicit workload ownership.
3. Approve a target-project migration and selected production profile after
   integration review. No project assets have been copied or remote paths guessed.

The two-GPU trial closes concurrent generation/collection, and the native live
trial closes the scoped 3080 H3 admission/window gate. Neither qualifies generic
uncertain-work recovery, all-host scheduling or unapproved production profiles.
The bounded release is usable; broader autonomous rollout remains gated.

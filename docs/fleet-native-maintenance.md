# Native Strata admission and model windows

## Supported contract

The native adapter protects one reviewed Strata HTTP service under a trusted
local account. It is not an all-process GPU owner or automatic recovery system.
The exact-version transformer in `fleet_strata_patch.py` refuses unknown or
already-patched source. Do not apply it to a different vendor revision or
silently bypass the source pin.

The adapter:

- Holds shared request leases through handler completion; records a closed
  window before draining those leases exclusively.
- Rejects new model-affecting HTTP requests while closed, including loaded
  inference, image generation, settings and model-control aliases.
- Keeps the existing service authentication. Only a live writer can issue
  single-use unload/load capabilities bound to the log head and gate instance.
  Closing the writer revokes outstanding permits before releasing its lease.
- Checks window state before engine construction at startup. Unleased automatic
  reloads are refused; startup holds a lease until the HTTP listener starts.
- Separates terminal media evidence, GPU release, exact prior-model readiness
  and reopened admission. Unknown outcomes never authorize replay or restoration.

The optional gateway and strict `before_load` prototype in `fleet_strata_guard.py`
are different integrations. A load hook alone cannot block already-loaded
inference. Do not call an additive proxy host-wide enforcement when clients can
still reach an unguarded backend.

## Deployment and rollback

Installing tools does not deploy or restart Strata. A service change requires
explicit owner approval and a private plan covering the exact listener,
interpreter, saved profile/model, source pins, credentials, GPU and ledger.

1. Inspect live work and readiness; do not interrupt unrelated clients or GPUs.
2. Stage a separate versioned copy of the reviewed control source. Retain the
   original package and exact launch. Never overwrite system dependencies or
   credentials as part of discovery or qualification.
3. Bind the native gate to one stable private ledger and physical GPU. A cloned
   ledger, different HOME or new state directory is not a recovery mechanism.
4. Test the candidate with disposable services before an approved takeover.
   Verify unchanged endpoint/authentication/model, rejection during a window,
   complete drain, one-shot media execution, release, restoration and reopening.
5. Preserve private launch/rollback records. Future approved starts must use the
   guarded entry point and verified environment, not the unguarded original.
   Do not install an automatic restart/boot policy unless separately qualified.

A missing process is not the same as a permission error, malformed observation
or unchanged listener. Do not launch a competing model when shutdown is unknown.
A live replacement that fails readiness may have accepted work; keep it for
explicit admission/settlement reconciliation instead of killing it blindly.
Even if a replacement exited, verify its resources and all relevant work are
settled before restoring the original launch. Never roll back over uncertain
media execution.

Private state assumes a trusted account: deliberate rewriting or rollback,
hostile-same-UID access and physical power loss are not covered. Preserve old
installed snapshots and their state schemas during repository upgrades.

## H3 window command

`media h3-window` is an owning-host, **loaded-prior-model and text-only** workflow.
It refuses an originally unloaded model rather than loading it as a side effect.
It is not a replacement for a production project's reference-bearing queue.

Privately supply the existing API key and owning **loopback** origin through
`CESAR_STRATA_KEY` / `CESAR_STRATA_URL`, or explicitly name alternate environment
variables. Never echo or persist credentials. Use existing private state/output
directories and the exact configured ledger.

```sh
python3 -B "$tools/fleet.py" media h3-window \
  --runtime "$reviewed_wangp_runtime" --script-sha256 "$approved_wgp_sha256" \
  --gpu "$approved_gpu_uuid" --model "$exact_loaded_strata_model" \
  --job new-h3-job --request "$approved_text_only_request" \
  --state-dir "$private_state" --output-dir "$private_output" \
  --ledger "$configured_native_ledger"
# After review: repeat with --apply --expect-sha256 "$request_digest"
# --resume: saved-result verification only; no model control or new submission.
```

Preview is offline. The approved digest binds the request and window parameters;
the canonical request is privately snapshotted before controls. The default
restore floor is 15,640 MiB; review requirements for the actual model/device.
A completed receipt is historical evidence, not proof of current availability.
`cesar_window_blocked` is intentional: do not evade it by changing endpoints,
forcing a reload, deleting state or assigning uncertain work to another GPU.

Inspect without mutating:

```sh
python3 -B "$tools/fleet.py" media window-status \
  --state-dir "$configured_native_ledger" --gpu "$approved_gpu_uuid"
```

There is no general force-clear or automatic uncertain-work recovery command.

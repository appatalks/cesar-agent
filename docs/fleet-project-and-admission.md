# Project H3 handoff and concurrent ACE dispatch

## Preserve the project's runner

`fleet.py media h3-project --project-root /absolute/project` checks only the
reviewed script set, runtime script and custom H3 VAE handler. It does not
import the project, read production assets, probe a GPU or run `--validate-only`.
The supported compatibility hashes are enforced by `fleet_h3_project.py`; a
different project/revision requires review, not a pin override or silent fallback.

The wrapper delegates to the project's actual `run_h3_queue.py`. It does not
replace lock, selection, handoff, stage, shot, identity, proof/scale, ownership,
output or post-dry-run checks. Preserve custom VAE selections, including `mt`;
an upstream-only runtime is not automatically equivalent.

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

Queue, lock, proof, cards and output paths are relative to the named song.
Proof/cards are optional at the wrapper boundary, but mandatory whenever the
project requires them. Existing creative decisions must already be approved;
Fleet must not manufacture them. Use an existing private state directory:

```sh
python3 -B "$tools/fleet.py" media h3-project --project-root "$project" \
  --request "$handoff" --state-dir "$private_state"
# After approval, on its independently cleared GPU only:
# repeat with --apply --expect-sha256 "$reviewed_request_digest"
# --resume reads the saved runner return only; it never launches.
```

The digest binds the handoff, gate/runtime pins, resolved runtime/interpreter,
queue, lock, production state, optional proof/cards and configuration files.
A private intent precedes one call to the project's runner. The initial bridge
requires one observed free GPU; it never unloads models, uploads assets or
rewrites project state to force authorization.

A zero return is **`runner_returned`**, not backend settlement or artistic
acceptance. Examine the project's logs, receipts and actual outputs. Missing or
failed returns remain uncertain. No automatic retry, failover, timeout
cancellation or output relocation is added. The caller must remain available
until the runner exits. If interrupted, do not assume its child stopped or
kill unrelated work. Private logs may contain sensitive project text.

The opt-in project integration test copies reviewed source into a disposable
namespace with synthetic song/identity state. It exposes no host GPU, private
home, production assets or network. It exercises real gates around a synthetic
inventory and renderer; it is not live production-profile qualification.

## Parallel direct ACE dispatch

`fleet.py media ace-wave` dispatches at most four independent approved jobs to
fixed, distinct operator-declared GPU routes. It is not automatic placement or
exclusive admission: prepare and approve each endpoint independently first.
Each endpoint's exact loaded-model inventory is checked by `ace-generate`.

```json
{
  "version": 1, "wave": "new-music-wave",
  "jobs": [
    {"job": "left", "endpoint": "approved-a", "model": "exact-model"},
    {"job": "right", "endpoint": "approved-b", "model": "exact-model"}
  ]
}
```

Place `left.json` and `right.json` next to the manifest in the restricted ACE
request format. Use distinct job names in the chosen state/output directories.
Preview is offline:

```sh
python3 -B "$tools/fleet.py" media ace-wave --manifest "$manifest" \
  --allow-endpoint approved-a --allow-endpoint approved-b \
  --state-dir "$private_state" --output-dir "$private_outputs"
# --apply --expect-sha256 "$reviewed_request_digest" submits each at most once.
# --resume verifies saved files or collects known tasks; never submits.
```

The digest pins endpoint identities, request bodies, jobs and output directory.
Each leg rechecks its pin at dispatch and owns a separate submission intent.
A failed leg never cancels, replaces or replays another. If the controller dies
before a leg is submitted, resume does not submit it. Completed file receipts
allow local-only verification. Existing or partially published files without a
matching receipt require manual review, not replacement or resubmission.

No model controls, SSH transfers, queue reshuffling or paid fallback are added.
Hashes are local integrity checks, not backend terminal or GPU-release evidence.
Concurrent success does not establish cancellation, crash recovery or creative
acceptance. Loopback regression tests verify overlapping submissions and
independent collection; they are not physical-device proof.

## Service admission is a separate capability

For the exact native Strata integration and `media h3-window`, follow the
[native service runbook](fleet-native-maintenance.md). The text-only H3 window
must not substitute for a project's reference-bearing production queue. A
service gate cannot exclude arbitrary GPU processes or grant project approval.
See the [release scope and checklist](fleet-release-checklist.md) before rollout.

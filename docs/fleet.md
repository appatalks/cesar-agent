# CESAR Fleet

Fleet provides explicit inference routing, GPU placement previews and bounded
media workflows. It does not grant project permissions, creative approval or
ownership of unrelated workloads.

## Commands and access levels

Use `python3 -B skills/cesar-hybrid/scripts/fleet.py --help` from a reviewed
checkout, or the exact path of a verified tools snapshot.

| Capability | Entry point | Boundary |
| --- | --- | --- |
| GPU observation | `discover`, `add` | Read-only discovery; registration requires `--apply`. SSH is optional host access, not authority. |
| Dedicated endpoint mapping | `bind-endpoint`, `plan --endpoint` | Operator-declared endpoint/model/GPU mapping, not proof of backend dispatch or settlement. |
| Multi-GPU placement | `plan-batch` | Advisory only; no reservations, model unloading, replay or implicit fallback. |
| WAV inspection | `media inspect-wav` | Local read-only measurements; technical integrity, not artistic acceptance. |
| CPU audio | `media silence` | Explicit bounded generation and verified artifact return. |
| ACE observation/retrieval | `media ace-status`, `media ace-fetch` | Existing tasks only; query status is not proof of GPU release. |
| ACE generation | `media ace-generate`, `media ace-wave` | Private intent before submission, exact model inventory, fixed approved endpoints, no uncertain replay. |
| Direct H3 | `media h3-generate` | Restricted text-only request on an independently prepared local GPU/runtime. |
| Project H3 handoff | `media h3-project` | Invokes the reviewed project's existing runner; preserves its gates and selected profile. |
| Guarded H3 window | `media h3-window` | Requires the installed native Strata adapter, owning-host access and explicit approved digest. |
| Window inspection | `media window-status` | Read-only evidence; neither an idle sample nor a completed historical record grants admission. |
| Pi integration | `/cesar-routes`, optional gateway | Inspect exact pins without changing the parent model; endpoint-only inference needs no SSH. |

See the [operator commands](../skills/cesar-hybrid/references/operator.md#gpu-fleet-preview),
[project/wave contracts](fleet-project-and-admission.md),
[native service integration](fleet-native-maintenance.md) and
[release checklist](fleet-release-checklist.md).

## Safety and recovery

- Preview is the default for media workflows. Apply only after reviewing the
  exact model, request, endpoint, output scope and resource ownership.
- Keep the same state directory and job identity. A lost reply is not permission
  to submit a replacement or move uncertain work to another GPU.
- Stop acknowledgement, client disconnect, process exit, backend terminal state,
  resource release and model readiness are separate observations.
- Downloads are bounded, checked and published without replacing files. A local
  digest does not prove server authenticity or approve a creative result.
- Private directories and filesystem checks assume a trusted account. They are
  not hostile-same-UID isolation, encryption or power-loss guarantees. Retained
  request text, staging and logs require an operator-managed retention policy.
- The native service adapter governs its reviewed Strata listener. It does not
  exclude arbitrary GPU processes, other services or independently configured
  hosts. Missing or conflicting evidence stays fenced.
- Production projects remain authoritative for locks, selections, source assets,
  identity, stage/proof/shot gates, output ownership and approved custom VAEs.
  A direct text-only request must never replace a gated production queue.
- Historical experimental owner state may still exist on a host. Legacy commands
  continue to refuse owner-managed directories; do not delete their markers to
  bypass a fence. Preserve the original installed version for recovery.

## Installation and upgrades

`install_fleet.py` copies an explicit production module allowlist to a private,
content-addressed `tools-...` directory. Preview first, then apply with the full
approved digest. It does not select a version, edit providers/projects, install
engines or activate services. Existing snapshots remain intact for rollback.

```sh
python3 -B skills/cesar-hybrid/scripts/install_fleet.py "$private_tools_store"
# After reviewing the preview:
python3 -B skills/cesar-hybrid/scripts/install_fleet.py "$private_tools_store" \
  --apply --expect-sha256 "$approved_digest"
```

Use the exact directory printed by the installer, not a latest-version glob.
Keep `-B` to avoid adding bytecode to immutable tool snapshots. Do not copy new
modules over a running service's pinned snapshot or remove its original launch,
private ledger, task receipts or rollback records. The native adapter is a
separately reviewed deployment, not an installer side effect.

## Verification

Regression tests stay in the repository because they protect shipped behavior.
They cover protocol parsing, pins, publication, request drift, no-replay resume,
admission/drain races, capability expiry, project gate handoff and upgrades.
Fixtures under `tests/fixtures/` support these tests; they are not installed.

```sh
python3 -B -m unittest discover -s tests -b
node --test tests/test_fleet_pi.mjs
ruff check --no-cache skills/cesar-hybrid/scripts/fleet*.py \
  skills/cesar-hybrid/scripts/install_fleet.py tests/*fleet*.py tests/fixtures/*.py
ruff format --no-cache --check skills/cesar-hybrid/scripts/fleet*.py \
  skills/cesar-hybrid/scripts/install_fleet.py tests/*fleet*.py tests/fixtures/*.py
git diff --check
```

Optional integration tests require explicit trusted dependencies:

- `CESAR_TEST_MEDIA=1`: local media tool checks with synthetic files.
- `CESAR_TEST_PI=1`, `CESAR_TEST_PI_MODULES` and `CESAR_TEST_PI_SUBAGENTS`: installed
  Pi/extension checks in disposable contexts; namespace tests have no host fallback.
- `CESAR_TEST_H3_PROJECT`: reviewed read-only project reference; real gate code
  is copied into a disposable namespace with synthetic state, not production assets.
- `CESAR_TEST_STRATA_SOURCE` / `CESAR_TEST_NATIVE_STRATA_SOURCE`: exact reviewed
  vendor source seams compiled against doubles, never a real engine launch.

## Repository scope

Only supported tooling, regression tests and current operator/developer docs
belong in the production tree. Experimental owners/mock engines, scheduling
simulators, historical handoffs, one-off live supervisors and session evidence
are not runtime dependencies and are not distributed by the installer.

Keep local experiments and qualification captures under `/.local-only/` (ignored).
Do not put credentials, private endpoint addresses, project assets or model
weights in Git. Earlier development material remains recoverable from Git
history; it is not an instruction to deploy an experimental service.

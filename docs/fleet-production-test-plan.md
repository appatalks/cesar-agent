# Remaining production-test approval and execution plan

**Update:** the user subsequently approved 3080 maintenance and conditional
keep/commit/push. The [native service and H3 window](fleet-native-live.json) passed
live qualification. The plan below records the earlier gates and the remaining
broader recovery/project requirements; it is not an executable migration script.
The user has made the 5070 Ti, 3080 and 2060 available for testing and authorized
Astra review. That enables bounded synthetic work; it does not identify an
approved production selection or authorize changing existing services/credentials.

## Evidence already complete

- [Three pinned inference routes](fleet-three-route-live.json): concurrent raw
  JSON, SSE and installed Pi SDK requests; nine bounded requests, no retry, same
  loaded models and ready/empty instances afterward.
- [5070 Ti + 3080 real media](fleet-parallel-live.json): concurrent synthetic
  ACE generation, verified WAV return, saved-result resume, own-server cleanup
  and restoration of both exact Strata pins. The Herdr process was preserved.
- [H3 listener-bound restoration](fleet-listener-qualification.json): pinned
  technical render and no-launch resume; rotated worker accepted only under the
  original listener and executable, no manual reconciliation needed.
- Real project code tested in a disposable namespace with synthetic state,
  without replacing its lock/selection/stage/identity/proof/ownership gates.
- Source-seam hook tests plus private-state crash/uncertainty tests. These are
  not production service or physical power-loss evidence.

The 2060 now responds normally. It reports 6 GiB VRAM, below the current H3
profile's 13,000 MiB floor. Keep it as a pinned inference/review lane unless a
separate media profile and host access are explicitly selected and qualified.
Do not unload it, invent host access, or substitute models merely to obtain a
three-media-GPU result. Astra reviews; it is not an extra media GPU.

## Gate 1: service/ingress maintenance approval

Before any mutation, record a concrete per-host plan privately:

1. Enumerate the authorized inference clients and independent GPU schedulers.
   Select the exact service instance, current model and runtime, control owner,
   backend settlement contract and recovery ledger. Do not inspect unrelated
   private configuration or assume all callers use CESAR.
2. Select the enforcement mechanism. The current optional proxy is not sufficient
   if direct clients can still reach the loaded backend. The strict load hook
   protects starts, not loaded inference. A real ingress/admission boundary must
   cover both, including auto-reload and legacy tools. If the service cannot
   supply that contract, propose an isolated managed service rather than silently
   patching or replacing the running one.
3. Present exact affected files/listeners/clients, maintenance order, rollback
   artifacts and health checks for approval. Do not rotate credentials, open a
   network listener, edit firewall rules or restart either service by assumption.
4. Qualify one host first. A newly approved barrier must reject late requests
   before backend execution, drain already admitted work, bind the prior model,
   unload, execute one authorized job, prove terminal state and resource release,
   restore the same model and only then reopen admission.
5. Repeat on the other approved media host, then test distinct-GPU concurrency.
   Keep the 2060 available for review. Never fail over an uncertain task.

## Gate 2: disposable-service recovery qualification

Before fault injection, publish a bounded matrix with ownership and cleanup:

| Fault | Required outcome |
| --- | --- |
| Rejected request before dispatch | No media launch; independent jobs unaffected |
| Lost submission reply after acceptance | Durable uncertainty; no replay or reassignment |
| Controller death after launch intent | Backend may continue; state stays fenced |
| Client disconnect during render | Not treated as task termination or resource release |
| Own backend exits without terminal evidence | Unknown; no automatic inference restore |
| Stop acknowledged before work ends | Still active/fenced until matching terminal and release |
| Lost restore reply or failed readiness | No second load; fence and inspect matching state |
| One GPU fails while another finishes | Preserve completed artifact and independent receipt |

Use only isolated services, private scratch state and synthetic inputs. Do not
kill a user's Strata/ACE/WanGP process or restart production to test recovery.
After unknown execution, preserve all evidence. Cleanup cannot be inferred from
absence of a PID alone. Power-loss testing needs a separate disposable machine
and storage plan; a process crash is not that test.

## Gate 3: selected project profile

The operator must select the target project and an existing approved profile,
input selection/lock and output scope. First exercise equivalent synthetic
fixtures without touching project state; then obtain permission for the live
project run. Preserve the project's custom VAE, stages, identity receipts,
creative selections and source assets. A technical renderer success is not
creative approval. No automatic upload or asset relocation.

## Acceptance and release

Run the full opt-in suite and repeat independent review against the exact final
snapshot after approved service/project changes. Record each test as passed,
failed, blocked or not run. Astra's earlier broad release review blocked
unattended rollout; subsequent targeted reviews and live tests now qualify the
scoped native 3080 H3 window. General recovery and unapproved production profiles
remain excluded. The user separately authorized keeping the tested service and
committing/pushing after checks; compute availability alone was not that approval.

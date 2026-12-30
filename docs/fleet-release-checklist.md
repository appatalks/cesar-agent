# Fleet release checklist and supported scope

Fleet is a bounded production toolset, not universal autonomous GPU management.
Keep this checklist about shipped contracts and current release requirements;
store per-session transcripts, live-run reports and experiments outside Git.

## Supported workflows

- Pinned inference and optional Pi integration without requiring SSH.
- Read-only GPU discovery, explicit endpoint declarations and advisory placement.
- Local WAV inspection and bounded CPU media generation/return.
- Direct ACE submission, observation, verified WAV retrieval and concurrent waves
  on distinct approved endpoints. Resume never submits unknown or missing work.
- Restricted local H3 generation, verified video return and saved-result resume.
- Handoff to a reviewed project's existing H3 runner, preserving its gates,
  custom profile and ownership policy. A wrapper return is not backend settlement.
- Native Strata HTTP admission and one-shot loaded-model H3 windows on the
  exact reviewed service integration. Unknown control or execution stays fenced.
- Content-addressed tools snapshots, explicit digest approval and no implicit
  activation or overwrite of existing configurations.

## Qualification baseline

The original bounded Fleet release qualified three pinned GPU inference routes
(JSON, SSE and Pi SDK), concurrent ACE generation/collection on two physical
GPUs, and a native-gated H3 window with late inference/reload refusal, artifact
verification, exact-model restoration and reopened inference. Those are technical
results, not creative acceptance or qualification of every production profile.

Project handoff tests use real gate code in a disposable namespace with synthetic
state. No live production project assets or custom-VAE profile were exercised by
that integration test. Regression tests remain in the repository; archived
experiments and one-off qualification supervisors are not installed or shipped.

## Before publishing a code change

- [ ] Run applicable regression tests, including native gate/window, no-replay,
  corruption/publication, protocol, matching, project handoff and installer tests.
- [ ] Run the optional Pi/media/vendor/project checks when those integrations
  are affected; distinguish not-run cases from passing cases.
- [ ] Check lint, formatting, JSON, whitespace and documentation links.
- [ ] Inspect the diff for credentials, private endpoints, assets and accidental
  session artifacts. Review dependencies added to the installer allowlist.
- [ ] Confirm the installer includes no experimental modules or test fixtures,
  and that upgrade/reapply preserves existing snapshots and customizations.
- [ ] Independently review material safety changes and verify regressions for
  the findings before accepting the milestone.
- [ ] Obtain explicit commit/push approval; production project deployment is a
  separate permission, not a side effect of updating this repository.

## Before a service or production-project rollout

- [ ] Approve the exact change, current workload ownership and rollback plan.
- [ ] Pin the target runtime/service/model/device, credentials mechanism and
  stable private state. Never infer authority from an endpoint or SSH login.
- [ ] Preserve all relevant clients and project lock/selection/identity/stage/
  proof/shot/output gates; do not silently substitute models or custom VAEs.
- [ ] Qualify source changes on disposable services before touching a live one.
- [ ] Verify admission, drain, one-shot execution, terminal evidence, resource
  release, exact prior state and reopening against the target service.
- [ ] Keep uncertain work fenced. A stop acknowledgement or successful artifact
  download alone is not permission to release resources or restore a model.
- [ ] Record live evidence privately, retaining the original installed versions
  and receipts. Do not copy private state into the repository.

## Excluded guarantees

No blanket ownership of arbitrary GPU programs or other services; no hostile-user
isolation, power-loss guarantee or general automatic recovery of uncertainty.
The native window currently supports a loaded prior model and a restricted H3
request. Actual film productions remain governed by their selected profiles,
approval gates and creative review. Destructive recovery and boot-time restart
policies require their own qualification.

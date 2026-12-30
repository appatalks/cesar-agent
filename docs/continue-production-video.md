# Continue the current production video with the Fleet update

Copy the prompt below into the **existing production project**, with Astra as
the supervisor. Use the CESAR commit identified in the release reply. This
prompt does not authorize changing a film's approved creative selections or
bypassing its gates.

```text
Continue my current production video from its actual saved checkpoint, using
the reviewed CESAR Fleet update. Do not start a new production or redo completed
work merely to exercise new tools.

First read this project's instructions, current production handoff/checkpoint,
active audio lock, selected direction/previs, approved frames and identity
receipts, completed takes and outstanding review notes. Determine the exact
next incomplete approved task. If more than one production is active or the
current selection is ambiguous, ask me one targeted question; do not choose by
file timestamp. Preserve all existing work and customizations.

Use a separate checkout of the CESAR revision named in the release reply.
Read docs/continue-production-video.md, docs/fleet-release-checklist.md,
docs/fleet-native-live.json and the operator guide. Verify installed tools and
project compatibility without changing project files. Do not automatically
replace agent definitions, rewrite routing, restart services, rotate credentials
or overwrite custom project scripts. Installer previews are not updates by
themselves; report any proposed project edits before applying them.

Keep Astra as Supervisor: plan the next small milestone, delegate bounded work,
review actual evidence and decide whether the milestone passed. Use approved,
exact GPU inference pins, with RTX 3080 for implementation/planning and RTX 2060
for independent review when available. Check the current loaded/registered pins
instead of inventing model names. Keep endpoint-only inference usable without
SSH. If a route is unavailable, report it rather than silently changing model
or using a paid fallback. Use media/vision inputs only where genuinely supported;
metadata or a text description is not a visual review of a shot.

The local RTX 5070 Ti and remote RTX 3080 have passed concurrent synthetic ACE
music generation/collection. All three inference routes passed JSON, SSE and Pi
SDK checks. The 2060 reports 6 GiB VRAM: do not send the current 13,000 MiB H3
profile there or silently substitute a smaller model.

The 3080's existing Strata endpoint now has a native service-level admission
barrier. An approved h3-window call can drain that service, unload its exact
loaded model, run one restricted text-only H3 job, verify the result, restore
the same model and reopen inference. This is NOT a replacement for this film's
production queue, references, soundtrack guides, custom VAE, identity adapter,
selection/stage/proof/shot gates or creative approvals. Do not route a production
queue through the ungated text-only generator just because it is convenient.

For the current film, continue using its authoritative run_h3_queue.py and
existing GPU ownership/window policy. Fleet h3-project may hand off to that
runner only if its pinned compatibility check passes and the original project
approvals remain valid. A wrapper return is not backend settlement or artistic
acceptance. If the profile is not yet qualified remotely, keep it on its approved
host; do not copy sensitive assets to another machine or substitute the upstream
VAE. In particular, preserve any selected custom mt VAE.

Before GPU work, inspect occupancy and ownership. Availability during the earlier
qualification is not standing permission to interrupt another session. Run at
most one exclusive media job per GPU unless that exact sharing arrangement has
been qualified. Independent approved jobs may run on different eligible GPUs.
The 3080 barrier protects its Strata service, not arbitrary GPU programs; the
other services have not been silently converted to managed hosts.

During a native window, cesar_window_blocked is an intentional refusal. Do not
bypass it with another endpoint, force a reload or retry uncertain work elsewhere.
If a submission or completion is uncertain, preserve the intent, task receipt,
logs and outputs. Resume only from matching saved evidence; never delete state
or change job IDs merely to force another render. A stop acknowledgement or
process exit is not sufficient GPU-release evidence.

Do not regenerate or replace the locked soundtrack to demonstrate ACE support.
Use ace-wave only if the current approved task genuinely needs independent new
music jobs and the endpoints/GPUs have been independently prepared and approved.
Use synthetic test inputs only for diagnostics; do not mix them with film assets.

For the next approved milestone, record the exact inputs, model/runtime/VAE,
seed, job identity and output path. Verify outputs and hashes, inspect actual
frames/motion/audio as appropriate, and preserve the existing creative review
and acceptance gates. Reuse valid completed takes. Stop at an unresolved gate
rather than modifying a lock, selection, proof or reference to make it pass.

Begin by reporting: (1) the current checkpoint, (2) what is already complete,
(3) the next approved task, (4) the chosen host/GPU and why it is eligible, and
(5) any missing permission or compatibility check. Then continue the approved
work within the existing project rules. Do not commit or push this production
project unless I explicitly request it.
```

## Important scope

The update provides usable direct media workflows, project-preserving handoff,
parallel ACE dispatch and a live-qualified native H3 window on the 3080. It does
not certify arbitrary production profiles, automatic recovery of unknown jobs,
hostile-user isolation, power-loss durability or creative acceptance. The
existing production project remains authoritative for its actual film.

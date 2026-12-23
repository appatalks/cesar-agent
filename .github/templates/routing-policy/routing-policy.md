---
name: routing-policy
kind: prompt-fragment
status: active
---

# Routing policy template

Copy the block below into the project's supervisor prompt (for Pi:
`.pi/prompts/cesar.md`; for other hosts: the equivalent supervisor
definition), replacing every `<placeholder>` with the deployment's lane
names and model IDs, then delete this header. Keep the router probe
(`skills/cesar-hybrid/scripts/model_router.py`, or a project copy) as the
availability source: the template states policy, the probe reports what is
up, and the driving model owns the decision. Re-check the matrix and the
window protocol in `skills/cesar-hybrid/references/gpu-media-windows.md`
whenever lanes change.

---

Route through the recorded lane policy exactly. The driving parent is
`<driving provider/model>`. Role preferences (probe first; every stand-in
is named in the next report):

- Supervisor: the driving model; when its lane is down or declared absent,
  promote the first available of `<local lane>`, `<assurance lane>`,
  `<advisory lane>`.
- Production: `<local lane>`, then `<assurance lane>`, then
  `<advisory lane>`. When production shares a card with media, coordinate
  through the GPU window protocol: one media worker at a time, CPU-side
  work inside a window, review after it.
- Assurance: `<assurance lane>`, then `<local lane>`, then `<advisory lane>`;
  always a fresh context and only after Production settles; a different
  card from Production whenever possible.
- Backburner: `<advisory lane>`, then `<assurance lane>`, then `<local lane>`.
- Media: `<local render lane>`, fixed; stalled when absent, never a silent
  backend switch.

Model IDs:

- `<lane name>`: `<provider/model>`
- `<lane name>`: `<provider/model>`

Only an explicit user change replaces the policy. The router probes
availability and reports the suggested routing; `--driver` re-points the
supervisor lane when the driving model changes, and `--driver none` records
that no driving model is available.

Routing rules:

- Never assume a provider is up; probe before dispatching a worker.
- Keep all available GPUs working in parallel, one writer per lane;
  assurance reviews after production settles; advisory work never overlaps
  a gate decision or a mandatory stop.
- The paid API is opt-in only: use it solely when the user manually chooses
  it; never route to it automatically as a fallback.
- On substitution name the substituted lane, the reason and the measured
  impact in the next report. No silent fallbacks.
- On capability mismatch stop the affected lane; defer advisory work
  without blocking the critical path.
- A 503/409 or a slow answer from a lane during its media window is
  expected, not a failure.
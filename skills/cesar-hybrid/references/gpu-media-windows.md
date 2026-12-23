# GPU media windows on a shared local card

One local GPU can serve three consumers at once in name only:

| Consumer | Needs | Holds when resident |
| --- | --- | --- |
| Local inference engine (the leader sessions' backend) | the card for inference | most of the card (expert cache is the elastic part) |
| Media server (audio generation, etc.) | several GiB; auto CPU-offload on small cards | its slice while the server runs |
| Video / asset batches | most of the card | job duration |

Only one of them can meaningfully use the GPU at a time. The coordination
tool is [`scripts/gpu_window.py`](../scripts/gpu_window.py) in this skill; the
protocol has two tiers. The routing probe
[`scripts/model_router.py`](../scripts/model_router.py) reports live
availability and a suggested routing per role; the routing decision itself
belongs to the driving model, and the probe never spends money or substitutes
on its own.

## Prerequisites (check before the first window)

- The local engine exposes the Strata control endpoints: `POST /v1/vram`
  (elastic shrink/restore), `POST /unload?wait=S`, `POST /load`,
  `GET /v1/models`. Tier 1 additionally requires the engine to be started
  with elastic VRAM (`"vram_elastic": true` in its run config, then a
  restart); without it `shrink` answers with a message and you use Tier 2.
- `"min_free_vram_mib"` in the run config makes an unloaded engine answer 503
  instead of trying to reload into a full card. Keep it; tune it with care.
- `nvidia-smi` on PATH. `gpu_window.py` targets the server at
  `$STRATA_API_URL` (default `http://127.0.0.1:8080`).
- Remote lanes (if any) are configured in the host's provider config and are
  probed by `model_router.py`, never by the GPU window.

## Tier 1 — elastic VRAM (small media and asset jobs)

Frees at most the expert cache; the leader session stays alive and keeps
answering, only more slowly (more reads over PCIe).

```bash
python3 gpu_window.py status
python3 gpu_window.py shrink --reserve-mib N     # N = what the media job needs free
python3 gpu_window.py wait-free --mib N --timeout 300
... media / asset batch ...
python3 gpu_window.py restore
```

Measured caveat (one host, 2026-12-23): with the leader actively serving,
on-demand expert reloads pull free memory back down during the wait, so a
`wait-free` floor above the shrink ceiling can time out even though the
shrink succeeded. Size the floor to the shrink ceiling plus headroom, or use
Tier 2. The shrink ceiling is the expert cache plus whatever was already
free — never enough for big video models.

## Tier 2 — full unload (video renders that need the whole card)

```bash
python3 gpu_window.py status
python3 gpu_window.py unload --wait 120     # waits for a running turn, frees the card
python3 gpu_window.py wait-free --mib N --timeout 300
... video / large batch ...
python3 gpu_window.py load                  # or let the next request reload it
```

During the window the local endpoint answers 503 (the `min_free_vram_mib`
guard) or reloads slowly on the next request. A missing local inference
endpoint is expected in media mode, not a production failure. Measured
wall times on one host: `unload --wait 60` 1.2 s to a fully free card,
`load` 7.1 s; the "~1 minute" downtime is an upper bound, not typical.

## Rules for sessions

- **Authorization:** the leader session (or the user) opens a media window;
  the media/Production session then operates `gpu_window.py` inside it. The
  service lifecycle (process, config, `runtime stop/start`) stays with the
  service owner; `/unload` and `/load` are the only exceptions. Never kill
  the engine's processes for a window.
- **Remote lanes are unaffected by local VRAM.** Production, Assurance and
  advisory workers on other machines keep working while the local card is
  fully media-bound. Only the local leader is paused by a Tier-2 window.
- **Media session:** run `status` first, take the card with `unload` (or
  `shrink` when the job is small), gate on `wait-free`, run the batch, then
  `restore`/`load`. Stop any media server you started when the window ends;
  the session that started it owns the process.
- **Leader session:** before dispatching a GPU batch, run `gpu_window.py
  status` and the project's existing `nvidia-smi` checks. Do not dispatch
  inference-heavy work into a media window; a 503/409 is the expected
  answer, not a failure.
- **One media worker at a time** on the local card. Another session or
  workspace may re-claim it: check `nvidia-smi --query-compute-apps` before
  every batch and never interrupt another session's running job.

## Availability scenarios

Recorded lane policy (probe first; `scripts/model_router.py` implements it
and names every stand-in). Role preferences:

- **Supervisor:** the driving model; when its lane is down or declared
  absent (`--driver none`), promote the first available of local, 3080, 2060.
- **Production:** local, 3080, 2060.
- **Assurance:** 3080, local, 2060 — a different card from Production when
  possible; always a fresh context, only after Production settles.
- **Backburner:** 2060, 3080, local.
- **Media:** the local render card, fixed by policy.

| # | Available | Supervisor | Production | Assurance | Backburner | Media (local card) |
|---|---|---|---|---|---|---|
| 1 | driver + local/3080/2060 | driver | local | 3080 | 2060 | window protocol, tier-2 for H3 |
| 2 | no driver + 3 GPUs | local | local | 3080 | 2060 | window protocol, tier-2 for H3 |
| 3 | driver + local/3080 | driver | local | 3080 | 3080 (stands in) | window protocol, tier-2 for H3 |
| 4 | driver + local only | driver | local | local | local | window protocol, tier-2 for H3 |
| 5 | local only | local | local | local | local | window protocol, tier-2 for H3 |
| 6 | 3080 only | 3080 | 3080 | 3080 | 3080 | stalled — no render GPU |
| 7 | 2060 only | 2060 | 2060 | 2060 | 2060 | stalled |

Reading the matrix:

- "Stands in" marks are shorthand in this table; the router sets
  `substituted` and names the reason for every stand-in, and policy requires
  naming it in the next report.
- When Production shares the local card with media (rows 1–5), the GPU
  window protocol serializes them: CPU-side work inside a window, renders
  queue-and-wait, review after the window closes. A 503/409 from the local
  endpoint during a window is expected, not a failure.
- When one lane hosts several roles (rows 4–7), keep one writer at a time:
  Production writes, Assurance reviews in a fresh context after it settles,
  advisory work never overlaps a gate decision.
- Media is the only role with no fallback: without the local card, video and
  audio generation stall until it returns. A retired or remote backend does
  not silently replace it.

## Bounded verification runbook

Run this once per new environment before the first real batch. It is bounded:
follow the numbered steps, do not improvise fixes, do not kill processes, do
not edit configs or restart the service. If a step fails, stop and report it.

1. **Routing probe.** Run `python3 model_router.py` (read-only). Record each
   provider's status and the suggested routing per role.
2. **Local status.** Run `python3 gpu_window.py status`. Record free/used MiB
   and the engine model status.
3. **Tier-1 round-trip (no downtime).** `shrink --reserve-mib N`, then
   `wait-free --mib N' --timeout 120`, then `restore`. Record free MiB at
   each step. Confirm the leader's own replies keep working while the cache
   is shrunk.
4. **Remote lanes.** Send one tiny probe completion (e.g. "reply with the
   word READY") to each remote provider. Record status and rough latency. No
   heavy work.
5. **Tier-2 drill — ask the user first** (it takes the local endpoint down,
   typically under a minute). `unload --wait 60`, then `load`, then `status`.
   Record the wall time of each.
6. **Report one table:** lane → provider → PASS/FAIL → measured numbers →
   notes. Flag any conflict with the project's routing rules.

Record the measured numbers as observations of this host, not guarantees.

## Deployment checklist for a similar environment

1. Confirm the engine build exposes the control endpoints and elastic VRAM;
   note the version. Without elastic VRAM, Tier 1 is unavailable and every
   window is Tier 2.
2. Set `"min_free_vram_mib"` so an unloaded engine answers 503 instead of
   thrashing a full card.
3. Configure remote lanes in the host's provider config with names that
   encode their role (see `model_router.py`), and verify them with the
   runbook's step 4.
4. Run the bounded verification runbook; keep its table with the production
   records.
5. Re-measure after any engine or driver change: the expert-cache size, the
   shrink ceiling and the reload times are host properties, and the routing
   policy (who owns the card, which lane is advisory) is a project decision,
   not inherited from this document.
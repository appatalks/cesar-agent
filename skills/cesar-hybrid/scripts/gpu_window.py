#!/usr/bin/env python3
"""GPU media-window coordination for a shared local card.

The local Strata engine (the leader sessions' backend) and the media jobs
(audio generation, video rendering, asset batches) share one card. The
resident engine holds most of it, so media work cannot run beside it. This
script gives sessions explicit controls around that sharing. It never kills
processes and never edits config: it asks the Strata server for its VRAM (or
for the whole model) and samples nvidia-smi.

Strata server endpoints used (POSTs carry application/json, no Origin, which
the control endpoints require):
  POST /v1/vram {"reserve_mib": N|null}  elastic expert-cache shrink/restore
                                         (needs the engine's --vram-elastic,
                                         i.e. "vram_elastic": true in the run
                                         config; frees at most the expert
                                         cache, ~9.5 GiB here)
  POST /unload ?wait=S                   give the whole GPU back between
                                         requests (waits up to S seconds for
                                         a running turn; 409 = busy)
  POST /load                             start the model now (a generation
                                         request also loads it)
  GET  /v1/models                        model load status

Verbs:
  status                       GPU sample + Strata model status (read-only)
  wait-free --mib N            poll until >= N MiB free (read-only)
  shrink --reserve-mib N       keep N MiB free for a media job (elastic only)
  restore                      hand the expert cache its start reserve back
  unload [--wait S]            unload the model, then wait for the VRAM
  load                         load the model now and wait until ready

Typical media window (a session that runs a media batch):
  python3 gpu_window.py status
  python3 gpu_window.py unload --wait 120    # or: shrink --reserve-mib N
  python3 gpu_window.py wait-free --mib N --timeout 300
  ... run the batch (audio / video / assets) ...
  python3 gpu_window.py load                 # or: restore

Leader rule: before dispatching a GPU batch, run `status` (the project's
existing nvidia-smi checks still apply). During a media window a 503, a 409
or a slow answer from the local endpoint is expected, not a production
failure.

Exit codes: 0 ok, 1 failure or timeout, 2 the server is busy (retry later).
See skills/cesar-hybrid/references/gpu-media-windows.md.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_API = os.environ.get("STRATA_API_URL", "http://127.0.0.1:8080")
EXIT_OK, EXIT_FAIL, EXIT_BUSY = 0, 1, 2


def api_root(url: str) -> str:
    """Accept a .../v1 base URL and return the server root."""
    stripped = url.rstrip("/")
    return stripped[:-3] if stripped.endswith("/v1") else stripped


def gpu_sample() -> dict:
    row = subprocess.check_output(
        [
            "nvidia-smi",
            "-i",
            "0",
            "--query-gpu=name,memory.total,memory.free,memory.used,utilization.gpu",
            "--format=csv,noheader,nounits",
        ],
        text=True,
        timeout=5,
    ).strip()
    name, total, free, used, util = (x.strip() for x in row.split(","))
    return {"name": name, "total_mib": int(total), "free_mib": int(free),
            "used_mib": int(used), "util_pct": int(util)}


def compute_apps() -> list[dict]:
    out = subprocess.check_output(
        ["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory",
         "--format=csv,noheader,nounits"],
        text=True, timeout=5,
    ).strip()
    apps = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 3:
            apps.append({"pid": int(parts[0]), "name": parts[1], "used_mib": int(parts[2])})
    return apps


def http_json(method: str, url: str, body: dict | None = None, timeout: float = 30.0):
    """-> (status, parsed_body). An HTTP error status is returned, not raised."""
    data = json.dumps(body if body is not None else {}).encode()
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}


def model_status(root: str) -> str:
    status, body = http_json("GET", root + "/v1/models", timeout=10)
    if status != 200:
        return f"server responded {status}"
    for model in body.get("data", []):
        value = (model.get("status") or {}).get("value")
        if value:
            return str(value)
    return "unknown"


def report(label: str, code: int, err: bool = False) -> None:
    print(f"[gpu-window] {label}", file=sys.stderr) if err else print(label)
    return


def cmd_status(args) -> int:
    gpu = gpu_sample()
    print(f"GPU {gpu['name']}: {gpu['free_mib']} MiB free of {gpu['total_mib']} "
          f"({gpu['used_mib']} MiB used, {gpu['util_pct']}% util)")
    for app in compute_apps():
        print(f"  compute pid {app['pid']} {app['name']} {app['used_mib']} MiB")
    print(f"Strata model status: {model_status(api_root(args.api))}")
    return EXIT_OK


def cmd_wait_free(args) -> int:
    deadline = time.time() + args.timeout
    while True:
        free = gpu_sample()["free_mib"]
        if free >= args.mib:
            print(f"{free} MiB free (>= {args.mib})")
            return EXIT_OK
        if time.time() >= deadline:
            print(f"timeout: {free} MiB free, need {args.mib}", file=sys.stderr)
            return EXIT_FAIL
        time.sleep(args.interval)


def cmd_shrink(args) -> int:
    root = api_root(args.api)
    status, body = http_json("POST", root + "/v1/vram", {"reserve_mib": args.reserve_mib},
                             timeout=args.timeout)
    if status != 200:
        message = (body.get("error") or {}).get("message", str(body))
        print(f"shrink failed ({status}): {message}", file=sys.stderr)
        if "--vram-elastic" in message:
            print("Hint: restart the Strata instance with \"vram_elastic\": true in its "
                  "run config, or use `gpu_window.py unload` for the whole card.",
                  file=sys.stderr)
        return EXIT_BUSY if status == 409 else EXIT_FAIL
    print(f"VRAM reserved for media: {body.get('vram_free_mib')} MiB free, "
          f"expert cache {body.get('expert_cache_mib')} of {body.get('expert_cache_full_mib')} MiB "
          f"({body.get('expert_slots')} slots)")
    return EXIT_OK


def cmd_restore(args) -> int:
    root = api_root(args.api)
    status, body = http_json("POST", root + "/v1/vram", {"reserve_mib": None},
                             timeout=args.timeout)
    if status != 200:
        print(f"restore failed ({status}): {(body.get('error') or {}).get('message', body)}",
              file=sys.stderr)
        return EXIT_BUSY if status == 409 else EXIT_FAIL
    print(f"expert cache restored: {body.get('vram_free_mib')} MiB free, "
          f"{body.get('expert_cache_mib')} MiB cached")
    return EXIT_OK


def cmd_unload(args) -> int:
    root = api_root(args.api)
    url = f"{root}/unload?wait={int(args.wait)}"
    status, body = http_json("POST", url, {}, timeout=args.wait + 30)
    if status == 409 or body.get("status") == "busy":
        print("busy: a request is running or queued; retry with a larger --wait",
              file=sys.stderr)
        return EXIT_BUSY
    if status != 200:
        print(f"unload failed ({status}): {(body.get('error') or {}).get('message', body)}",
              file=sys.stderr)
        return EXIT_FAIL
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        gpu = gpu_sample()
        strata_mib = sum(a["used_mib"] for a in compute_apps() if "strata" in a["name"])
        if strata_mib == 0:
            print(f"model unloaded; {gpu['free_mib']} MiB free")
            return EXIT_OK
        time.sleep(2)
    gpu = gpu_sample()
    print(f"unload acknowledged but {gpu['used_mib']} MiB still in use "
          f"({gpu['free_mib']} MiB free)", file=sys.stderr)
    return EXIT_FAIL


def cmd_load(args) -> int:
    root = api_root(args.api)
    status, body = http_json("POST", root + "/load", {}, timeout=60)
    if status != 200:
        print(f"load request ({status}): {(body.get('error') or {}).get('message', body)}",
              file=sys.stderr)
        if status == 503:
            return EXIT_BUSY
        return EXIT_FAIL
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        value = model_status(root)
        if value == "loaded":
            gpu = gpu_sample()
            print(f"model loaded; {gpu['free_mib']} MiB free")
            return EXIT_OK
        if "responded" in value:
            time.sleep(2)
            continue
        time.sleep(2)
    print(f"timeout waiting for the model to load (last status: {value})", file=sys.stderr)
    return EXIT_FAIL


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default=DEFAULT_API,
                        help=f"Strata server base URL (default {DEFAULT_API}; env STRATA_API_URL)")
    sub = parser.add_subparsers(dest="verb", required=True)

    p = sub.add_parser("status", help="GPU sample + Strata model status (read-only)")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("wait-free", help="poll until at least N MiB is free (read-only)")
    p.add_argument("--mib", type=int, required=True)
    p.add_argument("--timeout", type=float, default=300.0)
    p.add_argument("--interval", type=float, default=3.0)
    p.set_defaults(func=cmd_wait_free)

    p = sub.add_parser("shrink", help="keep N MiB free for a media job (elastic engines)")
    p.add_argument("--reserve-mib", type=int, required=True)
    p.add_argument("--timeout", type=float, default=330.0)
    p.set_defaults(func=cmd_shrink)

    p = sub.add_parser("restore", help="hand the expert cache its start reserve back")
    p.add_argument("--timeout", type=float, default=330.0)
    p.set_defaults(func=cmd_restore)

    p = sub.add_parser("unload", help="unload the model, then wait for the VRAM")
    p.add_argument("--wait", type=float, default=120.0,
                   help="seconds to wait for a running turn (server default 300)")
    p.add_argument("--timeout", type=float, default=120.0)
    p.set_defaults(func=cmd_unload)

    p = sub.add_parser("load", help="load the model now and wait until ready")
    p.add_argument("--timeout", type=float, default=600.0)
    p.set_defaults(func=cmd_load)

    args = parser.parse_args()
    try:
        return args.func(args)
    except subprocess.SubprocessError as e:
        print(f"[gpu-window] {e}", file=sys.stderr)
        return EXIT_FAIL
    except urllib.error.URLError as e:
        print(f"[gpu-window] the Strata server is unreachable: {e.reason}", file=sys.stderr)
        return EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
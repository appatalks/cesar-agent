#!/usr/bin/env python3
"""CESAR model router: probe every configured inference provider and GPU, then
recommend a routing for each role. Read-only, one-shot, no retries.

Usage (documented executable command)::

    python3 scripts/model_router.py            # JSON recommendation on stdout
    python3 scripts/model_router.py --quiet    # one summary line, JSON on stderr

This probes every ``strata-*`` provider in the host's Pi config
(``~/.pi/agent/models.json``) and adds a local GPU read. It never mutates
state, never dispatches, and never prints a secret, a private endpoint, or a
model prompt. The endpoint, key and private address stay inside a ``-K -``
curl config on stdin. Provider names encode the lane: ``local`` is the
production-priority card, ``3080`` the assurance-priority lane and ``2060``
the advisory lane; rename your providers accordingly.

Contract -- the routing decision belongs to the driving model (Astra by
default). This tool only reports availability and a suggested routing so that
model can route. It does NOT fall back on its own and does NOT spend money:
the paid ``openai`` API is never suggested unless the user opts in.

Output (JSON) fields::

    providers   provider id -> one of available | http <code> |
                model not listed | unreachable | config/key error
    local_gpu   {render_busy, util_pct, mem_used_mib, compute_apps}
    routing     role -> {provider, model, substituted, reason}
    notes       human-readable caveats (never secrets)

Roles: supervisor (the driving model; promote a lane when it is down or
absent), production, assurance, backburner, media. The media role is the
local render GPU and is not probed over HTTP; it is fixed by policy.
``--driver`` re-points the supervisor lane (default ``openai-codex``); the
recorded lane preferences live in ``recommend``'s docstring.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

CONFIG_RELPATH = Path(".pi") / "agent" / "models.json"
REQUIRED_PORT = 8080
REQUIRED_PATH = "/v1"

EXIT_AVAILABLE = 0
EXIT_STATUS = 1
EXIT_UNREACHABLE = 2
EXIT_CONFIG = 3


class ConfigError(Exception):
    """Invalid or missing local configuration; the message is never printed."""


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _is_rfc1918(octets: list[int]) -> bool:
    a, b = octets[0], octets[1]
    if a == 10:
        return True
    if a == 172 and 16 <= b <= 31:
        return True
    if a == 192 and b == 168:
        return True
    return False


def validate_base_url(raw: object, allow_localhost: bool) -> str:
    """Validate a provider endpoint and return the normalized base URL.

    Remote Strata providers must be RFC1918 private hosts on port 8080 under
    /v1. The local provider may also use 127.0.0.1 / localhost. Credentials,
    queries, fragments and path injection are rejected; the message is never
    printed.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ConfigError("baseUrl missing")
    if _has_control_chars(raw):
        raise ConfigError("baseUrl control character")
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        raise ConfigError("baseUrl unparsable") from exc
    if parts.scheme not in ("http", "https"):
        raise ConfigError("baseUrl scheme")
    if parts.query or parts.fragment:
        raise ConfigError("baseUrl query or fragment")
    if "@" in parts.netloc or parts.username or parts.password:
        raise ConfigError("baseUrl credentials")
    host = parts.hostname
    local_host = host in ("127.0.0.1", "localhost", "::1")
    numeric = host is not None and re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host)
    if numeric:
        octets = [int(chunk) for chunk in host.split(".")]
        if any(chunk > 255 for chunk in octets):
            raise ConfigError("baseUrl host octet")
        if local_host and not allow_localhost:
            raise ConfigError("baseUrl host not allowed for this provider")
        if not local_host and not _is_rfc1918(octets):
            raise ConfigError("baseUrl host not RFC1918")
    elif local_host and allow_localhost:
        pass
    else:
        raise ConfigError("baseUrl host not private")
    if port != REQUIRED_PORT:
        raise ConfigError("baseUrl port")
    if parts.path not in (REQUIRED_PATH, REQUIRED_PATH + "/"):
        raise ConfigError("baseUrl path")
    return f"{parts.scheme}://{host}:{port}{REQUIRED_PATH}"


def read_providers(home: Path) -> dict[str, dict[str, object]]:
    """Return {provider_id: {model_id, api_key, base_url}} for strata-* providers."""
    path = home / CONFIG_RELPATH
    if not path.is_file():
        raise ConfigError("models.json absent")
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError("models.json unreadable") from exc
    if not isinstance(config, dict):
        raise ConfigError("models.json shape")
    providers = config.get("providers")
    if not isinstance(providers, dict):
        raise ConfigError("providers missing")
    result: dict[str, dict[str, object]] = {}
    for name, provider in providers.items():
        if not name.startswith("strata-") or not isinstance(provider, dict):
            continue
        models = provider.get("models")
        if not isinstance(models, list) or not any(
            isinstance(model, dict) and isinstance(model.get("id"), str) for model in models
        ):
            raise ConfigError(f"pinned model missing: {name}")
        model_id = next(
            model["id"] for model in models if isinstance(model.get("id"), str)
        )
        api_key = provider.get("apiKey")
        if not isinstance(api_key, str) or not api_key.strip():
            raise ConfigError(f"apiKey missing: {name}")
        if _has_control_chars(api_key):
            raise ConfigError(f"apiKey control character: {name}")
        allow_local = "local" in name
        base_url = validate_base_url(provider.get("baseUrl"), allow_local)
        result[name] = {"model_id": model_id, "api_key": api_key, "base_url": base_url}
    if not result:
        raise ConfigError("no strata providers")
    return result


def _curl_config_quote(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def run_probe(api_key: str, base_url: str) -> tuple[int, str, str]:
    """Issue the single curl request; return (returncode, http_code, body)."""
    curl = shutil.which("curl")
    if curl is None:
        raise ConfigError("curl unavailable")
    body_file = tempfile.NamedTemporaryFile(prefix="model-router-", suffix=".json", delete=False)
    body_path = body_file.name
    body_file.close()
    config_text = (
        f'url = "{_curl_config_quote(base_url + "/models")}"\n'
        f'header = "Authorization: Bearer {_curl_config_quote(api_key)}"\n'
        f'output = "{_curl_config_quote(body_path)}"\n'
        'write-out = "%{http_code}"\n'
    )
    argv = [curl, "-q", "--noproxy", "*", "--connect-timeout", "2",
            "--max-time", "5", "-s", "-K", "-"]
    try:
        proc = subprocess.run(argv, input=config_text, capture_output=True, text=True,
                              timeout=15, env={"PATH": os.environ.get("PATH", os.defpath)})
    except subprocess.TimeoutExpired:
        return 28, "", ""
    except OSError:
        raise ConfigError("curl launch failed") from None
    body = ""
    try:
        body = Path(body_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        body = ""
    finally:
        try:
            os.unlink(body_path)
        except OSError:
            pass
    return proc.returncode, proc.stdout.strip(), body


def classify(returncode: int, http_code: str, body: str, model_id: str) -> tuple[str, list[str]]:
    """Map the raw curl outcome onto one sanitized status token plus listed model IDs.

    The listed IDs are public model identifiers, not secrets; they let the
    driving model see a provider swap (e.g. a different model loaded on the
    same GPU) without probing again.
    """
    if returncode != 0:
        return "unreachable", []
    if not re.fullmatch(r"\d{3}", http_code) or http_code == "000":
        return "unreachable", []
    listed: list[str] = []
    if http_code == "200":
        try:
            payload = json.loads(body)
        except ValueError:
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("data"), list):
            listed = [
                entry["id"] for entry in payload["data"]
                if isinstance(entry, dict) and isinstance(entry.get("id"), str)
            ][:8]
        if any(i == model_id for i in listed):
            return "available", listed
        return "model not listed", listed
    return f"http {http_code}", listed


def probe(providers: dict[str, dict[str, object]]) -> tuple[dict[str, str], dict[str, list[str]]]:
    status: dict[str, str] = {}
    listed: dict[str, list[str]] = {}
    for name, cfg in providers.items():
        try:
            rc, http, body = run_probe(str(cfg["api_key"]), str(cfg["base_url"]))
            status[name], listed[name] = classify(rc, http, body, str(cfg["model_id"]))
        except ConfigError:
            status[name], listed[name] = "config/key error", []
        except Exception:
            status[name], listed[name] = "unreachable", []
    return status, listed


def local_gpu() -> dict[str, object]:
    """Read the local GPU once; return busy state. Empty dict if nvidia-smi absent."""
    nvidia = shutil.which("nvidia-smi")
    if nvidia is None:
        return {}
    try:
        proc = subprocess.run(
            [nvidia, "--query-gpu=utilization.gpu,memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
            env={"PATH": os.environ.get("PATH", os.defpath)},
        )
        apps = subprocess.run(
            [nvidia, "--query-compute-apps=pid,name", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=5,
            env={"PATH": os.environ.get("PATH", os.defpath)},
        )
    except (subprocess.TimeoutExpired, OSError):
        return {}
    util = mem = None
    first = proc.stdout.strip().splitlines()
    if first:
        parts = [p.strip() for p in first[0].split(",")]
        try:
            util = int(parts[0])
            mem = int(parts[1])
        except (ValueError, IndexError):
            pass
    app_lines = [line for line in apps.stdout.strip().splitlines() if line.strip()]
    render_busy = bool(app_lines) or (util is not None and util >= 80)
    return {"render_busy": render_busy, "util_pct": util, "mem_used_mib": mem,
            "compute_apps": len(app_lines)}


def _status_exit(status: str) -> int:
    if status == "available":
        return EXIT_AVAILABLE
    if status == "unreachable":
        return EXIT_UNREACHABLE
    if status == "config/key error":
        return EXIT_CONFIG
    return EXIT_STATUS


def recommend(providers: dict[str, dict[str, object]], status: dict[str, str],
              gpu: dict[str, object], listed: dict[str, list[str]] | None = None,
              driver: str = "openai-codex") -> dict[str, object]:
    """Suggest a routing per role from live availability. Never spends money.

    Recorded lane preferences (probe first; every stand-in is named):
      supervisor  the driving model; when its lane is down or declared
                  absent, promote the first available of local, 3080, 2060
      production  local, 3080, 2060
      assurance   3080, local, 2060 (a different card from Production when
                  possible; always a fresh context, after Production settles)
      backburner  2060, 3080, local
      media       the local render card, fixed by policy
    """
    up = {name for name, s in status.items() if s == "available"}
    g_local = sorted(n for n in up if "local" in n)
    g_3080 = sorted(n for n in up if "3080" in n)
    g_2060 = sorted(n for n in up if "2060" in n)
    render_busy = bool(gpu.get("render_busy"))

    def route(groups: list[list[str]], note: str) -> tuple[str, str, str]:
        for gi, group in enumerate(groups):
            for name in group:
                if name in up:
                    reason = ""
                    if gi:
                        head = groups[0][0] if groups[0] else "preferred lane"
                        reason = f"{head} unavailable; {name} stands in"
                    return name, str(providers[name]["model_id"]), reason
        return "", "", note

    routing: dict[str, object] = {}
    if driver in ("", "none", None):
        name, model, reason = route([g_local, g_3080, g_2060],
                                    "no lane available to promote")
        routing["supervisor"] = {"provider": name, "model": model,
                                 "substituted": bool(name),
                                 "reason": reason or "no driving model; promoted "
                                           "first available lane"}
    elif driver in up:
        routing["supervisor"] = {"provider": driver,
                                 "model": str(providers[driver]["model_id"]),
                                 "substituted": False,
                                 "reason": "driving model; lane probed up"}
    elif driver not in providers:
        routing["supervisor"] = {"provider": driver, "model": "",
                                 "substituted": False,
                                 "reason": "driving model; host fact, not a probed "
                                           "lane; re-point with --driver when it changes"}
    else:
        name, model, reason = route([g_local, g_3080, g_2060],
                                    "no lane available to promote")
        routing["supervisor"] = {"provider": name, "model": model,
                                 "substituted": bool(name),
                                 "reason": reason or f"{driver} down; promoted "
                                           "first available lane"}
    prod = route([g_local, g_3080, g_2060], "no inference provider available")
    routing["production"] = {"provider": prod[0], "model": prod[1],
                             "substituted": bool(prod[2]), "reason": prod[2]}
    ass = route([g_3080, g_local, g_2060], "no assurance lane available")
    routing["assurance"] = {"provider": ass[0], "model": ass[1],
                            "substituted": bool(ass[2]), "reason": ass[2]}
    bb = route([g_2060, g_3080, g_local], "no advisory route available")
    routing["backburner"] = {"provider": bb[0], "model": bb[1],
                             "substituted": bool(bb[2]), "reason": bb[2]}
    routing["media"] = {"provider": "local-rtx5070", "model": "h3/ace-step",
                        "substituted": False,
                        "reason": "render GPU fixed; single-GPU policy"
                        + (" (render busy now)" if render_busy else "")}

    notes: list[str] = []
    for name, s in status.items():
        if s == "model not listed" and listed.get(name):
            notes.append(f"{name}: serves {', '.join(listed[name])} instead of the pinned model")
        elif s != "available":
            notes.append(f"{name}: {s}")
    if render_busy:
        notes.append("local render GPU busy: keep local Strata off until the render settles")
    if routing["production"]["provider"] in g_local:
        notes.append("production shares the local card with media: GPU window "
                     "protocol, one media worker at a time, CPU-side work inside "
                     "a window and review after it")
    if not up:
        notes.append("no inference provider available; only the driving model can act")
    notes.append("openai paid API is opt-in only; never suggested automatically")
    return {"routing": routing, "notes": notes}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CESAR model router (read-only).")
    parser.add_argument("--quiet", action="store_true", help="one summary line on stdout")
    parser.add_argument("--driver", default="openai-codex",
                        help="the driving model's provider (supervisor lane); "
                             "pass 'none' when no driving model is available")
    args = parser.parse_args(argv)
    try:
        providers = read_providers(Path.home())
    except ConfigError:
        if args.quiet:
            print("config/key error")
        else:
            print(json.dumps({"providers": {}, "local_gpu": {}, "routing": {},
                              "notes": ["config/key error"]}))
        return EXIT_CONFIG
    status, listed = probe(providers)
    gpu = local_gpu()
    result = {"providers": status, "listed": listed, "local_gpu": gpu}
    result.update(recommend(providers, status, gpu, listed, driver=args.driver))
    if args.quiet:
        up = sorted(n for n, s in status.items() if s == "available")
        print(f"available: {', '.join(up) if up else 'none'}; render_busy={gpu.get('render_busy')}")
    else:
        print(json.dumps(result, indent=2, sort_keys=True))
    # Exit code reflects the worst provider status so a caller can gate on it;
    # a successful probe that merely found a provider down still reports it.
    return max(_status_exit(s) for s in status.values())


if __name__ == "__main__":
    sys.exit(main())

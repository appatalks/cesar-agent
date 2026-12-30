"""Explicit synthetic three-route inference qualification; no model controls."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import http.client
import io
import json
from pathlib import Path
import sys
import threading
import time
from urllib.parse import urlsplit

SCRIPTS = Path(__file__).resolve().parents[2] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
from fleet_gateway import StrictResponse, completion, cutoff, events, parse_json  # noqa: E402
from fleet_strata_guard import require_quiet  # noqa: E402

NAMES = ("strata-local-rtx5070", "strata-remote-rtx3080", "strata-remote-rtx2060")


def connection(provider):
    target = urlsplit(provider["base_url"])
    if (
        target.scheme not in ("http", "https")
        or target.username
        or target.password
        or target.query
        or target.fragment
    ):
        raise ValueError("unsupported route")
    cls = (
        http.client.HTTPConnection
        if target.scheme == "http"
        else http.client.HTTPSConnection
    )
    client = cls(target.hostname, target.port, timeout=8)
    client.response_class = StrictResponse
    return client, target.path.rstrip("/")


def ready(provider, expected=None):
    snapshot = None
    for route in ("/v1/models", "/v1/telemetry"):
        client, _ = connection(provider)
        try:
            client.connect()
            deadline = time.monotonic() + 10
            with cutoff(client.sock, deadline):
                client.request(
                    "GET",
                    route,
                    headers={
                        "Authorization": "Bearer " + provider["api_key"],
                        "Connection": "close",
                    },
                )
                response = client.getresponse()
                body = response.read(524289)
                if (
                    response.status != 200
                    or len(body) > 524288
                    or time.monotonic() >= deadline
                ):
                    raise ValueError("preflight unavailable")
                data = parse_json(body)
                if route == "/v1/models":
                    rows = data.get("data")
                    if (
                        not isinstance(rows, list)
                        or len(rows) != 1
                        or rows[0].get("id") != provider["model_id"]
                        or rows[0].get("status", {}).get("value") != "loaded"
                    ):
                        raise ValueError("configured pin not loaded")
                else:
                    snapshot = require_quiet(data, expected)
        finally:
            client.close()
    return snapshot


def infer(provider, barrier, streaming, epoch):
    info = dict(submission_attempted=False, state="error", streaming=streaming)
    client = None
    try:
        client, base = connection(provider)
        client.connect()
        barrier.wait(timeout=10)
        deadline = time.monotonic() + 45
        body = json.dumps(
            dict(
                model=provider["model_id"],
                messages=[dict(role="user", content="Reply with READY only.")],
                max_tokens=32,
                temperature=0,
                stream=streaming,
                chat_template_kwargs=dict(enable_thinking=False),
            )
        ).encode()
        with cutoff(client.sock, deadline):
            info.update(
                submission_attempted=True, start_s=round(time.monotonic() - epoch, 6)
            )
            client.request(
                "POST",
                base + "/chat/completions",
                body,
                {
                    "Authorization": "Bearer " + provider["api_key"],
                    "Content-Type": "application/json",
                    "Connection": "close",
                },
            )
            response = client.getresponse()
            raw = response.read(65537)
            if (
                response.status != 200
                or len(raw) > 65536
                or time.monotonic() >= deadline
            ):
                raise ValueError("inference reply unconfirmed")
            if streaming:
                if response.headers.get_content_type() != "text/event-stream":
                    raise ValueError("unexpected response type")
                stream = io.BytesIO(raw)
                stream.length = 0
                terminal = None
                done = False
                content = []
                usage = False
                count = 0
                for frame in events(stream):
                    count += 1
                    if done:
                        raise ValueError("data after done")
                    if frame == b"[DONE]":
                        done = True
                        continue
                    data = parse_json(frame)
                    if terminal is not None:
                        if (
                            usage
                            or "error" in data
                            or data.get("model") != provider["model_id"]
                            or data.get("choices") != []
                            or not isinstance(data.get("usage"), dict)
                        ):
                            raise ValueError("unexpected terminal tail")
                        usage = True
                        continue
                    terminal = completion(data, provider["model_id"], streaming=True)
                    value = data["choices"][0]["delta"].get("content", "")
                    if not isinstance(value, str):
                        raise ValueError("bad content")
                    content.append(value)
                if not done or terminal is None:
                    raise ValueError("missing terminal")
                text = "".join(content)
                info.update(done_marker=True, sse_frames=count)
            else:
                data = parse_json(raw)
                terminal = completion(data, provider["model_id"])
                text = data["choices"][0]["message"].get("content")
            if not isinstance(text, str):
                raise ValueError("no text")
            info.update(
                state="completed",
                finish_reason=terminal,
                model_match=True,
                content_is_ready=text.strip() == "READY",
                end_s=round(time.monotonic() - epoch, 6),
            )
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        http.client.HTTPException,
        threading.BrokenBarrierError,
    ) as exc:
        barrier.abort()
        info.update(
            state="uncertain" if info["submission_attempted"] else "not_submitted",
            error_type=type(exc).__name__,
        )
    finally:
        if client is not None:
            client.close()
    return info


def qualify(providers):
    if set(providers) != set(NAMES):
        raise ValueError("exact three approved routes required")
    result = dict(
        scope="six synthetic requests on three pinned inference routes; no host control",
        utc=datetime.now(timezone.utc).isoformat(),
        state="blocked",
        max_output_tokens=32,
        max_retries=0,
        model_controls=False,
        rounds=[],
        admission="not_assessed",
    )
    with ThreadPoolExecutor(max_workers=3) as pool:
        try:
            instances = dict(
                zip(
                    NAMES,
                    pool.map(lambda name: ready(providers[name]), NAMES),
                    strict=True,
                )
            )
        except Exception as exc:
            result["preflight_error_type"] = type(exc).__name__
            return result
        for streaming in (False, True):
            epoch = time.monotonic()
            barrier = threading.Barrier(3)
            responses = list(
                pool.map(
                    lambda name: infer(providers[name], barrier, streaming, epoch),
                    NAMES,
                )
            )
            rows = [
                dict(provider=name, **response)
                for name, response in zip(NAMES, responses, strict=True)
            ]
            passed = all(
                row["state"] == "completed"
                and row["content_is_ready"]
                and row["finish_reason"] == "stop"
                for row in rows
            )
            overlap = all(row["state"] == "completed" for row in rows) and max(
                row["start_s"] for row in rows
            ) < min(row["end_s"] for row in rows)
            postflight = False
            try:
                list(
                    pool.map(
                        lambda name: ready(providers[name], instances[name]), NAMES
                    )
                )
                postflight = True
            except Exception as exc:
                result["postflight_error_type"] = type(exc).__name__
            result["rounds"].append(
                dict(
                    streaming=streaming,
                    all_requests_in_flight_overlap=overlap,
                    postflight_same_instances_idle=postflight,
                    jobs=rows,
                )
            )
            if not passed or not overlap or not postflight:
                result["state"] = "failed"
                return result
    result["state"] = "passed"
    return result


if __name__ == "__main__":
    if sys.argv[1:] != ["--apply-authorized-three-route-test"]:
        raise SystemExit("explicit synthetic test authorization required")
    from model_router import read_providers

    known = read_providers(Path.home())
    print(json.dumps(qualify({name: known[name] for name in NAMES}), indent=2))

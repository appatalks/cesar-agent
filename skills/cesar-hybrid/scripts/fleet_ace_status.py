"""Opt-in, one-shot ACE task observation; no submission, artifacts or authority.

The operator supplies an existing task ID. Even a completed response is an
unverified backend report, not owner settlement or proof of GPU routing.
"""

import http.client
import json
import os
from urllib.parse import urlsplit

from fleet_ace_protocol import MAX_BODY_BYTES, _validate_task_id, parse_poll
from fleet_endpoint import _fingerprint, resolve


def checked_target(endpoint):
    """Recheck the selected binding and its private environment value."""
    if resolve(endpoint.name, model=endpoint.model, capability="ace-step") != endpoint:
        raise ValueError("endpoint changed before observation")
    base = os.environ.get(endpoint.url_env, "")
    if (
        _fingerprint(endpoint.url_env) != endpoint.url_digest
        or os.environ.get(endpoint.url_env) != base
    ):
        raise ValueError("endpoint changed before observation")
    target = urlsplit(base)
    if target.scheme not in ("http", "https"):
        raise ValueError("unsupported endpoint scheme")
    return target


def connection_for(target):
    cls = (
        http.client.HTTPSConnection
        if target.scheme == "https"
        else http.client.HTTPConnection
    )
    return cls(target.hostname, target.port, timeout=10)


def query(endpoint, task_id, batch_size):
    """Query once and return parsed status and private refs, or raise generically."""
    target = checked_target(endpoint)
    connection = None
    try:
        connection = connection_for(target)
        payload = json.dumps({"task_id_list": [task_id]}, separators=(",", ":")).encode(
            "ascii"
        )
        path = target.path.rstrip("/") + "/query_result"
        connection.request(
            "POST",
            path,
            body=payload,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Connection": "close",
            },
        )
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("unexpected status")
        return parse_poll(
            response.read(MAX_BODY_BYTES + 1), task_id=task_id, batch_size=batch_size
        )
    except (OSError, TimeoutError, http.client.HTTPException, ValueError):
        raise ValueError("task observation unavailable or invalid") from None
    finally:
        if connection is not None:
            connection.close()


def observe(endpoint_name, model, task_id, batch_size, *, apply=False):
    """Preview by default; on apply query once, never follow redirects or retry."""
    if (
        type(apply) is not bool
        or type(batch_size) is not int
        or not 1 <= batch_size <= 4
    ):
        raise ValueError("invalid ACE task observation")
    _validate_task_id(task_id)
    endpoint = resolve(endpoint_name, model=model, capability="ace-step")
    info = dict(
        endpoint=endpoint.name,
        model=endpoint.model,
        capability="ace-step",
        submitted=False,
        artifacts_downloaded=False,
        reserved=False,
        admission="not_assessed",
        terminal_authority="not_established",
    )
    if not apply:
        return {**info, "state": "preview", "next": "--apply"}

    try:
        status, refs = query(endpoint, task_id, batch_size)
    except ValueError:
        return {
            **info,
            "state": "unknown",
            "error": "task observation unavailable or invalid; no terminal authority",
        }
    return {
        **info,
        "state": "observed",
        "reported_status": status,
        "reported_files": len(refs),
    }

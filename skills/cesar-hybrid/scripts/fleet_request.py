"""Frozen, canonical inference requests for the CESAR hybrid fleet."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math

MAX_BODY_BYTES = 16384
ALLOWED_KEYS = {"model", "messages", "max_tokens", "temperature", "stream"}
ROLES = {"system", "user", "assistant"}
_HEX64 = frozenset("0123456789abcdef")


@dataclass(frozen=True)
class InferenceRequest:
    body: bytes
    digest: str
    model: str


def _canonical(payload: dict, model: str) -> bytes:
    if set(payload) != ALLOWED_KEYS:
        raise ValueError(
            "payload keys must be exactly model, messages, max_tokens, temperature, stream"
        )
    expected = payload["model"]
    if (
        not isinstance(expected, str)
        or not expected
        or len(expected) > 128
        or expected != model
    ):
        raise ValueError(
            "model must be a nonempty string of at most 128 chars matching expected model"
        )
    messages = payload["messages"]
    if not isinstance(messages, list) or not 1 <= len(messages) <= 32:
        raise ValueError("messages must be a list of 1..32 entries")
    for message in messages:
        if not isinstance(message, dict) or set(message) != {"role", "content"}:
            raise ValueError("each message must have exactly role and content")
        if message["role"] not in ROLES:
            raise ValueError("message role must be system, user, or assistant")
        if not isinstance(message["content"], str):
            raise ValueError("message content must be a string")
        if len(message["content"]) > MAX_BODY_BYTES:
            raise ValueError("message content exceeds body bound")
    max_tokens = payload["max_tokens"]
    if (
        isinstance(max_tokens, bool)
        or not isinstance(max_tokens, int)
        or not 1 <= max_tokens <= 128
    ):
        raise ValueError("max_tokens must be an int in 1..128")
    temperature = payload["temperature"]
    if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
        raise ValueError("temperature must be a number")
    if not 0 <= temperature <= 2 or not math.isfinite(temperature):
        raise ValueError("temperature must be finite and in 0..2")
    if not isinstance(payload["stream"], bool):
        raise ValueError("stream must be a bool")
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def freeze(payload, *, model: str) -> InferenceRequest:
    if not isinstance(payload, dict):
        raise TypeError("payload must be a dict")
    snapshot = dict(payload)
    if isinstance(snapshot.get("messages"), list):
        if not 1 <= len(snapshot["messages"]) <= 32:
            raise ValueError("messages must be a list of 1..32 entries")
        snapshot["messages"] = [
            dict(message) if isinstance(message, dict) else message
            for message in snapshot["messages"]
        ]
    body = _canonical(snapshot, model)
    if len(body) > MAX_BODY_BYTES:
        raise ValueError("canonical body exceeds 16384 bytes")
    return InferenceRequest(
        body=body, digest=hashlib.sha256(body).hexdigest(), model=model
    )


def verify(body: bytes, *, digest: str, model: str) -> InferenceRequest:
    if not isinstance(body, bytes) or len(body) > MAX_BODY_BYTES:
        raise TypeError("body must be bytes of at most 16384 bytes")
    if (
        not isinstance(digest, str)
        or len(digest) != 64
        or any(c not in _HEX64 for c in digest)
    ):
        raise ValueError("digest must be lowercase hex sha256")
    try:
        payload = json.loads(
            body.decode("utf-8"),
            parse_constant=lambda token: (_ for _ in ()).throw(
                ValueError("nonfinite number")
            ),
            object_pairs_hook=_pairs_hook,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("body is not valid UTF-8 JSON") from None
    if not isinstance(payload, dict):
        raise ValueError("body JSON must be an object")
    request = freeze(payload, model=model)
    if request.body != body or request.digest != digest:
        raise ValueError("body does not match canonical form or digest")
    return request


def _pairs_hook(pairs: list) -> dict:
    seen: dict = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError("duplicate JSON key")
        seen[key] = value
    return seen

"""Strict stdlib-only response validators for the fleet ACE-Step protocol.

Pure functions only: no HTTP calls, no subprocesses, no file or URL opening.
All rejection paths raise a generic ``ValueError`` that never embeds raw body
content.
"""

from __future__ import annotations

import json
import math
import re
from urllib.parse import quote, unquote_to_bytes

MAX_BODY_BYTES = 65536
MAX_NESTING_DEPTH = 12
MAX_FILE_REF_CHARS = 512
MAX_BATCH_SIZE = 4

# Task IDs: alnum first char, then up to 95 chars of [A-Za-z0-9_.-].
_TASK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,95}\Z")
# The pinned ACE-Step server uses quote(path, safe=''), encoding every slash.
# Also accept legacy literal slashes, but never mixed or noncanonical encoding.
_AUDIO_PREFIX = "/v1/audio?path="
_PATH_PART = re.compile(r"[A-Za-z0-9_. -]+\Z")


def _file_path(ref: str) -> str:
    if (
        not isinstance(ref, str)
        or not ref.startswith(_AUDIO_PREFIX)
        or len(ref) > MAX_FILE_REF_CHARS
    ):
        raise ValueError("invalid file reference")
    raw = ref[len(_AUDIO_PREFIX) :]
    if raw.startswith("%2F"):
        try:
            path = unquote_to_bytes(raw).decode("utf-8")
        except UnicodeError:
            raise ValueError("invalid file reference") from None
        if quote(path, safe="") != raw:
            raise ValueError("noncanonical file reference")
    elif raw.startswith("/") and "%" not in raw and " " not in raw:
        path = raw
    else:
        raise ValueError("invalid file reference")
    parts = path.split("/")
    if (
        len(parts) < 2
        or len(parts) > 17
        or parts[0] != ""
        or any(
            part in ("", ".", "..") or not _PATH_PART.fullmatch(part)
            for part in parts[1:]
        )
        or not parts[-1].endswith(".wav")
    ):
        raise ValueError("unsafe file reference")
    return path


def _strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _reject_constant(_name: str) -> None:
    raise ValueError("non-finite JSON constant")


def _object_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key")
        obj[key] = value
    return obj


def _loads_strict(text: str) -> object:
    try:
        value = json.loads(
            text, object_pairs_hook=_object_pairs, parse_constant=_reject_constant
        )
        _check_nesting(value)
        return value
    except (ValueError, RecursionError):
        raise ValueError("invalid JSON content") from None


def _check_nesting(value: object, depth: int = 0) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("non-finite JSON number")
    if depth > MAX_NESTING_DEPTH:
        raise ValueError("JSON nesting too deep")
    if isinstance(value, dict):
        for item in value.values():
            _check_nesting(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _check_nesting(item, depth + 1)


def _decode_body(body: bytes) -> dict[str, object]:
    if not isinstance(body, bytes):
        raise ValueError("body must be bytes")
    if len(body) > MAX_BODY_BYTES:
        raise ValueError("response body too large")
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("response body is not valid UTF-8") from None
    value = _loads_strict(text)
    if not isinstance(value, dict):
        raise ValueError("response body must be a JSON object")
    return value


def _require_success(payload: dict[str, object]) -> None:
    code = payload.get("code")
    if not _strict_int(code) or code != 200:
        raise ValueError("unexpected response code")


def _validate_task_id(value: object) -> str:
    if not isinstance(value, str) or not _TASK_ID_RE.fullmatch(value):
        raise ValueError("invalid task id")
    return value


def parse_submission(body: bytes) -> str:
    """Validate a submission response and return its task id."""
    payload = _decode_body(body)
    _require_success(payload)
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ValueError("submission data must be an object")
    return _validate_task_id(data.get("task_id"))


def _parse_result_files(entry: dict[str, object], batch_size: int) -> tuple[str, ...]:
    result = entry.get("result")
    if isinstance(result, str):
        result = _loads_strict(result)
    if not isinstance(result, list):
        raise ValueError("completed task result must be a list")
    if len(result) != batch_size:
        raise ValueError("result length does not match batch size")
    refs: list[str] = []
    seen: set[str] = set()
    for item in result:
        if not isinstance(item, dict):
            raise ValueError("result item must be an object")
        ref = item.get("file")
        if not isinstance(ref, str):
            raise ValueError("result item is missing a file reference")
        path = _file_path(ref)
        if path in seen:
            raise ValueError("duplicate file reference")
        seen.add(path)
        refs.append(ref)
    return tuple(refs)


def parse_poll(
    body: bytes, *, task_id: str, batch_size: int
) -> tuple[str, tuple[str, ...]]:
    """Validate a poll response for ``task_id``; return (status, file refs)."""
    _validate_task_id(task_id)
    if not _strict_int(batch_size) or not 1 <= batch_size <= MAX_BATCH_SIZE:
        raise ValueError("batch size out of range")
    payload = _decode_body(body)
    _require_success(payload)
    data = payload.get("data")
    if not isinstance(data, list) or len(data) != 1:
        raise ValueError("expected a single task")
    entry = data[0]
    if not isinstance(entry, dict) or entry.get("task_id") != task_id:
        raise ValueError("task identity mismatch")
    status = entry.get("status")
    if not _strict_int(status):
        raise ValueError("invalid task status")
    if status == 0:
        return "pending", ()
    if status == 2:
        return "failed", ()
    if status == 1:
        return "completed", _parse_result_files(entry, batch_size)
    raise ValueError("unknown task status")

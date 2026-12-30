"""One-shot direct ACE generation with private intent and no uncertain replay.

This does not provide exclusive GPU admission or manage models. The operator
must prepare the endpoint/window independently. Intent retains approved request
text privately, without encryption or automatic retention cleanup.
"""

import hashlib
import http.client
import json
import os
from pathlib import Path
import stat

import fleet
from fleet_ace_fetch import fetch
from fleet_ace_protocol import MAX_BODY_BYTES, _decode_body, parse_submission
from fleet_ace_status import checked_target, connection_for
from fleet_artifact import create_private
from fleet_endpoint import resolve
from fleet_state import PrivateDirectory


def request(path, model):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("expected local request file")
        body = stream.read(MAX_BODY_BYTES + 1)
    row = _decode_body(body)
    required = {"model", "prompt", "lyrics", "audio_duration", "batch_size", "seed"}
    if set(row) != required or row["model"] != model:
        raise ValueError("expected exact bounded generation request")
    for field, maximum in (("prompt", 4096), ("lyrics", 16000)):
        if (
            not isinstance(row[field], str)
            or len(row[field]) > maximum
            or "\x00" in row[field]
        ):
            raise ValueError("invalid approved text")
    if (
        not row["prompt"].strip()
        or type(row["audio_duration"]) is not int
        or not 10 <= row["audio_duration"] <= 600
    ):
        raise ValueError("invalid duration or prompt")
    if (
        type(row["batch_size"]) is not int
        or not 1 <= row["batch_size"] <= 4
        or type(row["seed"]) is not int
        or not 0 <= row["seed"] < 2**31
    ):
        raise ValueError("invalid seed or batch")
    # No rewrite, planning LM, sensitive asset paths, LoRAs or model fallback.
    row.update(
        audio_format="wav",
        use_random_seed=False,
        thinking=False,
        use_cot_caption=False,
        use_cot_language=False,
        use_format=False,
        task_type="text2music",
        inference_steps=8,
    )
    return json.dumps(
        row, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8"), row["batch_size"]


def verify_loaded_model(endpoint):
    """Prevent the pinned vendor API's unknown-model fallback before submission."""
    target = checked_target(endpoint)
    conn = connection_for(target)
    try:
        conn.request(
            "GET",
            target.path.rstrip("/") + "/v1/model_inventory",
            headers={"Accept": "application/json", "Connection": "close"},
        )
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("model inventory unavailable")
        payload = _decode_body(response.read(MAX_BODY_BYTES + 1))
        if type(payload.get("code")) is not int or payload["code"] != 200:
            raise ValueError("invalid model inventory")
        rows = payload.get("data", {}).get("models")
        if not isinstance(rows, list):
            raise ValueError("invalid model inventory")
        matches = [
            row
            for row in rows
            if isinstance(row, dict) and row.get("name") == endpoint.model
        ]
        if len(matches) != 1 or matches[0].get("is_loaded") is not True:
            raise ValueError(
                "pinned ACE model not loaded; refusing fallback or lazy load"
            )
    except (OSError, http.client.HTTPException, AttributeError, ValueError):
        raise ValueError("pinned ACE model unavailable; refusing submission") from None
    finally:
        conn.close()


def _read(guard, name, bound):
    try:
        fd = guard.open_file(name)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        data = stream.read(bound + 1)
    if len(data) > bound:
        raise ValueError("oversized private state")
    guard.check()
    return data


def generate(
    endpoint_name,
    model,
    job,
    request_path,
    state_dir,
    output_dir,
    stem,
    *,
    apply=False,
    resume=False,
    wave_pin=None,
):
    if type(apply) is not bool or type(resume) is not bool or (apply and resume):
        raise ValueError("invalid mode")
    job = fleet.label(job)
    endpoint = resolve(endpoint_name, model=model, capability="ace-step")
    body, batch = request(request_path, model)
    wave_binding = {}
    if wave_pin is not None:
        wave_digest, expected_endpoint, expected_body = wave_pin
        if (
            endpoint.identity != expected_endpoint
            or hashlib.sha256(body).hexdigest() != expected_body
        ):
            raise ValueError("approved wave binding changed")
        wave_binding = {"wave_digest": wave_digest}
    info = dict(
        job_id=job,
        endpoint=endpoint.name,
        model=model,
        admission="not_assessed",
        terminal_authority="not_established",
        reserved=False,
    )
    intent = json.dumps(
        dict(
            version=1,
            endpoint_id=endpoint.identity,
            request=body.decode("utf-8"),
            request_digest=hashlib.sha256(body).hexdigest(),
            output=str(Path(output_dir).absolute()),
            stem=stem,
            **wave_binding,
        ),
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    intent_name = job + ".intent.json"
    task_name = job + ".task.json"
    stage = "preflight"
    submitted = False
    try:
        with PrivateDirectory(Path(state_dir).absolute()) as guard:
            prior = _read(guard, intent_name, MAX_BODY_BYTES + 8192)
            receipt = _read(guard, task_name, 4096)
            if prior is None:
                if receipt is not None or resume:
                    return {
                        **info,
                        "error": "missing intent; refusing submission",
                        "submitted": False,
                    }
                preview = fetch(
                    endpoint_name,
                    model,
                    "preflight",
                    batch,
                    output_dir,
                    stem,
                    expected_endpoint=endpoint,
                )
                if "error" in preview:
                    return {
                        **info,
                        "error": "output preflight failed",
                        "submitted": False,
                    }
                if not apply:
                    return {
                        **info,
                        "state": "preview",
                        "next": "--apply",
                        "submitted": False,
                        "request_digest": hashlib.sha256(body).hexdigest(),
                    }
                stage = "model_preflight"
                verify_loaded_model(endpoint)
                stage = "record_intent"
                create_private(guard, intent_name, intent)
                stage = "submit"
                conn = connection_for(checked_target(endpoint))
                try:
                    target = checked_target(endpoint)
                    # The intent is durably recorded before the only submission.
                    submitted = True
                    conn.request(
                        "POST",
                        target.path.rstrip("/") + "/release_task",
                        body=body,
                        headers={
                            "Content-Type": "application/json",
                            "Accept": "application/json",
                            "Connection": "close",
                        },
                    )
                    response = conn.getresponse()
                    if response.status != 200:
                        raise ValueError("submission unconfirmed")
                    task = parse_submission(response.read(MAX_BODY_BYTES + 1))
                finally:
                    conn.close()
                stage = "save_task"
                receipt = json.dumps(
                    dict(
                        version=1,
                        task_id=task,
                        intent_sha256=hashlib.sha256(intent).hexdigest(),
                    ),
                    sort_keys=True,
                ).encode()
                create_private(guard, task_name, receipt)
            elif prior != intent:
                return {
                    **info,
                    "error": "job already bound to different request, endpoint or output",
                    "submitted": False,
                }
            elif receipt is None:
                return {
                    **info,
                    "state": "uncertain",
                    "error": "submission intent has no task receipt; never replay",
                    "submitted": False,
                }
            elif apply:
                return {
                    **info,
                    "error": "job already recorded; use --resume",
                    "submitted": False,
                }
            elif not resume:
                return {
                    **info,
                    "state": "recorded",
                    "next": "--resume",
                    "submitted": False,
                }
            saved = _decode_body(receipt)
            if (
                set(saved) != {"version", "task_id", "intent_sha256"}
                or type(saved["version"]) is not int
                or saved["version"] != 1
                or saved["intent_sha256"] != hashlib.sha256(intent).hexdigest()
            ):
                raise ValueError("task receipt mismatch")
            stage = "retrieve"
            result = fetch(
                endpoint_name,
                model,
                saved["task_id"],
                batch,
                output_dir,
                stem,
                apply=True,
                expected_endpoint=endpoint,
            )
            return {**result, **info, "submitted": submitted}
    except (OSError, ValueError, TypeError, RuntimeError, http.client.HTTPException):
        return {
            **info,
            "submitted": submitted,
            "state": "uncertain" if stage in ("submit", "save_task") else "error",
            "error": f"{stage} failed; preserve private state; no automatic replay",
        }

"""One explicit local native-gated H3 window. Never replay uncertain operations.

Loaded prior model only; requires the reviewed native Strata installation.
Preview is offline. Resume checks saved artifacts/receipts, never model controls.
"""

import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
from urllib.parse import urlsplit

import fleet
import fleet_h3_direct as h3
from fleet_artifact import create_private
from fleet_ace_protocol import _decode_body
from fleet_state import PrivateDirectory
from fleet_strata_guard import listener, resident_identity, require_quiet
from fleet_strata_native import NativeWindow
from fleet_window_log import MAX_BYTES, _locked, binding_digest


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _sha(body):
    return hashlib.sha256(body).hexdigest()


class Client:
    def __init__(self, origin, key):
        parsed = urlsplit(origin)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in ("127.0.0.1", "localhost")
            or parsed.path not in ("", "/", "/v1", "/v1/")
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or not parsed.port
        ):
            raise ValueError("local owning Strata listener required")
        if not key or any(c in key for c in "\r\n"):
            raise ValueError("private existing API key required")
        self.host, self.port, self.key = parsed.hostname, parsed.port, key
        self.origin = f"http://{parsed.hostname}:{parsed.port}"

    def call(self, path, token=None):
        post = token is not None
        conn = http.client.HTTPConnection(
            self.host, self.port, timeout=90 if post else 10
        )
        try:
            headers = {
                "Authorization": "Bearer " + self.key,
                "Connection": "close",
                "Content-Type": "application/json",
            }
            if post:
                headers["X-Cesar-Window"] = token
            conn.request(
                "POST" if post else "GET",
                path,
                body=b"{}" if post else None,
                headers=headers,
            )
            response = conn.getresponse()
            body = response.read(524289)
            if response.status != 200 or len(body) > 524288:
                raise ValueError("control or observation unconfirmed")
            value = json.loads(body)
            if not isinstance(value, dict):
                raise ValueError("invalid observation")
            return value
        finally:
            conn.close()


def _loaded(client, model, expected):
    rows = client.call("/v1/models").get("data")
    if (
        not isinstance(rows, list)
        or len(rows) != 1
        or rows[0].get("id") != model
        or rows[0].get("status", {}).get("value") != expected
    ):
        raise ValueError("prior model mismatch")


def _device(gpu):
    devices = h3.node.sample().get("gpus", {})
    device = devices.get(gpu)
    if (
        set(devices) != {gpu}
        or not h3.node.valid_device(gpu, device)
        or device["ticket"]
    ):
        raise ValueError("single unticketed physical GPU required")
    return device


def _released(gpu, floor):
    device = _device(gpu)
    if device["pids"] or device["free_mib"] < floor:
        raise ValueError("resources not released")


def run_window(
    runtime,
    pin,
    gpu,
    job,
    request,
    state_dir,
    output_dir,
    ledger,
    model,
    *,
    apply=False,
    resume=False,
    expect_sha256=None,
    url_env="CESAR_STRATA_URL",
    key_env="CESAR_STRATA_KEY",
    restore_floor_mib=15640,
):
    if (
        type(apply) is not bool
        or type(resume) is not bool
        or apply
        and resume
        or type(restore_floor_mib) is not int
        or not 13000 <= restore_floor_mib <= 1048576
    ):
        raise ValueError("invalid window bounds")
    job = fleet.label(job)
    # Parse the origin offline. No connection is made until explicit apply.
    client = Client(os.environ.get(url_env, ""), os.environ.get(key_env, ""))
    runtime = Path(runtime).absolute()
    state_dir = Path(state_dir).absolute()
    output_dir = Path(output_dir).absolute()
    ledger = Path(ledger).absolute()
    body, _ = h3.profile(request)
    binding = _encode(
        dict(
            version=1,
            origin=client.origin,
            model=model,
            gpu=gpu,
            job=job,
            runtime=str(runtime),
            script=pin,
            request=_sha(body),
            state=str(state_dir),
            output=str(output_dir),
            ledger=str(ledger),
            restore_floor_mib=restore_floor_mib,
        )
    )
    digest = _sha(binding)
    if (apply or expect_sha256 is not None) and digest != expect_sha256:
        raise ValueError("approved window digest required")
    info = dict(
        job_id=job,
        request_digest=digest,
        admission="not_assessed",
        automatic_recovery=False,
        started=False,
        restored_verified=False,
    )
    name = job + ".native-window"
    snapshot = state_dir / (name + ".request.json")
    window = None
    stage = "preflight"
    with PrivateDirectory(state_dir) as state:
        prior = h3._read(state, name + ".intent", 4096)
        receipt = h3._read(state, name + ".result", 4096)
        if resume:
            if prior is None:
                raise ValueError("missing managed intent")
            saved = _decode_body(prior)
            if set(saved) != {"binding", "window"} or saved["binding"] != digest:
                raise ValueError("window drift")
            if receipt is None:
                return dict(
                    info,
                    state="uncertain",
                    error="window outcome unconfirmed; inspect native ledger; never replay",
                )
            report = _decode_body(receipt)
            if (
                report.get("intent") != _sha(prior)
                or report.get("restored_verified") is not True
                or not isinstance(report.get("head"), str)
            ):
                raise ValueError("invalid saved window result")
            # Verify the saved release against the validated ledger history,
            # without assuming it is still the newest/available window.
            with _locked(ledger, gpu, create=False) as (_, fd, _, _, _):
                if fd is None:
                    raise ValueError("missing window history")
                matching = [
                    line
                    for line in os.pread(fd, MAX_BYTES + 1, 0).splitlines(keepends=True)
                    if _sha(line) == report["head"]
                ]
                if len(matching) != 1:
                    raise ValueError("release receipt not in ledger")
                released = _decode_body(matching[0])
                if (
                    released.get("stage") != "restored"
                    or released.get("window") != saved["window"]
                ):
                    raise ValueError("different released window")
            # A saved successful window is historical proof, not live availability.
            if h3._read(state, snapshot.name, 65536) != body:
                raise ValueError("approved snapshot changed")
            artifact = h3.run_h3(
                runtime, pin, gpu, job, snapshot, state_dir, output_dir, resume=True
            )
            result = dict(
                info,
                state=artifact.get("state", "error"),
                artifact_result=artifact,
                restored_verified=True,
                restoration_evidence="saved_receipt_only",
            )
            if artifact.get("state") != "verified":
                result["error"] = (
                    "saved window restored, but artifact verification did not pass; no replay"
                )
            return result
        if prior is not None or receipt is not None:
            raise ValueError("window already recorded; inspect or resume only")
        preview = h3.run_h3(runtime, pin, gpu, job, request, state_dir, output_dir)
        if preview.get("state") != "preview":
            raise ValueError("direct job already recorded or incompatible")
        if not apply:
            return dict(
                info,
                state="preview",
                next="--apply --expect-sha256",
                scope="loaded-model H3 window on one native-gated service",
            )
        try:
            status = client.call("/cesar/fleet/status")
            with _locked(ledger, gpu, create=False) as (_, _, last, head, _):
                if (
                    not last
                    or last["stage"] != "restored"
                    or status.get("version") != 1
                    or status.get("stage") != "restored"
                    or status.get("head") != head
                    or status.get("scope") != "this-http-service"
                ):
                    raise ValueError("native gate ledger mismatch")
            _loaded(client, model, "loaded")
            instance = require_quiet(client.call("/v1/telemetry"))
            original = resident_identity(client.port, _device(gpu)["pids"])
            identity = secrets.token_hex(16)
            intent = _encode(dict(binding=digest, window=identity))
            create_private(state, name + ".intent", intent)
            create_private(state, snapshot.name, body)
            if h3.profile(snapshot)[0] != body:
                raise ValueError("approved snapshot differs")
            snapshot_preview = h3.run_h3(
                runtime, pin, gpu, job, snapshot, state_dir, output_dir
            )
            if snapshot_preview.get("state") != "preview":
                raise ValueError("snapshot preflight failed")
            window = NativeWindow(
                ledger,
                gpu,
                identity,
                binding_digest(
                    model=model,
                    service=json.dumps(
                        [client.origin, original, instance, status["instance"]]
                    ),
                    request=digest,
                    script=pin,
                    execution=job,
                ),
                status["instance"],
            )
            stage = "drain"
            window.begin()
            info["admission"] = "native-http-service-only"
            require_quiet(client.call("/v1/telemetry"), instance)
            _loaded(client, model, "loaded")
            if listener(client.port) != original[0]:
                raise ValueError("listener changed")
            stage = "unload"
            with window.permit("unload") as token:
                client.call("/unload?wait=10", token)
            _loaded(client, model, "unloaded")
            _released(gpu, restore_floor_mib)
            require_quiet(client.call("/v1/telemetry"), instance)
            if listener(client.port) != original[0]:
                raise ValueError("listener changed")
            window.record("unloaded")
            window.record("media_intent")
            stage = "media"
            info["started"] = None
            result = h3.run_h3(
                runtime, pin, gpu, job, snapshot, state_dir, output_dir, apply=True
            )
            info["started"] = result.get("started")
            if (
                result.get("state") in ("verified", "failed")
                and result.get("started") is True
            ):
                terminal = h3._read(state, job + ".terminal.json", 4096)
                direct_intent = h3._read(state, job + ".intent.json", 73728)
                if terminal is None or direct_intent is None:
                    raise ValueError("missing backend receipt")
                saved = _decode_body(terminal)
                expected = "completed" if result["state"] == "verified" else "failed"
                if (
                    saved.get("state") != expected
                    or saved.get("started") is not True
                    or saved.get("intent_digest") != _sha(direct_intent)
                ):
                    raise ValueError("terminal mismatch")
                window.record("media_terminal", evidence=_sha(terminal))
            elif (
                result.get("state") in ("unavailable", "rejected")
                and result.get("started") is False
            ):
                window.record("not_submitted")
            else:
                raise ValueError("media execution not proven terminal")
            stage = "restore_gate"
            _released(gpu, restore_floor_mib)
            _loaded(client, model, "unloaded")
            require_quiet(client.call("/v1/telemetry"), instance)
            if listener(client.port) != original[0]:
                raise ValueError("listener changed")
            window.record("resources_free")
            window.record("restore_intent")
            stage = "restore"
            with window.permit("load") as token:
                client.call("/load", token)
            _loaded(client, model, "loaded")
            require_quiet(client.call("/v1/telemetry"), instance)
            if resident_identity(client.port, _device(gpu)["pids"]) != original:
                raise ValueError("restored worker not attributed")
            window.record("restored")
            stage = "save_result"
            create_private(
                state,
                name + ".result",
                _encode(
                    dict(
                        intent=_sha(intent),
                        restored_verified=True,
                        head=window.window._head,
                        media_state=result["state"],
                    )
                ),
            )
            report = dict(
                info,
                state=result["state"],
                artifact_result=result,
                restored_verified=True,
            )
            if result["state"] != "verified":
                report["error"] = (
                    "prior model restored, but media did not complete; no replay"
                )
            return report
        except (
            OSError,
            ValueError,
            TypeError,
            RuntimeError,
            KeyError,
            http.client.HTTPException,
        ):
            return dict(
                info,
                state="uncertain" if window is not None else "error",
                error=f"{stage} failed; preserve ledger and receipts; no replay or automatic restoration",
            )
        finally:
            if window is not None:
                window.close()

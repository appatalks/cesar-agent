"""Operator-approved concurrent ACE calls on distinct declared devices.

This is direct dispatch, not a scheduler, reservation or model controller.
The manifest fixes each route in advance; failures never reassign work.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat

import fleet
from fleet_ace_generate import _read, generate, request
from fleet_ace_protocol import _decode_body
from fleet_artifact import create_private
from fleet_audio import MAX_BYTES
from fleet_endpoint import resolve_many
from fleet_state import PrivateDirectory


def _encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def _digest(data):
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Leg:
    job: str
    endpoint: str
    model: str
    identity: str
    request_digest: str
    batch: int
    path: Path

    def dispatch(self, state, output, digest, apply, resume):
        return generate(
            self.endpoint,
            self.model,
            self.job,
            self.path,
            state,
            output,
            self.job,
            apply=apply,
            resume=resume,
            wave_pin=(digest, self.identity, self.request_digest),
        )


def _plan(manifest, allowed):
    path = Path(os.path.abspath(manifest))
    if path.resolve(strict=True) != path:
        raise ValueError("linked manifest")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("regular manifest required")
        doc = _decode_body(stream.read(65537))
    if (
        set(doc) != {"version", "wave", "jobs"}
        or type(doc["version"]) is not int
        or doc["version"] != 1
    ):
        raise ValueError("invalid wave")
    name = fleet.label(doc["wave"])
    jobs = doc["jobs"]
    if (
        not isinstance(jobs, list)
        or not 1 <= len(jobs) <= 4
        or not isinstance(allowed, list)
        or len(allowed) != len(jobs)
    ):
        raise ValueError("approve one endpoint per job, 1..4")
    names = {fleet.label(x) for x in allowed}
    if len(names) != len(jobs):
        raise ValueError("duplicate route")
    routes = resolve_many(names)
    devices = set()
    ids = set()
    legs = []
    for row in jobs:
        if not isinstance(row, dict) or set(row) != {"job", "endpoint", "model"}:
            raise ValueError("expected exact pinned job")
        job = fleet.label(row["job"])
        route = routes.get(fleet.label(row["endpoint"]))
        if (
            route is None
            or route.capability != "ace-step"
            or route.model != row["model"]
            or route.gpu.lower() in devices
            or job in ids
        ):
            raise ValueError("unknown, duplicate or incompatible job/device")
        devices.add(route.gpu.lower())
        ids.add(job)
        source = path.parent / (job + ".json")
        body, batch = request(source, route.model)
        legs.append(
            Leg(
                job,
                route.name,
                route.model,
                route.identity,
                _digest(body),
                batch,
                source,
            )
        )
    return name, legs


def _verified(output, leg, files):
    if not isinstance(files, list) or len(files) != leg.batch:
        raise ValueError("wrong output count")
    for index, record in enumerate(files, 1):
        name = f"{leg.job}-{index:02}.wav"
        if (
            not isinstance(record, dict)
            or set(record) != {"name", "size", "duration_seconds", "sha256"}
            or record["name"] != name
            or type(record["size"]) is not int
            or not 12 <= record["size"] <= MAX_BYTES
        ):
            raise ValueError("wrong output binding")
        with os.fdopen(output.open_file(name), "rb") as stream:
            before = os.fstat(stream.fileno())
            if before.st_size != record["size"]:
                raise ValueError("artifact size changed")
            digest = hashlib.sha256()
            remaining = before.st_size
            while remaining:
                chunk = stream.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ValueError("truncated artifact")
                digest.update(chunk)
                remaining -= len(chunk)
            current = os.stat(name, dir_fd=output.fd, follow_symlinks=False)
            if (
                not os.path.samestat(before, current)
                or current.st_ctime_ns != before.st_ctime_ns
                or digest.hexdigest() != record["sha256"]
            ):
                raise ValueError("artifact changed")
        output.check()


def wave(
    manifest,
    allowed,
    state_dir,
    output_dir,
    *,
    apply=False,
    resume=False,
    expect_sha256=None,
):
    if type(apply) is not bool or type(resume) is not bool or apply and resume:
        raise ValueError("invalid wave mode")
    name, legs = _plan(manifest, allowed)
    state_dir = Path(state_dir).absolute()
    output_dir = Path(output_dir).absolute()
    intent = _encode(
        dict(
            version=1,
            wave=name,
            output=str(output_dir),
            jobs=[[leg.job, leg.identity, leg.request_digest] for leg in legs],
        )
    )
    digest = _digest(intent)
    if (apply or expect_sha256 is not None) and expect_sha256 != digest:
        raise ValueError("approved wave digest required")
    info = dict(
        wave=name,
        request_digest=digest,
        admission="not_assessed",
        mapping="operator_declared",
        reserved=False,
        terminal_authority="not_established",
    )
    record = name + ".ace-wave.json"
    with PrivateDirectory(state_dir) as state, PrivateDirectory(output_dir) as output:
        prior = _read(state, record, 8192)
        if resume:
            if prior != intent:
                raise ValueError("missing or changed wave")
        else:
            if prior is not None:
                raise ValueError("wave already recorded; resume only")
            for leg in legs:
                if (
                    _read(state, leg.job + ".wave-files.json", 4096) is not None
                    or leg.dispatch(state_dir, output_dir, digest, False, False).get(
                        "state"
                    )
                    != "preview"
                ):
                    raise ValueError("job or output already recorded")
            if not apply:
                return dict(
                    info,
                    state="preview",
                    jobs=[
                        dict(job_id=leg.job, endpoint=leg.endpoint, model=leg.model)
                        for leg in legs
                    ],
                )
            create_private(state, record, intent)

        def execute(leg):
            result = dict(job_id=leg.job, endpoint=leg.endpoint, submitted=False)
            try:
                receipt_name = leg.job + ".wave-files.json"
                saved = _read(state, receipt_name, 4096)
                if saved is not None:
                    if not resume:
                        raise ValueError("unexpected receipt")
                    receipt = _decode_body(saved)
                    if (
                        set(receipt) != {"wave_digest", "job", "files"}
                        or receipt["wave_digest"] != digest
                        or receipt["job"] != leg.job
                    ):
                        raise ValueError("corrupt wave receipt")
                    _verified(output, leg, receipt["files"])
                    return dict(result, state="verified", files=receipt["files"])
                state.check()
                output.check()
                result["submitted"] = None if apply else False
                observed = leg.dispatch(state_dir, output_dir, digest, apply, resume)
                result["submitted"] = observed.get("submitted")
                if observed.get("state") != "downloaded":
                    return dict(
                        result,
                        state=observed.get("state", "error"),
                        published=observed.get("published", []),
                        error=observed.get("error", "inspect saved job"),
                    )
                files = observed["files"]
                _verified(output, leg, files)
                create_private(
                    state,
                    receipt_name,
                    _encode(dict(wave_digest=digest, job=leg.job, files=files)),
                )
                return dict(result, state="verified", files=files)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError):
                return dict(
                    result,
                    state="uncertain",
                    error="preserve job records and artifacts; no replay",
                )

        with ThreadPoolExecutor(max_workers=len(legs)) as pool:
            jobs = list(pool.map(execute, legs))
        if any(job["state"] != "verified" for job in jobs):
            return dict(
                info,
                state="incomplete",
                jobs=jobs,
                error="inspect each leg; resume never submits missing jobs",
            )
        return dict(info, state="verified", jobs=jobs, creative_approval=False)

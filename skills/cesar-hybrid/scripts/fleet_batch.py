"""Read-only placement of independent, not-yet-submitted work on dedicated GPUs."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
import os
import re
import stat

import fleet
from fleet_endpoint import resolve_many
from fleet_matching import match
import fleet_node as node

MAX_MANIFEST = 65536
MAX_JOBS = 64
MAX_ENDPOINTS = 32
_PIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}")


@dataclass(frozen=True)
class Job:
    job_id: str
    capability: str
    model: str
    min_free_mib: int
    endpoints: tuple[str, ...]


def _labels(values):
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_ENDPOINTS:
        raise ValueError("expected 1..32 endpoints")
    names = tuple(fleet.label(value) for value in values)
    if len(set(names)) != len(names):
        raise ValueError("duplicate endpoint")
    return names


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _job(row):
    if not isinstance(row, dict) or set(row) != {
        "job_id",
        "capability",
        "model",
        "min_free_mib",
        "endpoints",
    }:
        raise ValueError("unexpected job fields")
    for field in ("capability", "model"):
        pin = row[field]
        if not isinstance(pin, str) or not _PIN.fullmatch(pin) or "://" in pin:
            raise ValueError("expected an exact model and capability")
    minimum = row["min_free_mib"]
    if type(minimum) is not int or not 0 <= minimum < 2**63:
        raise ValueError("invalid memory floor")
    return Job(
        fleet.label(row["job_id"]),
        row["capability"],
        row["model"],
        minimum,
        _labels(row["endpoints"]),
    )


def _manifest(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError
            raw = stream.read(MAX_MANIFEST + 1)
        if len(raw) > MAX_MANIFEST:
            raise ValueError
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
        if (
            not isinstance(data, dict)
            or set(data) != {"version", "project", "jobs"}
            or type(data["version"]) is not int
            or data["version"] != 1
            or not isinstance(data["jobs"], list)
            or not 1 <= len(data["jobs"]) <= MAX_JOBS
        ):
            raise ValueError
        project = fleet.label(data["project"])
        jobs = [_job(row) for row in data["jobs"]]
        if len({j.job_id for j in jobs}) != len(jobs):
            raise ValueError
        return project, jobs
    except (OSError, TypeError, ValueError, RecursionError):
        raise ValueError(
            "invalid or unreadable batch manifest; expected 1..64 unique jobs"
        ) from None


def _eligibility(job, alias, approved, endpoints):
    if alias not in approved:
        return "endpoint not approved"
    binding = endpoints.get(alias)
    if binding is None:
        return "unknown or changed endpoint"
    if binding.capability != job.capability or binding.model != job.model:
        return "capability or model mismatch"
    return None


def _inventory(bindings):
    # Only eligible registered aliases are probed. A host may have several GPUs.
    hosts = list(dict.fromkeys(e.ssh for e in bindings))
    with ThreadPoolExecutor(max_workers=4) as pool:
        reports = dict(zip(hosts, pool.map(fleet.probe, hosts)))
    samples = {}
    for binding in bindings:
        gpu = binding.gpu.lower()
        report = reports[binding.ssh]
        devices = report.get("gpus", {})
        device = devices.get(binding.gpu)
        if report.get("error") or not node.valid_device(binding.gpu, device):
            device = None
        # Multiple routes (even SSH aliases) do not create extra capacity.
        # A conflicting or unknown view must not hide observed occupancy.
        samples.setdefault(gpu, {})[binding.ssh] = device
    return samples


def plan_batch(manifest, allowed, limit=4):
    """One proposed wave only. No engine contact, queue writes or reservations."""
    if type(limit) is not int or not 1 <= limit <= MAX_ENDPOINTS:
        raise ValueError("--max-parallel must be 1..32")
    approved = set(_labels(allowed))
    project, jobs = _manifest(manifest)
    names = {alias for job in jobs for alias in job.endpoints if alias in approved}
    endpoints = resolve_many(names)
    reasons = [
        {a: _eligibility(job, a, approved, endpoints) for a in job.endpoints}
        for job in jobs
    ]
    eligible = {
        a: endpoints[a]
        for row in reasons
        for a, reason in row.items()
        if reason is None
    }
    samples = _inventory(eligible.values())
    choices = []
    for job, row in zip(jobs, reasons):
        by_gpu = {}
        for alias, reason in row.items():
            if reason is not None:
                continue
            gpu = eligible[alias].gpu.lower()
            for sample in samples[gpu].values():
                reason = fleet.blocker(sample, job.min_free_mib)
                if reason:
                    row[alias] = reason
                    break
            else:
                by_gpu.setdefault(gpu, alias)
        choices.append(by_gpu)

    assigned = match([list(row) for row in choices], limit)
    used = {gpu for gpu in assigned if gpu is not None}
    results = []
    for job, row, candidates, gpu in zip(jobs, reasons, choices, assigned):
        selected = None
        waiting = None
        if gpu is not None:
            alias = candidates[gpu]
            selected = dict(endpoint=alias, node=eligible[alias].node)
        elif not candidates:
            waiting = "no eligible GPU"
        else:
            waiting = (
                "GPU assigned to another job"
                if all(candidate in used for candidate in candidates)
                else "parallel limit"
            )
        results.append(
            dict(
                job_id=job.job_id,
                capability=job.capability,
                model=job.model,
                recommended=selected,
                waiting_reason=waiting,
                blockers=row,
            )
        )
    count = sum(gpu is not None for gpu in assigned)
    return dict(
        project=project,
        planned=count,
        waiting=len(jobs) - count,
        max_parallel=limit,
        reserved=False,
        admission="not_assessed",
        jobs=results,
    )

"""Offline scheduler experiment: grant distribution and journal overhead only."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import statistics
import sys
import tempfile
import time

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "skills/cesar-hybrid/scripts")
)
from fleet_sim import Job, Journal, Offer  # noqa: E402

GPU = "GPU-00000000-0000-0000-0000-00000000000a"


def benchmark():
    projects = [f"p{i}" for i in range(8)]
    routes = frozenset(("user", project, "work") for project in projects)

    def offer():
        return Offer(GPU, routes, 4096, True)

    order = []
    claim_ms = []
    with tempfile.TemporaryDirectory() as tmp:
        journal = Journal(Path(tmp) / "synthetic.sqlite", "host", create=True)
        start = time.perf_counter()
        # Submit in project order to test whether an early backlog monopolizes
        # the card. All jobs fit. Priority is fixed per project, cycling 0..3.
        for i, project in enumerate(projects):
            for n in range(32):
                name = f"{project}-{n}"
                digest = hashlib.sha256(name.encode()).hexdigest()
                journal.submit(
                    Job(name, "user", project, GPU, "work", digest, 1024, i % 4),
                    offer(),
                )
        for _ in range(256):
            before = time.perf_counter()
            job = journal.claim(offer())
            claim_ms.append(1000 * (time.perf_counter() - before))
            if job is None:
                raise RuntimeError("simulation stalled")
            order.append(job["project"])
            key = job["job_id"], job["generation"], job["job_id"]
            journal.acknowledge(*key)
            journal.settle(*key, "completed", "synthetic-receipt")
        elapsed = time.perf_counter() - start
        if journal.claim(offer()) or Counter(order) != Counter(projects * 32):
            raise RuntimeError("unexpected job count")
    print(
        json.dumps(
            dict(
                profile="simulated-exclusive",
                jobs=len(order),
                first_128_by_project=Counter(order[:128]),
                median_claim_ms=round(statistics.median(claim_ms), 3),
                journal_seconds=round(elapsed, 3),
            ),
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    benchmark()

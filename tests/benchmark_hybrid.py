"""Measure the offline lifecycle, not provider performance or quota."""

import json
import sqlite3
import statistics
import tempfile
import time
from contextlib import closing
from pathlib import Path

from test_hybrid import SKILL, api, cesar


def benchmark():
    spec = json.loads((SKILL / "example.json").read_text())
    samples = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for index in range(10):
            start = time.perf_counter()
            with closing(sqlite3.connect(root / f"{index}.sqlite")) as db:
                run = cesar.Run(db, api.config("mock"), spec, root / "queue")
                run.execute(spec)
                task = run.tasks["marker"]
                if task["state"] != "ACCEPTED" or task["attempt"] != 2:
                    raise RuntimeError("mock correction failed")
            samples.append(1000 * (time.perf_counter() - start))
    print(
        json.dumps(
            dict(
                profile="mock",
                accepted=len(samples),
                median_ms=statistics.median(samples),
                tokens=None,
                peak_vram=None,
            )
        )
    )


if __name__ == "__main__":
    benchmark()

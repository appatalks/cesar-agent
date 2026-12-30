"""Deterministic bipartite job-to-device matching (pure stdlib, no I/O).

match() assigns eligible physical device keys to independent jobs using
augmenting paths (Kuhn-style), prioritizing jobs in input order: an
already-assigned job is never dropped, but may be moved to another
permitted device when a later constrained job needs it. Unused devices
are preferred over displacing another job.
"""

MAX_JOBS = 64
MAX_KEYS_PER_JOB = 32


def match(choices: list[list[str]], limit: int) -> list[str | None]:
    """Assign one eligible device key per job, or None.

    choices[i] lists already eligible device keys for job i in preference
    order (may contain duplicates, may be empty). At most `limit` jobs are
    assigned; assignment maximizes the number of jobs matched. No device
    key is ever duplicated across jobs, and `choices` is not mutated.
    """
    if not isinstance(limit, int) or isinstance(limit, bool):
        raise ValueError(f"limit must be an int, got {type(limit).__name__}")
    if not 1 <= limit <= MAX_JOBS:
        raise ValueError(f"limit must be in 1..{MAX_JOBS}, got {limit}")
    if not isinstance(choices, list):
        raise ValueError(f"choices must be a list, got {type(choices).__name__}")
    if len(choices) > MAX_JOBS:
        raise ValueError(f"at most {MAX_JOBS} jobs allowed, got {len(choices)}")
    for row in choices:
        if not isinstance(row, list):
            raise ValueError(
                f"each job's choices must be a list, got {type(row).__name__}"
            )
        if len(row) > MAX_KEYS_PER_JOB:
            raise ValueError(f"at most {MAX_KEYS_PER_JOB} keys per job, got {len(row)}")
        for key in row:
            if not isinstance(key, str) or not key:
                raise ValueError(f"device keys must be nonempty strings, got {key!r}")

    assigned: list[str | None] = [None] * len(choices)
    owner: dict[str, int] = {}  # device key -> job index currently holding it

    def augment(job: int) -> bool:
        """Find an augmenting path for `job`; grow the matching by one if found."""
        visited: set[str] = set()

        def dfs(j: int) -> bool:
            # Prefer an unused device before displacing another job.
            for key in choices[j]:
                if key not in owner:
                    owner[key] = j
                    assigned[j] = key
                    return True
            # Otherwise search augmenting paths over occupied devices.
            for key in choices[j]:
                if key in visited:
                    continue
                visited.add(key)
                prev = owner.get(key)
                if prev is None:
                    continue
                if dfs(prev):
                    owner[key] = j
                    assigned[j] = key
                    return True
            return False

        return dfs(job)

    assigned_count = 0
    for job in range(len(choices)):
        if assigned_count == limit:
            break
        if augment(job):
            assigned_count += 1
    return assigned

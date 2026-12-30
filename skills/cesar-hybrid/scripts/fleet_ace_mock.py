"""Synthetic ACE-Step task boundary for Fleet owner tests. No HTTP or audio I/O.

The simulated API uses a separate durable mock store for task identity and
terminal evidence. Its file references are labels only, never fetch targets.
"""

from dataclasses import dataclass
import hashlib
import json

from fleet_ace_protocol import MAX_BATCH_SIZE, parse_poll, parse_submission
from fleet_endpoint import Endpoint, resolve
from fleet_engine_store import DurableMockEngine


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


@dataclass(frozen=True)
class AceRequest:
    model: str
    batch_size: int

    def __post_init__(self):
        if (
            type(self.batch_size) is not int
            or not 1 <= self.batch_size <= MAX_BATCH_SIZE
        ):
            raise ValueError("invalid synthetic batch size")
        if not isinstance(self.model, str) or not 1 <= len(self.model) <= 128:
            raise ValueError("invalid model pin")

    @property
    def body(self):
        # Deliberately no lyrics, project paths, URLs or user prompt surface.
        return _encode(
            dict(
                model=self.model,
                batch_size=self.batch_size,
                audio_format="wav",
                prompt="synthetic-check",
            )
        )

    @property
    def digest(self):
        return hashlib.sha256(self.body).hexdigest()


class AceMockAdapter:
    """One host-selected endpoint, model and batch profile, with durable mock tasks."""

    request_capability = "ace-step"

    def __init__(self, engine, *, endpoint, batch_size=1):
        if not isinstance(engine, DurableMockEngine) or not isinstance(
            endpoint, Endpoint
        ):
            raise TypeError("dedicated endpoint and durable mock engine required")
        if endpoint.capability != self.request_capability:
            raise ValueError("ACE-Step endpoint required")
        self.engine = engine
        self.endpoint = endpoint
        self.request_model = endpoint.model
        self.request = AceRequest(endpoint.model, batch_size)

    @property
    def store_id(self):
        return self.engine.store_id

    def freeze_request(self, payload, *, model):
        if model != self.request_model or _encode(payload) != self.request.body:
            raise ValueError("expected the pinned synthetic request")
        return self.request

    def verify_request(self, body, *, digest, model):
        if (
            model != self.request_model
            or not isinstance(body, bytes)
            or body != self.request.body
            or digest != self.request.digest
        ):
            raise ValueError("ACE-Step request mismatch")
        return self.request

    def _check(self, binding):
        current = resolve(
            self.endpoint.name,
            model=self.request_model,
            capability=self.request_capability,
        )
        if (
            current != self.endpoint
            or binding.gpu.lower() != current.gpu.lower()
            or binding.digest != self.request.digest
        ):
            raise ValueError("ACE-Step request or endpoint changed")

    def _release_task(self, binding, body):
        # Simulate /release_task: commit the execution before returning its ID.
        if body != self.request.body:
            raise ValueError("unexpected task payload")
        return _encode({"code": 200, "data": {"task_id": self.engine.launch(binding)}})

    def _query_result(self, body, observed):
        # Simulate /query_result for exactly one task. No remote file exists.
        task_id = observed.execution_id
        if body != _encode({"task_id_list": [task_id]}):
            raise ValueError("unexpected task selector")
        status = {None: 0, "completed": 1, "failed": 2}[observed.outcome]
        task = dict(task_id=task_id, status=status)
        if status == 1:
            task["result"] = json.dumps(
                [
                    {"file": f"/v1/audio?path=/mock/{task_id}/{i}.wav"}
                    for i in range(self.request.batch_size)
                ]
            )
        return _encode({"code": 200, "data": [task]})

    def launch(self, binding, body):
        self.verify_request(body, digest=binding.digest, model=self.request_model)
        self._check(binding)
        task_id = parse_submission(self._release_task(binding, body))
        observed = self.engine.lookup(binding)
        if observed is None or observed.execution_id != task_id:
            raise ValueError("task does not match mock execution")
        return task_id

    def lookup(self, binding):
        self._check(binding)
        observed = self.engine.lookup(binding)
        if observed is None:
            return None
        if observed.outcome not in (None, "completed", "failed"):
            raise ValueError("unsupported engine outcome")
        task_id = observed.execution_id
        status, refs = parse_poll(
            self._query_result(_encode({"task_id_list": [task_id]}), observed),
            task_id=task_id,
            batch_size=self.request.batch_size,
        )
        if status != (observed.outcome or "pending"):
            raise ValueError("task disagrees with engine evidence")
        if any(
            ref != f"/v1/audio?path=/mock/{task_id}/{i}.wav"
            for i, ref in enumerate(refs)
        ):
            raise ValueError("artifact labels belong to a different synthetic batch")
        # This proves mock engine settlement, NOT artifact receipt or acceptance.
        return observed

"""Request-verifying mock adapter; never invokes inference or arbitrary commands."""

from fleet_engine import MockEngine
from fleet_engine_store import DurableMockEngine
from fleet_request import freeze, verify


class BoundMockAdapter:
    """Verify admitted bytes at the simulated engine boundary before launch.

    Only storage-only mock engines are accepted. No provider, endpoint, HTTP,
    GPU, subprocess or cancellation implementation is attached here. The engine
    records the verified body's digest in its binding, not the prompt text.
    Mock stop requests and acknowledgements are forwarded to the engine; this
    is stop bookkeeping only, with no actual cancellation implementation.
    """

    request_capability = "inference"
    freeze_request = staticmethod(freeze)
    verify_request = staticmethod(verify)

    def __init__(self, engine, *, model, endpoint=None):
        if not isinstance(engine, (MockEngine, DurableMockEngine)):
            raise TypeError("a mock engine is required")
        if not isinstance(model, str) or not model or len(model) > 128:
            raise ValueError("an explicit model pin is required")
        if endpoint is not None and (
            endpoint.model != model or endpoint.capability != self.request_capability
        ):
            raise ValueError("endpoint model or capability mismatch")
        self.engine = engine
        self.request_model = model
        self.endpoint = endpoint

    @property
    def store_id(self):
        return getattr(self.engine, "store_id", None)

    def launch(self, binding, body):
        # Never trust an InferenceRequest object or caller-supplied digest alone.
        if (
            self.endpoint is not None
            and self.endpoint.gpu.lower() != binding.gpu.lower()
        ):
            raise ValueError("endpoint GPU mismatch")
        verify(body, digest=binding.digest, model=self.request_model)
        return self.engine.launch(binding)

    def lookup(self, binding):
        return self.engine.lookup(binding)

    def finish(self, execution_id, outcome):
        return self.engine.finish(execution_id, outcome)

    def request_stop(self, binding):
        return self.engine.request_stop(binding)

    def acknowledge_stop(self, execution_id):
        return self.engine.acknowledge_stop(execution_id)

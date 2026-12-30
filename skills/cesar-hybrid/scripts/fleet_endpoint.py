"""Operator-declared dedicated GPU endpoints. No HTTP, credential or SSH access."""

from dataclasses import asdict, dataclass
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import fleet_node as node
from fleet_state import PrivateDirectory, StateChanged
from fleet_artifact import create_private

_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_PIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}")


def _fingerprint(variable):
    if not isinstance(variable, str) or not re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_]{0,127}", variable
    ):
        raise ValueError("expected an endpoint environment variable name")
    value = os.environ.get(variable, "")
    try:
        if (
            not value.isascii()
            or len(value) > 1024
            or re.search(r"[\x00-\x20\x7f@?#%\\]", value)
        ):
            raise ValueError
        url = urlsplit(value)
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.netloc.endswith(":")
        ):
            raise ValueError
        host = url.hostname.lower().removesuffix(".")
        try:
            host = ipaddress.ip_address(host).compressed
        except ValueError:
            if re.fullmatch(r"[0-9.]+", host) or not all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                for part in host.split(".")
            ):
                raise ValueError from None
        port = (
            url.port if url.port is not None else (443 if url.scheme == "https" else 80)
        )
        if not port or not re.fullmatch(
            r"(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*/?", url.path
        ):
            raise ValueError
    except ValueError:
        raise ValueError(
            "missing or invalid endpoint base URL; omit credentials, queries and fragments"
        ) from None
    normalized = [url.scheme, host, port, url.path.removesuffix("/")]
    return hashlib.sha256(json.dumps(normalized).encode()).hexdigest()


@dataclass(frozen=True)
class Endpoint:
    name: str
    node: str
    ssh: str | None
    gpu: str
    capability: str
    model: str
    url_env: str
    url_digest: str

    def __post_init__(self):
        for value in (
            self.name,
            self.node,
            self.ssh if self.ssh is not None else "local",
        ):
            if not isinstance(value, str) or not _LABEL.fullmatch(value):
                raise ValueError("invalid endpoint or node label")
        if not all(
            isinstance(x, str) and _PIN.fullmatch(x)
            for x in (self.model, self.capability)
        ):
            raise ValueError("invalid endpoint capability or model pin")
        if (
            not isinstance(self.gpu, str)
            or not node.UUID.fullmatch(self.gpu)
            or not isinstance(self.url_digest, str)
            or not re.fullmatch("[a-f0-9]{64}", self.url_digest)
            or not isinstance(self.url_env, str)
            or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", self.url_env)
        ):
            raise ValueError("invalid endpoint binding")

    def check_node(self, record):
        if (
            record["gpu"] != self.gpu
            or record["ssh"] != self.ssh
            or self.capability not in record["capabilities"]
        ):
            raise ValueError("node, GPU or capability changed; review endpoint binding")

    @property
    def identity(self):
        return hashlib.sha256(_encode(self)).hexdigest()


def _encode(binding):
    return json.dumps(asdict(binding), sort_keys=True, separators=(",", ":")).encode()


def _root():
    return Path.home() / ".config/cesar-fleet/endpoints"


def _records(guard):
    by_name = {}
    devices = {}
    for filename in os.listdir(guard.fd):
        if not filename.endswith(".json"):
            continue
        with os.fdopen(guard.open_file(filename), "rb") as stream:
            raw = stream.read(4097)
        if len(raw) > 4096:
            raise ValueError
        binding = Endpoint(**json.loads(raw))
        if filename != binding.name + ".json" or _encode(binding) != raw:
            raise ValueError
        if (
            devices.setdefault(binding.url_digest, binding.gpu.lower())
            != binding.gpu.lower()
        ):
            raise ValueError
        by_name[binding.name] = binding
    guard.check()
    return by_name, devices


def bind(name, node_name, record, capability, model, url_env, *, apply=False):
    """Bind a registered node snapshot. Never modify an existing declaration."""
    binding = Endpoint(
        name,
        node_name,
        record["ssh"],
        record["gpu"],
        capability,
        model,
        url_env,
        _fingerprint(url_env),
    )
    binding.check_node(record)
    root = _root()
    action = "preview"
    try:
        if apply:
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.path.lexists(root):
            with PrivateDirectory(root) as guard:
                fcntl.flock(guard.fd, fcntl.LOCK_EX if apply else fcntl.LOCK_SH)
                by_name, devices = _records(guard)
                if name in by_name:
                    if by_name[name] != binding:
                        raise ValueError
                    action = "unchanged"
                elif (
                    devices.get(binding.url_digest, binding.gpu.lower())
                    != binding.gpu.lower()
                ):
                    raise ValueError
                elif apply:
                    create_private(guard, name + ".json", _encode(binding))
                    action = "registered"
    except (OSError, StateChanged, TypeError, ValueError, RecursionError):
        raise ValueError(
            "conflicting or unsafe endpoint registry; no rebind permitted"
        ) from None
    return dict(
        action=action,
        endpoint=name,
        node=node_name,
        model=model,
        capability=capability,
        mapping="operator_declared",
        admission="not_assessed",
        reserved=False,
    )


def resolve_many(names):
    """Read one registry snapshot. Omit missing or drifted routes, never probe."""
    from fleet import read_node

    if not names:
        return {}
    try:
        with PrivateDirectory(_root()) as guard:
            fcntl.flock(guard.fd, fcntl.LOCK_SH)
            records, _ = _records(guard)
    except (OSError, StateChanged, TypeError, ValueError, RecursionError):
        raise ValueError("missing or unsafe dedicated endpoint registry") from None
    valid = {}
    for name in names:
        try:
            endpoint = records[name]
            if endpoint.url_digest != _fingerprint(endpoint.url_env):
                continue
            endpoint.check_node(read_node(endpoint.node))
        except (OSError, TypeError, ValueError, RecursionError, KeyError):
            continue
        valid[name] = endpoint
    return valid


def resolve(name, *, model, capability):
    """Recheck URL, pin and declared node identity without contacting the engine."""
    endpoint = resolve_many([name]).get(name)
    if endpoint is None or endpoint.model != model or endpoint.capability != capability:
        raise ValueError("unknown, changed or incompatible dedicated endpoint")
    return endpoint

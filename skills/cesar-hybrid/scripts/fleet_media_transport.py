"""Opt-in transport for the synthetic CPU media worker, not a job scheduler.

Remote source is streamed to an existing, explicitly approved SSH alias. No
install, generic command, endpoint URL or GPU operation is exposed. A lost
connection is uncertain; this module never retries or claims remote settlement.
"""

from contextlib import closing
import math
import os
from pathlib import Path
import re
import selectors
import shlex
import signal
import subprocess
import sys
import time

from fleet_media import MediaRequest, verify_packet

MAX_PACKET = 65536
ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


class TransportError(RuntimeError):
    def __init__(self, *, uncertain):
        self.uncertain = uncertain
        super().__init__(
            "media worker outcome unknown; no automatic retry"
            if uncertain
            else "media worker did not start"
        )


def _command(host):
    source = Path(__file__).with_name("fleet_media.py")
    if host is None:
        return [sys.executable, "-I", "-B", str(source), "worker"]
    code = source.read_text(encoding="utf-8")
    return [
        "ssh",
        "-T",
        "-a",
        "-x",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectionAttempts=1",
        "-o",
        "ConnectTimeout=5",
        host,
        "python3 -I -B -c " + shlex.quote(code) + " worker",
    ]


def validate_route(host, allowed_hosts):
    """Check trusted operator policy without starting a worker or probing a host."""
    if not isinstance(allowed_hosts, (tuple, list, set, frozenset)):
        raise ValueError("approved aliases must be an explicit collection")
    if host is None and allowed_hosts:
        raise ValueError("an explicit SSH target is required with an allowlist")
    if host is not None and (
        not isinstance(host, str)
        or not ALIAS.fullmatch(host)
        or host not in allowed_hosts
    ):
        raise ValueError("SSH alias is not explicitly approved")


def run(request, *, host=None, allowed_hosts=(), timeout=15):
    """Return a verified packet, only after worker EOF and successful exit.

    allowed_hosts is trusted caller policy, never a field from a media request.
    Cancellation of this transport does not prove that remote work has stopped.
    """
    if not isinstance(request, MediaRequest):
        raise ValueError("a media request is required")
    request = MediaRequest.from_bytes(request.body)
    validate_route(host, allowed_hosts)
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not 1 <= timeout <= 30
        or not math.isfinite(timeout)
    ):
        raise ValueError("timeout must be finite and within 1..30 seconds")
    command = _command(host)
    deadline = time.monotonic() + timeout
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        raise TransportError(uncertain=False) from None
    try:
        with (
            closing(process.stdin),
            closing(process.stdout),
            selectors.DefaultSelector() as selector,
        ):
            process.stdin.write(request.body)  # <=1024 bytes, below pipe capacity
            process.stdin.close()
            selector.register(process.stdout, selectors.EVENT_READ)
            packet = bytearray()
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise TimeoutError
                chunk = os.read(
                    process.stdout.fileno(), min(8192, MAX_PACKET + 1 - len(packet))
                )
                if not chunk:
                    break
                packet.extend(chunk)
                if len(packet) > MAX_PACKET:
                    raise ValueError("worker response exceeds limit")
            if process.wait(timeout=max(0, deadline - time.monotonic())) != 0:
                raise ValueError("worker failed")
            packet = bytes(packet)
            verify_packet(request, packet)
            return packet
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.TimeoutExpired):
        raise TransportError(uncertain=True) from None
    finally:
        # This is only the locally created process group. For SSH it does not
        # establish remote process exit, nor authorize a retry or reservation release.
        if process.poll() is None:
            # The unreaped child keeps this PID reserved until our wait.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.wait()

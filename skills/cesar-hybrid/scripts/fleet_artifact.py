"""Atomic artifact publishing for fleet media packets."""

from __future__ import annotations

import hashlib
import os
import re

from fleet_media import MediaRequest, verify_packet
from fleet_state import PrivateDirectory

_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,90}\.wav")


def _write_all(fd: int, data: bytes) -> None:
    """Write all bytes to fd, handling partial writes."""
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        if n <= 0:
            raise OSError("write returned non-positive")
        view = view[n:]


def create_private(guard, name, data):
    """Publish complete bytes under one guarded basename, never replacing it."""
    if not name or name in (".", "..") or "/" in name:
        raise ValueError("expected a basename")
    fd = guard.fd
    temp_name = f".tmp{os.urandom(8).hex()}"
    guard.check()
    temp_fd = os.open(
        temp_name,
        os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
        dir_fd=fd,
    )
    try:
        try:
            _write_all(temp_fd, data)
            os.fsync(temp_fd)
        finally:
            # Even a failed close can have released the descriptor.
            os.close(temp_fd)
        guard.check()
        os.link(temp_name, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    finally:
        # Never remove a published destination, even if sync fails later.
        os.unlink(temp_name, dir_fd=fd)
    os.fsync(fd)
    guard.check()


def validate_name(name):
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        raise ValueError("invalid artifact name")


def receipt(request, name, wav):
    return {
        "job_id": request.job_id,
        "project": request.project,
        "request_digest": request.digest,
        "artifact": name,
        "size": len(wav),
        "sha256": hashlib.sha256(wav).hexdigest(),
    }


def publish(request: MediaRequest, packet: bytes, output_dir: str, name: str) -> dict:
    """Verify a packet and create a new WAV in a private output directory."""
    request = MediaRequest.from_bytes(request.body)
    wav = verify_packet(request, packet)
    validate_name(name)
    with PrivateDirectory(output_dir) as guard:
        create_private(guard, name, wav)
    return receipt(request, name, wav)

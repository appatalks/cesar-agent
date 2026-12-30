"""Explicit recovery of an existing ACE batch; no submission or GPU authority.

Preview is offline. Apply polls once and fetches only validated same-origin WAV
references. Every file is staged privately, parsed locally and published with
no replacement. A partial publish is reported, never rolled back or retried.
"""

import http.client
import os
from pathlib import Path
import stat
import struct
import uuid

import fleet
from fleet_ace_protocol import _file_path, _validate_task_id
from fleet_ace_status import checked_target, connection_for, query
from fleet_artifact import validate_name
from fleet_audio import MAX_BYTES, _scan
from fleet_endpoint import resolve
from fleet_state import PrivateDirectory


def _absent(guard, names):
    for name in names:
        try:
            os.stat(name, dir_fd=guard.fd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        raise ValueError("destination already exists")


def _download(guard, endpoint, ref, temp, staged):
    _file_path(ref)
    target = checked_target(endpoint)
    conn = connection_for(target)
    fd = None
    try:
        conn.request(
            "GET",
            target.path.rstrip("/") + ref,
            headers={"Accept": "audio/wav", "Connection": "close"},
        )
        response = conn.getresponse()
        if response.status != 200 or response.getheader("Content-Encoding") not in (
            None,
            "identity",
        ):
            raise ValueError("audio response unavailable")
        length = response.getheader("Content-Length")
        transfer = response.getheader("Transfer-Encoding")
        if transfer is not None and (
            transfer.lower() != "chunked" or length is not None
        ):
            raise ValueError("ambiguous audio framing")
        if length is not None:
            if (
                not length.isascii()
                or not length.isdecimal()
                or not 12 <= int(length) <= MAX_BYTES
            ):
                raise ValueError("invalid audio length")
            length = int(length)
        guard.check()
        fd = os.open(
            temp,
            os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=guard.fd,
        )
        opened = os.fstat(fd)
        staged.append((temp, (opened.st_dev, opened.st_ino)))
        with os.fdopen(fd, "w+b") as stream:
            fd = None
            total = 0
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_BYTES or (length is not None and total > length):
                    raise ValueError("audio too large")
                if stream.write(chunk) != len(chunk):
                    raise OSError("short write")
            if total < 12 or (length is not None and total != length):
                raise ValueError("truncated audio")
            stream.flush()
            os.fsync(stream.fileno())
            before = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(before.st_mode)
                or before.st_nlink != 1
                or before.st_size != total
            ):
                raise ValueError("staged file changed")
            stream.seek(0)
            report = _scan(stream, total)
            after = os.fstat(stream.fileno())
            if (
                before.st_dev,
                before.st_ino,
                before.st_size,
                before.st_mtime_ns,
                before.st_ctime_ns,
            ) != (
                after.st_dev,
                after.st_ino,
                after.st_size,
                after.st_mtime_ns,
                after.st_ctime_ns,
            ):
                raise ValueError("staged file changed")
        guard.check()
        return report, (before.st_dev, before.st_ino)
    finally:
        if fd is not None:
            os.close(fd)
        conn.close()


def fetch(
    endpoint_name,
    model,
    task_id,
    batch_size,
    output_dir,
    stem,
    *,
    apply=False,
    expected_endpoint=None,
):
    """Explicitly download a known task's full WAV batch, or preview offline."""
    if (
        type(apply) is not bool
        or type(batch_size) is not int
        or not 1 <= batch_size <= 4
    ):
        raise ValueError("invalid batch size")
    _validate_task_id(task_id)
    stem = fleet.label(stem)
    names = [f"{stem}-{i:02}.wav" for i in range(1, batch_size + 1)]
    for name in names:
        validate_name(name)
    endpoint = resolve(endpoint_name, model=model, capability="ace-step")
    if expected_endpoint is not None and endpoint != expected_endpoint:
        raise ValueError("endpoint changed after submission binding")
    info = dict(
        endpoint=endpoint.name,
        model=endpoint.model,
        admission="not_assessed",
        terminal_authority="not_established",
        submitted=False,
        reserved=False,
        artifacts=names,
    )
    published = []
    staged = []
    stage = "preflight"
    try:
        with PrivateDirectory(Path(output_dir).absolute()) as guard:
            _absent(guard, names)
            if not apply:
                return {**info, "state": "preview", "next": "--apply"}
            stage = "query"
            status, refs = query(endpoint, task_id, batch_size)
            if status != "completed":
                return {
                    **info,
                    "state": "not_ready",
                    "reported_status": status,
                    "error": "task did not report a complete batch",
                }
            if (
                len(refs) != batch_size
                or len({_file_path(ref) for ref in refs}) != batch_size
            ):
                raise ValueError("incomplete or duplicated batch")
            stage = "download"
            reports = []
            try:
                for ref in refs:
                    temp = ".cesar-ace-" + uuid.uuid4().hex + ".tmp"
                    reports.append(_download(guard, endpoint, ref, temp, staged))
                stage = "publish"
                for (temp, opened_identity), name, (_, identity) in zip(
                    staged, names, reports, strict=True
                ):
                    guard.check()
                    current = os.stat(temp, dir_fd=guard.fd, follow_symlinks=False)
                    if (
                        not stat.S_ISREG(current.st_mode)
                        or current.st_nlink != 1
                        or (current.st_dev, current.st_ino) != identity
                        or identity != opened_identity
                    ):
                        raise ValueError("staged file replaced")
                    os.link(
                        temp,
                        name,
                        src_dir_fd=guard.fd,
                        dst_dir_fd=guard.fd,
                        follow_symlinks=False,
                    )
                    published.append(name)
                    linked = os.stat(name, dir_fd=guard.fd, follow_symlinks=False)
                    if (
                        not stat.S_ISREG(linked.st_mode)
                        or (linked.st_dev, linked.st_ino) != identity
                    ):
                        raise ValueError("published file changed")
                os.fsync(guard.fd)
                guard.check()
            finally:
                for temp, identity in staged:
                    try:
                        current = os.stat(temp, dir_fd=guard.fd, follow_symlinks=False)
                        if (
                            stat.S_ISREG(current.st_mode)
                            and (current.st_dev, current.st_ino) == identity
                        ):
                            os.unlink(temp, dir_fd=guard.fd)
                    except FileNotFoundError:
                        pass
            return {
                **info,
                "state": "downloaded",
                "files": [
                    {
                        "name": name,
                        "sha256": r["sha256"],
                        "size": r["size"],
                        "duration_seconds": r["duration_seconds"],
                    }
                    for name, (r, _) in zip(names, reports, strict=True)
                ],
            }
    except (
        OSError,
        ValueError,
        TypeError,
        RuntimeError,
        http.client.HTTPException,
        struct.error,
    ):
        return {
            **info,
            "state": "partial" if published else "error",
            "published": published,
            "error": f"{stage} failed; no files overwritten or work resubmitted",
        }

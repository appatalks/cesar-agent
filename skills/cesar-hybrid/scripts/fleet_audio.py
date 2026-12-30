"""Read-only, streaming local WAV measurements. No decoders, network or GPU."""

from array import array
import hashlib
import math
from operator import mul
import os
import re
import stat
import struct
import sys

MAX_BYTES = 256 * 1024 * 1024
MAX_SECONDS = 1800
MAX_CHUNKS = 4096


def _format(body):
    if len(body) not in (16, 18, 40):
        raise ValueError("unsupported format size")
    tag, channels, rate, byte_rate, block, bits = struct.unpack_from("<HHIIHH", body)
    if tag == 0xFFFE:
        # WAVEFORMATEXTENSIBLE: only full-width PCM or IEEE float subtypes.
        if len(body) != 40:
            raise ValueError("invalid extended format")
        extension, valid, mask, tag = struct.unpack_from("<HHII", body, 16)
        if (
            extension != 22
            or valid != bits
            or (mask and mask.bit_count() != channels)
            or body[28:] != bytes.fromhex("00001000800000aa00389b71")
        ):
            raise ValueError("unsupported extended format")
    elif len(body) != 16 and body[16:] != b"\0\0":
        raise ValueError("unsupported format extension")
    if not ((tag == 1 and bits in (16, 24, 32)) or (tag == 3 and bits == 32)):
        raise ValueError("unsupported sample format")
    if (
        channels not in (1, 2)
        or not 1 <= rate <= 384000
        or block != channels * (bits // 8)
        or byte_rate != rate * block
    ):
        raise ValueError("inconsistent channel layout or sample rate")
    return tag, channels, rate, block, bits


def _samples(data, tag, bits):
    if bits == 24:
        # Left-align packed samples in signed 32-bit slots to preserve sign.
        padded = bytearray(len(data) // 3 * 4)
        for index in range(3):
            padded[index + 1 :: 4] = data[index::3]
        data = padded
    samples = array("f" if tag == 3 else "h" if bits == 16 else "i")
    samples.frombytes(data)
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


def _db(value):
    # JSON null represents digital zero, not a non-finite JSON number.
    return round(20 * math.log10(value), 3) if value else None


def _measure(read, size, fmt):
    tag, channels, rate, block, bits = fmt
    frames, remainder = divmod(size, block)
    if not frames or remainder or frames > rate * MAX_SECONDS:
        raise ValueError("empty, misaligned or overlong audio")
    scale = 1 if tag == 3 else 1 << (15 if bits == 16 else 31)
    maximum = 1 if tag == 3 else scale - (256 if bits == 24 else 1)
    peaks = [0] * channels
    squares = [0] * channels
    full = [0] * channels
    remaining = frames
    while remaining:
        count = min(16384, remaining)
        samples = _samples(read(count * block), tag, bits)
        for i in range(channels):
            values = samples[i::channels]
            squares[i] += sum(map(mul, values, values))
            if tag == 3:
                if not math.isfinite(squares[i]):
                    raise ValueError("non-finite float sample")
                full[i] += sum(abs(v) >= 1 for v in values)
            else:
                full[i] += values.count(-scale) + values.count(maximum)
            peaks[i] = max(peaks[i], abs(min(values)), abs(max(values)))
        remaining -= count
    return dict(
        frames=frames,
        channels=channels,
        sample_rate=rate,
        bits_per_sample=bits,
        encoding="float" if tag == 3 else "pcm",
        duration_seconds=round(frames / rate, 6),
        silent=not any(peaks),
        full_scale_samples=sum(full),
        per_channel=[
            dict(
                peak_dbfs=_db(peaks[i] / scale),
                rms_dbfs=_db(math.sqrt(squares[i] / frames) / scale),
                silent=not peaks[i],
                full_scale_samples=full[i],
            )
            for i in range(channels)
        ],
    )


def _scan(stream, size):
    digest = hashlib.sha256()

    def read(length):
        data = stream.read(length)
        if len(data) != length:
            raise ValueError("truncated chunk")
        digest.update(data)
        return data

    riff, length, kind = struct.unpack("<4sI4s", read(12))
    if (riff, kind) != (b"RIFF", b"WAVE") or length + 8 != size:
        raise ValueError("invalid container")
    fmt = report = None
    chunks = 0
    while stream.tell() < size:
        chunks += 1
        if chunks > MAX_CHUNKS:
            raise ValueError("too many chunks")
        name, length = struct.unpack("<4sI", read(8))
        if length > size - stream.tell():
            raise ValueError("chunk exceeds file")
        if name == b"fmt ":
            if fmt is not None or length > 40:
                raise ValueError("duplicate or oversized format")
            fmt = _format(read(length))
        elif name == b"data":
            if fmt is None or report is not None:
                raise ValueError("expected one audio stream after format")
            report = _measure(read, length, fmt)
        else:
            # Include metadata in the digest, never parse or echo its contents.
            for offset in range(0, length, 65536):
                read(min(65536, length - offset))
        if length % 2 and stream.tell() < size:
            read(1)
    if report is None:
        raise ValueError("no audio stream")
    return {**report, "sha256": digest.hexdigest(), "size": size}


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def inspect_wav(
    path, *, expect_sha256=None, require_signal=False, reject_full_scale=False
):
    """Check one operator-selected local file. Never include its path in results."""
    if expect_sha256 is not None and (
        not isinstance(expect_sha256, str)
        or not re.fullmatch(r"[a-f0-9]{64}", expect_sha256)
    ):
        return {"error": "expected a lowercase 64-character SHA-256 digest"}
    try:
        before = os.stat(path, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode):
            return {"error": "expected a regular WAV file, not a link or special file"}
        if not 12 <= before.st_size <= MAX_BYTES:
            return {"error": "WAV empty, truncated or larger than 256 MiB"}
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            if _identity(os.fstat(fd)) != _identity(before):
                raise ValueError("file changed before inspection")
            report = _scan(stream, before.st_size)
            if _identity(os.fstat(fd)) != _identity(before) or _identity(
                os.stat(path, follow_symlinks=False)
            ) != _identity(before):
                raise ValueError("file changed during inspection")
    except OSError:
        return {"error": "local WAV missing, inaccessible or changed during inspection"}
    except (ValueError, struct.error):
        return {
            "error": "invalid, changed or unsupported WAV; check format and duration limits"
        }
    failures = []
    if expect_sha256 is not None and report["sha256"] != expect_sha256:
        failures.append("digest mismatch")
    if require_signal and report["silent"]:
        failures.append("digital silence")
    if reject_full_scale and report["full_scale_samples"]:
        failures.append("full-scale samples")
    if failures:
        return {**report, "state": "rejected", "error": "; ".join(failures)}
    return {**report, "state": "inspected"}

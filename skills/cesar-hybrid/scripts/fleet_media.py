"""Synthetic silence WAV generation and packet verification for the fleet."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from dataclasses import dataclass

_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_KEYS = frozenset(["version", "kind", "job_id", "project", "duration_ms"])
_MAX_BODY, _MAX_PACKET, _MAX_WAV = 1024, 65536, 33024
_SR, _SW, _CH = 16000, 2, 1


def _strict_pairs(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError("duplicate JSON key")
        d[k] = v
    return d


def _reject_nonfinite(_c):
    raise ValueError("nonfinite constant")


def _parse_json(text: str):
    try:
        return json.loads(
            text, object_pairs_hook=_strict_pairs, parse_constant=_reject_nonfinite
        )
    except (json.JSONDecodeError, ValueError, RecursionError):
        raise ValueError("invalid JSON") from None


@dataclass(frozen=True)
class MediaRequest:
    job_id: str
    project: str
    duration_ms: int = 100

    def __post_init__(self) -> None:
        for f in ("job_id", "project"):
            v = getattr(self, f)
            if not isinstance(v, str) or not _ID_RE.fullmatch(v):
                raise ValueError(f"invalid {f}")
        if type(self.duration_ms) is not int:
            raise TypeError("duration_ms must be int")
        if not (100 <= self.duration_ms <= 1000):
            raise ValueError("duration_ms out of range")

    @property
    def body(self) -> bytes:
        return json.dumps(
            {
                "version": 1,
                "kind": "synthetic-silence",
                "job_id": self.job_id,
                "project": self.project,
                "duration_ms": self.duration_ms,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.body).hexdigest()

    @classmethod
    def from_bytes(cls, body: bytes) -> "MediaRequest":
        if not isinstance(body, bytes):
            raise TypeError("body must be bytes")
        if len(body) > _MAX_BODY:
            raise ValueError("body too large")
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("invalid UTF-8") from None
        data = _parse_json(text)
        if not isinstance(data, dict) or set(data.keys()) != _KEYS:
            raise ValueError("keys mismatch")
        if type(data["version"]) is not int or data["version"] != 1:
            raise ValueError("version must be int 1")
        if data["kind"] != "synthetic-silence":
            raise ValueError("kind mismatch")
        req = cls(data["job_id"], data["project"], data["duration_ms"])
        if body != req.body:
            raise ValueError("non-canonical body")
        return req


def _build_wav(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(_CH)
        w.setsampwidth(_SW)
        w.setframerate(_SR)
        w.writeframes(pcm)
    return buf.getvalue()


def produce(request: MediaRequest) -> bytes:
    """Generate silence WAV packet via ffmpeg CPU pipeline."""
    req = MediaRequest.from_bytes(request.body)
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("ffmpeg not found")
    argv = [
        ffmpeg,
        "-nostdin",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"anullsrc=r={_SR}:cl=mono",
        "-t",
        str(req.duration_ms / 1000.0),
        "-filter_threads",
        "1",
        "-threads",
        "1",
        "-c:a",
        "pcm_s16le",
        "-f",
        "s16le",
        "-fs",
        str(_MAX_WAV + 1),
        "pipe:1",
    ]
    try:
        with tempfile.TemporaryFile(mode="w+b") as tmp:
            result = subprocess.run(
                argv,
                stdout=tmp,
                stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={
                    "LC_ALL": "C"
                },  # Do not inherit FFREPORT or other output settings.
                timeout=5.0,
                check=False,
            )
            if result.returncode != 0:
                raise RuntimeError("ffmpeg failed")
            tmp.seek(0)
            raw = tmp.read(_MAX_WAV + 1)
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError("media tool unavailable or timed out") from None
    expected = req.duration_ms * _CH * _SW * _SR // 1000
    if len(raw) != expected:
        raise RuntimeError("PCM length mismatch")
    if raw != b"\x00" * expected:
        raise RuntimeError("non-zero PCM")
    wav = _build_wav(raw)
    if len(wav) > _MAX_WAV:
        raise RuntimeError("WAV too large")
    packet = json.dumps(
        {
            "version": 1,
            "request_digest": req.digest,
            "artifact": {
                "mime": "audio/wav",
                "size": len(wav),
                "sha256": hashlib.sha256(wav).hexdigest(),
                "data": base64.b64encode(wav).decode("ascii"),
            },
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    if len(packet) > _MAX_PACKET:
        raise RuntimeError("packet too large")
    return packet


def verify_packet(request: MediaRequest, packet: bytes) -> bytes:
    """Strictly verify packet and return WAV bytes."""
    req = MediaRequest.from_bytes(request.body)
    if not isinstance(packet, bytes):
        raise TypeError("packet must be bytes")
    if len(packet) > _MAX_PACKET:
        raise ValueError("packet too large")
    try:
        text = packet.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("invalid UTF-8") from None
    data = _parse_json(text)
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    if set(data.keys()) != {"version", "request_digest", "artifact"}:
        raise ValueError("top-level key mismatch")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("version must be int 1")
    if data["request_digest"] != req.digest:
        raise ValueError("digest mismatch")
    art = data["artifact"]
    if not isinstance(art, dict):
        raise ValueError("artifact must be object")
    if set(art.keys()) != {"mime", "size", "sha256", "data"}:
        raise ValueError("artifact key mismatch")
    if art["mime"] != "audio/wav":
        raise ValueError("mime mismatch")
    sz = art["size"]
    if type(sz) is not int or not (0 < sz <= _MAX_WAV):
        raise ValueError("invalid size")
    h = art["sha256"]
    if not isinstance(h, str) or not re.fullmatch(r"[0-9a-f]{64}", h):
        raise ValueError("invalid sha256 hex")
    b64 = art["data"]
    if not isinstance(b64, str):
        raise TypeError("data must be string")
    try:
        wav = base64.b64decode(b64, validate=True)
    except ValueError:
        raise ValueError("invalid base64") from None
    if base64.b64encode(wav).decode("ascii") != b64:
        raise ValueError("noncanonical base64")
    if len(wav) != sz:
        raise ValueError("size mismatch")
    if hashlib.sha256(wav).hexdigest() != h:
        raise ValueError("hash mismatch")
    exp_frames = req.duration_ms * _SR // 1000
    expected_wav = _build_wav(b"\x00" * (exp_frames * _CH * _SW))
    if wav != expected_wav:
        raise ValueError("WAV not canonical silence for expected duration")
    return wav


def _worker() -> None:
    if sys.argv[1:] != ["worker"]:
        sys.stderr.buffer.write(b"usage: worker\n")
        sys.stderr.buffer.flush()
        sys.exit(2)
    try:
        req = MediaRequest.from_bytes(sys.stdin.buffer.read(1025))
        sys.stdout.buffer.write(produce(req))
        sys.stdout.buffer.flush()
    except Exception:
        sys.stderr.buffer.write(b"error\n")
        sys.stderr.buffer.flush()
        sys.exit(1)


if __name__ == "__main__":
    _worker()

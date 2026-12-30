"""Explicit opt-in synthetic CPU media round trip; never discovered as a test."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile

SCRIPTS = Path(__file__).resolve().parents[2] / "skills/cesar-hybrid/scripts"
sys.path.insert(0, str(SCRIPTS))
from fleet_artifact import publish  # noqa: E402
from fleet_media import MediaRequest  # noqa: E402
from fleet_media_transport import run  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ssh", help="explicitly approved SSH alias; omitted means local"
    )
    parser.add_argument("--allow-host", action="append", default=[])
    args = parser.parse_args()
    request = MediaRequest("synthetic-audio-check", "fleet-qualification", 100)
    result = {
        "synthetic": True,
        "gpu_used": False,
        "tools_installed": False,
        "project_assets_uploaded": False,
        "fleet_reservations_used": False,
        "transport": "ssh" if args.ssh else "local",
        "worker_source_streamed": args.ssh is not None,
    }
    try:
        response = run(request, host=args.ssh, allowed_hosts=args.allow_host)
        with tempfile.TemporaryDirectory(prefix="cesar-media-return-") as root:
            receipt = publish(request, response, root, "synthetic.wav")
            target = Path(root) / receipt["artifact"]
            contents = target.read_bytes()
            if (
                hashlib.sha256(contents).hexdigest() != receipt["sha256"]
                or len(contents) != receipt["size"]
                or receipt["request_digest"] != request.digest
                or target.stat().st_mode & 0o777 != 0o600
            ):
                raise RuntimeError("published artifact failed verification")
            try:
                publish(request, response, root, "synthetic.wav")
            except FileExistsError:
                pass
            else:
                raise RuntimeError("overwrite was not refused")
            if target.read_bytes() != contents:
                raise RuntimeError("destination changed after collision")
            result.update(
                ok=True,
                artifact_bytes=len(contents),
                request_binding_verified=True,
                artifact_hash_verified=True,
                overwrite_refused=True,
                private_mode_verified=True,
            )
        if Path(root).exists():
            raise RuntimeError("temporary output not removed")
        result["controller_temporary_artifact_removed"] = True
    except Exception:
        result.update(ok=False, error="bounded-media-roundtrip-failed")
    print(json.dumps(result, sort_keys=True))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

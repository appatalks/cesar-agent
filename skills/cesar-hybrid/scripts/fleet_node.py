"""Read-only NVIDIA inventory. Also runs via python3 -B - on a trusted SSH host."""

import csv
import json
from pathlib import Path
import re
import subprocess


UUID = re.compile(r"GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


DEVICE_FIELDS = {"name", "total_mib", "free_mib", "util_pct", "pids", "ticket"}
DRIVER_MISMATCH = "NVIDIA driver/library version mismatch"
UNAVAILABLE = "GPU telemetry or reservation state unavailable"
SAMPLE_ERRORS = (
    DRIVER_MISMATCH,
    UNAVAILABLE,
)


def state_dir():
    return Path.home() / ".local/state/cesar-fleet"


def query(fields):
    result = subprocess.run(
        ["nvidia-smi", "--query-" + fields, "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        timeout=6,
    )
    if result.returncode:
        if "driver/library version mismatch" in (result.stdout + result.stderr).lower():
            raise ValueError(DRIVER_MISMATCH)
        raise ValueError("NVIDIA query failed")
    return csv.reader(result.stdout.splitlines(), skipinitialspace=True, strict=True)


def valid_device(uuid, device):
    try:
        return bool(
            UUID.fullmatch(uuid)
            and isinstance(device, dict)
            and set(device) == DEVICE_FIELDS
            and isinstance(device["name"], str)
            and device["name"]
            and all(
                type(device[key]) is int
                for key in ("total_mib", "free_mib", "util_pct")
            )
            and 0 <= device["free_mib"] <= device["total_mib"]
            and device["total_mib"] > 0
            and 0 <= device["util_pct"] <= 100
            and isinstance(device["pids"], list)
            and all(type(pid) is int and pid > 0 for pid in device["pids"])
            and (
                device["ticket"] is None
                or re.fullmatch("[0-9a-f]{32}", device["ticket"])
            )
        )
    except (KeyError, TypeError):
        return False


def inventory():
    devices = {}
    for uuid, name, total, free, util in query(
        "gpu=uuid,name,memory.total,memory.free,utilization.gpu"
    ):
        if not UUID.fullmatch(uuid) or uuid in devices:
            raise ValueError("invalid GPU identity")
        devices[uuid] = dict(
            name=name,
            total_mib=int(total),
            free_mib=int(free),
            util_pct=int(util),
            pids=[],
        )
    if not devices:
        raise ValueError("no GPU detected")
    for uuid, pid in query("compute-apps=gpu_uuid,pid"):
        if uuid not in devices:
            raise ValueError("invalid GPU process sample")
        devices[uuid]["pids"].append(int(pid))
    for uuid, device in devices.items():
        try:
            ticket = (state_dir() / uuid).read_text().strip()
        except FileNotFoundError:
            ticket = None
        device["ticket"] = ticket
        if not valid_device(uuid, device):
            raise ValueError("invalid GPU sample or reservation")
    return devices


def sample():
    try:
        return {"gpus": inventory()}
    except (OSError, subprocess.SubprocessError, csv.Error, ValueError) as exc:
        if str(exc) in SAMPLE_ERRORS:
            return {"error": str(exc)}
        return {"error": UNAVAILABLE}


if __name__ == "__main__":
    print(json.dumps(sample()))

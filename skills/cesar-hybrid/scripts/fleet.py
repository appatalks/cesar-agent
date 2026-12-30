"""Opt-in CESAR Fleet: inventory, placement, GPU reservations and CPU media."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import uuid

import fleet_node as node


class Unavailable(RuntimeError):
    pass


def label(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value
    ):
        raise ValueError("expected a node name or SSH alias")
    return value


def probe(host=None):
    if host is None:
        return node.sample()
    command = [
        "ssh",
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=6",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "UpdateHostKeys=no",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        "ForwardAgent=no",
        "-o",
        "ForwardX11=no",
        label(host),
        "python3 -B -",
    ]
    try:
        result = subprocess.run(
            command,
            input=Path(node.__file__).read_text(),
            capture_output=True,
            text=True,
            timeout=22,
            check=True,
        )
        report = json.loads(result.stdout)
        if isinstance(report, dict) and set(report) == {"error"}:
            if report["error"] in node.SAMPLE_ERRORS:
                return report
        if isinstance(report, dict) and set(report) == {"gpus"}:
            devices = report["gpus"]
            if (
                isinstance(devices, dict)
                and devices
                and all(node.valid_device(key, value) for key, value in devices.items())
            ):
                return report
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        pass
    return {"error": "SSH inventory unavailable"}


def registry_path(name):
    return Path.home() / ".config/cesar-fleet" / (label(name) + ".json")


def register(name, host, gpu, capabilities, apply):
    path = registry_path(name)
    if not capabilities or not all(c.strip() for c in capabilities):
        raise ValueError("expected a nonempty capability")
    report = probe(host)
    if "error" in report:
        raise Unavailable(report["error"])
    devices = report["gpus"]
    if gpu is None and len(devices) == 1:
        gpu = next(iter(devices))
    if gpu not in devices or not node.UUID.fullmatch(gpu):
        raise ValueError("select a GPU UUID from discover with --gpu")
    record = dict(ssh=host, gpu=gpu, capabilities=sorted(set(capabilities)))
    if path.exists():
        if read_node(name) != record:
            raise ValueError("node already exists; review " + str(path))
        action = "unchanged"
    elif apply:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with path.open("x") as stream:
            json.dump(record, stream, indent=2)
            stream.write("\n")
        action = "registered"
    else:
        action = "preview"
    return dict(
        action=action,
        node=name,
        gpu=gpu,
        device=devices[gpu]["name"],
        declared=record["capabilities"],
        engines_verified=False,
    )


def read_node(name):
    record = json.loads(registry_path(name).read_text())
    if not isinstance(record, dict) or set(record) != {"ssh", "gpu", "capabilities"}:
        raise ValueError("invalid node record")
    if record["ssh"] is not None:
        label(record["ssh"])
    caps = record["capabilities"]
    if not (
        isinstance(record["gpu"], str)
        and node.UUID.fullmatch(record["gpu"])
        and isinstance(caps, list)
        and caps
        and all(isinstance(c, str) and c for c in caps)
    ):
        raise ValueError("invalid GPU or capabilities")
    return record


def blocker(device, minimum, resident_pid=None):
    if not device:
        return "GPU missing or unknown"
    if device["ticket"]:
        return "reserved or awaiting reconciliation"
    if resident_pid is not None and resident_pid not in device["pids"]:
        return "resident process no longer observed on GPU"
    if any(pid != resident_pid for pid in device["pids"]):
        return "occupied by compute process"
    if device["free_mib"] < minimum:
        return "insufficient free VRAM"
    return None


def plan(names, capability, minimum, *, endpoint=None, model=None):
    if (endpoint is None) != (model is None):
        raise ValueError("use --endpoint and --model together")
    if endpoint is not None:
        from fleet_endpoint import resolve

        binding = resolve(endpoint, model=model, capability=capability)
        if binding.node not in names:
            raise ValueError("dedicated endpoint node is not allowed")
        # Never fall through to another model, node, or GPU when pinned.
        records = {binding.node: read_node(binding.node)}
        binding.check_node(records[binding.node])
    else:
        records = {name: read_node(name) for name in names}
    hosts = list(
        dict.fromkeys(
            r["ssh"] for r in records.values() if capability in r["capabilities"]
        )
    )
    with ThreadPoolExecutor(max_workers=4) as pool:
        reports = dict(zip(hosts, pool.map(probe, hosts)))
    candidates = []
    for name, record in records.items():
        if capability not in record["capabilities"]:
            candidates.append(dict(node=name, blocked="capability not declared"))
            continue
        report = reports[record["ssh"]]
        device = report.get("gpus", {}).get(record["gpu"])
        reason = report.get("error") or blocker(device, minimum)
        candidates.append(
            dict(
                node=name,
                gpu=record["gpu"],
                blocked=reason,
                remote=record["ssh"] is not None,
                sample=device,
            )
        )
    selected = next((c["node"] for c in candidates if not c["blocked"]), None)
    if endpoint is not None:
        # The public mapping is a logical label, not a dump of device IDs,
        # process lists, tickets, credentials or network configuration.
        return dict(
            recommended=selected,
            reserved=False,
            endpoint=endpoint,
            model=model,
            mapping="operator_declared",
            admission="not_assessed",
            candidates=[
                {k: c[k] for k in ("node", "blocked", "remote")} for c in candidates
            ],
        )
    return dict(recommended=selected, reserved=False, candidates=candidates)


@contextmanager
def lock(gpu):
    if not node.UUID.fullmatch(gpu):
        raise ValueError("invalid GPU UUID")
    root = node.state_dir()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Take a shared directory lock before checking ownership. A service must
    # acquire it exclusively before adopting tickets, so migration cannot race
    # a legacy reserve/reconcile. A stopped owner still owns its journal.
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(directory, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Unavailable("GPU state controlled by host owner") from None
        for marker in ("owner-journal", "owner.lock"):
            try:
                os.stat(marker, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise Unavailable(
                "owner-managed state; legacy reservation and recovery disabled"
            )
        with (root / (gpu + ".lock")).open("a") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Unavailable("GPU already reserved") from None
            yield root / gpu
    finally:
        os.close(directory)


def current(gpu):
    report = node.sample()
    if "error" in report:
        raise Unavailable(report["error"])
    if gpu not in report["gpus"]:
        raise Unavailable("registered GPU missing")
    return report["gpus"][gpu]


def process_start(pid):
    # Linux /proc field 22; comm can contain spaces, parentheses or non-UTF8.
    try:
        stat = Path(f"/proc/{pid}/stat").read_bytes()
        return int(stat.rsplit(b")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError):
        raise Unavailable("resident process unavailable") from None


@contextmanager
def reserve(gpu, minimum, resident_pid=None, resident_start=None, *, window_dir=None):
    with lock(gpu) as path:
        if window_dir is not None:
            from fleet_strata_guard import require_open

            require_open(window_dir, gpu)
        reason = blocker(current(gpu), minimum, resident_pid)
        if reason:
            raise Unavailable(reason)
        if resident_pid is not None and process_start(resident_pid) != resident_start:
            raise Unavailable("resident process changed")
        # A lost controller does not prove its subprocess or upstream request stopped.
        ticket = uuid.uuid4().hex
        # Publish only complete tickets, even if the controller dies mid-write.
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="w") as stream:
            stream.write(ticket)
            stream.flush()
            os.fsync(stream.fileno())
            os.link(stream.name, path)
        yield ticket
        path.unlink()


def reconcile(gpu, ticket):
    with lock(gpu) as path:
        device = current(gpu)
        if not ticket or device["ticket"] != ticket:
            raise Unavailable("no matching reservation")
        if device["pids"]:
            raise Unavailable("GPU still occupied")
        path.unlink()


def local_route(name, capability):
    record = read_node(name)
    if record["ssh"] is not None:
        raise ValueError("remote records are inventory only; run on the owning host")
    if capability not in record["capabilities"]:
        raise ValueError("capability not declared on this GPU")
    return record["gpu"]


def run(name, capability, minimum, command):
    if not command:
        raise ValueError("expected -- followed by a foreground command")
    gpu = local_route(name, capability)
    if os.getenv("CUDA_VISIBLE_DEVICES", gpu) != gpu:
        raise ValueError("refusing to override existing CUDA device visibility")
    with reserve(gpu, minimum):
        try:
            child = subprocess.Popen(
                command, env=dict(os.environ, CUDA_VISIBLE_DEVICES=gpu)
            )
        except OSError as exc:
            print(f"fleet: cannot launch: {exc}", file=sys.stderr)
            return 1
        code = child.wait()
        if code < 0:
            raise Unavailable(
                "command terminated by signal; reconcile GPU before retry"
            )
        return code


def mib(value):
    number = int(value)
    if number < 0:
        raise ValueError("minimum free VRAM must be non-negative")
    return number


def main():
    from fleet_workflow import add_media_command, media_command

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    add_media_command(sub)
    discover = sub.add_parser("discover", help="read GPU UUIDs and occupancy")
    discover.add_argument("--ssh", type=label, help="trusted OpenSSH alias")
    add = sub.add_parser(
        "add", help="preview or register one GPU and declared capabilities"
    )
    add.add_argument("name", type=label)
    add.add_argument("--ssh", type=label)
    add.add_argument("--gpu", help="full UUID; optional for a single GPU")
    add.add_argument("--capability", action="append", required=True)
    add.add_argument("--apply", action="store_true")
    bind = sub.add_parser(
        "bind-endpoint",
        help="declare a dedicated endpoint on a registered GPU",
        allow_abbrev=False,
    )
    bind.add_argument("name", type=label)
    bind.add_argument("--node", type=label, required=True)
    bind.add_argument("--capability", required=True)
    bind.add_argument("--model", required=True, help="exact model pin")
    bind.add_argument(
        "--url-env",
        required=True,
        help="name of a private base URL environment variable",
    )
    bind.add_argument("--apply", action="store_true")
    batch = sub.add_parser(
        "plan-batch",
        help="preview parallel jobs on distinct eligible GPUs",
        allow_abbrev=False,
    )
    batch.add_argument(
        "--manifest",
        type=Path,
        required=True,
        help="local JSON list of independent new jobs",
    )
    batch.add_argument(
        "--allow-endpoint",
        type=label,
        action="append",
        required=True,
        help="approved endpoint alias; repeat for each allowed route",
    )
    batch.add_argument(
        "--max-parallel", type=int, default=4, help="placement cap 1..32 (default 4)"
    )
    choose = sub.add_parser("plan", help="check approved nodes in preference order")
    choose.add_argument(
        "--endpoint", type=label, help="restrict to one declared endpoint"
    )
    choose.add_argument("--model", help="exact model required with --endpoint")
    choose.add_argument("--allow", type=label, action="append", required=True)
    launch = sub.add_parser(
        "run", help="reserve a local GPU for a foreground CUDA command"
    )
    launch.add_argument("--node", type=label, required=True)
    for p in (choose, launch):
        p.add_argument("--capability", required=True)
        p.add_argument("--min-free-mib", type=mib, required=True)
    launch.add_argument("command", nargs=argparse.REMAINDER)
    release = sub.add_parser(
        "reconcile", help="clear a confirmed abandoned local ticket"
    )
    release.add_argument("--gpu", required=True)
    release.add_argument("--confirmed-idle-ticket", required=True)
    args = parser.parse_args()
    try:
        if args.action == "discover":
            result = probe(args.ssh)
        elif args.action == "add":
            result = register(
                args.name, args.ssh, args.gpu, args.capability, args.apply
            )
        elif args.action == "bind-endpoint":
            from fleet_endpoint import bind

            result = bind(
                args.name,
                args.node,
                read_node(args.node),
                args.capability,
                args.model,
                args.url_env,
                apply=args.apply,
            )
        elif args.action == "plan-batch":
            from fleet_batch import plan_batch

            result = plan_batch(args.manifest, args.allow_endpoint, args.max_parallel)
        elif args.action == "plan":
            result = plan(
                args.allow,
                args.capability,
                args.min_free_mib,
                endpoint=args.endpoint,
                model=args.model,
            )
        elif args.action == "media":
            result = media_command(args)
        elif args.action == "run":
            command = args.command
            if command[:1] == ["--"]:
                command = command[1:]
            return run(args.node, args.capability, args.min_free_mib, command)
        else:
            reconcile(args.gpu, args.confirmed_idle_ticket)
            result = {"released": args.gpu}
        print(json.dumps(result, indent=2))
        return int(
            "error" in result
            or (args.action == "plan" and not result["recommended"])
            or (args.action == "plan-batch" and result["waiting"] > 0)
        )
    except (OSError, ValueError, Unavailable) as exc:
        print(f"fleet: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

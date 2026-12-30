"""Local handoff to the reviewed song-owned H3 runner, never to WanGP directly.

No project imports or GPU access in preview. Fleet checks the compatibility
profile and immutable launch inputs; only the project can authorize its queue.
A wrapper return is not backend settlement, availability, or creative approval.
"""

import ast
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

import fleet
from fleet_ace_protocol import _loads_strict
from fleet_artifact import create_private
import fleet_node
from fleet_state import PrivateDirectory

# Pin the reviewed integration, including its ownership and identity gates.
# No replacement runner, alternate gate set, or upstream-only VAE fallback.
SCRIPTS = """run_h3_queue storage_paths film_gates film_monitor film_guide_windows
film_lifecycle film_overlap film_shots film_stress gpu_window eva_identity
eva_identity_v5 project_log overlap_jobs overlap_resources""".split()
GATES = "b2d5533d2182c3501f9d9c0ddaab60b98dcba6a9b238425bfb0ec14c6620048d"
WGP = "47442e8ab41660552b856377e76669afe09070c0491bd1e0560ae6642beac1dc"
HANDLER = "dbe5698db0a1bb7c4848499e65acace90913c73050267d2de3bcedc7c5bc3bc6"


def _encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _read(path, limit=2**21):
    if path.resolve(strict=True) != path:
        raise ValueError("linked input")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("not a regular file")
        data = stream.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError("empty or oversized project input")
    return data


def _profile(root):
    scripts = root / "scripts"
    files = {name: _read(scripts / (name + ".py")) for name in SCRIPTS}
    if _sha(_encode({k: _sha(v) for k, v in files.items()})) != GATES:
        raise ValueError("project gate profile changed")
    # Read the pinned project's own runtime path, never an override from a job.
    tree = ast.parse(files["run_h3_queue"])
    (location,) = [
        item.value.args[0].value
        for item in tree.body
        if isinstance(item, ast.Assign)
        and isinstance(item.targets[0], ast.Name)
        and item.targets[0].id == "WANGP"
        and isinstance(item.value, ast.Call)
        and isinstance(item.value.func, ast.Name)
        and item.value.func.id == "Path"
        and len(item.value.args) == 1
        and isinstance(item.value.args[0], ast.Constant)
    ]
    # The reviewed runtime lives under an operator-managed mount alias.
    # Bind its resolved target and interpreter in the approved launch digest.
    runtime = Path(location).resolve(strict=True)
    python = (runtime / ".venv/bin/python").resolve(strict=True)
    if (
        not Path(location).is_absolute()
        or _sha(_read(runtime / "wgp.py")) != WGP
        or _sha(_read(runtime / "models/minimax_h3/minimax_h3_handler.py")) != HANDLER
        or not python.is_file()
        or not os.access(python, os.X_OK)
    ):
        raise ValueError("project runtime or custom VAE handler differs")
    return scripts / "run_h3_queue.py", (str(runtime), str(python))


def _relative(song, value):
    if (
        not isinstance(value, str)
        or not value
        or Path(value).is_absolute()
        or any(part in ("", ".", "..") for part in value.split("/"))
    ):
        raise ValueError("expected canonical song-relative path")
    path = song / value
    if path.resolve() != path:
        raise ValueError("linked project path")
    return path


def _plan(root, row):
    runner, runtime = _profile(root)
    song = root / "songs" / fleet.label(row["song"])
    scratch = song / "scratchpad"
    paths = {
        k: _relative(song, row[k])
        for k in ("settings", "lock", "output", "proof_manifest", "shot_cards")
        if k in row
    }
    output = paths["output"]
    if (
        not output.is_relative_to(scratch)
        or not output.parent.is_dir()
        or os.path.lexists(output)
        or (output.parent / "logs").resolve() != output.parent / "logs"
    ):
        raise ValueError("new song scratchpad output required")
    config, lora = Path(row["config"]), Path(row["lora_config"])
    if (
        not config.is_absolute()
        or config.resolve(strict=True) != config
        or not config.is_dir()
        or not lora.is_absolute()
    ):
        raise ValueError("absolute local configuration required")
    paths.update(lora_config=lora, production_state=scratch / "cesar/state.json")
    if os.path.lexists(config / "wgp_config.json"):
        paths["runtime_config"] = config / "wgp_config.json"
    digests = {
        key: _sha(_read(path, 16 * 1024 * 1024))
        for key, path in paths.items()
        if key != "output"
    }
    if (
        type(row["cpu_workers"]) is not int
        or not 0 <= row["cpu_workers"] <= 4
        or not re.fullmatch("[a-f0-9]{64}", row["previs_id"])
    ):
        raise ValueError("approved selection and CPU ceiling required")
    argv = [
        sys.executable,
        "-I",
        "-B",
        str(runner),
        str(paths["settings"]),
        str(output),
        "--lock",
        str(paths["lock"]),
        "--config",
        str(config),
        "--lora-config",
        str(lora),
        "--previs-id",
        row["previs_id"],
        "--cpu-workers",
        str(row["cpu_workers"]),
    ]
    for name in ("shot_cards", "proof_manifest"):
        if name in paths:
            argv.extend(["--" + name.replace("_", "-"), str(paths[name])])
    return argv, _sha(
        _encode([str(root), row, digests, GATES, WGP, HANDLER, runtime, sys.executable])
    )


def _saved(guard, name):
    try:
        fd = guard.open_file(name)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        data = stream.read(4097)
    guard.check()
    if len(data) > 4096:
        raise ValueError("oversized receipt")
    return data


def project(
    root, request=None, state_dir=None, *, apply=False, resume=False, expect_sha256=None
):
    root = Path(os.path.abspath(root))
    if (
        type(apply) is not bool
        or type(resume) is not bool
        or (apply and resume)
        or root.resolve(strict=True) != root
    ):
        raise ValueError("invalid project invocation")
    info = dict(
        admission="not_assessed",
        backend_settlement="not_assessed",
        creative_approval=False,
        started=False,
    )
    if request is None:
        if state_dir is not None or apply or resume or expect_sha256 is not None:
            raise ValueError("compatibility check only")
        _profile(root)
        return dict(
            info, state="compatible", gate_sha256=GATES, custom_handler_sha256=HANDLER
        )
    if state_dir is None:
        raise ValueError("private state directory required")
    row = _loads_strict(_read(Path(os.path.abspath(request)), 65536).decode())
    keys = {
        "version",
        "job",
        "song",
        "gpu",
        "settings",
        "output",
        "lock",
        "previs_id",
        "config",
        "lora_config",
        "cpu_workers",
    }
    if (
        not isinstance(row, dict)
        or not keys <= row.keys()
        or set(row) - keys - {"proof_manifest", "shot_cards"}
        or type(row["version"]) is not int
        or row["version"] != 1
        or not fleet_node.UUID.fullmatch(row["gpu"])
    ):
        raise ValueError("one motion handoff required")
    job = fleet.label(row["job"])
    info["job_id"] = job
    name = job + ".project-h3"
    binding = _sha(_encode([str(root), row]))
    with PrivateDirectory(Path(state_dir).absolute()) as guard:
        prior = _saved(guard, name + ".intent")
        receipt = _saved(guard, name + ".return")
        if resume:
            if not prior:
                raise ValueError("missing intent")
            saved = _loads_strict(prior.decode())
            if (
                not isinstance(saved, dict)
                or set(saved) != {"binding", "digest"}
                or saved["binding"] != binding
                or not re.fullmatch("[0-9a-f]{64}", saved["digest"])
                or expect_sha256 not in (None, saved["digest"])
            ):
                raise ValueError("changed project handoff")
            if receipt != _encode(dict(intent=_sha(prior), runner_exit=0)):
                return dict(
                    info,
                    state="uncertain",
                    error="no matching successful project return; never replay",
                )
            return dict(
                info,
                state="runner_returned",
                next="review project receipts and outputs",
            )
        if (
            prior is not None
            or receipt is not None
            or os.path.lexists(guard.path / (name + ".log"))
        ):
            raise ValueError("already recorded; inspect only")
        argv, digest = _plan(root, row)
        info["request_digest"] = digest
        if (apply or expect_sha256 is not None) and digest != expect_sha256:
            raise ValueError("approved preview digest required")
        if not apply:
            return dict(info, state="preview", next="--apply --expect-sha256")
        devices = fleet_node.sample().get("gpus", {})
        gpu = row["gpu"]
        if (
            set(devices) != {gpu}
            or not fleet_node.valid_device(gpu, devices[gpu])
            or fleet.blocker(devices[gpu], 13000)
        ):
            return dict(
                info, state="unavailable", error="single prepared project GPU required"
            )
        intent = _encode(dict(binding=binding, digest=digest))
        create_private(guard, name + ".intent", intent)
        if _plan(root, row) != (argv, digest):
            raise ValueError("project inputs changed before runner launch")
        env = dict(
            HOME=str(Path.home()),
            PATH="/usr/bin:/bin",
            CUDA_VISIBLE_DEVICES=gpu,
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            _WANGP_LAUNCH_CHILD="initial",
            PYTHONDONTWRITEBYTECODE="1",
        )
        try:
            guard.check()
            fd = os.open(
                name + ".log",
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=guard.fd,
            )
            with os.fdopen(fd, "wb") as log:
                info["started"] = None
                result = subprocess.run(
                    argv,
                    cwd=root,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    umask=0o077,
                )
                info["started"] = True
            create_private(
                guard,
                name + ".return",
                _encode(dict(intent=_sha(intent), runner_exit=result.returncode)),
            )
            if result.returncode == 0:
                return dict(
                    info,
                    state="runner_returned",
                    next="review project receipts and outputs",
                )
        except (OSError, RuntimeError, subprocess.SubprocessError):
            pass
        return dict(
            info,
            state="uncertain",
            error="project runner failed or return missing; preserve evidence; never replay",
        )

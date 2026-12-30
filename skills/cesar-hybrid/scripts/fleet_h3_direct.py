"""Restricted direct local H3 workflow; no model controls or managed admission.

The operator prepares an isolated trusted WanGP runtime and clears the chosen
GPU independently. Private intent prevents uncertain replay. Request text is
retained unencrypted, without automatic retention deletion. Existing production
project gates are not replaced by this standalone text-only workflow.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import time

import fleet
from fleet_ace_protocol import _decode_body, _loads_strict
from fleet_artifact import create_private
import fleet_node as node
from fleet_state import PrivateDirectory

MAX_VIDEO = 64 * 1024 * 1024
MAX_LOG = 4 * 1024 * 1024
MODEL = "minimax_h3_ref2va"


def _encode(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()


def _read(guard, name, maximum):
    try:
        fd = guard.open_file(name)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        body = stream.read(maximum + 1)
    guard.check()
    if len(body) > maximum:
        raise ValueError("oversized private file")
    return body


def profile(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("regular request required")
        body = stream.read(65537)
    if len(body) > 65536:
        raise ValueError("oversized request")
    value = _loads_strict(body.decode("utf-8"))
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    if not isinstance(value, dict):
        raise ValueError("one H3 job required")
    required = {
        "model_type",
        "config",
        "prompt",
        "seed",
        "resolution",
        "video_length",
        "num_inference_steps",
        "output_filename",
    }
    defaults = dict(
        negative_prompt="",
        guidance_phases=1,
        guidance_scale=1.0,
        flow_shift=12.0,
        sample_solver="euler",
        image_mode=0,
        video_prompt_type="",
        audio_prompt_type="",
        prompt_enhancer="",
        skip_steps_cache_type="",
        activated_loras=[],
    )
    if not required <= set(value) or set(value) - required - set(defaults):
        raise ValueError("unsupported H3 profile")
    for key, expected in defaults.items():
        if key in value and (
            value[key] != expected or type(value[key]) is not type(expected)
        ):
            raise ValueError("unsupported H3 option")
    if value["model_type"] != MODEL or value["config"] != "int8,bf16":
        raise ValueError("exact H3 and VAE profile required")
    if (
        not isinstance(value["prompt"], str)
        or not value["prompt"].strip()
        or len(value["prompt"]) > 4096
        or any(char != "\n" and not char.isprintable() for char in value["prompt"])
        or any(
            not line.strip()
            or line.lstrip().startswith(
                ("#", "!enhanced!", "Queue completed:", "[DRY-RUN]")
            )
            for line in value["prompt"].split("\n")
        )
        or "[/" in value["prompt"]
    ):
        raise ValueError("invalid approved text")
    if type(value["seed"]) is not int or not 0 <= value["seed"] < 2**32:
        raise ValueError("invalid seed")
    if type(value["video_length"]) is not int or value["video_length"] not in (
        107,
        124,
    ):
        raise ValueError("expected 107 or 124 frames")
    if (
        type(value["num_inference_steps"]) is not int
        or not 1 <= value["num_inference_steps"] <= 20
    ):
        raise ValueError("invalid steps")
    if not isinstance(value["resolution"], str) or not re.fullmatch(
        r"[0-9]{3}x[0-9]{3}", value["resolution"]
    ):
        raise ValueError("invalid resolution")
    width, height = map(int, value["resolution"].split("x"))
    if any(not 128 <= x <= 512 or x % 32 for x in (width, height)):
        raise ValueError("resolution outside tested bounds")
    name = value["output_filename"]
    if not isinstance(name, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.mp4", name
    ):
        raise ValueError("new MP4 basename required")
    value = {**defaults, **value}
    return _encode([value]), name


def _runtime(path, script_digest):
    root = Path(path).absolute()
    if root.resolve() != root or not root.is_dir():
        raise ValueError("isolated runtime path required")
    if not isinstance(script_digest, str) or not re.fullmatch(
        "[0-9a-f]{64}", script_digest
    ):
        raise ValueError("explicit script SHA-256 required")
    source = root / "wgp.py"
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("regular pinned script required")
        content = stream.read(2 * 1024 * 1024 + 1)
    if (
        len(content) > 2 * 1024 * 1024
        or hashlib.sha256(content).hexdigest() != script_digest
    ):
        raise ValueError("runtime script pin changed")
    if (
        not os.access(root / ".venv/bin/python", os.X_OK)
        or not (root / "ckpts").is_dir()
    ):
        raise ValueError("prepared runtime and checkpoints required")
    if os.path.lexists(root / "wgp_config.json"):
        raise ValueError("use an isolated runtime without persistent vendor config")
    return root


def _memory():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    raise ValueError("unknown host memory")


def _execute(runtime, work, gpu, timeout, script_digest, body):
    env = dict(
        HOME=str(work / "config"),
        PATH="/usr/bin:/bin",
        XDG_CACHE_HOME=str(work / "cache"),
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        CUDA_VISIBLE_DEVICES=gpu,
        PYTHONUNBUFFERED="1",
        _WANGP_LAUNCH_CHILD="initial",
    )
    command = [
        str(runtime / ".venv/bin/python"),
        "wgp.py",
        "--process",
        str(work / "request.json"),
        "--output-dir",
        str(work / "output"),
        "--config",
        str(work / "config"),
        "--profile",
        "4",
        "--bf16",
        "--attention",
        "sdpa",
        "--max-ram",
        "48",
        "--perc-reserved-mem-max",
        "0.10",
        "--offline",
    ]
    # Apply the same RAM/log guards and process isolation during validation.
    code, validation = _worker(
        command + ["--dry-run"], runtime, env, work / "validation.log", 180
    )
    if validation is None:
        return dict(state="uncertain", started=False)
    summaries = [
        line
        for line in validation.splitlines()
        if line.startswith("[DRY-RUN] Validation complete.")
    ]
    if code or summaries != ["[DRY-RUN] Validation complete. 1/1 task(s) valid."]:
        return dict(state="rejected", started=False)
    report = node.sample()
    device = report.get("gpus", {}).get(gpu)
    if (
        not node.valid_device(gpu, device)
        or fleet.blocker(device, 13000)
        or _memory() < 45000
    ):
        return dict(state="rejected", started=False)
    _runtime(runtime, script_digest)
    with PrivateDirectory(work) as guard, PrivateDirectory(work / "output") as staging:
        if _read(guard, "request.json", 65536) != body or os.listdir(staging.fd):
            raise ValueError("staging changed during validation")
    code, text = _worker(command, runtime, env, work / "worker.log", timeout)
    return dict(state=_terminal(code, text), started=True)


def _worker(command, runtime, env, log_path, timeout):
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as log:
        proc = subprocess.Popen(
            command,
            cwd=runtime,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            umask=0o077,
        )
    aborted = False
    try:
        deadline = time.monotonic() + timeout
        while proc.poll() is None:
            if (
                time.monotonic() > deadline
                or _memory() < 12000
                or log_path.stat().st_size > MAX_LOG
            ):
                aborted = True
                break
            time.sleep(0.25)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=10)
    with log_path.open("rb") as log:
        raw = log.read(MAX_LOG + 1)
    if aborted or len(raw) > MAX_LOG:
        return proc.returncode, None
    return proc.returncode, raw.decode("utf-8", "replace")


def _terminal(code, text):
    if text is None:
        return "uncertain"
    summaries = [
        line for line in text.splitlines() if line.startswith("Queue completed:")
    ]
    if len(summaries) != 1:
        return "uncertain"
    # WanGP format_time emits tenths of seconds, or minutes and whole seconds.
    marker = re.fullmatch(
        r"Queue completed: ([01])/1 tasks in (?:[0-9]+\.[0-9]s|[0-9]+m [0-5][0-9]s)",
        summaries[0],
    )
    if marker is None or code < 0 or "[SKIP]" in text:
        return "uncertain"
    if marker.group(1) == "0":
        return "failed"
    if code or re.search(r"\[ERROR\]|Traceback", text):
        return "uncertain"
    return "completed"


def _verify(work, name, expected=None, request_body=None):
    with PrivateDirectory(work) as request_guard:
        saved = _read(request_guard, "request.json", 65536)
        if saved is None or request_body is None or saved != request_body:
            raise ValueError("worker request changed")
    requested = json.loads(request_body)[0]
    with PrivateDirectory(work / "output") as guard:
        if sorted(os.listdir(guard.fd)) != [name]:
            raise ValueError("unexpected artifact batch")
        body = _read(guard, name, MAX_VIDEO)
        if body is None or len(body) < 12 or body[4:8] != b"ftyp":
            raise ValueError("missing video")
        digest = hashlib.sha256(body).hexdigest()
        if expected is not None and digest != expected:
            raise ValueError("artifact changed")
        target = str(work / "output" / name)
        tools = [
            shutil.which(tool, path="/usr/bin:/bin") for tool in ("ffprobe", "ffmpeg")
        ]
        if not all(tools):
            raise ValueError("local video tools unavailable")
        local_mp4 = ["-protocol_whitelist", "file", "-f", "mov"]
        report = subprocess.run(
            [
                tools[0],
                "-v",
                "error",
                *local_mp4,
                "-count_frames",
                "-show_entries",
                "stream=codec_type,width,height,nb_frames,nb_read_frames:format=duration",
                "-of",
                "json",
                target,
            ],
            capture_output=True,
            timeout=20,
            check=True,
        )
        media = _decode_body(report.stdout)
        video = [s for s in media.get("streams", []) if s.get("codec_type") == "video"]
        audio = [s for s in media.get("streams", []) if s.get("codec_type") == "audio"]
        width, height = (
            (video[0].get("width"), video[0].get("height"))
            if len(video) == 1
            else (None, None)
        )
        if (
            report.stderr
            or len(media["streams"]) != 2
            or len(video) != 1
            or len(audio) != 1
            or int(audio[0].get("nb_read_frames", 0)) < 1
            or str(video[0].get("nb_read_frames")) != str(requested["video_length"])
            or any(type(x) is not int or not 128 <= x <= 512 for x in (width, height))
            or not 0 < float(media.get("format", {}).get("duration", 0)) <= 6
        ):
            raise ValueError("unexpected media layout")
        if (width, height) != tuple(
            map(int, requested["resolution"].split("x"))
        ) or str(video[0].get("nb_frames")) != str(requested["video_length"]):
            raise ValueError("video differs from requested dimensions or frame count")
        subprocess.run(
            [
                tools[1],
                "-nostdin",
                "-v",
                "error",
                "-xerror",
                *local_mp4,
                "-i",
                target,
                "-map",
                "0:v:0",
                "-map",
                "0:a:0",
                "-f",
                "null",
                "-",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=True,
        )
        if _read(guard, name, MAX_VIDEO) != body:
            raise ValueError("video changed during inspection")
    return body, dict(artifact=name, sha256=digest, size=len(body))


def run_h3(
    runtime,
    script_digest,
    gpu,
    job,
    request_path,
    state_dir,
    output_dir,
    *,
    apply=False,
    resume=False,
    timeout=1800,
    sample=None,
):
    if (
        type(apply) is not bool
        or type(resume) is not bool
        or apply
        and resume
        or type(timeout) is not int
        or not 1 <= timeout <= 1800
    ):
        raise ValueError("invalid mode or time bound")
    job = fleet.label(job)
    if not isinstance(gpu, str) or not node.UUID.fullmatch(gpu):
        raise ValueError("exact GPU UUID required")
    runtime = Path(runtime).absolute()
    if not resume:
        runtime = _runtime(runtime, script_digest)
    elif not isinstance(script_digest, str) or not re.fullmatch(
        "[0-9a-f]{64}", script_digest
    ):
        raise ValueError("explicit script SHA-256 required")
    body, name = profile(request_path)
    state_dir, output_dir = Path(state_dir).absolute(), Path(output_dir).absolute()
    intent = _encode(
        dict(
            version=2,
            job=job,
            runtime=str(runtime),
            script_digest=script_digest,
            gpu=gpu,
            request=body.decode(),
            output=str(output_dir),
        )
    )
    intent_digest = hashlib.sha256(intent).hexdigest()
    info = dict(
        job_id=job,
        model=MODEL,
        admission="not_assessed",
        terminal_authority="not_established",
        reserved=False,
        request_digest=hashlib.sha256(body).hexdigest(),
    )
    stage = "preflight"
    started = False
    try:
        with (
            PrivateDirectory(state_dir) as state,
            PrivateDirectory(output_dir) as output,
        ):
            prior = _read(state, job + ".intent.json", 73728)
            receipt = _read(state, job + ".terminal.json", 4096)
            work = state_dir / (job + ".work")
            existing = _read(output, name, MAX_VIDEO)
            if prior is None:
                if (
                    receipt is not None
                    or work.exists()
                    or existing is not None
                    or resume
                ):
                    raise ValueError("orphan state or existing output")
                if not apply:
                    return {
                        **info,
                        "state": "preview",
                        "next": "--apply",
                        "started": False,
                    }
                report = (sample or node.sample)()
                device = report.get("gpus", {}).get(gpu)
                if (
                    not node.valid_device(gpu, device)
                    or fleet.blocker(device, 13000)
                    or _memory() < 45000
                ):
                    return {
                        **info,
                        "state": "unavailable",
                        "started": False,
                        "error": "GPU occupied, unknown or insufficient host resources",
                    }
                stage = "record_intent"
                create_private(state, job + ".intent.json", intent)
                work.mkdir(mode=0o700)
                for directory in ("config", "output"):
                    (work / directory).mkdir(mode=0o700)
                with PrivateDirectory(work) as guard:
                    create_private(guard, "request.json", body)
                _runtime(runtime, script_digest)
                stage = "execute"
                started = None  # An exception cannot prove that launch never occurred.
                observation = _execute(runtime, work, gpu, timeout, script_digest, body)
                started = observation["started"]
                if observation["state"] == "uncertain":
                    return {
                        **info,
                        "state": "uncertain",
                        "started": started,
                        "error": "no confirmed backend terminal result; never replay",
                    }
                record = dict(
                    version=1,
                    intent_digest=intent_digest,
                    state=observation["state"],
                    started=started,
                )
                if observation["state"] == "completed":
                    stage = "verify"
                    _, artifact = _verify(work, name, request_body=body)
                    record.update(artifact)
                stage = "save_terminal"
                receipt = _encode(record)
                create_private(state, job + ".terminal.json", receipt)
            elif prior != intent:
                raise ValueError("immutable job binding changed")
            elif receipt is None:
                return {
                    **info,
                    "state": "uncertain",
                    "started": False,
                    "error": "intent has no verified terminal receipt; never replay",
                }
            elif apply:
                raise ValueError("already recorded; use resume")
            elif not resume:
                return {
                    **info,
                    "state": "recorded",
                    "started": False,
                    "next": "--resume",
                }
            record = _decode_body(receipt)
            expected_keys = {"version", "intent_digest", "state", "started"}
            if record.get("state") == "completed":
                expected_keys |= {"artifact", "sha256", "size"}
            if (
                set(record) != expected_keys
                or type(record.get("version")) is not int
                or record["version"] != 1
                or record.get("started") is not (record.get("state") != "rejected")
                or (
                    record.get("state") == "completed"
                    and type(record.get("size")) is not int
                )
                or record.get("intent_digest") != intent_digest
                or record.get("state") not in ("completed", "failed", "rejected")
            ):
                raise ValueError("invalid terminal receipt")
            if record["state"] != "completed":
                return {
                    **info,
                    "state": record["state"],
                    "started": started,
                    "error": "recorded terminal job did not complete; no replay",
                }
            stage = "publish"
            video, artifact = _verify(
                work, name, record.get("sha256"), request_body=body
            )
            if artifact != {k: record.get(k) for k in artifact}:
                raise ValueError("terminal artifact binding changed")
            if existing is not None and existing != video:
                raise ValueError("existing output differs")
            if existing is None:
                create_private(output, name, video)
            if _read(output, name, MAX_VIDEO) != video:
                raise ValueError("publication changed")
            return {
                **info,
                **artifact,
                "state": "verified",
                "started": started,
                "creative_approval": False,
            }
    except (
        OSError,
        ValueError,
        TypeError,
        RuntimeError,
        subprocess.SubprocessError,
        IndexError,
        AttributeError,
    ):
        return {
            **info,
            "state": "uncertain"
            if stage in ("execute", "verify", "save_terminal")
            else "error",
            "started": started,
            "error": f"{stage} failed; preserve state; no automatic replay",
        }

"""Project-preserving native-gated H3 window: one declared motion job per window.

Combines the existing project handoff (fleet_h3_project) with the native
service window lifecycle (fleet_strata_window/fleet_strata_native). The
project runner keeps every project gate (lock, selection, identity, proof,
shot cards, ownership); Fleet wraps one declared motion job in a drain-safe
native window and requires bound terminal evidence beyond a bare runner exit.

Capability-based per host: it uses the installed native Strata service and the
project's pinned runtime. It is not hostname-specific and has no global
scheduling switch. One approved motion job per window; unknowns are refused.

Preview is offline: no mutation, no GPU, no service calls. Apply requires the
approved digest, binds the real project request digest before any control,
re-previews the snapshot before drain, and passes that exact digest to the
project runner. Resume is offline verification of saved matching evidence
only; it never replays, never reloads and never requires the output absent.

Limitations (verified behaviour, not claims):
- Single declared motion job (image_mode != 1) with shot cards; stills,
  multi-job queues and duplicate names are refused.
- Terminal proof requires the sole expected MP4, a streaming full-file hash,
  real ffprobe/ffmpeg decode of both streams, exact frame count / 24 fps /
  duration, a declared returned raster, and the linked unique vendor render
  log with an unambiguous 1/1 completion summary.
- The capacity preflight (system RAM/cgroup vs the pinned 95 GiB worker
  budget plus headroom, output storage, no GPU ticket) is a coarse gate and is
  NOT live-qualified.
- Does not establish production profile or creative acceptance; does not
  support concurrent jobs; does not vendor-direct or substitute the text-only
  profile; does not change the project's gate pins, custom VAE or runtime; and
  provides no automatic recovery or power-loss durability.
"""

import hashlib
import http.client
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
import re
import secrets
import shutil
import stat
import subprocess

import fleet
from fleet_ace_protocol import _loads_strict
from fleet_artifact import create_private
import fleet_node
import fleet_h3_project as bridge
from fleet_state import PrivateDirectory
from fleet_strata_guard import listener, resident_identity, require_quiet
from fleet_strata_native import NativeWindow
from fleet_strata_window import Client, _loaded, _device, _released
from fleet_window_log import MAX_BYTES, _locked, binding_digest

# The project runner pins its WanGP worker budget at --max-ram 95 (GiB). The
# host must be able to back that budget plus an operating headroom. Both the
# headroom and the storage floor are coarse, documented constants; the whole
# capacity preflight is NOT live-qualified.
MAX_RAM_GIB = 95
RAM_HEADROOM_MIB = 8192
STORAGE_FLOOR_MIB = 4096
RESTORE_FLOOR_MIN = 15640
MAX_VIDEO = 512 * 1024 * 1024
MAX_LOG = 4 * 1024 * 1024
MAX_RECEIPT = 16 * 1024 * 1024
MAX_BINDING = 65536
_CHUNK = 1024 * 1024
DIGEST = re.compile(r"[0-9a-f]{64}")
_ID = re.compile(r"[0-9a-f]{32}")
# Declared allowed returned rasters. The project's 1280x720 H3 VAE may return
# a 32-aligned 1280x704; every other declared resolution must match exactly.
ALLOWED_RASTER = {"1280x720": ("1280x720", "1280x704")}
_QUEUE_TIME = r"(?:\d+h \d+m \d+s|\d+m \d+s|\d+\.\d+s)"


def _encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _read(state, name, limit):
    """Read a private artifact from the guarded state directory."""
    try:
        fd = state.open_file(name)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        data = stream.read(limit + 1)
    state.check()
    if len(data) > limit:
        raise ValueError("oversized project window artifact")
    return data


def _read_raw(path, limit):
    """Read one existing regular, unlinked file with a size bound."""
    if path.resolve(strict=True) != path:
        raise ValueError("linked input")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("not a regular file")
        data = stream.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError("empty or oversized input")
    return data


def _stream_sha256(path):
    """Streaming full-file SHA-256 and size for ALL sizes (no shortcut)."""
    digest = hashlib.sha256()
    size = 0
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        while True:
            chunk = stream.read(_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _system_ram_mib():
    """Effective system RAM: MemTotal capped by any finite cgroup memory limit."""
    total = None
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemTotal:"):
            total = int(line.split()[1]) // 1024
            break
    if total is None:
        raise ValueError("unknown host memory")
    limit = None
    try:
        raw = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        if raw and raw != "max":
            limit = int(raw) // (1024 * 1024)
    except (OSError, ValueError):
        limit = None
    if limit is None:
        try:
            value = int(Path("/sys/fs/cgroup/memory/memory.limit_in_bytes").read_text())
            if value < (1 << 62):
                limit = value // (1024 * 1024)
        except (OSError, ValueError):
            limit = None
    return min(total, limit) if limit is not None else total


def _capacity_preflight(output_parent, gpu):
    """Reject a clear capacity mismatch before any control. Not live-qualified."""
    required = MAX_RAM_GIB * 1024 + RAM_HEADROOM_MIB
    ram = _system_ram_mib()
    if ram < required:
        raise ValueError("system RAM below the pinned worker budget plus headroom")
    info = os.statvfs(output_parent)
    free = info.f_bavail * info.f_frsize // (1024 * 1024)
    if free < STORAGE_FLOOR_MIB:
        raise ValueError("output filesystem below the storage floor")
    devices = fleet_node.sample().get("gpus", {})
    device = devices.get(gpu)
    if not fleet_node.valid_device(gpu, device):
        raise ValueError("GPU sample invalid or unknown")
    if device.get("ticket"):
        raise ValueError("GPU carries a reservation ticket")


def _derive_scope(root, row):
    """Derive the single declared motion job's expected output contract."""
    song = root / "songs" / fleet.label(row["song"])
    settings_path = bridge._relative(song, row["settings"])
    raw = json.loads(bridge._read(settings_path, MAX_RECEIPT).decode())
    if isinstance(raw, list):
        jobs = raw
    elif isinstance(raw, dict) and isinstance(raw.get("jobs"), list):
        jobs = raw["jobs"]
    else:
        raise ValueError("settings must be a job list or an identity-queue object")
    if len(jobs) != 1:
        raise ValueError("expected exactly one declared motion job")
    job = jobs[0]
    if not isinstance(job, dict):
        raise ValueError("job must be an object")
    if job.get("model_type") != "minimax_h3_ref2va":
        raise ValueError("only the H3 Ref2VA backend is in scope")
    if job.get("image_mode") == 1:
        raise ValueError("still job out of scope; this window is motion-only")
    name = job.get("output_filename")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.mp4)?", name):
        raise ValueError("invalid output_filename")
    canonical = name[:-4] + ".mp4" if name.endswith(".mp4") else name + ".mp4"
    frames = job.get("video_length")
    if type(frames) is not int or not 107 <= frames or (frames - 5) % 17 != 0:
        raise ValueError("video_length must be native 17n+5 frames (>= 107)")
    if job.get("fps", 24) != 24:
        raise ValueError("only native 24 fps is in scope")
    resolution = job.get("resolution")
    if not isinstance(resolution, str) or not re.fullmatch(
        r"[0-9]{2,4}x[0-9]{2,4}", resolution
    ):
        raise ValueError("invalid resolution")
    return dict(name=canonical, frames=frames, fps=24, resolution=resolution)


def _work_digest(root, row):
    """Stable claim over the immutable work identity, excluding the job label."""
    song = root / "songs" / fleet.label(row["song"])
    keys = ("settings", "lock", "output", "proof_manifest", "shot_cards")
    paths = {k: bridge._relative(song, row[k]) for k in keys if k in row}
    config, lora = Path(row["config"]), Path(row["lora_config"])
    paths.update(
        lora_config=lora, production_state=song / "scratchpad" / "cesar" / "state.json"
    )
    if os.path.lexists(config / "wgp_config.json"):
        paths["runtime_config"] = config / "wgp_config.json"
    digests = {
        key: bridge._sha(bridge._read(path, MAX_RECEIPT))
        for key, path in paths.items()
        if key != "output"
    }
    return bridge._sha(
        bridge._encode(
            [str(root), {k: row[k] for k in sorted(row) if k != "job"}, digests]
        )
    )


def _verify_media(path, frames, resolution):
    """Streaming hash plus real ffprobe/ffmpeg decode of both streams."""
    tools = [shutil.which(tool, path="/usr/bin:/bin") for tool in ("ffprobe", "ffmpeg")]
    if not all(tools):
        raise ValueError("local video tools unavailable")
    sha, size = _stream_sha256(path)
    if size < 12:
        raise ValueError("output too small to be media")
    with open(path, "rb") as stream:
        if stream.read(8)[4:8] != b"ftyp":
            raise ValueError("missing MP4 box")
    report = subprocess.run(
        [
            tools[0],
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-f",
            "mov",
            "-count_frames",
            "-show_entries",
            "stream=codec_type,width,height,r_frame_rate,avg_frame_rate,nb_frames,nb_read_frames:format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        timeout=60,
        check=True,
    )
    media = _loads_strict(report.stdout.decode())
    streams = media.get("streams", [])
    video = [s for s in streams if s.get("codec_type") == "video"]
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    if report.stderr or len(streams) != 2 or len(video) != 1 or len(audio) != 1:
        raise ValueError("unexpected media layout")
    v = video[0]
    raster = f"{v.get('width')}x{v.get('height')}"
    if raster not in ALLOWED_RASTER.get(resolution, (resolution,)):
        raise ValueError("returned raster differs from the declared scope")
    if str(v.get("nb_read_frames")) != str(frames) or (
        v.get("nb_frames") is not None and str(v.get("nb_frames")) != str(frames)
    ):
        raise ValueError("frame count differs from the declared length")
    rate = v.get("avg_frame_rate") or v.get("r_frame_rate")
    try:
        num, den = rate.split("/")
        if int(num) / int(den) != 24:
            raise ValueError("frame rate differs from 24 fps")
    except (AttributeError, ValueError, ZeroDivisionError):
        raise ValueError("unreadable frame rate") from None
    duration = float(media.get("format", {}).get("duration", 0))
    if not 0 < duration or abs(duration - frames / 24.0) > 0.5:
        raise ValueError("duration differs from the declared timing")
    subprocess.run(
        [
            tools[1],
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-protocol_whitelist",
            "file",
            "-i",
            str(path),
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
        timeout=120,
        check=True,
    )
    if _stream_sha256(path) != (sha, size):
        raise ValueError("video changed during inspection")
    return sha, size, raster


def _verify_vendor_log(render_log):
    """Require an unambiguous 1/1 completion summary in the vendor render log."""
    data = _read_raw(render_log, MAX_LOG)
    text = data.decode("utf-8", "replace")
    if re.search(r"\[ERROR\]|Traceback", text):
        raise ValueError("vendor log reports an error")
    if "[SKIP]" in text:
        raise ValueError("vendor log reports a skip")
    task_lines = [
        line for line in text.splitlines() if re.search(r"Task \d+ completed", line)
    ]
    if len(task_lines) != 1 or not re.fullmatch(
        r"\s*Task 1 completed\s*", task_lines[0]
    ):
        raise ValueError("expected exactly one 'Task 1 completed' line")
    queue_lines = [
        line for line in text.splitlines() if line.startswith("Queue completed:")
    ]
    if len(queue_lines) != 1:
        raise ValueError("expected exactly one 'Queue completed:' summary")
    summary = queue_lines[0].strip()
    if "skipped" in summary:
        raise ValueError("vendor queue completed partially (skipped tasks)")
    if not re.fullmatch(rf"Queue completed: 1/1 tasks in {_QUEUE_TIME}", summary):
        raise ValueError("vendor queue summary is not an unambiguous 1/1 completion")
    return _sha(data)


def _collect_receipts(log_dir, output_name):
    """Digest the engine-settings / shot-checks / guide / identity receipts."""
    receipts = {}
    for key, suffix in (
        ("engine_settings", "-engine-settings.json"),
        ("shot_checks", "-shot-checks.json"),
        ("guide_windows", "-guide-windows.json"),
    ):
        path = log_dir / (output_name + suffix)
        if path.is_file():
            receipts[key] = _sha(_read_raw(path, MAX_RECEIPT))
    identity_dir = log_dir / (output_name + "-identity-receipts")
    if identity_dir.is_dir():
        entries = {}
        for item in sorted(identity_dir.iterdir()):
            if item.is_file() and not item.name.startswith("."):
                entries[item.name] = _sha(_read_raw(item, MAX_RECEIPT))
        if entries:
            receipts["identity_receipts"] = entries
    return receipts


def _verify_terminal(output_dir, scope, bridge_digest):
    """Strict terminal proof for the single declared motion job."""
    if not output_dir.is_dir():
        raise ValueError("project output directory missing after runner")
    entries = sorted(output_dir.iterdir())
    if len(entries) != 1:
        raise ValueError("unexpected output batch")
    out = entries[0]
    if out.name != scope["name"]:
        raise ValueError("unexpected output name")
    info = os.lstat(out)
    if not stat.S_ISREG(info.st_mode) or out.is_symlink() or info.st_nlink != 1:
        raise ValueError("output is not a sole regular unlinked file")
    if info.st_size == 0 or info.st_size > MAX_VIDEO:
        raise ValueError("output size out of bounds")
    sha, size, raster = _verify_media(out, scope["frames"], scope["resolution"])
    log_dir = output_dir.parent / "logs"
    render_log = log_dir / (output_dir.name + "-render.log")
    if not render_log.is_file() or render_log.is_symlink():
        raise ValueError("linked vendor render log missing")
    log_sha = _verify_vendor_log(render_log)
    receipts = _collect_receipts(log_dir, output_dir.name)
    if "shot_checks" not in receipts:
        raise ValueError("shot-checks receipt missing")
    return dict(
        version=1,
        bridge=bridge_digest,
        artifact=scope["name"],
        output=str(out),
        sha256=sha,
        size=size,
        frames=scope["frames"],
        fps=scope["fps"],
        resolution=scope["resolution"],
        raster_returned=raster,
        vendor_log=str(render_log),
        vendor_log_sha256=log_sha,
        receipts=receipts,
    )


def run_project_window(
    project_root,
    request,
    state_dir,
    output_dir,
    ledger,
    gpu,
    model,
    script_sha256,
    runtime,
    *,
    apply=False,
    resume=False,
    expect_sha256=None,
    url_env="CESAR_STRATA_URL",
    key_env="CESAR_STRATA_KEY",
    restore_floor_mib=RESTORE_FLOOR_MIN,
):
    """Run a project-preserving native-gated H3 window for one motion job."""
    if (
        type(apply) is not bool
        or type(resume) is not bool
        or apply
        and resume
        or type(restore_floor_mib) is not int
        or not RESTORE_FLOOR_MIN <= restore_floor_mib <= 1048576
    ):
        raise ValueError("invalid window bounds")

    request_path = Path(os.path.abspath(request))
    if not request_path.is_file():
        raise ValueError("request file not found")
    row = _loads_strict(_read_raw(request_path, 65536).decode())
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
        or "shot_cards" not in row
    ):
        raise ValueError("one motion handoff with shot cards required")

    job = fleet.label(row["job"])
    root = Path(os.path.abspath(project_root))
    if root.resolve(strict=True) != root:
        raise ValueError("project root must resolve strictly")
    if gpu != row["gpu"]:
        raise ValueError("declared GPU must equal the handoff GPU")
    if script_sha256 != bridge.WGP:
        raise ValueError("script pin must equal the project WGP pin")

    state_dir = Path(os.path.abspath(state_dir))
    output_dir = Path(os.path.abspath(output_dir))
    ledger = Path(os.path.abspath(ledger))
    name = job + ".project-window"

    runtime_path = Path(os.path.abspath(runtime))
    canonical = bridge._relative(
        root / "songs" / fleet.label(row["song"]), row["output"]
    )
    if output_dir != canonical:
        raise ValueError("output-dir must equal the canonical project output path")

    # Resume is fully offline: it verifies saved matching evidence only and
    # never replays. It must not call the project plan (which requires the
    # output absent), the service or the GPU.
    if resume:
        with PrivateDirectory(state_dir) as state:
            prior = _read(state, name + ".intent", 4096)
            receipt = _read(state, name + ".result", 4096)
            return _resume(
                state,
                name,
                prior,
                receipt,
                root,
                state_dir,
                ledger,
                gpu,
                dict(
                    row=row,
                    output=str(output_dir),
                    runtime=str(runtime_path.resolve()),
                    model=model,
                    script=script_sha256,
                    restore_floor_mib=restore_floor_mib,
                    approval=expect_sha256,
                    origin=os.environ.get(url_env),
                ),
                dict(
                    job_id=job,
                    admission="not_assessed",
                    automatic_recovery=False,
                    started=False,
                    restored_verified=False,
                    terminal_verified=False,
                ),
            )

    client = Client(os.environ.get(url_env, ""), os.environ.get(key_env, ""))
    runner, (resolved_runtime, resolved_python) = bridge._profile(root)
    if runtime_path.resolve() != Path(resolved_runtime):
        raise ValueError("runtime must match the resolved project runtime")
    argv, bridge_digest = bridge._plan(root, row)
    scope = _derive_scope(root, row)

    log_dir = output_dir.parent / "logs"
    render_log = log_dir / (output_dir.name + "-render.log")
    dryrun_log = log_dir / (output_dir.name + "-dryrun-before-render.log")
    if os.path.lexists(render_log) or os.path.lexists(dryrun_log):
        raise ValueError("stale vendor log path; choose a fresh output name")

    binding = _encode(
        dict(
            version=1,
            origin=client.origin,
            model=model,
            gpu=gpu,
            job=job,
            runtime=resolved_runtime,
            python=resolved_python,
            script=script_sha256,
            project=str(root),
            bridge=bridge_digest,
            state=str(state_dir),
            output=str(output_dir),
            ledger=str(ledger),
            restore_floor_mib=restore_floor_mib,
        )
    )
    if len(binding) > MAX_BINDING:
        raise ValueError("approved binding too large")
    digest = _sha(binding)
    if (apply or expect_sha256 is not None) and digest != expect_sha256:
        raise ValueError("approved window digest required")

    info = dict(
        job_id=job,
        request_digest=digest,
        bridge_digest=bridge_digest,
        admission="not_assessed",
        automatic_recovery=False,
        started=False,
        restored_verified=False,
        terminal_verified=False,
    )
    window = None
    stage = "preflight"

    with PrivateDirectory(state_dir) as state:
        prior = _read(state, name + ".intent", 4096)
        receipt = _read(state, name + ".result", 4096)

        if prior is not None or receipt is not None:
            raise ValueError("window already recorded; inspect or resume only")
        if not apply:
            return dict(
                info,
                state="preview",
                next="--apply --expect-sha256",
                scope="project-preserving H3 window on one native-gated service",
                artifact=scope["name"],
            )

        # Apply-only refusal, checked before any window state: the same work
        # under a renamed job is rejected by the stable claim. The claim is
        # keyed by work digest (excluding the job label), so renaming the job
        # cannot hide an already-claimed unit of work.
        work_digest = _work_digest(root, row)
        claim_name = "project-window.claim." + work_digest
        existing_claim = _read(state, claim_name, 4096)
        if existing_claim is not None:
            claim = _loads_strict(existing_claim)
            if claim.get("job") != job:
                raise ValueError(
                    "same work already claimed under another job; no replay"
                )
            raise ValueError("work already claimed; inspect or resume only")

        try:
            stage = "capacity"
            _capacity_preflight(output_dir.parent, gpu)

            stage = "gate"
            status = client.call("/cesar/fleet/status")
            with _locked(ledger, gpu, create=False) as (_, _, last, head, _):
                if (
                    not last
                    or last["stage"] != "restored"
                    or status.get("version") != 1
                    or status.get("stage") != "restored"
                    or status.get("head") != head
                    or status.get("scope") != "this-http-service"
                ):
                    raise ValueError("native gate ledger mismatch")
            _loaded(client, model, "loaded")
            instance = require_quiet(client.call("/v1/telemetry"))
            original = resident_identity(client.port, _device(gpu)["pids"])

            stage = "intent"
            identity = secrets.token_hex(16)
            intent = _encode(
                dict(binding=digest, window=identity, bridge=bridge_digest)
            )
            create_private(
                state,
                claim_name,
                _encode(
                    dict(version=1, job=job, bridge=bridge_digest, work=work_digest)
                ),
            )
            create_private(state, name + ".intent", intent)
            create_private(state, name + ".binding.json", binding)
            body = _encode(row)
            create_private(state, name + ".request.json", body)

            snapshot = state_dir / (name + ".request.json")
            snap_row = _loads_strict(_read_raw(snapshot, 65536).decode())
            if snap_row != row:
                raise ValueError("approved snapshot differs")
            _, digest_again = bridge._plan(root, snap_row)
            if digest_again != bridge_digest:
                raise ValueError("snapshot plan differs from the approved digest")

            stage = "window"
            window = NativeWindow(
                ledger,
                gpu,
                identity,
                binding_digest(
                    model=model,
                    service=json.dumps(
                        [client.origin, original, instance, status["instance"]]
                    ),
                    request=bridge_digest,
                    script=script_sha256,
                    execution=job,
                ),
                status["instance"],
            )

            stage = "drain"
            window.begin()
            info["admission"] = "native-http-service-only"
            require_quiet(client.call("/v1/telemetry"), instance)
            _loaded(client, model, "loaded")
            if listener(client.port) != original[0]:
                raise ValueError("listener changed")

            stage = "unload"
            with window.permit("unload") as token:
                client.call("/unload?wait=10", token)
            _loaded(client, model, "unloaded")
            _released(gpu, restore_floor_mib)
            require_quiet(client.call("/v1/telemetry"), instance)
            if listener(client.port) != original[0]:
                raise ValueError("listener changed")
            window.record("unloaded")
            window.record("media_intent")

            stage = "media"
            info["started"] = None
            result = bridge.project(
                root, snapshot, state_dir, apply=True, expect_sha256=bridge_digest
            )
            info["started"] = result.get("started")
            if result.get("state") != "runner_returned":
                raise ValueError(
                    "project runner did not return successfully: %s"
                    % result.get("state")
                )

            stage = "terminal"
            terminal = _verify_terminal(output_dir, scope, bridge_digest)
            terminal["intent"] = _sha(intent)
            terminal_receipt = _encode(terminal)
            create_private(state, name + ".terminal.json", terminal_receipt)
            info["terminal_verified"] = True
            window.record("media_terminal", evidence=_sha(terminal_receipt))

            stage = "restore_gate"
            _released(gpu, restore_floor_mib)
            _loaded(client, model, "unloaded")
            require_quiet(client.call("/v1/telemetry"), instance)
            if listener(client.port) != original[0]:
                raise ValueError("listener changed")
            window.record("resources_free")
            window.record("restore_intent")

            stage = "restore"
            with window.permit("load") as token:
                client.call("/load", token)
            _loaded(client, model, "loaded")
            require_quiet(client.call("/v1/telemetry"), instance)
            if resident_identity(client.port, _device(gpu)["pids"]) != original:
                raise ValueError("restored worker not attributed")
            window.record("restored")

            stage = "save_result"
            create_private(
                state,
                name + ".result",
                _encode(
                    dict(
                        intent=_sha(intent),
                        restored_verified=True,
                        terminal_verified=True,
                        head=window.window._head,
                        bridge=bridge_digest,
                    )
                ),
            )
            return dict(
                info,
                state="verified",
                restored_verified=True,
                terminal_verified=True,
                artifact=terminal["artifact"],
                sha256=terminal["sha256"],
                size=terminal["size"],
            )
        except (
            OSError,
            ValueError,
            TypeError,
            RuntimeError,
            KeyError,
            IndexError,
            http.client.HTTPException,
            subprocess.SubprocessError,
        ):
            return dict(
                info,
                state="uncertain" if window is not None else "error",
                error="%s failed; preserve ledger and receipts; no replay or automatic restoration"
                % stage,
            )
        finally:
            if window is not None:
                window.close()


def _resume(
    state,
    name,
    prior,
    receipt,
    root,
    state_dir,
    ledger,
    gpu,
    invocation,
    info,
):
    """Offline verification of saved matching evidence; never replay or reload."""
    if prior is None:
        raise ValueError("missing managed intent")
    saved = _loads_strict(prior)
    if (
        not isinstance(saved, dict)
        or set(saved) != {"binding", "window", "bridge"}
        or not DIGEST.fullmatch(saved["binding"])
        or not _ID.fullmatch(saved["window"])
        or not DIGEST.fullmatch(saved["bridge"])
    ):
        raise ValueError("invalid saved intent")
    window_id = saved["window"]
    binding_bytes = _read(state, name + ".binding.json", MAX_BINDING)
    if binding_bytes is None or _sha(binding_bytes) != saved["binding"]:
        raise ValueError("missing or changed approved window binding")
    binding = _loads_strict(binding_bytes)
    keys = {
        "version",
        "origin",
        "model",
        "gpu",
        "job",
        "runtime",
        "python",
        "script",
        "project",
        "bridge",
        "state",
        "output",
        "ledger",
        "restore_floor_mib",
    }
    if (
        not isinstance(binding, dict)
        or set(binding) != keys
        or type(binding["version"]) is not int
        or binding["version"] != 1
    ):
        raise ValueError("invalid approved window binding")
    expected = dict(
        project=str(root),
        state=str(state_dir),
        ledger=str(ledger),
        gpu=gpu,
        job=invocation["row"]["job"],
        bridge=saved["bridge"],
        **{
            k: invocation[k]
            for k in ("output", "runtime", "model", "script", "restore_floor_mib")
        },
    )
    if any(binding[k] != value for k, value in expected.items()) or invocation[
        "approval"
    ] not in (None, saved["binding"]):
        raise ValueError("window invocation differs from approved binding")
    if invocation["origin"] is not None:
        target = urlsplit(invocation["origin"])
        if (
            target.scheme != "http"
            or target.hostname not in ("127.0.0.1", "localhost")
            or not target.port
            or target.username
            or target.password
            or target.query
            or target.fragment
            or target.path not in ("", "/", "/v1", "/v1/")
            or binding["origin"] != f"http://{target.hostname}:{target.port}"
        ):
            raise ValueError("configured service origin differs from approved binding")
    snapshot_body = _read(state, name + ".request.json", 65536)
    if snapshot_body != _encode(invocation["row"]):
        raise ValueError("handoff differs from approved snapshot")
    info["request_digest"] = saved["binding"]

    if receipt is None:
        return dict(
            info,
            state="uncertain",
            error="window outcome unconfirmed; inspect native ledger; never replay",
        )
    report = _loads_strict(receipt)
    if (
        not isinstance(report, dict)
        or report.get("intent") != _sha(prior)
        or report.get("restored_verified") is not True
        or report.get("terminal_verified") is not True
        or not isinstance(report.get("head"), str)
        or not DIGEST.fullmatch(report["head"])
        or report.get("bridge") != saved["bridge"]
    ):
        raise ValueError("invalid saved window result")

    term_data = _read(state, name + ".terminal.json", MAX_RECEIPT)
    if term_data is None:
        return dict(
            info, state="uncertain", error="terminal receipt missing; never replay"
        )
    terminal = _loads_strict(term_data)
    if (
        not isinstance(terminal, dict)
        or terminal.get("intent") != _sha(prior)
        or terminal.get("bridge") != saved["bridge"]
        or terminal.get("version") != 1
    ):
        raise ValueError("terminal receipt not bound to this window")

    snapshot = state_dir / (name + ".request.json")
    if _read(state, name + ".request.json", 65536) is None:
        raise ValueError("missing approved snapshot")

    bridge_result = bridge.project(
        root, snapshot, state_dir, resume=True, expect_sha256=saved["bridge"]
    )
    if bridge_result.get("state") != "runner_returned":
        return dict(
            info,
            state="uncertain",
            error="saved project return unconfirmed; never replay",
        )

    out = Path(terminal["output"])
    if not out.is_file():
        return dict(info, state="uncertain", error="saved output missing; never replay")
    sha, size, raster = _verify_media(out, terminal["frames"], terminal["resolution"])
    if sha != terminal["sha256"] or size != terminal["size"]:
        return dict(
            info,
            state="uncertain",
            error="saved output changed since terminal; never replay",
        )

    with _locked(ledger, gpu, create=False) as (_, fd, _, _, _):
        if fd is None:
            raise ValueError("missing window history")
        lines = os.pread(fd, MAX_BYTES + 1, 0).splitlines(keepends=True)
    term_evidence = _sha(term_data)
    terminal_rows = [
        line
        for line in lines
        if (
            lambda r: r.get("stage") == "media_terminal"
            and r.get("evidence") == term_evidence
        )(_loads_strict(line))
    ]
    if len(terminal_rows) != 1:
        raise ValueError("terminal receipt not bound in ledger")
    matching = [line for line in lines if _sha(line) == report["head"]]
    if len(matching) != 1:
        raise ValueError("release receipt not in ledger")
    released = _loads_strict(matching[0])
    if released.get("stage") != "restored" or released.get("window") != window_id:
        raise ValueError("different released window")

    return dict(
        info,
        state="verified",
        restored_verified=True,
        terminal_verified=True,
        restoration_evidence="saved_receipt_only",
        artifact=terminal["artifact"],
        sha256=sha,
        size=size,
    )

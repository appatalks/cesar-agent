"""Direct media workflows. Dispatch requires explicit apply; resume never launches."""

import json
import os
from pathlib import Path

from fleet_artifact import create_private, receipt, validate_name
from fleet_media import MediaRequest, verify_packet
from fleet_media_transport import MAX_PACKET, TransportError, run, validate_route
from fleet_state import PrivateDirectory


def add_media_command(sub):
    media = sub.add_parser(
        "media",
        help="restricted media workflow, inspection or ACE task observation",
        allow_abbrev=False,
    )
    kinds = media.add_subparsers(dest="kind", required=True)
    window = kinds.add_parser(
        "window-status",
        allow_abbrev=False,
        help="inspect a manual qualification window log; never changes GPU state",
    )
    window.add_argument(
        "--state-dir",
        type=Path,
        required=True,
        help="existing private window-log directory",
    )
    window.add_argument("--gpu", required=True, help="physical GPU UUID")
    inspect = kinds.add_parser(
        "inspect-wav",
        allow_abbrev=False,
        help="measure a local WAV without modifying or uploading it",
    )
    inspect.add_argument(
        "--input", type=Path, required=True, help="one local mono or stereo WAV"
    )
    inspect.add_argument(
        "--expect-sha256", help="reject a mismatch against the expected file digest"
    )
    inspect.add_argument(
        "--require-signal",
        action="store_true",
        help="reject digital silence across all channels",
    )
    inspect.add_argument(
        "--reject-full-scale", action="store_true", help="reject any full-scale samples"
    )
    ace = kinds.add_parser(
        "ace-status",
        allow_abbrev=False,
        help="one-shot observation of an existing ACE task; never submits work",
    )
    ace.add_argument(
        "--endpoint", required=True, help="approved dedicated ACE endpoint alias"
    )
    ace.add_argument("--model", required=True, help="exact endpoint model pin")
    ace.add_argument(
        "--task-id",
        required=True,
        help="existing task ID (visible in process arguments)",
    )
    ace.add_argument(
        "--batch-size", type=int, required=True, help="original batch size, 1..4"
    )
    ace.add_argument(
        "--apply",
        action="store_true",
        help="query the selected endpoint once; default is offline preview",
    )
    wave = kinds.add_parser(
        "ace-wave",
        allow_abbrev=False,
        help="concurrent one-shot jobs on explicitly prepared dedicated ACE endpoints",
    )
    wave.add_argument("--manifest", type=Path, required=True)
    wave.add_argument(
        "--allow-endpoint",
        action="append",
        required=True,
        help="repeat for each distinct dedicated endpoint",
    )
    wave.add_argument("--state-dir", type=Path, required=True)
    wave.add_argument("--output-dir", type=Path, required=True)
    wave.add_argument(
        "--expect-sha256", help="full approved wave request_digest, required for apply"
    )
    modes = wave.add_mutually_exclusive_group()
    modes.add_argument(
        "--apply",
        action="store_true",
        help="submit one job per declared GPU without failover or retries",
    )
    modes.add_argument(
        "--resume",
        action="store_true",
        help="verify existing files or collect previously submitted tasks only",
    )
    generation = kinds.add_parser(
        "ace-generate",
        allow_abbrev=False,
        help="submit one approved direct ACE request once; requires independently prepared GPU",
    )
    generation.add_argument("--endpoint", required=True)
    generation.add_argument("--model", required=True)
    generation.add_argument(
        "--job", required=True, help="immutable job label within state directory"
    )
    generation.add_argument(
        "--request",
        type=Path,
        required=True,
        help="approved local JSON request; text is retained privately",
    )
    generation.add_argument(
        "--state-dir",
        type=Path,
        required=True,
        help="existing private durable submission-state directory",
    )
    generation.add_argument("--output-dir", type=Path, required=True)
    generation.add_argument("--stem", required=True)
    modes = generation.add_mutually_exclusive_group()
    modes.add_argument(
        "--apply",
        action="store_true",
        help="submit exactly once, poll once and retrieve if completed",
    )
    modes.add_argument(
        "--resume",
        action="store_true",
        help="poll/retrieve saved task only; never submits",
    )
    fetch = kinds.add_parser(
        "ace-fetch",
        allow_abbrev=False,
        help="explicitly retrieve one existing complete ACE WAV batch; never submits work",
    )
    fetch.add_argument(
        "--endpoint", required=True, help="approved dedicated ACE endpoint alias"
    )
    fetch.add_argument("--model", required=True, help="exact endpoint model pin")
    fetch.add_argument(
        "--task-id",
        required=True,
        help="existing task ID (visible in process arguments)",
    )
    fetch.add_argument(
        "--batch-size", type=int, required=True, help="original batch size, 1..4"
    )
    fetch.add_argument(
        "--output-dir", type=Path, required=True, help="existing private directory"
    )
    fetch.add_argument(
        "--stem", required=True, help="non-sensitive new output basename"
    )
    fetch.add_argument(
        "--apply",
        action="store_true",
        help="query and explicitly download the selected WAV batch; default is offline preview",
    )
    project = kinds.add_parser(
        "h3-project",
        allow_abbrev=False,
        help="check a local song project or hand off to its pinned H3 gate runner",
    )
    project.add_argument(
        "--project-root",
        type=Path,
        required=True,
        help="trusted existing project; alone checks code compatibility only",
    )
    project.add_argument(
        "--request",
        type=Path,
        help="local motion handoff JSON; selection token is visible to the project runner",
    )
    project.add_argument(
        "--state-dir",
        type=Path,
        help="existing private directory for handoff intents, returns and logs",
    )
    project.add_argument(
        "--expect-sha256",
        help="approved request_digest from preview; required for apply",
    )
    modes = project.add_mutually_exclusive_group()
    modes.add_argument(
        "--apply",
        action="store_true",
        help="invoke the project's real runner once, never vendor commands directly",
    )
    modes.add_argument(
        "--resume",
        action="store_true",
        help="read the saved wrapper return, never run the project",
    )
    h3 = kinds.add_parser(
        "h3-generate",
        allow_abbrev=False,
        help="restricted direct local H3 job; requires an independently cleared GPU",
    )
    h3.add_argument(
        "--runtime", type=Path, required=True, help="prepared isolated WanGP directory"
    )
    h3.add_argument(
        "--script-sha256", required=True, help="operator-approved wgp.py SHA-256 pin"
    )
    h3.add_argument("--gpu", required=True, help="exact physical GPU UUID on this host")
    h3.add_argument("--job", required=True)
    h3.add_argument(
        "--request",
        type=Path,
        required=True,
        help="approved text-only JSON; retained privately",
    )
    h3.add_argument(
        "--state-dir", type=Path, required=True, help="existing private state directory"
    )
    h3.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="existing private output directory",
    )
    h3.add_argument(
        "--timeout",
        type=int,
        default=1800,
        help="worker bound 1..1800 seconds; never authorizes replay",
    )
    modes = h3.add_mutually_exclusive_group()
    modes.add_argument(
        "--apply",
        action="store_true",
        help="validate and launch a new job once; never unloads models",
    )
    modes.add_argument(
        "--resume",
        action="store_true",
        help="verify/publish saved result only; never launches",
    )
    window = kinds.add_parser(
        "h3-window",
        allow_abbrev=False,
        help="explicit loaded-model H3 window on an installed native-gated local Strata service",
    )
    for field in ("runtime", "request", "state-dir", "output-dir", "ledger"):
        window.add_argument("--" + field, type=Path, required=True)
    for field in ("script-sha256", "gpu", "job", "model"):
        window.add_argument("--" + field, required=True)
    window.add_argument(
        "--url-env",
        default="CESAR_STRATA_URL",
        help="environment variable with owning loopback Strata origin",
    )
    window.add_argument(
        "--key-env",
        default="CESAR_STRATA_KEY",
        help="environment variable containing existing Strata API key",
    )
    window.add_argument("--restore-floor-mib", type=int, default=15640)
    window.add_argument(
        "--expect-sha256", help="full approved preview digest required for apply"
    )
    modes = window.add_mutually_exclusive_group()
    modes.add_argument(
        "--apply",
        action="store_true",
        help="drain, unload, one-shot media and exact-model restore; unknown outcomes stay fenced",
    )
    modes.add_argument(
        "--resume",
        action="store_true",
        help="saved result verification only; no service calls or replay",
    )
    pwin = kinds.add_parser(
        "h3-project-window",
        allow_abbrev=False,
        help="project-preserving native-gated H3 window; retains project gates in a drain-safe window",
    )
    pwin.add_argument(
        "--project-root",
        type=Path,
        required=True,
        help="trusted existing project root",
    )
    for field in ("request", "state-dir", "output-dir", "ledger"):
        pwin.add_argument("--" + field, type=Path, required=True)
    for field in ("script-sha256", "gpu", "model", "runtime"):
        pwin.add_argument("--" + field, required=True)
    pwin.add_argument(
        "--url-env",
        default="CESAR_STRATA_URL",
        help="environment variable with owning loopback Strata origin",
    )
    pwin.add_argument(
        "--key-env",
        default="CESAR_STRATA_KEY",
        help="environment variable containing existing Strata API key",
    )
    pwin.add_argument("--restore-floor-mib", type=int, default=15640)
    pwin.add_argument(
        "--expect-sha256", help="full approved preview digest required for apply"
    )
    pmodes = pwin.add_mutually_exclusive_group()
    pmodes.add_argument(
        "--apply",
        action="store_true",
        help="drain, unload, project runner, terminal verification, restore",
    )
    pmodes.add_argument(
        "--resume",
        action="store_true",
        help="saved result verification only; no service calls or replay",
    )
    media = kinds.add_parser(
        "silence", allow_abbrev=False, help="generate mono 16 kHz PCM silence"
    )
    media.add_argument(
        "--job", required=True, help="unique job ID in this output directory"
    )
    media.add_argument("--project", required=True, help="non-sensitive project label")
    media.add_argument(
        "--duration-ms", type=int, default=100, help="100–1000 ms (default 100)"
    )
    media.add_argument(
        "--output",
        type=Path,
        required=True,
        help="new .wav in an existing private directory",
    )
    media.add_argument(
        "--ssh", metavar="ALIAS", help="explicit SSH target (default: local CPU)"
    )
    media.add_argument(
        "--allow-host",
        action="append",
        default=[],
        help="approve an SSH alias for this invocation",
    )
    mode = media.add_mutually_exclusive_group()
    mode.add_argument(
        "--apply",
        action="store_true",
        help="start a new job once; default is read-only preview",
    )
    mode.add_argument(
        "--resume",
        action="store_true",
        help="finish from a saved result locally; never dispatch",
    )


def _read(guard, name, limit):
    try:
        fd = guard.open_file(name)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        data = stream.read(limit + 1)
    guard.check()
    if len(data) > limit:
        raise ValueError("oversize workflow file")
    return data


def media_command(args):
    """Read-only observation is distinct from explicit dispatch."""
    if getattr(args, "kind", "silence") == "window-status":
        from fleet_window_log import status

        try:
            report = status(args.state_dir, args.gpu)
            if report["fenced"]:
                report["error"] = (
                    "unfinished window; preserve evidence, do not replay or restore"
                )
            return report
        except (ValueError, OSError, RuntimeError):
            return {
                "error": "untrusted or inaccessible window log; manual review required",
                "fenced": True,
                "admission": "not_assessed",
            }
    if getattr(args, "kind", "silence") == "h3-window":
        from fleet_strata_window import run_window

        try:
            return run_window(
                args.runtime,
                args.script_sha256,
                args.gpu,
                args.job,
                args.request,
                args.state_dir,
                args.output_dir,
                args.ledger,
                args.model,
                apply=args.apply,
                resume=args.resume,
                expect_sha256=args.expect_sha256,
                url_env=args.url_env,
                key_env=args.key_env,
                restore_floor_mib=args.restore_floor_mib,
            )
        except (OSError, ValueError, TypeError, RuntimeError):
            return {
                "error": "invalid managed window or private state; inspect before further action"
            }
    if getattr(args, "kind", "silence") == "h3-project-window":
        from fleet_h3_project_window import run_project_window

        try:
            return run_project_window(
                args.project_root,
                args.request,
                args.state_dir,
                args.output_dir,
                args.ledger,
                args.gpu,
                args.model,
                args.script_sha256,
                args.runtime,
                apply=args.apply,
                resume=args.resume,
                expect_sha256=args.expect_sha256,
                url_env=args.url_env,
                key_env=args.key_env,
                restore_floor_mib=args.restore_floor_mib,
            )
        except (OSError, ValueError, TypeError, RuntimeError):
            return {
                "error": "invalid project window or private state; inspect before further action"
            }

    if getattr(args, "kind", "silence") == "h3-project":
        from fleet_h3_project import project

        try:
            return project(
                args.project_root,
                args.request,
                args.state_dir,
                apply=args.apply,
                resume=args.resume,
                expect_sha256=args.expect_sha256,
            )
        except (OSError, ValueError, TypeError, RuntimeError, SyntaxError):
            return {
                "error": "check project profile, input pins and private state; preserve any existing handoff; no retry"
            }
    if getattr(args, "kind", "silence") == "h3-generate":
        from fleet_h3_direct import run_h3

        try:
            return run_h3(
                args.runtime,
                args.script_sha256,
                args.gpu,
                args.job,
                args.request,
                args.state_dir,
                args.output_dir,
                apply=args.apply,
                resume=args.resume,
                timeout=args.timeout,
            )
        except (OSError, ValueError, TypeError):
            return {
                "error": "invalid H3 request, runtime pin, GPU or private state; no dispatch"
            }
    if getattr(args, "kind", "silence") == "ace-wave":
        from fleet_ace_wave import wave

        try:
            return wave(
                args.manifest,
                args.allow_endpoint,
                args.state_dir,
                args.output_dir,
                apply=args.apply,
                resume=args.resume,
                expect_sha256=args.expect_sha256,
            )
        except (OSError, ValueError, RuntimeError, TypeError):
            return {
                "error": "invalid or interrupted ACE wave; inspect private state before any further action"
            }
    if getattr(args, "kind", "silence") == "ace-generate":
        from fleet_ace_generate import generate

        try:
            return generate(
                args.endpoint,
                args.model,
                args.job,
                args.request,
                args.state_dir,
                args.output_dir,
                args.stem,
                apply=args.apply,
                resume=args.resume,
            )
        except (OSError, ValueError, TypeError):
            return {
                "error": "invalid request, endpoint, model or private state; no request sent"
            }
    if getattr(args, "kind", "silence") == "ace-fetch":
        from fleet_ace_fetch import fetch

        try:
            return fetch(
                args.endpoint,
                args.model,
                args.task_id,
                args.batch_size,
                args.output_dir,
                args.stem,
                apply=args.apply,
            )
        except (ValueError, TypeError):
            return {
                "error": "invalid task, endpoint, model pin or output name; no request sent"
            }
    if getattr(args, "kind", "silence") == "ace-status":
        from fleet_ace_status import observe

        try:
            return observe(
                args.endpoint,
                args.model,
                args.task_id,
                args.batch_size,
                apply=args.apply,
            )
        except (ValueError, TypeError):
            return {"error": "invalid task, endpoint or model pin; no request sent"}
    if getattr(args, "kind", "silence") == "inspect-wav":
        from fleet_audio import inspect_wav

        return inspect_wav(
            args.input,
            expect_sha256=args.expect_sha256,
            require_signal=args.require_signal,
            reject_full_scale=args.reject_full_scale,
        )
    try:
        request = MediaRequest(args.job, args.project, args.duration_ms)
        name = args.output.name
        validate_name(name)
        validate_route(args.ssh, args.allow_host)
    except (TypeError, ValueError):
        return {"error": "invalid request, WAV basename or unapproved SSH alias"}
    info = dict(
        job_id=request.job_id,
        project=request.project,
        artifact=name,
        duration_ms=request.duration_ms,
        request_digest=request.digest,
        transport="ssh" if args.ssh else "local",
        gpu_used=False,
    )
    intent = json.dumps(
        {"request_digest": request.digest, "output": name, "ssh": args.ssh},
        sort_keys=True,
    ).encode()
    prefix = f".cesar-{request.job_id}"
    marker = prefix + ".intent.json"
    returned = prefix + ".return.json"
    stage = "preflight"
    try:
        with PrivateDirectory(args.output.absolute().parent) as guard:
            prior = _read(guard, marker, 1024)
            packet = _read(guard, returned, MAX_PACKET)
            existing = _read(guard, name, 33024)
            if prior is None:
                if packet is not None or existing is not None:
                    return {
                        **info,
                        "error": "destination or orphaned result already exists",
                    }
                if args.resume:
                    return {**info, "error": "no recorded job to resume"}
                if not args.apply:
                    return {**info, "state": "preview", "next": "--apply"}
                # No replacement: concurrent controllers cannot both win this job.
                stage = "record_intent"
                create_private(guard, marker, intent)
                stage = "dispatch"
                packet = run(request, host=args.ssh, allowed_hosts=args.allow_host)
                verify_packet(request, packet)
                stage = "save_return"
                create_private(guard, returned, packet)
            elif prior != intent:
                return {
                    **info,
                    "error": "job ID already bound to different work, output or target",
                }
            elif packet is None:
                return {
                    **info,
                    "state": "uncertain",
                    "error": "no verified return; inspect before retrying",
                }
            elif args.apply:
                return {
                    **info,
                    "error": "job already recorded; use --resume instead of --apply",
                }

            stage = "verify_return"
            wav = verify_packet(request, packet)
            if existing is not None and existing != wav:
                return {
                    **info,
                    "error": "existing artifact differs; refusing to overwrite",
                }
            if existing is None:
                if not args.apply and not args.resume:
                    return {**info, "state": "returned", "next": "--resume"}
                stage = "publish"
                create_private(guard, name, wav)
            stage = "verify_publication"
            if _read(guard, name, len(wav)) != wav:
                raise ValueError("publication changed")
            if args.resume:
                os.fsync(guard.fd)
            guard.check()
            return {**info, **receipt(request, name, wav), "state": "verified"}
    except TransportError as error:
        return {
            **info,
            "state": "uncertain" if error.uncertain else "not_started",
            "error": str(error),
        }
    except (OSError, ValueError, RuntimeError):
        # Do not expose file paths, host addresses, subprocess details or payloads.
        if stage in ("dispatch", "save_return"):
            return {
                **info,
                "state": "uncertain",
                "error": "no confirmed saved return; inspect before retrying",
            }
        return {
            **info,
            "error": f"{stage} failed; inspect private output and job records",
        }

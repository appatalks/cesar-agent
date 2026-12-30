"""One explicit live two-device ACE wave; only synthetic 30-second inputs.

This fixture is not a production remote dispatcher. The two host supervisors
must already be authorized and running. It never repeats apply after uncertainty.
"""

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time


def main():
    os.umask(0o077)
    config = json.load(sys.stdin)
    if config.pop("authorization", None) != "5070-3080-synthetic-ace-wave-controller":
        raise ValueError("authorization required")
    run = Path(config["run"])
    root = Path.home() / ".local/share/cesar-fleet"
    if (
        run.parent != root
        or run.resolve() != run
        or not run.name.startswith("parallel-")
    ):
        raise ValueError("isolated controller path required")
    label = json.loads((run / "run.json").read_text())["label"]
    host_run = root / "ace-step-1.5-6d467e4b" / label
    ssh = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "UpdateHostKeys=no",
        "-o",
        "ConnectTimeout=8",
    ]

    def remote(code):
        r = subprocess.run(
            [*ssh, "rtx-3080", "python3", "-IB", "-"],
            input=code,
            text=True,
            capture_output=True,
            timeout=18,
        )
        if r.returncode:
            raise RuntimeError("remote inspection failed")
        return json.loads(r.stdout)

    def host_read(name):
        local = (
            json.loads((host_run / name).read_text())
            if (host_run / name).exists()
            else None
        )
        distant = remote(
            f"from pathlib import Path\nimport json\np=Path.home()/'.local/share/cesar-fleet/ace-step-1.5-6d467e4b/{label}/{name}'\nprint(p.read_text() if p.exists() else 'null')"
        )
        return [local, distant]

    def marker(name):
        (host_run / name).touch(exist_ok=False, mode=0o600)
        remote(
            f"from pathlib import Path\nimport json\np=Path.home()/'.local/share/cesar-fleet/ace-step-1.5-6d467e4b/{label}/{name}'\np.touch(exist_ok=False,mode=0o600)\nprint('true')"
        )

    def save(name, data):
        from fleet_artifact import create_private
        from fleet_state import PrivateDirectory

        with PrivateDirectory(run) as directory:
            create_private(directory, name, json.dumps(data, sort_keys=True).encode())

    tunnel = None
    submitted = False
    started = False
    result = dict(state="failed", automatic_exclusivity_proven=False)
    try:
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            ready = host_read("ready.json")
            if all(ready):
                break
            if any(host_read("result.json")):
                raise ValueError("host supervisor exited")
            time.sleep(2)
        else:
            raise TimeoutError("servers not ready")
        if ready[0]["gpu"].lower() == ready[1]["gpu"].lower():
            raise ValueError("not distinct GPUs")
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        with (run / "tunnel.log").open("x") as log:
            tunnel = subprocess.Popen(
                [
                    *ssh,
                    "-o",
                    "ExitOnForwardFailure=yes",
                    "-o",
                    "ServerAliveInterval=15",
                    "-o",
                    "ServerAliveCountMax=3",
                    "-N",
                    "-L",
                    f"127.0.0.1:{port}:127.0.0.1:{ready[1]['port']}",
                    "rtx-3080",
                ],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

        def query(index):
            c = http.client.HTTPConnection(
                "127.0.0.1", ready[0]["port"] if index == 0 else port, timeout=5
            )
            try:
                c.request(
                    "GET", "/cesar_qualification", headers={"Connection": "close"}
                )
                r = c.getresponse()
                d = json.loads(r.read(65536))
                if r.status != 200:
                    raise ValueError("observation failed")
                return d
            finally:
                c.close()

        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                if tunnel.poll() is not None:
                    raise RuntimeError("tunnel exited")
                if query(1)["jobs"] != [] or query(0)["jobs"] != []:
                    raise RuntimeError("existing work")
                break
            except OSError:
                time.sleep(0.2)
        else:
            raise TimeoutError("tunnel not ready")
        for name in ("client-home", "state", "output"):
            (run / name).mkdir(mode=0o700)
        os.environ["HOME"] = str(run / "client-home")
        os.environ["ACE_WAVE_LOCAL"] = f"http://127.0.0.1:{ready[0]['port']}"
        os.environ["ACE_WAVE_REMOTE"] = f"http://127.0.0.1:{port}"
        import fleet
        from fleet_endpoint import bind
        from fleet_ace_wave import wave

        for i, job in enumerate(("local", "remote")):
            # Node mapping uses the host's actual pre-submission inventory,
            # observed independently from the private ready receipt.
            fleet.register(
                job, None if i == 0 else "rtx-3080", ready[i]["gpu"], ["ace-step"], True
            )
            bind(
                job,
                job,
                fleet.read_node(job),
                "ace-step",
                "acestep-v15-turbo",
                "ACE_WAVE_" + job.upper(),
                apply=True,
            )
        manifest = run / "wave.json"
        manifest.write_text(
            json.dumps(
                dict(
                    version=1,
                    wave="two-gpus",
                    jobs=[
                        dict(job=x, endpoint=x, model="acestep-v15-turbo")
                        for x in ("local", "remote")
                    ],
                )
            )
        )
        args = (manifest, ["local", "remote"], run / "state", run / "output")
        preview = wave(*args)
        save("preview.json", preview)
        marker("armed")
        save("apply-intent.json", dict(request_digest=preview["request_digest"]))
        started = True
        overlap = False
        observations = []
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                wave, *args, apply=True, expect_sha256=preview["request_digest"]
            )
            deadline = time.monotonic() + 750
            while time.monotonic() < deadline:
                a = query(0)
                b = query(1)
                c = query(0)
                observations.append(
                    dict(at=time.monotonic(), local=a, remote=b, local_after=c)
                )
                # The same local task running around the remote observation,
                # with both own server PIDs on their pinned physical GPU.
                if (
                    all(
                        len(x["jobs"]) == 1
                        and x["jobs"][0]["status"] == "running"
                        and x["gpu_bound"]
                        for x in (a, b, c)
                    )
                    and a["jobs"][0]["task_id"] == c["jobs"][0]["task_id"]
                ):
                    overlap = True
                if all(
                    len(x["jobs"]) == 1
                    and x["jobs"][0]["finished"] is not None
                    and x["jobs"][0]["status"] in ("succeeded", "failed")
                    for x in (a, b)
                ):
                    break
                if future.done() and future.exception():
                    raise future.exception()
                time.sleep(0.2)
            else:
                raise TimeoutError("backend terminal missing")
            response = future.result(timeout=20)
        save("observations.json", observations)
        save("first-result.json", response)
        submitted = any(j.get("submitted") for j in response.get("jobs", []))
        result["overlap_observed"] = overlap
        if response.get("state") != "verified":
            response = wave(*args, resume=True)
        save("collected-result.json", response)
        if response.get("state") != "verified":
            raise ValueError("artifact collection incomplete")
        resumed = wave(*args, resume=True)
        save("resume-result.json", resumed)
        if resumed.get("state") != "verified" or any(
            j["submitted"] for j in resumed["jobs"]
        ):
            raise ValueError("resume not verified")
        # Require each returned task ID to match the real backend record.
        for job, status in zip(("local", "remote"), (a, b), strict=True):
            task = json.loads((run / "state" / (job + ".task.json")).read_text())[
                "task_id"
            ]
            if (
                status["jobs"][0]["task_id"] != task
                or status["jobs"][0]["status"] != "succeeded"
            ):
                raise ValueError("task identity or outcome mismatch")
        result.update(
            state="passed" if overlap else "failed",
            wave_verified=True,
            resume_without_submission=True,
            files=[j["files"] for j in response["jobs"]],
            distinct_physical_gpus=True,
        )
        marker("collected")
    except Exception as exc:
        result["error_type"] = type(exc).__name__
        if not started:
            try:
                marker("abort-before-submit")
            except (OSError, RuntimeError):
                pass
    finally:
        result["apply_attempted"] = started
        result["submitted_reported"] = submitted
        if tunnel is not None:
            tunnel.terminate()
            try:
                tunnel.wait(timeout=5)
            except subprocess.TimeoutExpired:
                tunnel.kill()
                tunnel.wait(timeout=5)
        save("result.json", result)
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()

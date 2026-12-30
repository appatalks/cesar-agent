"""One authorized synthetic H3 window against the activated native service."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import json
import os
from pathlib import Path
import sys
import time


def main():
    p = json.load(sys.stdin)
    if p.pop("authorization", None) != "approved-native-h3-qualification":
        raise ValueError("explicit live approval required")
    os.umask(0o077)
    root = Path(__file__).absolute().parent
    base = Path.home() / ".local/share/cesar-fleet"
    if root.parent != base or not root.name.startswith("native-h3-"):
        raise ValueError("isolated evidence directory required")
    sys.path.insert(0, str(base / "tools-1cea1b2c527f"))
    from fleet_strata_window import run_window
    from fleet_state import PrivateDirectory
    from fleet_artifact import create_private

    def save(name, data):
        with PrivateDirectory(root) as guard:
            create_private(guard, name, json.dumps(data, sort_keys=True).encode())

    def api(path, body=None, wrong_key=False):
        c = http.client.HTTPConnection("127.0.0.1", p["port"], timeout=8)
        try:
            c.request(
                "POST" if body is not None else "GET",
                path,
                body=json.dumps(body).encode() if body is not None else None,
                headers={
                    "Authorization": "Bearer "
                    + ("synthetic-incorrect-key" if wrong_key else p["key"]),
                    "Content-Type": "application/json",
                    "Connection": "close",
                },
            )
            r = c.getresponse()
            data = json.loads(r.read(524288))
            return r.status, data, r.getheader("x-should-retry")
        finally:
            c.close()

    result = dict(
        state="failed",
        automatic_recovery=False,
        scope="native Strata HTTP service; not arbitrary GPU processes",
    )
    try:
        os.environ["CESAR_STRATA_URL"] = f"http://127.0.0.1:{p['port']}"
        os.environ["CESAR_STRATA_KEY"] = p["key"]
        for name in ("state", "output"):
            (root / name).mkdir(mode=0o700)
        request = root / "request.json"
        if hashlib.sha256(request.read_bytes()).hexdigest() != p["request_sha256"]:
            raise ValueError("input drift")
        args = (
            base / "wangp-f4cfc125/src",
            "47442e8ab41660552b856377e76669afe09070c0491bd1e0560ae6642beac1dc",
            p["gpu"],
            "synthetic",
            request,
            root / "state",
            root / "output",
            base / "ace-step-1.5-6d467e4b/parallel-windows",
            p["model"],
        )
        preview = run_window(*args)
        save("preview.json", preview)
        if preview.get("state") != "preview":
            raise ValueError("preview refused")
        probes = []
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                run_window, *args, apply=True, expect_sha256=preview["request_digest"]
            )
            while not future.done():
                code, status, _ = api("/cesar/fleet/status")
                if code != 200:
                    raise ValueError("native status unavailable")
                if status["stage"] == "media_intent" and not probes:
                    payload = dict(
                        model=p["model"],
                        messages=[
                            dict(
                                role="user",
                                content="Synthetic blocked request; reply READY.",
                            )
                        ],
                        max_tokens=1,
                        stream=False,
                    )
                    for path, body in (
                        ("/v1/chat/completions", payload),
                        ("/load", {}),
                        ("/v1/load", {}),
                    ):
                        code, data, retry = api(path, body)
                        probes.append(
                            dict(
                                route=path,
                                status=code,
                                error_code=data.get("error", {}).get("code"),
                                retry_header=retry,
                            )
                        )
                    save("blocked-probes.json", probes)
                time.sleep(0.1)
            report = future.result()
        save("window-result.json", report)
        if (
            report.get("state") != "verified"
            or report.get("restored_verified") is not True
        ):
            raise ValueError("managed media window failed")
        if len(probes) != 3 or any(
            x["status"] != 503
            or x["error_code"] != "cesar_window_blocked"
            or x["retry_header"] != "false"
            for x in probes
        ):
            raise ValueError("service admission refusal missing")
        resumed = run_window(*args, resume=True)
        save("resume-result.json", resumed)
        if resumed.get("state") != "verified" or resumed.get("started") is not False:
            raise ValueError("saved result resume failed")
        release = json.loads(
            (root / "state/synthetic.native-window.result").read_text()
        )
        code, gate, _ = api("/cesar/fleet/status")
        if (
            code != 200
            or gate["stage"] != "restored"
            or gate["head"] != release["head"]
        ):
            raise ValueError("release not matched")
        request = dict(
            model=p["model"],
            messages=[dict(role="user", content="Reply READY only.")],
            max_tokens=32,
            temperature=0,
            stream=False,
            chat_template_kwargs=dict(enable_thinking=False),
        )
        code, reply, _ = api("/v1/chat/completions", request)
        if (
            code != 200
            or reply.get("model") != p["model"]
            or reply["choices"][0]["finish_reason"] != "stop"
            or reply["choices"][0]["message"]["content"].strip() != "READY"
        ):
            raise ValueError("reopened inference failed")
        if api("/v1/models", wrong_key=True)[0] != 401:
            raise ValueError("authentication changed")
        artifact = report["artifact_result"]
        result.update(
            state="passed",
            blocked_requests=probes,
            resume_without_replay=True,
            matched_release=True,
            restored_verified=True,
            reopened_inference_verified=True,
            authentication_preserved=True,
            artifact={key: artifact[key] for key in ("artifact", "size", "sha256")},
        )
    except Exception as exc:
        result["error_type"] = type(exc).__name__
    save("result.json", result)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()

"""Loopback-only, single-model Pi gateway sharing the node's GPU reservation."""

import argparse
from contextlib import contextmanager, suppress
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
import os
from pathlib import Path
import re
import socket
import sys
import threading
import time

import fleet


LIMIT = 16 * 1024 * 1024
FINISH_REASONS = ("stop", "length", "tool_calls", "function_call", "content_filter")


# Only opt in after verifying that this engine rejects *before* dispatch.
REJECTIONS = (400, 401, 403, 404, 409, 422, 429)


@contextmanager
def cutoff(sock, deadline):
    """Interrupt blocked reads even if the peer keeps trickling bytes."""
    # HTTPConnection may detach and close its socket while the response's
    # makefile is still reading. Own a separate handle to the same connection.
    with sock.dup() as handle:

        def interrupt():
            with suppress(OSError):
                handle.shutdown(socket.SHUT_RDWR)

        timer = threading.Timer(max(0, deadline - time.monotonic()), interrupt)
        timer.start()
        try:
            yield timer
        finally:
            timer.cancel()
            timer.join()


class StrictResponse(http.client.HTTPResponse):
    """Narrow HTTP/1.x subset. EOF during the final chunk isn't settlement."""

    def begin(self):
        if self.headers is not None:
            return
        # HTTPResponse parses fields with the permissive email parser. Validate
        # physical lines first: folding or a bare CR can hide Content-Length.
        limit = 65536
        status = self.fp.readline(limit + 1)
        if not re.fullmatch(rb"HTTP/1\.[01] [2-5][0-9]{2}(?: [^\r\n]*)?\r\n", status):
            raise ValueError("invalid response status")
        head = bytearray(status)
        while True:
            line = self.fp.readline(max(1, limit + 1 - len(head)))
            head.extend(line)
            if len(head) > limit:
                raise ValueError("response headers too large")
            if line == b"\r\n":
                break
            if not re.fullmatch(
                rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+:[\t -~\x80-\xff]*\r\n", line
            ):
                raise ValueError("invalid response field")
        source = self.fp
        try:
            self.fp = io.BytesIO(head)
            super().begin()
        finally:
            self.fp = source
        if self.headers.defects:
            raise ValueError("malformed response headers")
        lengths = self.headers.get_all("Content-Length", [])
        encodings = self.headers.get_all("Transfer-Encoding", [])
        if lengths and (
            len(lengths) != 1
            or encodings
            or self.length is None
            or not re.fullmatch("[0-9]+", lengths[0])
        ):
            raise ValueError("ambiguous response length")
        if encodings and (len(encodings) != 1 or not self.chunked):
            raise ValueError("unsupported transfer encoding")

    def _get_chunk_left(self):
        # CPython's default accepts missing final CRLF and discards arbitrary
        # bytes between chunks. Keep its buffered body reads, but require exact
        # delimiters and a complete zero chunk. No extensions or trailers.
        if self.chunk_left:
            return self.chunk_left
        if self.chunk_left == 0 and self.fp.read(2) != b"\r\n":
            raise ValueError("invalid chunk delimiter")
        size = self.fp.readline(19)
        if not re.fullmatch(rb"[0-9A-Fa-f]{1,16}\r\n", size):
            raise ValueError("invalid chunk size")
        self.chunk_left = int(size, 16)
        if self.chunk_left > sys.maxsize:
            raise ValueError("chunk size out of range")
        if self.chunk_left:
            return self.chunk_left
        if self.fp.read(2) != b"\r\n":
            raise ValueError("incomplete final chunk")
        self._close_conn()
        self.chunk_left = None
        return None


def parse_json(body):
    # Do not settle on values that Pi rejects or on ambiguous model IDs.
    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("non-finite JSON number")
        return number

    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate JSON key")
        return obj

    return json.loads(
        body.decode("utf-8"),
        parse_constant=finite,
        parse_float=finite,
        object_pairs_hook=unique,
    )


def completion(data, model, streaming=False):
    """Validate the pinned, single-choice subset; return its finish reason."""
    if not isinstance(data, dict) or data.get("model") != model or "error" in data:
        raise ValueError("unexpected completion")
    choices = data.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        raise ValueError("expected one choice")
    choice = choices[0]
    if (
        not isinstance(choice, dict)
        or choice.get("index", 0) != 0
        or not isinstance(choice.get("delta" if streaming else "message"), dict)
    ):
        raise ValueError("invalid choice")
    reason = choice.get("finish_reason")
    if reason not in FINISH_REASONS and not (streaming and reason is None):
        raise ValueError("missing or unsupported finish reason")
    return reason


def events(response):
    """Read one data field per SSE event; never forward unparsed wire bytes."""
    pending = None
    while line := response.readline(LIMIT + 1):
        if len(line) > LIMIT or not line.endswith(b"\n"):
            raise ValueError("oversized or incomplete SSE line")
        line = line.removesuffix(b"\n").removesuffix(b"\r")
        if b"\r" in line:
            raise ValueError("invalid SSE framing")
        if not line:
            if pending is not None:
                yield pending
                pending = None
        elif line.startswith(b"data:") and pending is None:
            pending = line[5:].strip()
        elif not line.startswith(b":"):
            raise ValueError("expected a single data line")
    if pending is not None or response.length:
        raise ValueError("incomplete SSE response")


class Handler(BaseHTTPRequestHandler):
    def handle(self):
        self.read_deadline = time.monotonic() + self.server.read_seconds
        with cutoff(self.connection, self.read_deadline) as self.read_timer:
            with suppress(OSError):  # A disconnected client cannot receive a reply.
                super().handle()

    def log_message(self, *args):
        pass

    def reply(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if status >= 400:
            self.send_header("x-should-retry", "false")
        self.end_headers()
        self.wfile.write(body)

    def authorized(self, path):
        auth = self.headers.get("Authorization", "").encode("latin1")
        if not hmac.compare_digest(auth, self.server.auth):
            self.reply(401, {"error": "authentication required"})
            return False
        if self.path != path:
            self.reply(404, {"error": "unsupported route"})
            return False
        return True

    def do_GET(self):
        if self.authorized("/v1/models"):
            self.reply(200, {"object": "list", "data": [{"id": self.server.model}]})

    def do_POST(self):
        if not self.authorized("/v1/chat/completions"):
            return
        try:
            if len(self.headers.get_all("Content-Length", [])) != 1:
                raise ValueError
            size = int(self.headers["Content-Length"])
            if not 0 < size <= LIMIT or "Transfer-Encoding" in self.headers:
                raise ValueError
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError
            self.read_timer.cancel()
            if time.monotonic() >= self.read_deadline:
                return
            payload = parse_json(body)
            if (
                not isinstance(payload, dict)
                or payload.get("model") != self.server.model
                or type(payload.get("stream", False)) is not bool
                or type(payload.get("n", 1)) is not int
                or payload.get("n", 1) != 1
            ):
                raise ValueError
        except (ValueError, RecursionError):
            self.reply(400, {"error": "expected JSON for the configured model"})
            return
        self.started = False
        try:
            with self.server.admit():
                result = self.forward(payload)
        except fleet.Unavailable:
            self.reply(409, {"error": "GPU unavailable; inspect fleet discovery"})
            return
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            error = {"message": "upstream uncertain; reconcile GPU before retry"}
            if self.started:
                try:
                    self.wfile.write(
                        b"data: " + json.dumps({"error": error}).encode() + b"\n\n"
                    )
                except OSError:
                    pass  # Client left; the uncertain reservation stays fenced.
            else:
                self.reply(502, {"error": error})
            return
        # A client may issue a follow-up immediately on seeing the terminal event.
        if self.started:
            self.wfile.write(result)
        else:
            self.reply(*result)

    def forward(self, payload):
        self.deadline = time.monotonic() + self.server.upstream_seconds
        upstream = http.client.HTTPConnection(
            "127.0.0.1",
            self.server.upstream,
            timeout=min(5, self.server.upstream_seconds),
        )
        upstream.response_class = StrictResponse
        try:
            try:
                upstream.connect()
            except OSError:
                # No request bytes could have been sent. Do not strand a ticket.
                return 503, {"error": "upstream unavailable before dispatch"}
            upstream.sock.settimeout(self.remaining())
            with cutoff(upstream.sock, self.deadline):
                upstream.request(
                    "POST",
                    "/v1/chat/completions",
                    json.dumps(payload),
                    self.server.upstream_headers,
                )
                with upstream.getresponse() as response:
                    result = self.receive(response, payload.get("stream"))
            # A watchdog-induced EOF can look like a complete close-delimited
            # response, even after [DONE]. Never release on that path.
            self.remaining()
            return result
        finally:
            upstream.close()

    def remaining(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("upstream deadline exceeded")
        return remaining

    def receive(self, response, streaming):
        if response.status in self.server.rejected_statuses:
            return response.status, {"error": "upstream rejected request"}
        if response.status != 200:
            raise ValueError("unknown upstream settlement")
        if streaming:
            return self.stream(response)
        body = response.read(LIMIT + 1)
        if len(body) > LIMIT or response.length:
            raise ValueError("incomplete or oversized response")
        data = parse_json(body)
        completion(data, self.server.model)
        return 200, data

    def stream(self, response):
        if response.headers.get_content_type() != "text/event-stream":
            raise ValueError("expected server-sent events")
        # Pi can accept EOF after finish_reason without [DONE]. Stream deltas
        # immediately, but withhold the finish and optional usage until settled.
        terminal = usage = None
        done = False
        for data in events(response):
            self.connection.settimeout(min(30, self.remaining()))
            if done:
                raise ValueError("event after [DONE]")
            if data == b"[DONE]":
                done = True
                continue
            event = parse_json(data)
            frame = b"data: " + data + b"\n\n"
            if terminal is not None:
                if (
                    usage is not None
                    or not isinstance(event, dict)
                    or event.get("model") != self.server.model
                    or "error" in event
                    or event.get("choices") != []
                    or not isinstance(event.get("usage"), dict)
                ):
                    raise ValueError("unexpected event after finish")
                usage = frame
                continue
            reason = completion(event, self.server.model, streaming=True)
            if not self.started:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.started = True
            if reason:
                terminal = frame
            else:
                self.wfile.write(frame)
        if not done or terminal is None:
            raise ValueError("stream interrupted")
        return terminal + (usage or b"") + b"data: [DONE]\n\n"


class Gateway(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(
        self,
        port,
        upstream,
        gpu,
        model,
        minimum,
        pid=None,
        *,
        max_clients=16,
        read_seconds=30,
        upstream_seconds=900,
        rejected_statuses=(),
        strata_window_dir=None,
    ):
        if type(max_clients) is not int or not 1 <= max_clients <= 256:
            raise ValueError("max clients must be between 1 and 256")
        if not all(
            0 < seconds <= 86400 for seconds in (read_seconds, upstream_seconds)
        ):
            raise ValueError("deadlines must be positive and at most 86400 seconds")
        self.slots = threading.BoundedSemaphore(max_clients)
        self.read_seconds = read_seconds
        self.upstream_seconds = upstream_seconds
        self.rejected_statuses = frozenset(rejected_statuses)
        if not self.rejected_statuses.issubset(REJECTIONS):
            raise ValueError("unsupported rejection status")
        token = os.environ.get("CESAR_FLEET_TOKEN", "")
        if not re.fullmatch(r"[!-~]{16,}", token):
            raise ValueError("set a private CESAR_FLEET_TOKEN (at least 16 characters)")
        if port == upstream or not 1 <= upstream <= 65535 or not 0 <= port <= 65535:
            raise ValueError("choose distinct gateway and upstream ports")
        self.auth = ("Bearer " + token).encode("ascii")
        self.upstream_headers = {"Content-Type": "application/json"}
        if key := os.environ.get("CESAR_LOCAL_API_KEY"):
            self.upstream_headers["Authorization"] = "Bearer " + key
        self.upstream, self.gpu, self.model, self.minimum = (
            upstream,
            gpu,
            model,
            minimum,
        )
        self.pid = pid
        self.start = None
        if pid is not None:
            if pid <= 0:
                raise ValueError("invalid resident PID")
            self.start = fleet.process_start(pid)
            if pid not in fleet.current(gpu)["pids"]:
                raise ValueError("resident PID not observed on this GPU")
            if fleet.process_start(pid) != self.start:
                raise fleet.Unavailable("resident process changed during startup")
        self.window_dir = strata_window_dir
        if self.window_dir is not None:
            from fleet_strata_guard import resident_identity

            if pid is None or not Path(self.window_dir).is_absolute():
                raise ValueError(
                    "guarded gateway requires a resident PID and absolute window log directory"
                )
            self._identity = resident_identity(upstream, [pid])
        super().__init__(("127.0.0.1", port), Handler)

    def admit(self):
        if self.window_dir is None:
            return fleet.reserve(self.gpu, self.minimum, self.pid, self.start)
        from fleet_strata_guard import resident_identity
        import subprocess

        try:
            workers = fleet.current(self.gpu)["pids"]
            if resident_identity(self.upstream, workers) != self._identity:
                raise fleet.Unavailable("Strata listener or worker binary changed")
            pid = workers[0]
            start = fleet.process_start(pid)
        except (OSError, ValueError, IndexError, subprocess.SubprocessError) as exc:
            raise fleet.Unavailable("resident identity unavailable") from exc
        # The ledger is checked inside the same GPU lock as ticket creation.
        return fleet.reserve(
            self.gpu, self.minimum, pid, start, window_dir=self.window_dir
        )

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            with suppress(OSError):
                request.setblocking(False)
                request.sendall(
                    b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\n"
                    b"x-should-retry: false\r\nConnection: close\r\n\r\n"
                )
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def get_request(self):
        sock, address = super().get_request()
        sock.settimeout(30)
        return sock, address


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", required=True, type=fleet.label)
    parser.add_argument("--model", required=True, help="exact upstream model ID")
    parser.add_argument("--min-free-mib", required=True, type=fleet.mib)
    parser.add_argument(
        "--resident-pid", type=int, help="verified inference server GPU PID"
    )
    parser.add_argument(
        "--strata-window-dir",
        type=Path,
        help="opt-in absolute manual ledger path; require restored, pinned Strata listener and resident worker",
    )
    parser.add_argument("--upstream-port", type=int, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--max-clients", type=int, default=16)
    parser.add_argument("--upstream-seconds", type=int, default=900)
    parser.add_argument(
        "--rejected-status",
        type=int,
        choices=REJECTIONS,
        action="append",
        default=[],
        help="verified pre-dispatch rejection status for this backend (repeatable)",
    )
    args = parser.parse_args()
    try:
        gpu = fleet.local_route(args.node, "inference:" + args.model)
        with Gateway(
            args.port,
            args.upstream_port,
            gpu,
            args.model,
            args.min_free_mib,
            args.resident_pid,
            max_clients=args.max_clients,
            upstream_seconds=args.upstream_seconds,
            rejected_statuses=args.rejected_status,
            strata_window_dir=args.strata_window_dir,
        ) as server:
            print(f"Pi gateway: http://127.0.0.1:{server.server_port}/v1", flush=True)
            server.serve_forever()
    except (ValueError, OSError, fleet.Unavailable) as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

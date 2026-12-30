"""The HTTP binding (http-mcp.mdx, "HTTP"), with the Python standard library only.

The server listens on 127.0.0.1 only and checks that the Host names it and that no Origin is sent. Its size
limits are the offer's `http_limits` (16 MiB each way unless the operator sets others), declared in the capability's
`sizeLimits.http` as the binding starts and enforced here (capability.mdx, "Size limits"). It writes no request
bodies, exceptions or credentials to its log.

The client does not follow redirects or retry, and checks each response as `ocp_sdk.client.Client` does. It reads
a response up to the server's declared `maxResponseBytes`, learnt from the capability (the specification's floor,
1 MiB, until then), whatever Content-Length says. A request over the server's declared `maxRequestBytes` is not
sent: it raises `RequestTooLarge`, an `OcpFailure` with `LIMIT_EXCEEDED`. Before the limit is known, a request the
server answers with 413 raises `OcpFailure` with `LIMIT_EXCEEDED`, and one whose connection the server closes
instead raises `RequestTooLarge`.
"""

from __future__ import annotations

import errno
import http.client
import logging
import re
import socket
import sys
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import wire
from .client import CALL_TIMEOUT_S, RequestTooLarge, ResponseMismatch, answer_timeout_s, request_headers
from .extensions import extension_operations
from .offer import BindingLimits
from .schema import PROTOCOL_VERSION
from .server import (
    NOT_STRICT_JSON,
    Server,
    call_extension_operation,
    failure,
    request_too_large,
    response_too_large,
)

log = logging.getLogger("ocp_sdk.http")

HOST = "127.0.0.1"
FLOOR_REQUEST = 128 * 1024
FLOOR_RESPONSE = 1024 * 1024
"""The specification's floor: every server accepts requests this large and can send responses this large
(capability.mdx, "Size limits"). The client assumes them until it has read the capability."""
MAX_DRAIN = 16 * 1024 * 1024
"""A request over the limit is read and discarded up to this many bytes past the limit before the 413 answer, so the
client receives the answer instead of a connection closed while it sends. A larger body is not read: the connection
is closed after the answer, and the client may see it closed instead."""
POST_PATHS = {
    "/v1/input-schema": "get_input_schema",
    "/v1/validate": "validate",
    "/v1/solve": "solve",
    "/v1/solve-jobs": "start_solve_job",
    "/v1/evaluate": "evaluate",
}
STATUS = {
    "INVALID_REQUEST": 400,
    "UNAUTHENTICATED": 401,
    "FORBIDDEN": 403,
    "NOT_FOUND": 404,
    "VERSION_MISMATCH": 422,
    "UNSUPPORTED_EXTENSION": 422,
    "SOLVE_ID_CONFLICT": 422,
    "LIMIT_EXCEEDED": 500,
    "EXECUTION_ERROR": 500,
    "DEADLINE_EXCEEDED": 504,
}


def status_of(message: dict[str, Any], operation: str | None = None) -> int:
    """The HTTP status a message travels with (bindings/http.mdx): every Failure has a non-2xx status, every result
    200. A request too large is answered with 413 by the handler itself; an answer too large is a LIMIT_EXCEEDED
    with 500; an extension's own codes use 422."""
    if message["kind"] == "Failure":
        code = message["error"]["code"]
        if code == "LIMIT_EXCEEDED" and message["error"]["retryable"]:
            return 429  # limits on calls or jobs over time
        return STATUS.get(code, 422)
    if message["kind"] == "SolveJob" and operation == "start_solve_job":
        return 202
    return 200


def _job_id(segment: str) -> str:
    """A job ID from its path segment, percent-decoded; the segment as it is when that is not UTF-8."""
    try:
        return unquote(segment, errors="strict")
    except UnicodeDecodeError:
        return segment


class _BadBody(ValueError):
    """A request body whose length cannot be told."""


def _route(method: str, path: str, query: str = "") -> tuple[str, dict[str, Any] | None] | None:
    """The operation for a method and path, and the request a bodiless path stands for. `GET /v1/capability` may
    name a served Problem Definition version with the query parameters `problemDefinition` and `version`."""
    if method == "GET" and path == "/v1/capability":
        request: dict[str, Any] = {"protocolVersion": PROTOCOL_VERSION, "kind": "GetCapabilityRequest"}
        params = parse_qs(query)
        if "problemDefinition" in params or "version" in params:
            request["problemDefinition"] = {
                "id": params.get("problemDefinition", [""])[0],
                "version": params.get("version", [""])[0],
            }
        return "get_capability", request
    parts = path.split("/")
    if len(parts) == 4 and parts[:3] == ["", "v1", "solve-jobs"] and parts[3] and method == "GET":
        return "get_solve_job", {
            "protocolVersion": PROTOCOL_VERSION,
            "kind": "GetJobRequest",
            "jobId": _job_id(parts[3]),
        }
    cancel = len(parts) == 5 and parts[:3] == ["", "v1", "solve-jobs"] and parts[3] and parts[4] == "cancel"
    if cancel and method == "POST":
        job_id = _job_id(parts[3])
        return "cancel_solve_job", {"protocolVersion": PROTOCOL_VERSION, "kind": "CancelJobRequest", "jobId": job_id}
    if method == "POST" and path in POST_PATHS:
        return POST_PATHS[path], None
    return None


def _handler(server: Server, port: int, limits: BindingLimits) -> type[BaseHTTPRequestHandler]:
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    max_request, max_response = limits.max_request_bytes, limits.max_response_bytes

    class Handler(BaseHTTPRequestHandler):
        server_version = "ocp-sdk"
        sys_version = ""
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # method and path only, never bodies
            log.info("%s %s", self.command, self.path.split("?")[0])

        def _send(self, message: dict[str, Any], operation: str | None = None, status: int | None = None) -> None:
            body = wire.dumps(message).encode("utf-8")
            # An answer over the response limit is a limit of the server, not of the request's size:
            # LIMIT_EXCEEDED with HTTP 500 (bindings/http.mdx, "Size limits").
            if len(body) > max_response:
                message = response_too_large(server, "http", len(body), max_response, message.get("solveId"))
                body, status = wire.dumps(message).encode("utf-8"), 500
            status = status or status_of(message, operation)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _discard(self, size: int) -> None:
            """Read and drop a body over the limit, up to `MAX_DRAIN` bytes, a chunk at a time."""
            left = size if size <= max_request + MAX_DRAIN else 0
            while left > 0:
                chunk = self.rfile.read(min(left, 64 * 1024))
                if not chunk:
                    return
                left -= len(chunk)

        def _allowed(self) -> bool:
            if self.headers.get("Origin") is not None:
                self._send(failure("FORBIDDEN", "Requests from a browser origin are not accepted"))
                return False
            if self.headers.get("Host") not in hosts:
                self._send(failure("FORBIDDEN", "The Host header does not name this server"))
                return False
            return True

        def _chunked(self) -> tuple[int, bytes]:
            """The size and bytes of a body sent with `Transfer-Encoding: chunked` (RFC 9112, section 7.1). Past the
            limit its bytes are dropped, and past `MAX_DRAIN` more it is not read on."""
            size, kept = 0, []
            while True:
                line = self.rfile.readline(1024)
                digits = line.split(b";")[0].strip()
                if not line.endswith(b"\n") or not re.fullmatch(rb"[0-9A-Fa-f]{1,16}", digits):
                    raise _BadBody("a chunk of the body has no valid size")
                left = int(digits, 16)
                if left == 0:
                    while (line := self.rfile.readline(65537)) not in (b"\r\n", b"\n", b""):  # trailer fields
                        pass
                    return size, b"".join(kept)
                size += left
                if size > max_request:
                    kept.clear()
                if size > max_request + MAX_DRAIN:
                    return size, b""
                while left > 0:
                    data = self.rfile.read(min(left, 64 * 1024))
                    if not data:
                        raise _BadBody("the body ends inside a chunk")
                    left -= len(data)
                    if size <= max_request:
                        kept.append(data)
                if self.rfile.readline(3) not in (b"\r\n", b"\n"):
                    raise _BadBody("a chunk of the body is not as long as its size says")

        def _body(self) -> tuple[int, bytes]:
            """The size of the request's body, and its bytes unless it is over the limit. Raises `_BadBody`."""
            length, coding = self.headers.get("Content-Length"), self.headers.get("Transfer-Encoding")
            if coding is not None:
                if length is not None:
                    raise _BadBody("the request has both Content-Length and Transfer-Encoding")
                if coding.strip().lower() != "chunked":
                    raise _BadBody("the only Transfer-Encoding accepted is chunked")
                return self._chunked()
            if length is None:
                return 0, b""
            if not re.fullmatch("[0-9]{1,100}", length):
                raise _BadBody("Content-Length is not a length")
            size = int(length)
            if size > max_request:
                self._discard(size)
                return size, b""
            return size, self.rfile.read(size)

        def _serve(self) -> None:
            try:
                size, body = self._body()
            except _BadBody as exc:
                self.close_connection = True
                self._send(failure("INVALID_REQUEST", f"The body cannot be read: {exc}"))
                return
            if size > max_request:
                # 413 with LIMIT_EXCEEDED naming the declared limit (http-mcp.mdx, "Size limits"). The body is never
                # parsed, so the solve ID is unknown: null (basic/index.mdx, "Failures").
                self.close_connection = True
                self._send(request_too_large("http", size, max_request), status=413)
                return
            if not self._allowed():
                return
            path = urlsplit(self.path).path
            if path.startswith("/v1/ext/"):
                self._serve_extension(path, body)
                return
            route = _route(self.command, path, urlsplit(self.path).query)
            if route is None:
                self._send(failure("NOT_FOUND", "This server does not offer that path"))
                return
            operation, request = route
            if request is None:
                try:
                    request = wire.loads(body)
                except wire.NotJson:
                    self._send(failure("INVALID_REQUEST", f"The body is {NOT_STRICT_JSON}"))
                    return
            self._send(server.handle(operation, request), operation)

        def _serve_extension(self, path: str, body: bytes) -> None:
            """`POST /v1/ext/{name}/{operation}`: an operation of an extension the server lists
            (basic/extensions.mdx, "Extension operations"); any other path or method is `NOT_FOUND`."""
            parts = path.split("/")
            operation = extension_operations(server).get(tuple(parts[3:])) if len(parts) == 5 else None
            if operation is None or self.command != "POST":
                self._send(failure("NOT_FOUND", "This server does not offer that path"))
                return
            try:
                request = wire.loads(body)
            except wire.NotJson:
                self._send(failure("INVALID_REQUEST", f"The body is {NOT_STRICT_JSON}"))
                return
            self._send(call_extension_operation(operation, request))

        def __getattr__(self, name: str) -> Any:
            """`do_{METHOD}` for every method: one no path offers is answered as an unknown path is, not with the
            standard library's HTML page."""
            if name.startswith("do_"):
                return self._serve
            raise AttributeError(name)

    return Handler


class _HttpServer(ThreadingHTTPServer):
    """The standard library's server, holding its port alone on every platform.

    `HTTPServer` sets SO_REUSEADDR, which on Windows lets a second server bind a port that another server is
    listening on, so neither learns the port was taken. There the port is bound with SO_EXCLUSIVEADDRUSE instead,
    and a port in use fails as it does elsewhere.
    """

    allow_reuse_address = sys.platform != "win32"
    # Connections that may wait to be accepted. The standard library's 5 is too few for requests sent at once: beyond
    # it, macOS resets the connection and Linux makes the client wait a second or more and try again.
    request_queue_size = 128

    def server_bind(self) -> None:
        if sys.platform == "win32":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


# A port another socket holds: EADDRINUSE, which Windows reports as WSAEADDRINUSE.
_IN_USE = {errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", errno.EADDRINUSE)}


def make_http_server(server: Server, port: int = 0) -> ThreadingHTTPServer:
    """An HTTP server for `server` on 127.0.0.1; port 0 picks a free port. Call `serve_forever()` on it."""
    limits = server.serve_on("http")
    httpd = _HttpServer((HOST, port), BaseHTTPRequestHandler)
    httpd.daemon_threads = True
    httpd.RequestHandlerClass = _handler(server, httpd.server_address[1], limits)
    return httpd


def _open(server: Server, port: int, port_option: str) -> ThreadingHTTPServer:
    try:
        httpd = make_http_server(server, port)
    except OSError as exc:
        reason = "is in use" if exc.errno in _IN_USE else f"cannot be opened ({exc.strerror or exc})"
        raise SystemExit(f"✗ port {port} {reason}; pass another with {port_option}") from None
    log.warning("listening on http://%s:%d", HOST, httpd.server_address[1])
    return httpd


def serve_http(server: Server, port: int = 8000, port_option: str = "--http PORT") -> None:
    """Serve HTTP on 127.0.0.1:`port` until interrupted. Exits with status 1 and a one-line message when the port
    cannot be had, such as when another server holds it; the message tells the user to pass another port with
    `port_option`, the server command's own option (`--http PORT` in the SDK's examples and starter)."""
    httpd = _open(server, port, port_option)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


def start_http(server: Server, port: int = 8000, port_option: str = "--http PORT") -> ThreadingHTTPServer:
    """Serve HTTP on 127.0.0.1:`port` in a background (daemon) thread and return at once, as `serve_http` does
    otherwise: for a process that also serves MCP over Streamable HTTP (`ocp_sdk.mcp_binding.serve_mcp_http`) in the
    foreground, on another port. Both carry messages to the same `server`, so a job started over one is seen over
    the other."""
    httpd = _open(server, port, port_option)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


@contextmanager
def running(server: Server) -> Iterator[str]:
    """Serve HTTP on a free loopback port in a background thread; yields the base URL."""
    httpd = make_http_server(server, 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://{HOST}:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def _not_readable(response: http.client.HTTPResponse, problem: Exception) -> str:
    """What came instead of an OCP message: a proxy's own page, or the answer of a server of something else."""
    media = response.headers.get("Content-Type")
    said = f"HTTP {response.status} with {f'content type {media}' if media else 'no content type'}, not an OCP message"
    if response.headers.get_content_type() != "application/json" or not media:
        said += (
            "; something other than the OCP server probably answered, such as a proxy or another server on that port"
        )
    return f"{said} ({problem})"


class HttpTransport:
    """Carries calls to an OCP server over HTTP. No redirects, no retries. It reads responses up to the server's
    declared `maxResponseBytes` once it has seen the capability, and at most `max_read_bytes` whatever the server
    declares; until then, up to the specification's floor of 1 MiB.

    It connects within `connect_timeout_s`, then waits for the answer as long as the call needs: a direct solve its
    time limit plus `ocp_sdk.client.SOLVE_MARGIN_S`, any other call `ocp_sdk.client.CALL_TIMEOUT_S`
    (`ocp_sdk.client.answer_timeout_s`). `timeout_s`, when given, is the wait for every call instead. Every request
    carries `User-Agent: ocp-sdk-python/<version> ...` (`ocp_sdk.client.USER_AGENT`) and the caller's `headers`, such
    as `{"Authorization": "Bearer ..."}` for a server behind a login."""

    def __init__(
        self,
        base_url: str,
        timeout_s: float | None = None,
        max_read_bytes: int = 256 * 1024 * 1024,
        *,
        connect_timeout_s: float = 30.0,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        parts = urlsplit(base_url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(f"not an http(s) URL: {base_url}")
        self.parts, self.timeout_s, self.max_read_bytes = parts, timeout_s, max_read_bytes
        self.connect_timeout_s = connect_timeout_s
        self._headers = request_headers(headers)
        self.last_status: int | None = None
        self.max_request_bytes: int | None = None
        """The server's declared request limit, once a capability has been read; None before."""
        self.max_response_bytes = FLOOR_RESPONSE

    def learn(self, capability: dict[str, Any]) -> None:
        """Take the HTTP size limits a capability declares (capability.mdx, "Size limits")."""
        declared = capability.get("sizeLimits", {}).get("http")
        if declared:
            self.max_request_bytes = declared["maxRequestBytes"]
            self.max_response_bytes = min(declared["maxResponseBytes"], self.max_read_bytes)

    def _connection(self, wait_s: float) -> http.client.HTTPConnection:
        """A connection made within `connect_timeout_s` (TLS included), then waiting up to `wait_s` for each read."""
        kind = http.client.HTTPSConnection if self.parts.scheme == "https" else http.client.HTTPConnection
        connection = kind(self.parts.hostname, self.parts.port, timeout=self.connect_timeout_s)
        connection.connect()
        connection.sock.settimeout(wait_s)
        return connection

    def request(
        self, method: str, path: str, body: bytes | None = None, *, wait_s: float | None = None
    ) -> tuple[int, Any]:
        """One HTTP exchange: the status and the parsed body. `wait_s` is how long to wait for the answer
        (`timeout_s` if set, else `CALL_TIMEOUT_S`). Raises `ValueError` for a body that is too large or not strict
        JSON."""
        wait = self.timeout_s if self.timeout_s is not None else wait_s if wait_s is not None else CALL_TIMEOUT_S
        headers = dict(self._headers)
        if body is not None:
            headers["Content-Type"] = "application/json"
        connection = self._connection(wait)
        try:
            try:
                connection.request(method, self.parts.path.rstrip("/") + path, body=body, headers=headers)
                response = connection.getresponse()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # A server may close the connection instead of reading a request over its size limit
                # (RFC 9110, "413 Content Too Large"; http-mcp.mdx, "Size limits"). Only then is it named as one.
                limit = self.max_request_bytes or FLOOR_REQUEST
                if body is not None and len(body) > limit:
                    raise RequestTooLarge(len(body), limit) from None
                raise
            data = response.read(self.max_response_bytes + 1)
            if len(data) > self.max_response_bytes:
                raise ValueError(f"the response is larger than {self.max_response_bytes} bytes")
            try:
                return response.status, wire.loads(data)
            except wire.NotJson as exc:
                raise wire.NotJson(_not_readable(response, exc)) from exc
        finally:
            connection.close()

    def call(self, operation: str, message: dict[str, Any]) -> dict[str, Any]:
        if operation == "get_capability":
            method, path, body = "GET", "/v1/capability", None
            wanted = message.get("problemDefinition")
            if wanted:
                path += f"?problemDefinition={quote(wanted['id'], safe='')}&version={quote(wanted['version'], safe='')}"
        elif operation == "get_solve_job":
            method, path, body = "GET", f"/v1/solve-jobs/{quote(message['jobId'], safe='')}", None
        elif operation == "cancel_solve_job":
            method, path, body = "POST", f"/v1/solve-jobs/{quote(message['jobId'], safe='')}/cancel", None
        else:
            path = {v: k for k, v in POST_PATHS.items()}[operation]
            method, body = "POST", wire.dumps(message).encode("utf-8")
            # The server would refuse it unread: do not send what it declared it will not take.
            if self.max_request_bytes is not None and len(body) > self.max_request_bytes:
                raise RequestTooLarge(len(body), self.max_request_bytes)
        status, answer = self.request(method, path, body, wait_s=answer_timeout_s(operation, message))
        self.last_status = status
        if operation == "get_capability" and isinstance(answer, dict) and answer.get("kind") == "GetCapabilityResult":
            self.learn(answer)
        if isinstance(answer, dict) and answer.get("kind"):
            expected = status_of(answer, operation)
            size = status == 413 and answer["kind"] == "Failure" and answer["error"]["code"] == "LIMIT_EXCEEDED"
            if status != expected and not size:
                raise ResponseMismatch(f"HTTP {status} with a {answer['kind']}; the binding uses {expected}")
        return answer

"""The MCP binding (http-mcp.mdx, "MCP"), on the official MCP Python SDK. Install the `mcp` extra.

Server: one tool per operation the server offers, `ocp_get_capability`, `ocp_get_input_schema`, `ocp_validate`,
`ocp_solve` (not when jobs are required), `ocp_evaluate`, the job tools when jobs are offered, and the tools of any
extension the server was given (`ServerExtension.mcp_tools`, and `ocp_ext_{name}_{operation}` for each of its
operations). Each operation tool takes the Core request message as
its arguments and returns the Core answer as `structured_content`, with the same JSON as text; a `Failure` is
returned with `is_error=True`. Its size limits are the offer's `mcp_limits`, declared in the capability's
`sizeLimits.mcp` and enforced here on the Core messages as compact UTF-8 JSON (http-mcp.mdx, "MCP").

The server runs over MCP's two standard transports, the same tools on each: stdio (`serve_mcp`), or Streamable
HTTP (`serve_mcp_http`), where one endpoint (`/mcp` by default) takes MCP's JSON-RPC messages. On both, a tool reads
its arguments from the message's text (the line on stdio, the body over HTTP), not from the `mcp` library's parse,
which keeps only the last of a repeated member name and refuses some text itself: the message rules hold on every
binding (basic/index.mdx, "Message format"), so a repeated member name, an integer beyond 2^53-1, a number whose
double is infinite, a surrogate or noncharacter, bytes that are not UTF-8 or nesting beyond `ocp_sdk.wire.MAX_DEPTH`
levels gets `INVALID_REQUEST` as a tool error. Over HTTP it is
stateless (each POST stands alone, no MCP session) and answers with JSON, listens on 127.0.0.1, and keeps the `mcp`
library's DNS-rebinding protection on: the Host must be a loopback name with this port or one the operator allows,
and a request with an Origin is refused unless the operator allows that origin. Behind a reverse proxy at a path
prefix, the proxy strips the prefix (or `path` names the full path) and either rewrites Host or the operator allows
the public host. Authentication, TLS and quotas belong to how it is deployed.

Client: `McpTransport` starts a server process, or reaches a server over Streamable HTTP by URL, and carries calls
to it, checking that the text content is the same JSON as the structured content and that `is_error` is set exactly
for a `Failure`.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import socket
import sys
import threading
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from typing import IO, Any

import anyio
import httpx2
import mcp_types as types
from anyio.from_thread import start_blocking_portal
from anyio.lowlevel import RunVar
from mcp import Client, MCPError, StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from mcp.server.lowlevel import Server as McpServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.message import ServerMessageMetadata, SessionMessage
from pydantic_core import ValidationError, from_json

from . import wire
from .client import CALL_TIMEOUT_S, RequestTooLarge, ResponseMismatch, answer_timeout_s, request_headers
from .extensions import extension_operations
from .schema import PROTOCOL_VERSION, core_type_schema
from .server import (
    NOT_STRICT_JSON,
    OPERATIONS,
    Server,
    call_extension_operation,
    failure,
    request_too_large,
    response_too_large,
    solve_id_of,
)

log = logging.getLogger("ocp_sdk.mcp")

LOOPBACK = "127.0.0.1"

TOOLS = {
    "ocp_get_capability": (
        "get_capability",
        "What this OCP server offers: its problem definition with schemas, objectives, constraints, a suggested "
        "selection, solve parameters, time limits and limitations. Takes a GetCapabilityRequest.",
    ),
    "ocp_get_input_schema": (
        "get_input_schema",
        "The input this server needs for a selection of objectives and constraints. Takes a GetInputSchemaRequest.",
    ),
    "ocp_validate": (
        "validate",
        "Check a request without solving: every issue with its input, selection, solve parameters and budget. "
        "Takes a ValidateRequest.",
    ),
    "ocp_solve": (
        "solve",
        "Solve one problem and return the SolveResult: status, plan, metrics and constraint evaluations, and "
        "provenance. Takes a SolveRequest.",
    ),
    "ocp_start_solve_job": (
        "start_solve_job",
        "Start a solve as a job and return the SolveJob at once. Takes a SolveRequest; sending the same request "
        "again returns the same job.",
    ),
    "ocp_get_solve_job": ("get_solve_job", "Look up a solve job. Takes a GetJobRequest."),
    "ocp_cancel_solve_job": ("cancel_solve_job", "Ask a solve job to stop. Takes a CancelJobRequest."),
    "ocp_evaluate": (
        "evaluate",
        "Measure a given solution without solving: metrics, constraint violations with their locations, and the "
        "combined objective. Takes an EvaluateRequest.",
    ),
}


def _described(description: str, kind: str) -> str:
    """A tool's description with what its arguments must hold: an agent that reads only descriptions, not the input
    schema, otherwise sends `{}` or wraps the request (http-mcp.mdx, "MCP": each tool takes its Core request message
    as its arguments)."""
    return (
        f"{description} The arguments are the {kind} itself, not wrapped, with "
        f'"kind": "{kind}" and "protocolVersion": "{PROTOCOL_VERSION}".'
    )


MAX_ANSWER_DEPTH = 200
"""The mcp library cannot write an answer nested much deeper than this, counted with the messages around it."""


def _result(message: dict[str, Any], is_error: bool) -> types.CallToolResult:
    if wire.too_deep(message, MAX_ANSWER_DEPTH):
        text = f"The answer is nested more than {MAX_ANSWER_DEPTH} levels deep, which this server cannot send over MCP"
        message, is_error = failure("EXECUTION_ERROR", text, solve_id_of(message)), True
    return types.CallToolResult(
        content=[types.TextContent(text=json.dumps(message, ensure_ascii=False, allow_nan=False))],
        structured_content=message,
        is_error=is_error,
    )


def _size(message: Any) -> int:
    """A request's size as compact UTF-8 JSON (http-mcp.mdx, "MCP"), also when it holds a value JSON cannot carry,
    such as the infinity `1e400` is read as, which the server then refuses."""
    text = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
    return len(text.encode("utf-8", "surrogatepass"))


@dataclass(frozen=True)
class MessageText:
    """The text of one message as it came over stdio: the transport hands it to the tool that answers the message as
    its request context (`ServerMessageMetadata.request_context`), as Streamable HTTP hands the HTTP request."""

    data: bytes


ORIGINAL_BODY = "ocp_sdk.original_body"
"""The key in an ASGI scope of the body as it was sent, when `_ReadableBody` gave the transport another."""


async def _text(request: Any) -> bytes | None:
    """The text of the message being answered: the line on stdio, the body of the HTTP request (a Starlette
    `Request`, which keeps the body the transport read) on Streamable HTTP; None in process."""
    if isinstance(request, MessageText):
        return request.data
    original = getattr(request, "scope", {}).get(ORIGINAL_BODY)
    if original is not None:
        return original
    body = getattr(request, "body", None)
    return await body() if callable(body) else None


async def _arguments(ctx: Any, params: types.CallToolRequestParams) -> dict[str, Any]:
    """The tool call's arguments, read from the message's text by the message rules (`wire.tool_arguments`): raises
    `wire.NotJson` for a repeated member name."""
    text = await _text(getattr(ctx, "request", None))
    found = wire.tool_arguments(text) if text is not None else None
    return found if isinstance(found, dict) else dict(params.arguments or {})


# Direct solves can occupy workers for their full search budget. Keep AnyIO's default
# capacity available for capability, job operations and stdio reads and writes.
# Share the solve limit across all MCP endpoints on the same event loop.
_solve_workers = RunVar[anyio.CapacityLimiter]("ocp_mcp_solve_workers")


def _solve_limiter() -> anyio.CapacityLimiter:
    limiter = _solve_workers.get(None)
    if limiter is None:
        limiter = anyio.CapacityLimiter(anyio.to_thread.current_default_thread_limiter().total_tokens)
        _solve_workers.set(limiter)
    return limiter


def build_mcp_server(server: Server) -> McpServer:
    """A low-level MCP server whose tools call `server`."""
    limits = server.serve_on("mcp")
    offered = {name: entry for name, entry in TOOLS.items() if server.offers(entry[0])}
    tools = [
        types.Tool(
            name=name,
            description=_described(description, OPERATIONS[operation]),
            input_schema={"type": "object", **core_type_schema(OPERATIONS[operation])},
        )
        for name, (operation, description) in offered.items()
    ]
    # Tools an extension adds (ocp_sdk.extensions.ServerExtension.mcp_tools), offered only when the server was
    # given that extension; an operation tool's name cannot be taken.
    extra = {}
    for extension in server.extensions:
        for tool in extension.mcp_tools(server):
            if tool.name in TOOLS or tool.name in extra:
                raise ValueError(f"the extension {extension.id} offers the tool {tool.name}, which is taken")
            extra[tool.name] = tool
            tools.append(types.Tool(name=tool.name, description=tool.description, input_schema=tool.input_schema))

    # Each extension operation is the tool ocp_ext_{name}_{operation} (basic/extensions.mdx, "Extension operations").
    operations = {f"ocp_ext_{name}_{op}": operation for (name, op), operation in extension_operations(server).items()}
    for tool_name, operation in operations.items():
        if tool_name in TOOLS or tool_name in extra:
            raise ValueError(f"the tool {tool_name} is taken")
        tools.append(types.Tool(name=tool_name, description=operation.description, input_schema=operation.input_schema))

    async def list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tools)

    async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        # Each operation tool takes its Core request, ocp_get_capability a GetCapabilityRequest; a tool not
        # offered gets a Failure with NOT_FOUND, as a tool error (http-mcp.mdx, "MCP").
        if params.name not in operations and params.name not in extra and params.name not in offered:
            name = params.name if wire.acceptable_string(params.name) else "of that name"
            return _result(failure("NOT_FOUND", f"This server does not offer the tool {name}"), True)
        try:
            arguments = await _arguments(ctx, params)
        except wire.NotJson:
            return _result(failure("INVALID_REQUEST", f"The arguments are {NOT_STRICT_JSON}"), True)
        # The request's size is its message as compact UTF-8 JSON; over the declared limit it is not read
        # (http-mcp.mdx, "MCP"; capability.mdx, "Size limits"). The limits hold for every tool.
        size = _size(arguments)
        if size > limits.max_request_bytes:
            return _result(request_too_large("mcp", size, limits.max_request_bytes), True)
        is_error = None
        if params.name in operations:
            answer = await anyio.to_thread.run_sync(call_extension_operation, operations[params.name], arguments)
        elif params.name in extra:
            answer = await anyio.to_thread.run_sync(extra[params.name].call, arguments)
            is_error = False
        else:
            operation = offered[params.name][0]
            limiter = _solve_limiter() if operation == "solve" else None
            answer = await anyio.to_thread.run_sync(server.handle, operation, arguments, limiter=limiter)
        size = len(wire.dumps(answer).encode("utf-8"))
        if size > limits.max_response_bytes:
            answer = response_too_large(server, "mcp", size, limits.max_response_bytes, answer.get("solveId"))
            is_error = True
        return _result(answer, answer.get("kind") == "Failure" if is_error is None else is_error)

    info = server.offer.server_info
    return McpServer(
        info["name"],
        version=info["version"],
        instructions=" ".join(
            [f"An OCP {PROTOCOL_VERSION} server for {server.package.id} {server.package.version}."]
            + [h for e in server.extensions if (h := e.mcp_instructions(server))]
        ),
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


@contextmanager
def _wire() -> Iterator[tuple[IO[bytes], IO[bytes]]]:
    """Standard input and output for the messages alone: they are read and written through private duplicates while
    fd 0 reads the null device and fd 1 writes to standard error, so a solver's stray output or a child process never
    reaches the wire (as the `mcp` library's stdio transport does). In place when they are not fds 0 and 1."""
    try:
        claimed = sys.stdin.fileno() == 0 and sys.stdout.fileno() == 1
    except (AttributeError, OSError, ValueError):
        claimed = False
    if not claimed:
        yield sys.stdin.buffer, sys.stdout.buffer
        return
    sys.stdout.flush()
    wire_in, wire_out = os.dup(0), os.dup(1)
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    os.dup2(2, 1)
    try:
        # Kept open after: a reader thread may still be waiting on the input when the server stops.
        yield os.fdopen(wire_in, "rb", closefd=False), os.fdopen(wire_out, "wb", closefd=False)
    finally:
        sys.stdout.flush()  # what the solver printed goes where it was printed: to stderr
        os.dup2(wire_in, 0)
        os.dup2(wire_out, 1)


def _jsonrpc(line: bytes) -> types.JSONRPCMessage:
    """One JSON-RPC message, read as the `mcp` library reads it. A tool call it cannot read, such as one whose
    arguments hold a surrogate escape or bytes that are not UTF-8, or are nested deeply, still reaches its tool, which
    reads the arguments from the line itself and refuses them with INVALID_REQUEST rather than leaving the call
    unanswered (`wire.tool_call_envelope`)."""
    try:
        return types.jsonrpc_message_adapter.validate_json(line, by_name=False)
    except ValueError as first:
        try:
            return types.jsonrpc_message_adapter.validate_python(wire.tool_call_envelope(line), by_name=False)
        except ValueError:
            raise first from None


class _ReadableBody:
    """ASGI middleware that does over HTTP what `_jsonrpc` does on stdio: a tool call the `mcp` library cannot read
    reaches its tool with its arguments emptied, and the tool reads them from the body as sent (`ORIGINAL_BODY`).
    A body over `limit` is passed on as it comes: the library answers 413."""

    def __init__(self, app: Any, limit: int) -> None:
        self.app, self.limit = app, limit

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        received, size, more = [], 0, True
        while more and size <= self.limit:
            event = await receive()
            received.append(event)
            size += len(event.get("body", b""))
            more = event["type"] == "http.request" and event.get("more_body", False)
        if not more and received[-1]["type"] == "http.request":
            body = b"".join(event.get("body", b"") for event in received)
            received = [{"type": "http.request", "body": self._readable(scope, body), "more_body": False}]

        async def replay() -> Any:
            return received.pop(0) if received else await receive()

        await self.app(scope, replay, send)

    @staticmethod
    def _readable(scope: Any, body: bytes) -> bytes:
        try:
            from_json(body)  # as the library parses it
            return body
        except ValueError:
            pass
        try:
            readable = json.dumps(wire.tool_call_envelope(body)).encode()
        except wire.NotJson:
            return body
        scope[ORIGINAL_BODY] = body
        return readable


def _send_line(out: IO[bytes], data: bytes) -> None:
    out.write(data)
    out.flush()


@asynccontextmanager
async def _stdio() -> AsyncIterator[tuple[Any, Any]]:
    """MCP's stdio transport, one JSON-RPC message per line, handing each message's line to the tool that answers it
    (`MessageText`)."""
    with _wire() as (wire_in, wire_out):
        read_writer, read = anyio.create_memory_object_stream[SessionMessage | Exception](0)
        write, write_reader = anyio.create_memory_object_stream[SessionMessage](0)

        async def reader() -> None:
            async with read_writer:
                while line := await anyio.to_thread.run_sync(wire_in.readline, abandon_on_cancel=True):
                    try:
                        message = _jsonrpc(line)
                    except ValueError as exc:
                        await read_writer.send(exc)
                        continue
                    text = ServerMessageMetadata(request_context=MessageText(line))
                    await read_writer.send(SessionMessage(message, metadata=text))

        async def writer() -> None:
            async with write_reader:
                async for sent in write_reader:
                    data = sent.message.model_dump_json(by_alias=True, exclude_unset=True) + "\n"
                    await anyio.to_thread.run_sync(_send_line, wire_out, data.encode("utf-8"))

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(reader)
            tasks.start_soon(writer)
            yield read, write


def serve_mcp(server: Server) -> None:
    """Serve MCP over standard input and output until the client disconnects."""
    app = build_mcp_server(server)

    async def run() -> None:
        async with _stdio() as (read, write):
            await app.run(read, write, app.create_initialization_options())

    anyio.run(run)


def build_mcp_http_app(
    server: Server,
    port: int,
    *,
    path: str = "/mcp",
    allowed_hosts: Sequence[str] = (),
    allowed_origins: Sequence[str] = (),
) -> Any:
    """The ASGI (Starlette) app serving `server` over MCP's Streamable HTTP transport at `path`, stateless, with JSON
    answers. `port` is the port it is reached on locally: Host `127.0.0.1:port`, `localhost:port` and `[::1]:port` are
    accepted, and so is each of `allowed_hosts` (such as `ocp.example.org`, or `ocp.example.org:*` for any port). A
    request carrying an Origin is refused (403) unless the origin is in `allowed_origins`; one naming another Host
    gets 421. Both checks are the `mcp` library's own."""
    limits = server.serve_on("mcp")
    hosts = [f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}", *allowed_hosts]
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=list(allowed_origins)
    )
    # The HTTP body is the JSON-RPC message around the Core request, and may be written less compactly than the
    # compact JSON the declared limit counts: a client that escapes every character (`\u0061`) sends six bytes for one,
    # and a server accepts every request within its limit (capability.mdx, "Size limits"). Allow it six times the
    # limit and a little more, so that such a request is served, and one just over the limit is still read far enough
    # to get LIMIT_EXCEEDED as a tool error (http-mcp.mdx, "MCP"); bodies beyond that get the transport's own 413.
    body_limit = 6 * limits.max_request_bytes + 64 * 1024
    app = build_mcp_server(server).streamable_http_app(
        streamable_http_path=path,
        stateless_http=True,
        json_response=True,
        transport_security=security,
        max_request_body_size=body_limit,
    )
    app.add_middleware(_ReadableBody, limit=body_limit)
    return app


def _listen(host: str, port: int, port_option: str) -> socket.socket:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        return socket.create_server((host, port), family=family)
    except OSError as exc:
        reason = "is in use" if exc.errno == errno.EADDRINUSE else f"cannot be opened ({exc.strerror or exc})"
        raise SystemExit(f"✗ port {port} {reason}; pass another with {port_option}") from None


def _uvicorn(app: Any) -> Any:
    import uvicorn  # a dependency of the mcp library

    return uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, lifespan="on"))


def serve_mcp_http(
    server: Server,
    port: int = 8000,
    *,
    path: str = "/mcp",
    allowed_hosts: Sequence[str] = (),
    allowed_origins: Sequence[str] = (),
    host: str = LOOPBACK,
    port_option: str = "--mcp-http PORT",
) -> None:
    """Serve MCP over Streamable HTTP on `host`:`port` (127.0.0.1 by default) at `path` until interrupted; see
    `build_mcp_http_app` for the Host and Origin checks. Exits with status 1 and a one-line message when the port
    cannot be had; the message names `port_option`, the server command's own option."""
    sock = _listen(host, port, port_option)
    bound = sock.getsockname()[1]
    app = build_mcp_http_app(server, bound, path=path, allowed_hosts=allowed_hosts, allowed_origins=allowed_origins)
    shown = f"[{host}]" if ":" in host else host
    log.warning("MCP over Streamable HTTP on http://%s:%d%s", shown, bound, path)
    try:
        _uvicorn(app).run(sockets=[sock])
    finally:
        sock.close()


@contextmanager
def running_mcp_http(server: Server, **options: Any) -> Iterator[str]:
    """Serve MCP over Streamable HTTP on a free loopback port in a background thread; yields the endpoint's URL.
    `options` are `build_mcp_http_app`'s."""
    sock = _listen(LOOPBACK, 0, "a free port")
    port = sock.getsockname()[1]
    uv = _uvicorn(build_mcp_http_app(server, port, **options))
    thread = threading.Thread(target=uv.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        while not uv.started:
            if not thread.is_alive():
                raise RuntimeError("the MCP HTTP server did not start")
            threading.Event().wait(0.01)
        yield f"http://{LOOPBACK}:{port}{options.get('path', '/mcp')}"
    finally:
        uv.should_exit = True
        thread.join(10)
        sock.close()


def _http_client(headers: dict[str, str]) -> httpx2.AsyncClient:
    """The HTTP client for MCP over Streamable HTTP: the mcp library's 30 s to connect, write and wait for a pooled
    connection, no read timeout (each call sets its own wait), and `headers`
    on every request (`ocp_sdk.client.request_headers`)."""
    return httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(30.0, read=None))


MCP_FAULTS: tuple[type[BaseException], ...] = (MCPError, httpx2.HTTPError, BaseExceptionGroup)
"""What the mcp library raises when there is no MCP server to talk to, or it stops answering as one."""


class McpTransport:
    """Carries calls to an OCP server over MCP: one run as a stdio process, or one reached over Streamable HTTP by
    its endpoint's URL. Use it as a context manager:

    with McpTransport([sys.executable, "server.py", "--mcp"]) as transport:
        Client(transport).get_capability()
    with McpTransport(url="https://ocp.example.org/routing-vehicles/mcp") as transport:
        Client(transport).get_capability()

    With a URL, `headers` are sent on every request, such as `{"Authorization": "Bearer ..."}` for a server behind a
    login; a process takes its credentials through `env`.
    """

    def __init__(
        self,
        command: Sequence[str] | None = None,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        *,
        url: str | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        if (command is None) == (url is None):
            raise ValueError("give a command or a url, not both")
        if headers and url is None:
            raise ValueError("headers go with a url: a command's process has none; use env")
        self.url = url
        self._headers = request_headers(headers)
        self._waiting: set[anyio.CancelScope] = set()
        self._unreadable = ""
        self.params: StdioServerParameters | None = None
        if url is None:
            assert command is not None
            self.params = StdioServerParameters(command=command[0], args=list(command[1:]), env=env, cwd=cwd)

    def __enter__(self) -> McpTransport:
        self._portal_cm = start_blocking_portal()
        self._portal = self._portal_cm.__enter__()
        self._http: httpx2.AsyncClient | None = None
        try:
            target: Any = self.params
            if self.url is not None:
                # Streamable HTTP with this SDK's User-Agent. The wait for an answer is set per call (`call_tool`),
                # so the HTTP client has no read timeout of its own: the mcp library's default, 300 s, would cut
                # off a solve whose time limit is near the largest a server accepts.
                self._http = self._portal.call(_http_client, self._headers)
                target = streamable_http_client(self.url, http_client=self._http)
            self._client_cm = self._portal.wrap_async_context_manager(Client(target, message_handler=self._received))
            self.client = self._client_cm.__enter__()
        except BaseException:
            self._close_http()
            self._portal_cm.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        try:
            self._client_cm.__exit__(*exc)
        finally:
            try:
                self._close_http()
            finally:
                self._portal_cm.__exit__(*exc)

    def _close_http(self) -> None:
        if self._http is not None:
            self._portal.call(self._http.aclose)
            self._http = None

    def tool_names(self) -> list[str]:
        return [tool.name for tool in self._portal.call(self.client.list_tools).tools]

    def call_tool(
        self, name: str, arguments: dict[str, Any], read_timeout_s: float | None = None
    ) -> types.CallToolResult:
        """Call one tool, waiting up to `read_timeout_s` for its answer (`ocp_sdk.client.CALL_TIMEOUT_S` if None).
        Raises `ResponseMismatch` when the server sends a message the mcp library cannot read: it may be this call's
        answer, which would never come."""
        wait = CALL_TIMEOUT_S if read_timeout_s is None else read_timeout_s
        return self._portal.call(self._call_tool, name, arguments, wait)

    async def _call_tool(self, name: str, arguments: dict[str, Any], wait: float) -> types.CallToolResult:
        with anyio.CancelScope() as waiting:
            self._waiting.add(waiting)
            try:
                return await self.client.call_tool(name, arguments, read_timeout_seconds=wait)
            finally:
                self._waiting.discard(waiting)
        raise ResponseMismatch(f"the server sent a message that is not one MCP can carry: {self._unreadable}")

    async def _received(self, item: Any) -> None:
        """End the calls that wait when a JSON object cannot be read as a message. A stray line of text is not one."""
        if not isinstance(item, ValidationError):
            return
        problem = item.errors(include_url=False)[0]
        if str(problem["input"]).lstrip().startswith("{"):
            self._unreadable = problem["msg"]
            for waiting in list(self._waiting):
                waiting.cancel()

    max_request_bytes: int | None = None
    """The server's declared MCP request limit, once a capability has been read."""

    def call(self, operation: str, message: dict[str, Any]) -> dict[str, Any]:
        name = next(tool for tool, (op, _) in TOOLS.items() if op == operation)
        size = len(wire.dumps(message).encode("utf-8"))
        if self.max_request_bytes is not None and size > self.max_request_bytes:
            raise RequestTooLarge(size, self.max_request_bytes)  # the server would refuse it unread
        answer = self.unwrap(self.call_tool(name, message, answer_timeout_s(operation, message)))
        if answer.get("kind") == "GetCapabilityResult" and answer.get("sizeLimits", {}).get("mcp"):
            self.max_request_bytes = answer["sizeLimits"]["mcp"]["maxRequestBytes"]
        return answer

    @staticmethod
    def unwrap(result: types.CallToolResult) -> dict[str, Any]:
        """The Core message a tool returned, after checking the binding's rules for it."""
        message = result.structured_content
        if not isinstance(message, dict):
            raise ResponseMismatch("the tool's structured content is not a JSON object")
        texts = [c.text for c in result.content if isinstance(c, types.TextContent)]
        try:
            same = len(texts) == 1 and wire.equal(wire.loads(texts[0]), message)
        except wire.NotJson:
            same = False
        if not same:
            raise ResponseMismatch("the tool's text content is not the same JSON as its structured content")
        if result.is_error != (message.get("kind") == "Failure"):
            raise ResponseMismatch("is_error must be set exactly when the tool returns a Failure")
        return message

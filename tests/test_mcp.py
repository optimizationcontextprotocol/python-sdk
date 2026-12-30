"""The MCP binding over stdio and Streamable HTTP: its tools, the tools an extension adds, the same answers as in
process, and the HTTP transport's Host and Origin checks."""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import time

import httpx2
import pytest
from conftest import EXAMPLE, FEASIBLE, example, message

from ocp_sdk import PROTOCOL_VERSION, Client, ResponseMismatch
from ocp_sdk.extensions import ExtensionOperation, ExtensionTool, ServerExtension, with_extension
from ocp_sdk.mcp_binding import McpTransport, running_mcp_http
from ocp_sdk.offer import BindingLimits


@pytest.fixture(scope="module", params=["stdio", "streamable-http"])
def transport(request):
    if request.param == "stdio":
        with McpTransport([sys.executable, str(EXAMPLE / "server.py"), "--mcp"]) as running:
            yield running
    else:
        # A server of its own, served over this binding only, as the stdio process is.
        with running_mcp_http(example.make_server()) as url, McpTransport(url=url) as running:
            yield running


LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
ACCEPT = {"Accept": "application/json, text/event-stream"}


def test_http_checks_host_and_origin(server):
    with running_mcp_http(server) as url:
        assert httpx2.post(url, json=LIST_TOOLS, headers=ACCEPT).status_code == 200
        assert httpx2.post(url, json=LIST_TOOLS, headers=ACCEPT | {"Host": "ocp.example.org"}).status_code == 421
        origin = ACCEPT | {"Origin": "http://127.0.0.1:1"}
        assert httpx2.post(url, json=LIST_TOOLS, headers=origin).status_code == 403


def test_http_behind_a_proxy(server):
    """A proxy that keeps the public Host and strips its path prefix: the operator allows that host and origin."""
    options = {"allowed_hosts": ["ocp.example.org"], "allowed_origins": ["https://ocp.example.org"]}
    with running_mcp_http(server, **options) as url:
        headers = ACCEPT | {"Host": "ocp.example.org", "Origin": "https://ocp.example.org"}
        answer = httpx2.post(url, json=LIST_TOOLS, headers=headers)
        assert answer.status_code == 200 and "ocp_solve" in answer.text
    with running_mcp_http(server, path="/routing-vehicles/mcp") as url, McpTransport(url=url) as prefixed:
        assert url.endswith("/routing-vehicles/mcp") and "ocp_solve" in prefixed.tool_names()


def test_the_example_serves_http_and_mcp_over_http_at_once(tmp_path):
    import socket

    ports = []
    for _ in range(2):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            ports.append(probe.getsockname()[1])
    command = [sys.executable, str(EXAMPLE / "server.py"), "--http", str(ports[0]), "--mcp-http", str(ports[1])]
    process = subprocess.Popen(command, stderr=subprocess.PIPE, text=True)
    try:
        assert "MCP over Streamable HTTP" in process.stderr.readline() + process.stderr.readline()
        with McpTransport(url=f"http://127.0.0.1:{ports[1]}/mcp") as over_mcp:
            capability = over_mcp.call(
                "get_capability", {"protocolVersion": PROTOCOL_VERSION, "kind": "GetCapabilityRequest"}
            )
        assert set(capability["sizeLimits"]) == {"http", "mcp"}
        over_http = httpx2.get(f"http://127.0.0.1:{ports[0]}/v1/capability").json()
        assert over_http["sizeLimits"] == capability["sizeLimits"]
    finally:
        process.terminate()
        process.wait(10)


def test_the_tools_follow_job_support(transport):
    assert set(transport.tool_names()) == {
        "ocp_get_capability",
        "ocp_get_input_schema",
        "ocp_validate",
        "ocp_solve",
        "ocp_evaluate",
        "ocp_start_solve_job",
        "ocp_get_solve_job",
        "ocp_cancel_solve_job",
    }


def test_a_failure_is_a_tool_error(transport):
    result = transport.call_tool("ocp_solve", {"protocolVersion": PROTOCOL_VERSION, "kind": "Wrong"})
    message_ = McpTransport.unwrap(result)
    assert result.is_error and message_["error"]["code"] == "INVALID_REQUEST"


def test_the_same_answer_as_in_process(transport, server):
    request = message("EvaluateRequest", FEASIBLE)
    assert transport.call("evaluate", request) == server.handle("evaluate", request)


def test_size_limits_are_declared_and_enforced(transport):
    capability = transport.call("get_capability", {"protocolVersion": PROTOCOL_VERSION, "kind": "GetCapabilityRequest"})
    limit = capability["sizeLimits"]["mcp"]["maxRequestBytes"]
    assert capability["sizeLimits"] == {"mcp": {"maxRequestBytes": limit, "maxResponseBytes": 16 * 2**20}}
    request = {
        "protocolVersion": PROTOCOL_VERSION,
        "kind": "GetInputSchemaRequest",
        "problemDefinition": capability["problemDefinition"] | {},
        **capability["suggestedSelection"],
    }
    request["problemDefinition"] = {"id": request["problemDefinition"]["id"], "version": "0.1.1"}
    base = len(json.dumps(request | {"padding": ""}, separators=(",", ":")).encode())
    under = transport.unwrap(transport.call_tool("ocp_get_input_schema", request | {"padding": "x" * (limit - base)}))
    assert under["kind"] == "Failure" and under["error"]["code"] == "INVALID_REQUEST"  # read: an unknown field
    over = transport.unwrap(
        transport.call_tool("ocp_get_input_schema", request | {"padding": "x" * (limit - base + 1)})
    )
    assert over["error"]["code"] == "LIMIT_EXCEEDED" and over["solveId"] is None


def test_an_extension_adds_its_tools_and_instructions(tmp_path):
    script = tmp_path / "extended.py"
    script.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(EXAMPLE)!r})\n"
        "import server as example\n"
        "from ocp_sdk.extensions import ExtensionTool, ServerExtension\n"
        "from ocp_sdk.mcp_binding import serve_mcp\n"
        "class Echo(ServerExtension):\n"
        "    id, version = 'com.example/echo', '0.1.0'\n"
        "    def mcp_tools(self, server):\n"
        "        return [ExtensionTool('example_echo', 'Echoes its arguments.', {'type': 'object'},\n"
        "                              lambda arguments: {'echo': arguments})]\n"
        "    def mcp_instructions(self, server):\n"
        "        return 'Call example_echo to test.'\n"
        "serve_mcp(example.make_server((Echo(),)))\n"
    )
    with McpTransport([sys.executable, str(script)]) as extended:
        assert "example_echo" in extended.tool_names()
        result = extended.call_tool("example_echo", {"a": 1})
        assert not result.is_error and result.structured_content == {"echo": {"a": 1}}
        capability = extended.call(
            "get_capability", {"protocolVersion": PROTOCOL_VERSION, "kind": "GetCapabilityRequest"}
        )
        assert list(capability["extensions"]) == ["com.example/echo"]


def test_the_descriptions_say_what_the_arguments_hold(transport):
    tools = {t.name: t for t in transport._portal.call(transport.client.list_tools).tools}
    for name, kind in (("ocp_get_capability", "GetCapabilityRequest"), ("ocp_start_solve_job", "SolveRequest")):
        assert f'"kind": "{kind}" and "protocolVersion": "{PROTOCOL_VERSION}"' in tools[name].description


def test_an_empty_or_wrapped_call_is_told_what_is_missing(transport):
    empty = McpTransport.unwrap(transport.call_tool("ocp_get_capability", {}))
    assert empty["error"]["message"] == (
        "This operation takes a GetCapabilityRequest; the message has no kind and no protocolVersion: add "
        f'"kind": "GetCapabilityRequest" and "protocolVersion": "{PROTOCOL_VERSION}"'
    )
    # Where the message breaks Core's schema: INVALID_DATA at a pointer into it (conformance.mdx).
    assert [(i["code"], i["path"]) for i in empty["error"]["issues"]] == [
        ("INVALID_DATA", "/kind"),
        ("INVALID_DATA", "/protocolVersion"),
    ]
    request = {"kind": "GetCapabilityRequest", "protocolVersion": PROTOCOL_VERSION}
    wrapped = McpTransport.unwrap(transport.call_tool("ocp_get_capability", {"request": request}))
    assert wrapped["error"]["message"].endswith('Send the GetCapabilityRequest itself, not wrapped in "request"')
    no_version = McpTransport.unwrap(transport.call_tool("ocp_get_capability", {"kind": "GetCapabilityRequest"}))
    assert f'add "protocolVersion": "{PROTOCOL_VERSION}"' in no_version["error"]["message"]


def test_each_call_waits_as_long_as_it_needs(monkeypatch):
    """A solve waits for its time limit plus the margin, any other call for the fixed wait; over Streamable HTTP the
    HTTP client has no read timeout of its own (the mcp library's 300 s would cut off a long solve) and sends the
    SDK's User-Agent."""
    from ocp_sdk import mcp_binding
    from ocp_sdk.client import CALL_TIMEOUT_S, SOLVE_MARGIN_S, USER_AGENT, request_headers

    waits = []
    with running_mcp_http(example.make_server()) as url, McpTransport(url=url) as running:
        assert running._http.headers["User-Agent"] == USER_AGENT and running._http.timeout.read is None
        original = running.call_tool
        monkeypatch.setattr(running, "call_tool", lambda n, a, w=None: waits.append(w) or original(n, a, w))
        running.call("get_capability", {"kind": "GetCapabilityRequest", "protocolVersion": PROTOCOL_VERSION})
        request = message("SolveRequest", FEASIBLE)
        running.call("solve", request)
    assert waits == [CALL_TIMEOUT_S, request["budget"]["timeLimitMs"] / 1000 + SOLVE_MARGIN_S]
    assert mcp_binding._http_client(request_headers(None)).headers["User-Agent"].startswith("ocp-sdk-python/")


def _get_capability(extra: str = "", encoding: str = "utf-8") -> bytes:
    return f'{{"protocolVersion":"{PROTOCOL_VERSION}","kind":"GetCapabilityRequest"{extra}}}'.encode(encoding)


def _probe(value: str) -> str:
    return f',"extensions":{{"org.example/probe":{{"version":"1.0.0","required":false,"value":{value}}}}}'


TEXTS = {
    # basic/index.mdx, "Message format": the rules hold on every binding, on the message's text.
    "a repeated member name": _get_capability(',"kind":"GetCapabilityRequest"'),
    "a repeated member name deep inside": _get_capability(_probe('{"a":1,"a":2}')),
    "an integer beyond 2^53-1": _get_capability(_probe("9007199254740993")),
    "a number whose double is infinite": _get_capability(_probe("1e400")),
    "bytes that are not UTF-8": _get_capability(_probe('"\xff"'), "latin-1"),
    "a surrogate escape": _get_capability(_probe('"\\ud800"')),
    "a noncharacter": _get_capability(_probe('"\\uffff"')),
    "a protocol version that cannot be repeated": b'{"protocolVersion":"\\ud800","kind":"GetCapabilityRequest"}',
    "nesting deeper than 512 levels": _get_capability(_probe("[" * 600 + "]" * 600)),
    "nesting deeper than a parser's stack": _get_capability(_probe("[" * 50_000 + "]" * 50_000)),
}
ACCEPTED = _get_capability(_probe("9007199254740993.0"))
DEEPEST = _get_capability(_probe("[" * 510 + "]" * 510))
"""The probe's value is inside 3 objects, so its innermost array is inside 512 arrays and objects: more than the mcp
library's own parser takes, and the most the message rules take."""


def _call(arguments: bytes, number: int) -> bytes:
    head = b'{"jsonrpc":"2.0","id":%d,"method":"tools/call","params":{"name":"ocp_get_capability","arguments":'
    return head % number + arguments + b"}}"


def _answer(line: bytes) -> dict:
    result = json.loads(line)["result"]
    return result["structuredContent"] | {"isError": result["isError"]}


def test_stdio_reads_each_message_from_its_text():
    """A repeated member name never reaches the tool through the mcp library's parse, so the tool reads the line."""
    process = subprocess.Popen(
        [sys.executable, str(EXAMPLE / "server.py"), "--mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    try:
        _initialize(process)
        for number, text in enumerate([ACCEPTED, DEEPEST, *TEXTS.values()], 1):
            process.stdin.write(_call(text, number) + b"\n")
            process.stdin.flush()
            answer = _answer(process.stdout.readline())
            if text in (ACCEPTED, DEEPEST):
                assert answer["kind"] == "GetCapabilityResult" and not answer["isError"]
            else:
                assert (answer["kind"], answer["error"]["code"], answer["isError"]) == (
                    "Failure",
                    "INVALID_REQUEST",
                    True,
                )
    finally:
        process.stdin.close()
        process.wait(10)


@pytest.mark.parametrize("name", list(TEXTS))
def test_streamable_http_reads_each_message_from_its_body(server, name):
    headers = ACCEPT | {"Content-Type": "application/json", "MCP-Protocol-Version": "2025-03-26"}
    with running_mcp_http(server) as url:
        for text in (ACCEPTED, DEEPEST):
            assert _answer(httpx2.post(url, content=_call(text, 1), headers=headers).content)["isError"] is False
        answer = httpx2.post(url, content=_call(TEXTS[name], 2), headers=headers)
    found = _answer(answer.content)
    assert (found["kind"], found["error"]["code"], found["isError"]) == ("Failure", "INVALID_REQUEST", True)


class Deep(ServerExtension):
    """Adds an entry nested 300 levels deep to every result."""

    id, version = "com.example/deep", "1.0.0"

    def finish_result(self, server, request, result):
        value: list = []
        for _ in range(300):
            value = [value]
        return with_extension(result, self.id, self.version, value)


def test_an_answer_nested_too_deep_for_the_library_is_a_failure():
    """The mcp library cannot write it: the call gets a Failure rather than no answer, and the server goes on."""
    with running_mcp_http(example.make_server((Deep(),))) as url, McpTransport(url=url) as transport:
        answer = transport.call("validate", message("ValidateRequest", FEASIBLE))
        assert answer["kind"] == "Failure" and answer["error"]["code"] == "EXECUTION_ERROR"
        assert "200 levels" in answer["error"]["message"] and answer["solveId"] == "page-example-ValidateRequest"
        assert (
            transport.call("get_capability", {"protocolVersion": PROTOCOL_VERSION, "kind": "GetCapabilityRequest"})[
                "kind"
            ]
            == "GetCapabilityResult"
        )


class Large(ServerExtension):
    """An operation and a tool whose answers are over the response limit."""

    id, version = "com.example/large", "1.0.0"

    def operations(self, server):
        return [ExtensionOperation("get", "Large.", {"type": "object"}, lambda request: self.answer())]

    def mcp_tools(self, server):
        return [ExtensionTool("large", "Large.", {"type": "object"}, lambda request: self.answer())]

    def answer(self):
        return {"protocolVersion": PROTOCOL_VERSION, "kind": "Large", "text": "x" * 2**20}


def test_the_size_limits_hold_for_every_tool():
    """1 MiB of text is over the response limit once it is in an answer; so is an argument over the request limit."""
    server = example.make_server((Large(),))
    server.offer = dataclasses.replace(server.offer, mcp_limits=BindingLimits(128 * 1024, 2**20))
    with running_mcp_http(server) as url, McpTransport(url=url) as transport:
        for tool in ("ocp_ext_large_get", "large"):
            for arguments, said in (({}, "maxResponseBytes"), ({"x": "y" * 2**17}, "maxRequestBytes")):
                result = transport.call_tool(tool, arguments)
                answer = transport.unwrap(result)
                assert answer["error"]["code"] == "LIMIT_EXCEEDED" and result.is_error
                assert said in answer["error"]["issues"][0]["message"]


def test_a_request_within_the_limit_is_accepted_however_it_is_escaped():
    """The limit counts the message as compact JSON; a client may escape every character of it."""
    server = example.make_server()
    server.offer = dataclasses.replace(server.offer, mcp_limits=BindingLimits(128 * 1024, 2**20))
    text = "a" * (120 * 1024)
    headers = ACCEPT | {"Content-Type": "application/json", "MCP-Protocol-Version": "2025-03-26"}
    with running_mcp_http(server) as url:
        arguments = _get_capability(_probe('"' + "\\u0061" * len(text) + '"'))
        answer = httpx2.post(url, content=_call(arguments, 1), headers=headers)
        assert answer.status_code == 200 and _answer(answer.content)["kind"] == "GetCapabilityResult"
        arguments = _get_capability(_probe('"' + "\\u0061" * (len(text) + 16 * 1024) + '"'))
        answer = _answer(httpx2.post(url, content=_call(arguments, 1), headers=headers).content)
        assert answer["error"]["code"] == "LIMIT_EXCEEDED"


NOISY = """
import subprocess, sys
sys.path.insert(0, sys.argv[1])
import server as example
from ocp_sdk.mcp_binding import serve_mcp

def noisy(task):
    print("stray output from the solver")
    subprocess.run([sys.executable, "-c", "print('stray output from a child')"], check=True)
    return example.solve(task)

server = example.make_server()
server.solver = noisy
serve_mcp(server)
"""


def _initialize(process: subprocess.Popen) -> None:
    initialize = {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}
    call = {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": initialize}
    process.stdin.write(json.dumps(call).encode() + b"\n")
    process.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
    process.stdin.flush()
    assert b"serverInfo" in process.stdout.readline()


def test_stray_output_never_reaches_the_stdio_wire():
    """The transport reads and writes the messages through its own copies of stdin and stdout; a solver's print and a
    child process write to stderr instead."""
    command = [sys.executable, "-c", NOISY, str(EXAMPLE)]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        _initialize(process)
        arguments = json.dumps(message("SolveRequest", FEASIBLE))
        call = '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"ocp_solve","arguments":%s}}'
        process.stdin.write((call % arguments).encode() + b"\n")
        process.stdin.flush()
        assert _answer(process.stdout.readline())["kind"] == "SolveResult"
    finally:
        process.stdin.close()
        rest, errors = process.stdout.read(), process.stderr.read()
        process.wait(10)
    assert rest == b""
    assert b"stray output from the solver" in errors and b"stray output from a child" in errors


UNREADABLE = """
import json, sys

for line in sys.stdin:
    sent = json.loads(line)
    if sent.get("method") == "initialize":
        info = {"name": "test", "version": "1"}
        version = sent["params"]["protocolVersion"]
        result = json.dumps({"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": info})
    elif sent.get("method") == "tools/call":
        print("a stray line, which is not the answer", flush=True)
        value = open(sys.argv[1], encoding="utf-8").read()
        message = '{"kind":"Failure","value":' + value + "}"
        content = json.dumps([{"type": "text", "text": message}])
        result = '{"isError":true,"structuredContent":' + message + ',"content":' + content + "}"
    elif "id" in sent:  # a method this server does not have
        error = {"code": -32601, "message": "Method not found"}
        print(json.dumps({"jsonrpc": "2.0", "id": sent["id"], "error": error}), flush=True)
        continue
    else:
        continue
    print('{"jsonrpc":"2.0","id":' + json.dumps(sent["id"]) + ',"result":' + result + "}", flush=True)
"""


@pytest.mark.parametrize(
    "value",
    ['"\\ud800"', "[" * 600 + "]" * 600, "[" * 50_000 + "]" * 50_000, "9007199254740993", "1e400"],
    ids=lambda v: v[:16],
)
def test_an_answer_no_message_can_carry_ends_the_call_at_once(tmp_path, value):
    """The mcp library drops a line it cannot read: the call must not wait for its answer until the time limit."""
    script = tmp_path / "server.py"
    script.write_text(UNREADABLE)
    answer = tmp_path / "value.txt"  # a file: Windows limits a command line to 32,767 characters
    answer.write_text(value, encoding="utf-8")
    with McpTransport([sys.executable, str(script), str(answer)]) as transport:
        started = time.monotonic()
        with pytest.raises(ResponseMismatch):
            Client(transport).get_capability()
        assert time.monotonic() - started < 10

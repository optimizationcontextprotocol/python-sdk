"""Extension operations (`ServerExtension.operations`): offered over HTTP as `POST /v1/ext/{name}/{operation}` and
over MCP as the tool `ocp_ext_{name}_{operation}`, only for an extension the server was given."""

from __future__ import annotations

import json
import sys

import pytest
from conftest import EXAMPLE, example

from ocp_sdk.extensions import ExtensionOperation, ServerExtension, extension_operations
from ocp_sdk.http_binding import HttpTransport, running
from ocp_sdk.mcp_binding import McpTransport
from ocp_sdk.schema import PROTOCOL_VERSION
from ocp_sdk.server import failure


def answer(request: dict) -> dict:
    if request.get("kind") != "EchoRequest":
        return failure("INVALID_REQUEST", "Not an EchoRequest")
    return {"protocolVersion": request["protocolVersion"], "kind": "EchoResult", "said": request.get("say")}


class Echo(ServerExtension):
    id, version = "com.example/echo", "0.1.0"

    def operations(self, server):
        return [ExtensionOperation("say", "Echoes what it is told.", {"type": "object"}, answer)]


ECHO = {"protocolVersion": PROTOCOL_VERSION, "kind": "EchoRequest", "say": "hello"}


def test_the_operations_are_found_by_the_extension_name():
    assert set(extension_operations(example.make_server((Echo(),)))) == {("echo", "say")}
    assert extension_operations(example.make_server()) == {}


def test_a_bad_or_repeated_operation_name_is_refused():
    class Bad(Echo):
        def operations(self, server):
            return [ExtensionOperation("Say/It", "", {}, answer)]

    class Twice(Echo):
        def operations(self, server):
            return [ExtensionOperation("say", "", {}, answer)] * 2

    for extension in (Bad(), Twice()):
        with pytest.raises(ValueError):
            extension_operations(example.make_server((extension,)))


def test_http_answers_the_operation_and_its_failures():
    with running(example.make_server((Echo(),))) as url:
        transport = HttpTransport(url)
        body = json.dumps(ECHO).encode()
        assert transport.request("POST", "/v1/ext/echo/say", body) == (200, answer(ECHO))
        status, refused = transport.request("POST", "/v1/ext/echo/say", json.dumps({"kind": "Other"}).encode())
        assert status == 400 and refused["error"]["code"] == "INVALID_REQUEST"
        for not_a_request in (b"[1]", b'{"say": "\\uffff"}'):
            status, refused = transport.request("POST", "/v1/ext/echo/say", not_a_request)
            assert status == 400 and refused["error"]["code"] == "INVALID_REQUEST"
        for method, path in (("POST", "/v1/ext/echo/shout"), ("GET", "/v1/ext/echo/say"), ("POST", "/v1/ext/x/say")):
            status, missing = transport.request(method, path, body if method == "POST" else None)
            assert status == 404 and missing["error"]["code"] == "NOT_FOUND"
    with running(example.make_server()) as url:  # not given the extension: not offered
        status, missing = HttpTransport(url).request("POST", "/v1/ext/echo/say", json.dumps(ECHO).encode())
        assert status == 404 and missing["error"]["code"] == "NOT_FOUND"


def test_mcp_offers_the_operation_as_a_tool(tmp_path):
    script = tmp_path / "extended.py"
    script.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(EXAMPLE)!r})\n"
        f"sys.path.insert(0, {str(tmp_path.parent)!r})\n"
        "import server as example\n"
        "from ocp_sdk.extensions import ExtensionOperation, ServerExtension\n"
        "from ocp_sdk.mcp_binding import serve_mcp\n"
        "from ocp_sdk.server import failure\n"
        "def answer(request):\n"
        "    if request.get('kind') != 'EchoRequest':\n"
        "        return failure('INVALID_REQUEST', 'Not an EchoRequest')\n"
        "    return {'protocolVersion': request['protocolVersion'], 'kind': 'EchoResult', 'said': request.get('say')}\n"
        "class Echo(ServerExtension):\n"
        "    id, version = 'com.example/echo', '0.1.0'\n"
        "    def operations(self, server):\n"
        "        return [ExtensionOperation('say', 'Echoes what it is told.', {'type': 'object'}, answer)]\n"
        "serve_mcp(example.make_server((Echo(),)))\n"
    )
    with McpTransport([sys.executable, str(script)]) as extended:
        assert "ocp_ext_echo_say" in extended.tool_names()
        assert extended.unwrap(extended.call_tool("ocp_ext_echo_say", ECHO)) == answer(ECHO)
        refused = extended.call_tool("ocp_ext_echo_say", {"kind": "Other"})
        assert refused.is_error and extended.unwrap(refused)["error"]["code"] == "INVALID_REQUEST"

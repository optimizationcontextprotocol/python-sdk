"""Headers a caller adds to every request, such as a login's `Authorization`."""

from __future__ import annotations

import http.server
import json
import threading
import urllib.error
import urllib.request
from contextlib import contextmanager
from importlib.resources import files

import pytest

from ocp_sdk import Client
from ocp_sdk.commands import call_main
from ocp_sdk.http_binding import HttpTransport, running
from ocp_sdk.mcp_binding import MCP_FAULTS, McpTransport, running_mcp_http
from ocp_sdk.wire import NotJson

LOGIN = {"Authorization": "Bearer s3cret"}


@contextmanager
def behind_a_login(upstream: str):
    """A proxy that answers 401 with a page of its own unless the request carries LOGIN, and passes on the rest."""
    refused = []

    class Proxy(http.server.BaseHTTPRequestHandler):
        def _answer(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.headers.get("Authorization") != LOGIN["Authorization"]:
                refused.append(self.path)
                return self._send(401, "text/html", b"<h1>Sign in</h1>", {})
            kept = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "authorization", "connection")}
            request = urllib.request.Request(upstream + self.path, data=body or None, method=self.command, headers=kept)
            try:
                answer = urllib.request.urlopen(request, timeout=30)
            except urllib.error.HTTPError as exc:
                answer = exc
            passed = {k: v for k, v in answer.headers.items() if k.lower().startswith("mcp-")}
            return self._send(answer.status, answer.headers.get("Content-Type"), answer.read(), passed)

        do_GET = do_POST = do_DELETE = _answer

        def _send(self, status, media, body, headers):
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            if media:
                self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", refused
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_http_sends_them_on_every_request(server):
    with running(server) as base, behind_a_login(base) as (url, refused):
        with pytest.raises(NotJson, match="HTTP 401"):
            Client(HttpTransport(url)).get_capability()
        assert refused == ["/v1/capability"]
        client = Client(HttpTransport(url, headers=LOGIN))
        capability = client.get_capability()  # a GET, then a POST
        assert client.validate(Client.solve_request(capability, input={}, kind="ValidateRequest"))["valid"] is False
        assert refused == ["/v1/capability"]


def test_mcp_by_url_sends_them_on_every_request(server):
    with running_mcp_http(server) as endpoint, behind_a_login(endpoint.removesuffix("/mcp")) as (url, refused):
        with pytest.raises(MCP_FAULTS), McpTransport(url=f"{url}/mcp"):
            pass
        count = len(refused)
        assert count
        with McpTransport(url=f"{url}/mcp", headers=LOGIN) as transport:
            assert Client(transport).get_capability()["kind"] == "GetCapabilityResult"
        assert len(refused) == count


def test_ocp_call_sends_them(server, capsys):
    with running(server) as base, behind_a_login(base) as (url, _):
        assert call_main(["--http", url, "capability"]) == 1
        capsys.readouterr()
        assert call_main(["--http", url, "--header", "Authorization: Bearer s3cret", "capability"]) == 0
        assert json.loads(capsys.readouterr().out)["kind"] == "GetCapabilityResult"


@pytest.mark.parametrize(
    "headers",
    [
        {"Content-Type": "text/plain"},
        {"host": "ocp.example.org"},
        {"Mcp-Session-Id": "1"},
        {"Bad Name": "s3cret"},
        {"Authorization": ""},
        {"Authorization": "Bearer s3cret\r\nX-Other: 1"},
        {"Authorization": "Bearer s3cret\n"},
        {"Authorization": "Bearer s3crét"},
    ],
)
def test_a_header_that_cannot_be_sent_is_refused_without_its_value(headers):
    for transport in (
        lambda: HttpTransport("http://127.0.0.1:1", headers=headers),
        lambda: McpTransport(url="http://127.0.0.1:1/mcp", headers=headers),
    ):
        with pytest.raises(ValueError) as refused:
            transport()
        assert "s3cr" not in str(refused.value)


def test_headers_need_a_url(capsys):
    with pytest.raises(ValueError, match="env"):
        McpTransport(["server"], headers=LOGIN)
    for wrong in (["--mcp", "server", "--header", "A: b"], ["--http", "http://127.0.0.1:1", "--header", "s3cret"]):
        with pytest.raises(SystemExit) as stopped:
            call_main([*wrong, "capability"])
        assert stopped.value.code == 2 and "s3cret" not in capsys.readouterr().err


def test_the_package_says_it_is_typed():
    assert files("ocp_sdk").joinpath("py.typed").is_file()

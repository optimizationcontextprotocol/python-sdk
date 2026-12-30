"""The HTTP binding: paths, statuses, limits, Host and Origin checks, and the client's checks."""

from __future__ import annotations

import dataclasses
import http.client
import http.server
import json
import socket
import threading
import time
from urllib.parse import urlsplit

import pytest
from conftest import FEASIBLE, example, message

from ocp_sdk import Client, OcpFailure, RequestTooLarge, ResponseMismatch, http_binding
from ocp_sdk.http_binding import HttpTransport, make_http_server, running
from ocp_sdk.offer import BindingLimits

SMALL = BindingLimits(max_request_bytes=128 * 1024, max_response_bytes=1024 * 1024)
"""The specification's floor, so the limit tests stay small."""


@pytest.fixture(scope="module")
def base():
    server = example.make_server()
    server.offer = dataclasses.replace(server.offer, http_limits=SMALL)
    with running(server) as url:
        yield url


def raw(base: str, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
    parts = urlsplit(base)
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=30)
    connection.request(method, path, body=body, headers=headers or {})
    response = connection.getresponse()
    answer = response.status, json.loads(response.read())
    connection.close()
    return answer


def test_get_capability(base):
    status, answer = raw(base, "GET", "/v1/capability")
    assert status == 200 and answer["kind"] == "GetCapabilityResult"
    assert answer["sizeLimits"] == {"http": {"maxRequestBytes": 128 * 1024, "maxResponseBytes": 1024 * 1024}}
    # Extensions are off until the server opts in: this example server takes no document references.
    assert "extensions" not in answer


def test_a_server_that_opts_in_lists_its_extension():
    from ocp_sdk.extensions import ServerExtension

    class Listed(ServerExtension):
        id, version = "com.example/listed", "1.0.0"

        def capability_value(self, server):
            return {"on": True}

    with running(example.make_server((Listed(),))) as url:
        status, answer = raw(url, "GET", "/v1/capability")
    listed = {"version": "1.0.0", "required": False, "value": {"on": True}}
    assert status == 200 and answer["extensions"] == {"com.example/listed": listed}


def test_a_path_not_offered_is_404(base):
    status, answer = raw(base, "GET", "/v1/nothing")
    assert status == 404 and answer["error"]["code"] == "NOT_FOUND"
    status, answer = raw(base, "GET", "/v1/solve")
    assert status == 404


def test_a_body_that_is_not_strict_json_is_400(base):
    for body in (b"{", b'{"a": 1, "a": 2}', b'{"a": NaN}', b"\xff"):
        status, answer = raw(base, "POST", "/v1/validate", body)
        assert status == 400 and answer["error"]["code"] == "INVALID_REQUEST", body


def test_a_request_over_the_declared_limit_is_413_unread_and_names_it(base):
    status, answer = raw(base, "POST", "/v1/validate", b" " * (128 * 1024 + 1))
    assert status == 413 and answer["error"]["code"] == "LIMIT_EXCEEDED" and answer["solveId"] is None
    assert "131072 bytes" in answer["error"]["issues"][0]["message"]
    # Exactly at the limit, the body is read: whitespace alone is not JSON.
    status, answer = raw(base, "POST", "/v1/validate", b" " * (128 * 1024))
    assert status == 400 and answer["error"]["code"] == "INVALID_REQUEST"


def test_a_larger_declared_limit_takes_a_larger_request(server):
    request = message("ValidateRequest", FEASIBLE)
    request["input"] = request["input"] | {"padding": "x" * (400 * 1024)}  # breaks the input schema, once read
    with running(server) as url:  # the example's default limits: 16 MiB
        answer = Client(HttpTransport(url)).validate(request)
    assert answer["valid"] is False and answer["issues"][0]["code"] == "INVALID_DATA"


def test_limits_below_the_floor_do_not_start():
    server = example.make_server()
    server.offer = dataclasses.replace(server.offer, http_limits=BindingLimits(64 * 1024, 1024 * 1024))
    with pytest.raises(ValueError, match="size limits"):
        make_http_server(server)
    assert server.capability["sizeLimits"] == {}


def test_an_answer_over_the_response_limit_is_limit_exceeded_with_500():
    server = example.make_server()
    httpd = make_http_server(server)
    # A response limit of 100 bytes is below the floor, so it is set on the handler directly: a test only.
    httpd.RequestHandlerClass = http_binding._handler(server, httpd.server_address[1], BindingLimits(131072, 100))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        status, answer = raw(f"http://127.0.0.1:{httpd.server_address[1]}", "GET", "/v1/capability")
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert status == 500 and answer["kind"] == "Failure" and answer["error"]["code"] == "LIMIT_EXCEEDED"
    assert answer["error"]["retryable"] is False and "100 bytes" in answer["error"]["issues"][0]["message"]


def test_origin_and_host_are_checked(base):
    status, answer = raw(base, "GET", "/v1/capability", headers={"Origin": "https://example.com"})
    assert status == 403 and answer["error"]["code"] == "FORBIDDEN"
    status, _ = raw(base, "GET", "/v1/capability", headers={"Host": "attacker.example"})
    assert status == 403


def test_results_with_issues_are_200_and_failures_are_not(base):
    request = message("ValidateRequest", FEASIBLE)
    request["objectives"] = [{"id": "maximize_fun", "weight": 1}]
    status, answer = raw(base, "POST", "/v1/validate", json.dumps(request).encode())
    assert status == 200 and answer["valid"] is False
    request = message("SolveRequest", FEASIBLE) | {"problemDefinition": {"id": "routing.vehicles", "version": "9.0.0"}}
    status, answer = raw(base, "POST", "/v1/solve", json.dumps(request).encode())
    assert status == 422 and answer["error"]["code"] == "VERSION_MISMATCH"


def test_jobs_over_http(base):
    client = Client(HttpTransport(base))
    request = message("SolveRequest", FEASIBLE, solve_id="http-job-1")
    transport = client.transport
    job = client.start_solve_job(request)
    assert transport.last_status == 202
    assert client.start_solve_job(request)["jobId"] == job["jobId"]
    deadline = time.monotonic() + 10
    while (job := client.get_solve_job(job["jobId"]))["state"] != "done":
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert job["outcome"]["status"] == "feasible"
    with pytest.raises(OcpFailure) as raised:
        client.get_solve_job("no-such-job")
    assert raised.value.code == "NOT_FOUND" and transport.last_status == 404
    with pytest.raises(OcpFailure) as raised:
        client.start_solve_job(request | {"budget": {"timeLimitMs": 5}})
    assert raised.value.code == "SOLVE_ID_CONFLICT" and transport.last_status == 422


def test_the_client_rejects_a_status_that_does_not_fit(base, monkeypatch):
    transport = HttpTransport(base)
    monkeypatch.setattr(transport, "request", lambda *a, **k: (500, {"kind": "GetCapabilityResult"}))
    with pytest.raises(ResponseMismatch):
        transport.call("get_capability", {})


def padded(size: int) -> dict:
    """A valid solve request of about `size` bytes: the feasible case with a long extra input field."""
    request = message("SolveRequest", FEASIBLE)
    request["input"] = request["input"] | {"padding": "x" * size}
    return request


def test_a_request_over_the_limit_is_ocp_failure_limit_exceeded(base):
    client = Client(HttpTransport(base))
    with pytest.raises(OcpFailure) as raised:
        client.solve(padded(200 * 1024))
    assert raised.value.code == "LIMIT_EXCEEDED" and raised.value.message["solveId"] is None
    assert client.transport.last_status == 413
    assert client.get_capability()["kind"] == "GetCapabilityResult"  # the server still answers
    # Once the client has read the limit, it does not send what the server declared it will refuse.
    client.transport.last_status = None
    with pytest.raises(RequestTooLarge) as raised:
        client.solve(padded(200 * 1024))
    assert raised.value.code == "LIMIT_EXCEEDED" and client.transport.last_status is None


def test_a_connection_closed_on_a_request_over_the_limit_names_the_limit(base, monkeypatch):
    from ocp_sdk import http_binding

    monkeypatch.setattr(http_binding, "MAX_DRAIN", 0)  # the server answers without reading the body
    with pytest.raises(OcpFailure) as raised:
        Client(HttpTransport(base)).solve(padded(8 * 1024 * 1024))
    assert raised.value.code == "LIMIT_EXCEEDED"
    if isinstance(raised.value, RequestTooLarge):
        assert raised.value.limit == 128 * 1024 and "131072 bytes" in str(raised.value)


def test_serving_on_a_port_in_use_exits_with_one_line(server, capsys):
    with running(server) as base:
        port = urlsplit(base).port
        with pytest.raises(SystemExit) as stopped:
            http_binding.serve_http(server, port)
    message = str(stopped.value.code)
    assert f"port {port}" in message and "in use" in message and "\n" not in message
    assert "pass another with --http PORT" in message


def test_the_client_names_itself_and_waits_as_long_as_the_call_needs(base, monkeypatch):
    """Every request carries the SDK's User-Agent; a solve waits for its time limit plus the margin, any other call
    for the fixed wait, and a `timeout_s` given is the wait for every call."""
    from ocp_sdk.client import CALL_TIMEOUT_S, SOLVE_MARGIN_S, USER_AGENT

    seen = []

    class Recording(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers.get("User-Agent"))
            body = b"{}"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Recording)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        assert HttpTransport(f"http://127.0.0.1:{httpd.server_address[1]}").request("GET", "/") == (200, {})
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert seen == [USER_AGENT] and USER_AGENT.startswith("ocp-sdk-python/")

    waits = []
    transport = HttpTransport(base)
    original = transport._connection
    monkeypatch.setattr(transport, "_connection", lambda wait: waits.append(wait) or original(wait))
    client = Client(transport)
    client.get_capability()
    request = message("SolveRequest", FEASIBLE)
    client.solve(request)
    assert waits == [CALL_TIMEOUT_S, request["budget"]["timeLimitMs"] / 1000 + SOLVE_MARGIN_S]
    fixed = HttpTransport(base, timeout_s=7)
    original_fixed = fixed._connection
    monkeypatch.setattr(fixed, "_connection", lambda wait: waits.append(wait) or original_fixed(wait))
    Client(fixed).solve(message("SolveRequest", FEASIBLE))
    assert waits[-1] == 7


def sent(base: str, request: bytes) -> tuple[int, dict | None, bool]:
    """The answer to bytes written as they are: its status, its JSON body, and whether the connection then closes."""
    parts = urlsplit(base)
    with socket.create_connection((parts.hostname, parts.port), timeout=10) as connection:
        connection.sendall(request.replace(b"HOST", parts.netloc.encode()))
        response = http.client.HTTPResponse(connection, method=request.split()[0].decode())
        response.begin()
        body = response.read()
        return response.status, json.loads(body) if body else None, response.will_close


def chunked(body: bytes, size: int = 1000) -> bytes:
    chunks = [body[i : i + size] for i in range(0, len(body), size)]
    return b"".join(b"%x;note=1\r\n%s\r\n" % (len(c), c) for c in chunks) + b"0\r\nTrailer: x\r\n\r\n"


VALIDATE = b"POST /v1/validate HTTP/1.1\r\nHost: HOST\r\n"
CHUNKED = VALIDATE + b"Transfer-Encoding: chunked\r\n\r\n"


def test_a_chunked_body_is_read_with_the_same_limit(base):
    body = json.dumps(message("ValidateRequest", FEASIBLE)).encode()
    status, answer, closes = sent(base, CHUNKED + chunked(body))
    assert status == 200 and answer["valid"] is True and not closes
    # At the limit it is read (whitespace is not JSON); over it, it is not, and the size is the body's, unframed.
    status, answer, _ = sent(base, CHUNKED + chunked(b" " * (128 * 1024)))
    assert status == 400 and answer["error"]["code"] == "INVALID_REQUEST"
    for size in (128 * 1024 + 1, 3 * 1024 * 1024):
        status, answer, closes = sent(base, CHUNKED + chunked(b" " * size, 50_000))
        assert status == 413 and answer["error"]["code"] == "LIMIT_EXCEEDED" and answer["solveId"] is None and closes
        assert f"{size} bytes" in answer["error"]["issues"][0]["message"]


@pytest.mark.parametrize(
    "request_",
    [
        CHUNKED + b"zz\r\n{}\r\n0\r\n\r\n",
        CHUNKED + b"-2\r\n{}\r\n0\r\n\r\n",
        CHUNKED + b"1\r\n{}\r\n0\r\n\r\n",
        VALIDATE + b"Transfer-Encoding: gzip, chunked\r\n\r\n",
        VALIDATE + b"Transfer-Encoding: chunked\r\nContent-Length: 2\r\n\r\n2\r\n{}\r\n0\r\n\r\n",
        VALIDATE + b"Content-Length: -5\r\n\r\n",
        VALIDATE + b"Content-Length: five\r\n\r\n",
        VALIDATE + b"Content-Length: " + b"9" * 5000 + b"\r\n\r\n",
    ],
)
def test_a_body_whose_length_cannot_be_told_is_400(base, request_):
    status, answer, closes = sent(base, request_)
    assert status == 400 and answer["error"]["code"] == "INVALID_REQUEST" and closes


def test_a_method_no_path_offers_is_404(base):
    for method in ("PATCH", "OPTIONS", "PUT", "DELETE", "TRACE", "MADEUP"):
        status, answer, closes = sent(base, f"{method} /v1/capability HTTP/1.1\r\nHost: HOST\r\n\r\n".encode())
        assert status == 404 and answer["error"]["code"] == "NOT_FOUND" and not closes, method
    assert sent(base, b"HEAD /v1/capability HTTP/1.1\r\nHost: HOST\r\n\r\n") == (404, None, False)


def test_the_job_id_in_a_path_is_percent_decoded(base):
    job = Client(HttpTransport(base)).start_solve_job(message("SolveRequest", FEASIBLE, solve_id="encoded"))
    encoded = "".join(f"%{ord(c):02X}" for c in job["jobId"])
    status, answer = raw(base, "GET", f"/v1/solve-jobs/{encoded}")
    assert status == 200 and answer["jobId"] == job["jobId"]
    status, answer = raw(base, "POST", f"/v1/solve-jobs/{encoded}/cancel")
    assert status == 200 and answer["jobId"] == job["jobId"]
    assert raw(base, "GET", "/v1/solve-jobs/%FF")[0] == 404  # not UTF-8: no such job


def test_requests_sent_at_once_are_all_answered(base):
    """More connections than the standard library's queue of 5: none is reset, and none waits for a retry."""
    at_once, address = 32, urlsplit(base)
    ready, answers = threading.Barrier(at_once), []

    def call() -> None:
        ready.wait()
        connection = http.client.HTTPConnection(address.hostname, address.port, timeout=10)
        try:
            connection.request("GET", "/v1/capability")
            answers.append(connection.getresponse().status)
        except OSError as exc:
            answers.append(repr(exc))
        finally:
            connection.close()

    started = time.monotonic()
    threads = [threading.Thread(target=call) for _ in range(at_once)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert answers == [200] * at_once
    assert time.monotonic() - started < 1

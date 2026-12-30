"""What the client refuses to send, and which answers it refuses, by the specification's rules for a client."""

from __future__ import annotations

import copy
import http.server
import json
import threading
from dataclasses import replace

import pytest
from conftest import FEASIBLE, PACKAGE, example, message

from ocp_sdk import (
    PROTOCOL_VERSION,
    Client,
    InProcessTransport,
    NotOffered,
    OcpFailure,
    ResponseMismatch,
    Server,
    check_response,
)
from ocp_sdk.canonical import selection_fingerprint
from ocp_sdk.extensions import ClientExtension, ServerExtension, with_extension
from ocp_sdk.http_binding import HttpTransport
from ocp_sdk.wire import NotJson

UNKNOWN = "com.example/unknown"


class Recording:
    """A transport that lists the operations called and changes each answer but the capability."""

    def __init__(self, server, change=lambda answer: None):
        self.server, self.change, self.calls = server, change, []

    def call(self, operation, request):
        self.calls.append(operation)
        answer = copy.deepcopy(self.server.handle(operation, request))
        if operation != "get_capability":
            self.change(answer)
        return answer


def entry(required: bool = True, version: str = "1.0.0") -> dict:
    return {"version": version, "required": required, "value": {}}


# basic/extensions.mdx: a receiver rejects a message with an unknown extension marked required.


def add_entry(required=True):
    def change(answer):
        (answer.get("outcome") or answer).setdefault("extensions", {})[UNKNOWN] = entry(required)

    return change


def test_an_answer_that_requires_an_unknown_extension_is_refused(server):
    request = message("SolveRequest", FEASIBLE)
    with pytest.raises(ResponseMismatch, match=f"UNSUPPORTED_EXTENSION.*{UNKNOWN} 1.0.0"):
        Client(Recording(server, add_entry())).solve(request)
    assert Client(Recording(server, add_entry(required=False))).solve(request)["extensions"]

    class Known(ClientExtension):
        id, version = UNKNOWN, "1.0.0"

    assert Client(Recording(server, add_entry()), extensions=[Known()]).solve(request)["extensions"]
    # An extension the request itself uses is known.
    answer = with_extension(server.handle("solve", request), UNKNOWN, "1.0.0", {}, required=True)
    assert check_response("solve", with_extension(request, UNKNOWN, "1.0.0", {}), answer) == []
    assert check_response("solve", with_extension(request, UNKNOWN, "2.0.0", {}), answer) != []


def test_a_failure_or_an_outcome_that_requires_an_unknown_extension_is_refused(server):
    request = message("SolveRequest", FEASIBLE) | {"solveId": "job-extension"}
    transport = Recording(server)
    client = Client(transport)
    job_id = client.start_solve_job(request)["jobId"]
    while client.get_solve_job(job_id)["state"] != "done":
        pass
    transport.change = add_entry()
    for asking in (client, Client(transport)):  # also one that did not start the job
        with pytest.raises(ResponseMismatch, match="UNSUPPORTED_EXTENSION"):
            asking.get_solve_job(job_id)


# server/jobs.mdx: the answer is the job asked for.


def test_a_job_with_another_id_is_refused(server):
    transport = Recording(server)
    client = Client(transport)
    job_id = client.start_solve_job(message("SolveRequest", FEASIBLE) | {"solveId": "job-id"})["jobId"]
    transport.change = lambda answer: answer.update(jobId="another")
    for call in (client.get_solve_job, client.cancel_solve_job, Client(transport).get_solve_job):
        with pytest.raises(ResponseMismatch, match="the job is 'another'"):
            call(job_id)


# basic/selection.mdx: a server fills in the defaults the parameters schemas give, and nothing else.


def applied(field, index, parameters=None, **changes):
    """Change one item of the applied selection, and the fingerprint with it."""

    def change(answer):
        item = answer["appliedSelection"][field][index]
        item.update(changes)
        item["parameters"].update(parameters or {})
        answer["provenance"]["fingerprints"]["selection"] = selection_fingerprint(answer["appliedSelection"])

    return change


@pytest.mark.parametrize("field", ["rank", "resolution"])
def test_an_added_rank_or_resolution_is_refused(server, field):
    with pytest.raises(ResponseMismatch, match=field):
        Client(Recording(server, applied("objectives", 0, **{field: 1}))).solve(message("SolveRequest", FEASIBLE))


def test_an_added_parameter_is_the_schemas_default_or_refused(server):
    """The capability gives the defaults: a client that has not read it does when a parameter was added."""
    request = message("SolveRequest", FEASIBLE)

    class WithDefault(Recording):
        """The server's capability gives the first objective one more parameter, `note`, with a default."""

        def call(self, operation, sent):
            answer = super().call(operation, sent)
            if operation == "get_capability":
                offered = next(o for o in answer["objectives"] if o["id"] == request["objectives"][0]["id"])
                offered["parametersSchema"].setdefault("properties", {})["note"] = {"default": "none"}
            return answer

    for value, accepted in (("none", True), ("other", False)):
        for read_before in (True, False):
            transport = WithDefault(server, applied("objectives", 0, parameters={"note": value}))
            client = Client(transport)
            if read_before:
                client.get_capability(request["problemDefinition"])
            if accepted:
                client.solve(request)
            else:
                with pytest.raises(ResponseMismatch, match="parameters.note is 'other'"):
                    client.solve(request)
            assert transport.calls.count("get_capability") == 1


# basic/index.mdx, "Message format": the rules hold for what the client receives.


@pytest.fixture
def answering():
    """An HTTP server that answers every call with the bytes it is given."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.do_GET()

        def do_GET(self):
            self.send_response(self.server.status)
            self.send_header("Content-Type", self.server.content_type)
            self.send_header("Content-Length", str(len(self.server.body)))
            self.end_headers()
            self.wfile.write(self.server.body)

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.status, httpd.content_type = 200, "application/json"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


@pytest.mark.parametrize(
    "value",
    ["9007199254740993", "1e400", '"\\ud800"', '"\\uffff"', '{"\\ud800":1}', "[" * 600 + "]" * 600, "[" * 99999],
    ids=lambda v: v[:16],
)
def test_an_answer_no_message_can_carry_is_refused(server, answering, value):
    request = message("SolveRequest", FEASIBLE)
    answer = server.handle("solve", request) | {"extensions": {UNKNOWN: entry(False) | {"value": "@"}}}
    answering.body = json.dumps(answer).replace('"@"', value).encode()
    client = Client(HttpTransport(f"http://127.0.0.1:{answering.server_port}"))
    with pytest.raises((ResponseMismatch, NotJson)):
        client.solve(request)
    answering.body = json.dumps(answer).encode()
    assert client.solve(request) == answer


def test_an_answer_no_message_can_carry_is_refused_in_process(server):
    def change(answer):
        answer["extensions"] = {UNKNOWN: entry(False) | {"value": 2**53}}

    with pytest.raises(ResponseMismatch, match="/extensions/com.example~1unknown/value"):
        Client(Recording(server, change)).solve(message("SolveRequest", FEASIBLE))


# basic/extensions.mdx, "Support", and server/capability.mdx, "Job support": what a client does not send.


def test_an_extension_the_capability_does_not_list_is_not_sent():
    class Listed(ServerExtension):
        id, version = UNKNOWN, "1.0.0"

    request = message("SolveRequest", FEASIBLE)
    transport = Recording(example.make_server((Listed(),)))
    client = Client(transport)
    client.solve(with_extension(request, UNKNOWN, "1.0.0", {}))
    client.solve(with_extension(request, UNKNOWN, "1.0.0", {}))
    assert transport.calls == ["get_capability", "solve", "solve"]  # the capability is read once
    for sent, said in (
        (with_extension(request, UNKNOWN, "2.0.0", {}), "version 1.0.0 only"),
        (with_extension(request, "com.example/other", "1.0.0", {}), "no such extension"),
    ):
        with pytest.raises(NotOffered, match=said):
            client.solve(sent)
    assert transport.calls.count("solve") == 2
    # A test of a server can send it.
    unchecked = Client(transport, check_capability=False)
    with pytest.raises(OcpFailure, match="UNSUPPORTED_EXTENSION"):
        unchecked.solve(with_extension(request, "com.example/other", "1.0.0", {}, required=True))


def test_no_job_is_asked_of_a_server_that_forbids_jobs():
    transport = Recording(Server(PACKAGE, replace(example.OFFER, job_support="forbidden"), example.solve))
    request = message("SolveRequest", FEASIBLE)
    with pytest.raises(NotOffered, match="jobSupport is forbidden"):
        Client(transport).start_solve_job(request)
    assert transport.calls == ["get_capability"]
    with pytest.raises(OcpFailure, match="NOT_FOUND"):
        Client(transport, check_capability=False).start_solve_job(request)


def test_a_request_without_extensions_reads_no_capability(server):
    transport = Recording(server)
    client = Client(transport)
    client.validate(message("ValidateRequest", FEASIBLE))
    assert transport.calls == ["validate"]
    assert client.get_capability({"id": PACKAGE.id, "version": PACKAGE.version})["protocolVersion"] == PROTOCOL_VERSION
    client.start_solve_job(message("SolveRequest", FEASIBLE) | {"solveId": "read-before"})
    assert transport.calls == ["validate", "get_capability", "start_solve_job"]
    assert Client(InProcessTransport(server)).check_capability is True

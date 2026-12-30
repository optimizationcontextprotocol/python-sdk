"""The message rules at a server (basic/index.mdx, "Message format"): a message that is not I-JSON, or is nested deeper
than the SDK reads, is answered with a `Failure` INVALID_REQUEST wherever the value is and whatever the binding. The
MCP texts are in test_mcp.py."""

from __future__ import annotations

import http.client
import json
from dataclasses import replace
from urllib.parse import urlsplit

import pytest
from conftest import FEASIBLE, PACKAGE, example, message

from ocp_sdk import Proposal, Server
from ocp_sdk.extensions import ExtensionOperation, ServerExtension
from ocp_sdk.http_binding import running
from ocp_sdk.schema import core_errors
from ocp_sdk.wire import MAX_DEPTH, NotJson, copied, equal, loads, tool_arguments

BAD_STRINGS = {"a lone surrogate": "a\ud800", "a noncharacter": "a\uffff"}


def nested(levels: int, last=None):
    """`levels` arrays and objects, one inside the other, around `last`."""
    value = last
    for n in range(levels):
        value = [value] if n % 2 else {"in": value}
    return value


class Echo(ServerExtension):
    id, version = "com.example/echo", "1.0.0"

    def operations(self, server):
        return [ExtensionOperation("say", "Echoes.", {"type": "object"}, lambda request: request)]


@pytest.fixture(scope="module")
def lenient():
    """A server whose solve parameters may hold anything, so that a deep value reaches every part of the server."""
    schema = {"type": "object", "properties": {"note": True}, "additionalProperties": False}
    offer = replace(example.OFFER, solve_parameters_schema=schema)
    return Server(PACKAGE, offer, lambda task: Proposal(None, "completed"), [Echo()])


@pytest.fixture(scope="module")
def base(lenient):
    with running(lenient) as url:
        yield url


def post(base: str, path: str, body: bytes) -> tuple[int, dict]:
    parts = urlsplit(base)
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=30)
    try:
        connection.request("POST", path, body=body)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def refused(answer: dict) -> bool:
    return answer["kind"] == "Failure" and answer["error"]["code"] == "INVALID_REQUEST"


@pytest.mark.parametrize("text", BAD_STRINGS.values(), ids=BAD_STRINGS)
@pytest.mark.parametrize("field", ["solveId", "protocolVersion", "kind", "a member name", "problemDefinition"])
def test_a_string_no_message_can_carry_is_invalid_request(lenient, base, field, text):
    request = message("SolveRequest", FEASIBLE)
    if field == "a member name":
        request[text] = 1
    elif field == "problemDefinition":
        request[field] = {"id": text, "version": text}
    else:
        request[field] = text
    # The answer keeps the solve ID, unless that is what no message can carry: then it is null.
    solve_id = None if field == "solveId" else request["solveId"]
    for operation, path in (("solve", "/v1/solve"), ("start_solve_job", "/v1/solve-jobs")):
        status, answer = post(base, path, json.dumps(request).encode())
        assert status == 400 and refused(answer) and answer["solveId"] == solve_id
        assert core_errors("Failure", answer) == [] and answer["error"]["issues"][0]["code"] == "INVALID_DATA"
        assert lenient.handle(operation, request) == answer


def test_an_empty_solve_id_is_null_in_the_failure(lenient):
    answer = lenient.handle("solve", message("SolveRequest", FEASIBLE) | {"solveId": ""})
    assert refused(answer) and answer["solveId"] is None


@pytest.mark.parametrize("levels", [600, 3000, 50_000, 200_000])
def test_deep_nesting_is_invalid_request(lenient, base, levels):
    deep = b"[" * levels + b"]" * levels
    body = json.dumps(message("ValidateRequest", FEASIBLE)).encode()[:-1] + b',"extra":' + deep + b"}"
    for path in ("/v1/validate", "/v1/ext/echo/say"):
        status, answer = post(base, path, body)
        assert status == 400 and refused(answer), answer
    assert refused(lenient.handle("validate", message("ValidateRequest", FEASIBLE) | {"extra": nested(levels)}))


@pytest.mark.parametrize("place", ["input", "solveParameters", "parameters", "solution", "extensions"])
def test_the_deepest_message_accepted_is_answered(base, place):
    """At the limit, every part of the server that reads, checks, copies or digests the message still answers."""
    kind, path = ("EvaluateRequest", "/v1/evaluate") if place == "solution" else ("SolveRequest", "/v1/solve")
    request = message(kind, FEASIBLE)
    if place == "input":
        request["input"]["vendorData"] = {"com.example/x": nested(MAX_DEPTH - 3)}
    elif place == "solveParameters":
        request["solveParameters"] = {"note": nested(MAX_DEPTH - 3)}  # one level deeper in the result's provenance
    elif place == "parameters":
        request["objectives"][0]["parameters"] = {"x": nested(MAX_DEPTH - 4)}
    elif place == "solution":
        request["solution"]["vendorData"] = {"com.example/x": nested(MAX_DEPTH - 3)}
    else:
        entry = {"version": "1.0.0", "required": False, "value": nested(MAX_DEPTH - 3)}
        request["extensions"] = {"com.example/unknown": entry}
    text = json.dumps(request)
    status, answer = post(base, path, text.encode())
    assert status == 200 and answer["kind"] == kind.replace("Request", "Result"), answer
    if place == "solveParameters":
        assert answer["provenance"]["solveParameters"] == request["solveParameters"]
        return
    status, answer = post(base, path, text.replace("null}", '{"one": "more"}}').replace("null]", "[[]]]").encode())
    assert status == 400 and refused(answer), answer


def test_the_depth_is_counted_alike_everywhere():
    for value, taken in ((nested(MAX_DEPTH), True), (nested(MAX_DEPTH + 1), False)):
        text = json.dumps(value)
        envelope = json.dumps({"params": {"arguments": value}})
        for read, given in ((loads, text), (tool_arguments, envelope)):
            if taken:
                assert equal(read(given), value) and equal(copied(value), value)
            else:
                with pytest.raises(NotJson, match="512"):
                    read(given)


def test_an_answer_no_message_can_carry_is_execution_error(lenient):
    """A solver's note, say: the server says it failed instead of closing the connection."""
    server = Server(PACKAGE, lenient.offer, lambda task: Proposal(None, "completed", notes=["\ud800"]))
    answer = server.handle("solve", message("SolveRequest", FEASIBLE))
    assert answer["kind"] == "Failure" and answer["error"]["code"] == "EXECUTION_ERROR"


def test_a_number_computed_beyond_2_53_is_execution_error(server, base):
    """The evaluator writes the violation as an integer beyond 2^53-1, which no message may carry: it is not sent."""
    request = message("EvaluateRequest", FEASIBLE)
    request["input"]["visits"][1]["demand"]["volume"] = 1e16
    with running(server) as url:
        status, answer = post(url, "/v1/evaluate", json.dumps(request).encode())
    assert status == 500 and answer["kind"] == "Failure" and answer["error"]["code"] == "EXECUTION_ERROR"
    assert answer["error"]["message"] == "The problem definition's reference evaluator failed"
    assert answer["solveId"] == request["solveId"]

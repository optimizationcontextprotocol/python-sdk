"""Strict JSON, value equality, and the client's checks of a response against its request."""

from __future__ import annotations

import copy

import pytest
from conftest import FEASIBLE, message

from ocp_sdk import Client, InProcessTransport, ResponseMismatch, check_response
from ocp_sdk.wire import NotJson, equal, loads, unsafe_value


def test_strict_json():
    assert loads(b'{"a": [1, 2.5, "x"]}') == {"a": [1, 2.5, "x"]}
    for bad in (b'{"a": 1, "a": 1}', b"[NaN]", b"[Infinity]", b"\xff", b"{"):
        with pytest.raises(NotJson):
            loads(bad)


@pytest.mark.parametrize(
    ("literal", "refused"),
    [
        ("9007199254740993", True),  # an integer, without a fraction or an exponent, beyond 2^53-1
        ("-9007199254740992", True),
        ("1e400", True),  # its nearest double is infinite
        ("9007199254740991", False),
        ("9007199254740993.0", False),  # every other number is read as the nearest double
        ("1e300", False),
        ("0.1", False),
        ("1e-400", False),
        ("3.141592653589793238462643383279", False),
    ],
)
def test_which_numbers_a_receiver_refuses(literal, refused):
    # basic/index.mdx, "Message format".
    assert (unsafe_value(loads(f'{{"a": {literal}}}')) == "/a") is refused


def test_unsafe_values():
    assert unsafe_value({"a": [1, 2**53 - 1]}) is None
    assert unsafe_value({"a": [1, 2**53]}) == "/a/1"
    assert unsafe_value({"b": float("nan")}) == "/b"
    # I-JSON (RFC 7493, section 2.1): no surrogate that is not in a pair, and no noncharacter, in a string or a name.
    assert unsafe_value({"c": "x\ud83d"}) == "/c" and unsafe_value({"c": ["\uffff"]}) == "/c/0"
    # A member with such a name cannot be named in the answer either: the pointer is its object's.
    assert unsafe_value({"\U0001fffe": 1}) == "" and unsafe_value({"a": [{"\ud800": 1}]}) == "/a/0"
    assert unsafe_value({"c": "\U0001f600 \u00e9 \ufffd"}) is None


def test_json_equality():
    assert equal({"a": 1, "b": [1.0]}, {"b": [1], "a": 1.0})
    assert not equal({"a": True}, {"a": 1})
    assert not equal([1, 2], [2, 1])


class Tampering:
    """A transport that changes each answer before the client sees it."""

    def __init__(self, server, change):
        self.server, self.change = server, change

    def call(self, operation, request):
        answer = copy.deepcopy(self.server.handle(operation, request))
        self.change(answer)
        return answer


@pytest.mark.parametrize(
    "change",
    [
        lambda a: a.update(solveId="someone-else"),
        lambda a: a["provenance"].update(solveId="someone-else"),
        lambda a: a.update(problemDefinition={"id": "routing.vehicles", "version": "0.0.1"}),
        lambda a: a["appliedSelection"]["objectives"][0].update(weight=5),
        lambda a: a["appliedSelection"]["constraints"].pop(),
        lambda a: a.update(status="optimal"),  # optimal without a proof is not valid Core
        lambda a: a.update(kind="EvaluateResult"),
    ],
)
def test_the_client_rejects_an_answer_that_does_not_fit_the_request(server, change):
    with pytest.raises(ResponseMismatch):
        Client(Tampering(server, change)).solve(message("SolveRequest", FEASIBLE))


def test_the_client_accepts_an_honest_answer(server):
    request = message("SolveRequest", FEASIBLE)
    answer = Client(InProcessTransport(server)).solve(request)
    assert check_response("solve", request, answer) == []


def test_the_client_builds_explicit_requests(server):
    client = Client(InProcessTransport(server))
    capability = client.get_capability()
    request = Client.solve_request(capability, FEASIBLE["request"]["input"])
    assert request["objectives"] == capability["suggestedSelection"]["objectives"]
    assert client.solve(request)["status"] in ("feasible", "unknown")
    with pytest.raises(ValueError):
        client.solve(request | {"kind": "SolveRequest", "budget": {}})

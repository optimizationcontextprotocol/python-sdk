"""Every routing.vehicles case through the example server, in process, over HTTP, and over MCP on both of its
transports (stdio and Streamable HTTP).

Input cases are validated, and solved; evaluation cases are evaluated, and their inputs solved. A solve's plan
is checked against the definition's reference evaluator, run here independently of the server's run of it, and its
fingerprints against the input and the applied selection. The definition is assembled from a base and parts: the
cases of each select it alone, and the lock's combination cases select several parts at once, ranked or not
(problem-definitions.mdx, "Assembly"). The example server takes ranks, so every case is answered as recorded.
"""

from __future__ import annotations

import sys
from typing import Any

import pytest
from conftest import CASES, EXAMPLE, PACKAGE, message

from ocp_sdk import Client, InProcessTransport
from ocp_sdk.http_binding import HttpTransport, running
from ocp_sdk.mcp_binding import McpTransport, running_mcp_http
from ocp_sdk.testing import check_solve as judged
from ocp_sdk.testing import issues_differ, measurements_differ


@pytest.fixture(scope="module", params=["in-process", "http", "mcp", "mcp-http"])
def client(request, server):
    if request.param == "in-process":
        yield Client(InProcessTransport(server))
    elif request.param == "http":
        with running(server) as base:
            yield Client(HttpTransport(base))
    elif request.param == "mcp":
        with McpTransport([sys.executable, str(EXAMPLE / "server.py"), "--mcp"]) as transport:
            yield Client(transport)
    else:
        with running_mcp_http(server) as url, McpTransport(url=url) as transport:
            yield Client(transport)


def _id(case: dict[str, Any]) -> str:
    return case["name"]


@pytest.mark.parametrize("case", [c for c in CASES if c["layer"] == "problem_definition_input"], ids=_id)
def test_input_case(client: Client, case: dict[str, Any]) -> None:
    expected = case["expected"]
    result = client.validate(message("ValidateRequest", case))
    assert result["valid"] is expected["valid"]
    assert issues_differ(expected["issues"], result["issues"]) is None
    solved = client.solve(message("SolveRequest", case))
    if expected["valid"]:
        check_solve(solved, case)
    else:  # nothing solved, and the same issues validate reports
        assert solved["termination"] == "invalid_request" and solved["solution"] is None
        assert issues_differ(expected["issues"], solved["issues"]) is None


EVALUATION_CASES = [c for c in CASES if c["layer"] == "problem_definition_evaluation"]


def test_the_lock_s_combination_cases_are_among_them() -> None:
    combined = {c["name"] for c in CASES if c.get("package", {}).get("kind") == "lock"}
    assert {"page-example", "ranked", "ranked-without-a-rank", "instance-id-in-two-parts"} <= combined


@pytest.mark.parametrize("case", EVALUATION_CASES, ids=_id)
def test_evaluation_case(client: Client, case: dict[str, Any]) -> None:
    expected = case["expected"]
    result = client.evaluate(message("EvaluateRequest", case))
    assert result["valid"] is expected["valid"]
    assert issues_differ(expected["issues"], result["issues"]) is None
    if expected["valid"]:
        assert measurements_differ(PACKAGE, expected, result, case["request"]) is None
    check_solve(client.solve(message("SolveRequest", case)), case)


def check_solve(result: dict[str, Any], case: dict[str, Any]) -> None:
    """A solve of a valid input, judged as a client can with the reference evaluator run here, apart from the
    server; the heuristic never claims optimal or infeasible."""
    assert result["status"] in ("feasible", "unknown")
    judged(PACKAGE, result, case["request"]["input"])

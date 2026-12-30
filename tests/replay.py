"""A server that replays the plans of a definition's cases, for the tests of definitions without a solver.

python tests/replay.py PACKAGE_FOLDER     # serves it over MCP's stdio, as the stdio binding's tests start it
"""

from __future__ import annotations

import copy
import sys
from typing import Any

from ocp_sdk import ConstraintOffer, DefinitionPackage, Offer, Proposal, Server
from ocp_sdk.canonical import canonical


def offer(package: DefinitionPackage, lexicographic: bool = True) -> Offer:
    """Every objective and constraint of the definition, each constraint hard or soft and as often as asked; ranked
    selections too unless `lexicographic` is False."""
    return Offer(
        server_info={"name": "replay", "version": "0.1.0"},
        solver_info={"name": "replay", "version": "0.1.0"},
        objectives=[o["id"] for o in package.definition["objectives"]],
        constraints=[
            ConstraintOffer(c["id"], ("hard", "soft"), multiple_instances=True)
            for c in package.definition["constraints"]
        ],
        suggested_selection={"objectives": [], "constraints": []},
        limitations=["Replays the plan of a case"],
        budget={"minTimeLimitMs": 1, "maxTimeLimitMs": 60000},
        lexicographic=lexicographic,
        conflict_sets=True,
    )


def replaying(package: DefinitionPackage, **claims: Any):
    """A solver that proposes the plan of a case with the same input and applied selection whose plan keeps every
    rule, with `claims`; none for any other request."""
    plans = {}
    for case in package.cases():
        if "solution" in case["request"] and case["expected"]["valid"]:
            request = case["request"]
            plans[canonical([request["input"], request["objectives"], request["constraints"]])] = request["solution"]

    def solve(task):
        found = plans.get(canonical([task.input, task.objectives, task.constraints]))
        return Proposal(copy.deepcopy(found), "completed", **claims)

    return solve


def server_for(package: DefinitionPackage, lexicographic: bool = True, **claims: Any) -> Server:
    return Server(package, offer(package, lexicographic), replaying(package, **claims))


if __name__ == "__main__":
    from ocp_sdk.mcp_binding import serve_mcp

    serve_mcp(server_for(DefinitionPackage(sys.argv[1])))

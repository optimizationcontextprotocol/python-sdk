"""An OCP server for com.example/bin-packing 0.1.0: first fit decreasing, built with the OCP Python SDK.

    python -m ocp_sdk.sync <source> com.example/bin-packing@0.1.0 bin-packing   copy the package first
    python server.py --http 8765                                               serve HTTP on 127.0.0.1:8765
"""

import argparse
from pathlib import Path

from ocp_sdk import ConstraintOffer, Offer, Proposal, Server, SolveTask

PACKAGE = Path(__file__).parent / "bin-packing" / "0.1.0"

OFFER = Offer(
    server_info={"name": "ffd-bin-packing", "version": "0.1.0"},
    solver_info={"name": "first-fit-decreasing", "version": "0.1.0"},
    objectives=["minimize_bins_used", "maximize_packed_weight"],
    constraints=[
        ConstraintOffer("bin_capacity", ("hard", "soft")),
        ConstraintOffer("all_items_packed", ("hard", "soft")),
        ConstraintOffer("max_bins"),
    ],
    suggested_selection={
        "objectives": [{"id": "minimize_bins_used", "weight": 1}],
        "constraints": [
            {"id": "bin_capacity", "hardness": "hard"},
            {"id": "all_items_packed", "hardness": "hard"},
        ],
    },
    budget={"minTimeLimitMs": 1, "maxTimeLimitMs": 60000},
    limitations=["First fit decreasing: no search, so plans are never claimed optimal; max_bins is only checked"],
)


def solve(task: SolveTask) -> Proposal:
    capacity = task.input["binCapacity"]
    bins: list[dict] = []
    for item in sorted(task.input["items"], key=lambda i: -i["weight"]):
        if task.should_stop():
            return Proposal(solution=None, termination="time_limit")
        if item["weight"] > capacity:
            continue  # fits in no bin: left unpacked
        for b in bins:
            if b["load"] + item["weight"] <= capacity:
                b["items"].append(item["id"])
                b["load"] += item["weight"]
                break
        else:
            bins.append({"items": [item["id"]], "load": item["weight"]})
    return Proposal(solution={"bins": [{"items": b["items"]} for b in bins]}, termination="completed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--http", type=int, metavar="PORT", help="serve HTTP on 127.0.0.1:PORT; MCP on stdio otherwise")
    args = parser.parse_args()
    server = Server(PACKAGE, OFFER, solve)
    if args.http:
        from ocp_sdk.http_binding import serve_http

        serve_http(server, args.http)
    else:
        from ocp_sdk.mcp_binding import serve_mcp

        serve_mcp(server)


if __name__ == "__main__":
    main()

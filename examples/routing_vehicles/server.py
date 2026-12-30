"""An OCP server for routing.vehicles 0.3.0, built with ocp_sdk: what a server author writes.

The author writes two things: the `Offer` (what the server offers, in its capability) and a solver that turns
one valid request into a proposed plan. The SDK checks every request, runs the definition's reference
evaluator on the plan, decides the status and fills in everything else.

The solver is a plain greedy insertion heuristic. It never claims `optimal` or `infeasible`; the SDK reports
`feasible` only when the reference evaluator finds every hard constraint kept.

    uv run python examples/routing_vehicles/server.py --http 8000   # HTTP on 127.0.0.1:8000
    uv run python examples/routing_vehicles/server.py --mcp         # MCP over stdio (the `mcp` extra)
    uv run python examples/routing_vehicles/server.py --mcp-http 8001             # MCP over Streamable HTTP, /mcp
    uv run python examples/routing_vehicles/server.py --http 8000 --mcp-http 8001 # both, from one process
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ocp_sdk import ConstraintOffer, Offer, Proposal, Server, SolveTask
from ocp_sdk.extensions import ServerExtension

PACKAGE = Path(__file__).parent / "routing.vehicles" / "0.3.0"
EVERY_HARDNESS = ("hard", "soft")
FALLBACK_START = datetime(2000, 1, 1, tzinfo=UTC)  # when the input names no time at all

OFFER = Offer(
    server_info={"name": "routing-vehicles-example", "version": "0.1.0"},
    solver_info={"name": "greedy-insertion", "version": "0.1.0"},
    objectives=["minimize_total_distance", "minimize_total_duration", "minimize_vehicles_used"],
    constraints=[
        ConstraintOffer("weight_capacity", EVERY_HARDNESS),
        ConstraintOffer("volume_capacity", EVERY_HARDNESS),
        ConstraintOffer("time_windows", EVERY_HARDNESS),
        ConstraintOffer("shifts", EVERY_HARDNESS),
        ConstraintOffer("all_visits_assigned", EVERY_HARDNESS),
    ],
    suggested_selection={
        "objectives": [{"id": "minimize_total_distance", "weight": 1}],
        "constraints": [
            {"id": "weight_capacity", "hardness": "hard"},
            {"id": "time_windows", "hardness": "hard"},
            {"id": "shifts", "hardness": "hard"},
            {"id": "all_visits_assigned", "hardness": "hard"},
        ],
    },
    budget={"minTimeLimitMs": 1, "maxTimeLimitMs": 60000},
    job_support="optional",
    lexicographic=True,  # ranked selections too: the reference evaluator computes them, and nothing is claimed
    limitations=[
        "Greedy insertion heuristic: plans are never claimed optimal, and no infeasibility is ever proven",
        "Every selected constraint is kept while inserting, hard or soft; a visit that fits nowhere is left "
        "unassigned, and its cost is not weighed against the objectives",
        "The time limit covers the solver's search only, not validation, evaluation or serialization",
    ],
)


def _time(text: str) -> datetime:
    """An RFC 3339 date-time; a leap second (`:60`) reads as the start of the next minute, which Python's
    datetime cannot hold."""
    text = text.replace("Z", "+00:00").replace("z", "+00:00").replace("t", "T")
    if text[17:19] == "60":
        return datetime.fromisoformat(text[:17] + "59" + text[19:]) + timedelta(seconds=1)
    return datetime.fromisoformat(text)


def _text(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


class Routing:
    """The input's lookups, and a schedule for one vehicle's sequence of visits."""

    def __init__(self, task: SolveTask) -> None:
        problem = task.input
        self.depot = problem["depot"]
        self.index = {node: i for i, node in enumerate(problem["matrix"]["nodes"])}
        self.distances, self.durations = problem["matrix"]["distances"], problem["matrix"]["durations"]
        self.visits = {v["id"]: v for v in problem["visits"]}
        self.vehicles = {v["id"]: v for v in problem["vehicles"]}
        selected = {c["id"] for c in task.constraints}
        self.windows, self.shifts = "time_windows" in selected, "shifts" in selected
        self.weight, self.volume = "weight_capacity" in selected, "volume_capacity" in selected
        times = [_time(v["shift"]["start"]) for v in problem["vehicles"] if "shift" in v]
        times += [_time(v["timeWindow"]["start"]) for v in problem["visits"] if "timeWindow" in v]
        self.start = min(times, default=FALLBACK_START)

    def distance(self, a: str, b: str) -> float:
        return self.distances[self.index[a]][self.index[b]]

    def travel(self, a: str, b: str) -> timedelta:
        return timedelta(seconds=self.durations[self.index[a]][self.index[b]])

    def added_distance(self, sequence: list[str], position: int, visit: str) -> float:
        before = sequence[position - 1] if position else self.depot
        after = sequence[position] if position < len(sequence) else self.depot
        return self.distance(before, visit) + self.distance(visit, after) - self.distance(before, after)

    def schedule(self, vehicle_id: str, sequence: list[str], check: bool = True) -> dict[str, Any] | None:
        """The route for a sequence, each stop as early as allowed; None when `check` and a selected
        constraint would break."""
        vehicle = self.vehicles[vehicle_id]
        shift = vehicle.get("shift")
        departure = _time(shift["start"]) if shift else self.start
        clock, here, stops = departure, self.depot, []
        for visit_id in sequence:
            visit = self.visits[visit_id]
            start = clock + self.travel(here, visit_id)
            window = visit.get("timeWindow")
            if self.windows and window:
                start = max(start, _time(window["start"]))
            clock = start + timedelta(seconds=visit.get("serviceTime", 0))
            if check and self.windows and window and clock > _time(window["end"]):
                return None
            stops.append({"visit": visit_id, "start": _text(start)})
            here = visit_id
        if check and self.shifts and shift and clock + self.travel(here, self.depot) > _time(shift["end"]):
            return None
        if check and not self._fits(vehicle, sequence):
            return None
        if stops:  # leave as late as the first stop allows: waiting at the depot is not driving time
            departure = max(departure, _time(stops[0]["start"]) - self.travel(self.depot, sequence[0]))
        return {"vehicle": vehicle_id, "departure": _text(departure), "stops": stops}

    def _fits(self, vehicle: dict[str, Any], sequence: list[str]) -> bool:
        for dimension, active in (("weight", self.weight), ("volume", self.volume)):
            if active and sum(self.visits[v]["demand"][dimension] for v in sequence) > vehicle["capacity"][dimension]:
                return False
        return True

    def may_serve(self, vehicle_id: str, visit_id: str) -> bool:
        """The definition's input data rules: required skills and a preassigned vehicle."""
        visit, vehicle = self.visits[visit_id], self.vehicles[vehicle_id]
        if visit.get("preassignedVehicle", vehicle_id) != vehicle_id:
            return False
        return set(visit.get("requiredSkills", [])) <= set(vehicle.get("skills", []))


def solve(task: SolveTask) -> Proposal:
    """Insert visits one by one where they add the least distance, keeping every selected constraint."""
    routing = Routing(task)
    sequences: dict[str, list[str]] = {v: [] for v in routing.vehicles}
    # The most restricted visits first: preassigned, needing skills, then by time window.
    order = sorted(
        routing.visits.values(),
        key=lambda v: (
            "preassignedVehicle" not in v,
            not v.get("requiredSkills"),
            "timeWindow" not in v,
            v.get("timeWindow", {}).get("start", ""),
            v["id"],
        ),
    )
    termination = "completed"
    for visit in order:
        if task.should_stop():
            termination = "cancelled" if task.stop_requested() else "time_limit"
            break
        best = None
        for vehicle_id, sequence in sequences.items():
            if not routing.may_serve(vehicle_id, visit["id"]):
                continue
            for position in range(len(sequence) + 1):
                candidate = sequence[:position] + [visit["id"]] + sequence[position:]
                if routing.schedule(vehicle_id, candidate) is None:
                    continue
                cost = routing.added_distance(sequence, position, visit["id"])
                if best is None or cost < best[0]:
                    best = (cost, vehicle_id, candidate)
        if best is not None:
            sequences[best[1]] = best[2]
        elif "preassignedVehicle" in visit and routing.may_serve(visit["preassignedVehicle"], visit["id"]):
            # The rule says a preassigned visit is served; it goes last, and the evaluation shows what breaks.
            sequences[visit["preassignedVehicle"]].append(visit["id"])
    placed = {v for sequence in sequences.values() for v in sequence}
    if any("preassignedVehicle" in v and v["id"] not in placed for v in routing.visits.values()):
        return Proposal(solution=None, termination=termination, notes=["A preassigned visit could not be served"])
    routes = [routing.schedule(vehicle_id, seq, check=False) for vehicle_id, seq in sequences.items() if seq]
    return Proposal(solution={"routes": routes}, termination=termination)


def make_server(extensions: tuple[ServerExtension, ...] = ()) -> Server:
    """The server; `extensions` are the extensions it supports, none by default (see `ocp_sdk.extensions`)."""
    return Server(PACKAGE, OFFER, solve, extensions)


def main() -> None:
    parser = argparse.ArgumentParser(description="An OCP server for routing.vehicles 0.3.0")
    parser.add_argument("--http", type=int, metavar="PORT", help="serve HTTP on 127.0.0.1:PORT")
    parser.add_argument("--mcp", action="store_true", help="serve MCP over stdio")
    parser.add_argument(
        "--mcp-http", type=int, metavar="PORT", help="serve MCP over Streamable HTTP on 127.0.0.1:PORT at /mcp"
    )
    args = parser.parse_args()
    if args.mcp == (args.http is not None or args.mcp_http is not None):
        parser.error("give --mcp, or --http PORT and/or --mcp-http PORT")
    server = make_server()
    if args.mcp:
        from ocp_sdk.mcp_binding import serve_mcp

        serve_mcp(server)
    elif args.mcp_http is not None:
        from ocp_sdk.http_binding import start_http
        from ocp_sdk.mcp_binding import serve_mcp_http

        if args.http is not None:
            start_http(server, args.http)  # in the background, on its own port
        serve_mcp_http(server, args.mcp_http)
    else:
        from ocp_sdk.http_binding import serve_http

        serve_http(server, args.http)


if __name__ == "__main__":
    main()

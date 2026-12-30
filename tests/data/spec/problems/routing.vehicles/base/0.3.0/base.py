"""routing.vehicles base 0.3.0: the depot, the vehicles with their weight capacities and skills, the visits
with their weights, service times, skills, preassignments and penalties, and the travel matrix; the solution's
routes; the rules; the distance, duration, vehicle and unassigned metrics. Python standard library only.
"""

from datetime import datetime, timedelta
from math import fsum


def issue(code, path, message, rule=None):
    found = {"code": code, "path": path, "message": message}
    if rule:
        found["rule"] = rule
    return found


def when(text):
    """An RFC 3339 date-time with its offset, or None."""
    if not isinstance(text, str) or len(text) < 20 or text[10] not in "Tt ":
        return None
    try:
        moment = datetime.fromisoformat(text.replace("z", "Z"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def check_window(kind, field):
    """A part's check that each of its time windows ends after it starts (EMPTY_TIME_WINDOW)."""
    def check(view):
        issues = []
        for i, item in enumerate(view.input[kind]):
            window = item.get(field)
            if window and when(window["end"]) <= when(window["start"]):
                issues.append(issue("EMPTY_TIME_WINDOW", f"/input/{kind}/{i}/{field}", "end is not after start"))
        return issues
    return check


def no_parameters(constraint_id):
    """A constraint part's check that it was sent no parameters."""
    def check(view, parameters, path):
        return [issue("UNSUPPORTED_SELECTION", path, f"{constraint_id} takes no parameters")] if parameters else []
    return check


def check_scale(view, parameters, path):
    """An objective part's check of its one parameter, `scale`."""
    issues = []
    for name, value in parameters.items():
        where = f"{path}/{name}"
        if name != "scale":
            issues.append(issue("UNSUPPORTED_SELECTION", where, f"{name} is not a parameter"))
        elif isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            issues.append(issue("UNSUPPORTED_SELECTION", where, "scale is a number above 0"))
    return issues


class View:
    """The input's lookups, and each route's times as the solution states them."""

    def __init__(self, problem):
        self.input = problem
        self.index = {node: i for i, node in enumerate(problem["matrix"]["nodes"])}
        self.visits = {v["id"]: v for v in problem["visits"]}
        self.vehicles = {v["id"]: v for v in problem["vehicles"]}
        self.solution = None

    def distance(self, a, b):
        return self.input["matrix"]["distances"][self.index[a]][self.index[b]]

    def travel(self, a, b):
        return timedelta(seconds=self.input["matrix"]["durations"][self.index[a]][self.index[b]])

    def service(self, visit_id):
        return timedelta(seconds=self.visits[visit_id].get("serviceTime", 0))

    def route_return(self, route):
        """When the route is back at the depot: its last service's end plus the travel home."""
        last = route["stops"][-1]
        return when(last["start"]) + self.service(last["visit"]) + self.travel(last["visit"], self.input["depot"])

    def unassigned(self):
        served = {stop["visit"] for route in self.solution["routes"] for stop in route["stops"]}
        return [(i, v) for i, v in enumerate(self.input["visits"]) if v["id"] not in served]


def check_input(problem):
    issues = []
    nodes = problem["matrix"]["nodes"]
    for kind, ids in (("visits", [v["id"] for v in problem["visits"]]), ("vehicles", [v["id"] for v in problem["vehicles"]])):
        seen = set()
        for i, item_id in enumerate(ids):
            if item_id in seen:
                issues.append(issue("DUPLICATE_ID", f"/input/{kind}/{i}/id", f"{item_id} appears twice"))
            seen.add(item_id)
    for i, visit in enumerate(problem["visits"]):
        if visit["id"] == problem["depot"]:
            issues.append(issue("DUPLICATE_ID", f"/input/visits/{i}/id", "a visit has the depot's ID"))
    if len(set(nodes)) != len(nodes):
        issues.append(issue("DUPLICATE_ID", "/input/matrix/nodes", "a node appears twice"))
    for name in ("distances", "durations"):
        rows = problem["matrix"][name]
        if len(rows) != len(nodes) or any(len(row) != len(nodes) for row in rows):
            issues.append(issue("MATRIX_SHAPE", f"/input/matrix/{name}", "not one row and one column per node"))
    known = set(nodes)
    if problem["depot"] not in known:
        issues.append(issue("UNKNOWN_REFERENCE", "/input/depot", f"{problem['depot']} is not in the matrix"))
    for i, visit in enumerate(problem["visits"]):
        if visit["id"] not in known:
            issues.append(issue("UNKNOWN_REFERENCE", f"/input/visits/{i}/id", f"{visit['id']} is not in the matrix"))
    vehicles = {v["id"] for v in problem["vehicles"]}
    for i, visit in enumerate(problem["visits"]):
        if "preassignedVehicle" in visit and visit["preassignedVehicle"] not in vehicles:
            issues.append(issue("UNKNOWN_REFERENCE", f"/input/visits/{i}/preassignedVehicle",
                                f"{visit['preassignedVehicle']} is not a vehicle"))
    return issues, View(problem)


def check_solution(view, solution):
    issues = []
    for r, route in enumerate(solution["routes"]):
        if route["vehicle"] not in view.vehicles:
            issues.append(issue("UNKNOWN_REFERENCE", f"/solution/routes/{r}/vehicle", "unknown vehicle", "known_ids_only"))
        for s, stop in enumerate(route["stops"]):
            if stop["visit"] not in view.visits:
                issues.append(issue("UNKNOWN_REFERENCE", f"/solution/routes/{r}/stops/{s}/visit", "unknown visit", "known_ids_only"))
    if issues:
        return issues  # the other rules read the input's data for each ID
    depot = view.input["depot"]
    vehicles_seen, served = set(), {}
    for r, route in enumerate(solution["routes"]):
        vehicle = view.vehicles[route["vehicle"]]
        if vehicle["id"] in vehicles_seen:
            issues.append(issue("RULE_BROKEN", f"/solution/routes/{r}", "the vehicle has two routes", "one_route_per_vehicle"))
        vehicles_seen.add(vehicle["id"])
        clock, here = when(route["departure"]), depot
        for s, stop in enumerate(route["stops"]):
            path = f"/solution/routes/{r}/stops/{s}"
            visit = view.visits[stop["visit"]]
            if visit["id"] in served:
                issues.append(issue("RULE_BROKEN", path, "the visit is served twice", "each_visit_at_most_once"))
            served.setdefault(visit["id"], vehicle["id"])
            missing = set(visit.get("requiredSkills", [])) - set(vehicle.get("skills", []))
            if missing:
                issues.append(issue("RULE_BROKEN", path, f"the vehicle lacks {', '.join(sorted(missing))}", "required_skills"))
            if visit.get("preassignedVehicle", vehicle["id"]) != vehicle["id"]:
                issues.append(issue("RULE_BROKEN", path, f"the visit is preassigned to {visit['preassignedVehicle']}", "preassigned_vehicle"))
            start = when(stop["start"])
            if start < clock + view.travel(here, visit["id"]):
                issues.append(issue("RULE_BROKEN", f"{path}/start", "the service starts before the vehicle can arrive", "times_consistent"))
            clock, here = start + view.service(visit["id"]), visit["id"]
    for i, visit in enumerate(view.input["visits"]):
        if "preassignedVehicle" in visit and visit["id"] not in served:
            issues.append(issue("RULE_BROKEN", f"/input/visits/{i}", "a preassigned visit is on no route", "preassigned_vehicle"))
    if not issues:
        view.solution = solution
    return issues


# --- Metrics ---------------------------------------------------------------------------------------------


def total_distance(view, parameters):
    depot, distance = view.input["depot"], []
    for route in view.solution["routes"]:
        path = [depot, *(stop["visit"] for stop in route["stops"]), depot]
        distance += [view.distance(a, b) for a, b in zip(path, path[1:])]
    return {"value": number(fsum(distance)), "reason": None}


def total_duration(view, parameters):
    duration = [(view.route_return(route) - when(route["departure"])).total_seconds() for route in view.solution["routes"]]
    return {"value": number(fsum(duration)), "reason": None}


def vehicles_used(view, parameters):
    return {"value": len(view.solution["routes"]), "reason": None}


def unassigned_visits(view, parameters):
    return {"value": len(view.unassigned()), "reason": None}


def unassigned_penalty(view, parameters):
    return {"value": number(fsum(v.get("unassignedPenalty", 0) for _, v in view.unassigned())), "reason": None}


METRICS = {"total_distance": total_distance, "total_duration": total_duration, "vehicles_used": vehicles_used,
           "unassigned_visits": unassigned_visits, "unassigned_penalty": unassigned_penalty}

# Loads may be decimal: a route is over capacity only when its excess is above this (satisfiedWithin).
CAPACITY_SLACK = 1e-9


def capacity(view, dimension):
    """Each route whose load is over its vehicle's capacity in one dimension, by how much."""
    places = []
    for r, route in enumerate(view.solution["routes"]):
        load = fsum(view.visits[stop["visit"]]["demand"][dimension] for stop in route["stops"])
        excess = load - view.vehicles[route["vehicle"]]["capacity"][dimension]
        if excess > CAPACITY_SLACK:
            places.append({"path": f"/solution/routes/{r}", "amount": excess})
    return measured(places)


def measured(places):
    for place in places:
        place["amount"] = number(place["amount"])
    return {"violation": number(fsum(place["amount"] for place in places)), "locations": places}


def number(x):
    """A whole float written as an integer, so that 6500.0 reads 6500."""
    return int(x) if isinstance(x, float) and x.is_integer() else x

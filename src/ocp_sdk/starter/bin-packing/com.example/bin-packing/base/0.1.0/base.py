"""com.example/bin-packing base 0.1.0: items with weights, packed into identical bins of one capacity. It checks the
input and the two rules, binds a plan to the view, and computes the metrics of the plan as a whole. Python standard
library only.

A part's module finds this module under the global name `base`, and may use:
  view.input       the request's input
  view.solution    the plan, once it keeps the rules
  view.loads       each bin's load, the sum of its items' weights, in the plan's order
  view.unpacked    (index, item) for each item of the input in no bin
  base.issue(code, path, message, rule=None) and base.number(x)
"""

from math import fsum


def issue(code, path, message, rule=None):
    found = {"code": code, "path": path, "message": message}
    if rule:
        found["rule"] = rule
    return found


def number(x):
    """A whole float as an integer, so a count of 3 reads 3, not 3.0."""
    return int(x) if isinstance(x, float) and x.is_integer() else x


class View:
    def __init__(self, problem):
        self.input = problem
        self.weights = {item["id"]: item["weight"] for item in problem["items"]}
        self.solution = None
        self.loads = None
        self.unpacked = None


def check_input(problem):
    """What the input schema cannot say: item IDs are unique."""
    issues, seen = [], set()
    for i, item in enumerate(problem["items"]):
        if item["id"] in seen:
            issues.append(issue("DUPLICATE_ID", f"/input/items/{i}/id", f"{item['id']} appears twice"))
        seen.add(item["id"])
    return issues, View(problem)


def check_solution(view, solution):
    """The rules: bins name only known items, and each item at most once."""
    issues, placed = [], set()
    for b, bin_ in enumerate(solution["bins"]):
        for k, item_id in enumerate(bin_["items"]):
            path = f"/solution/bins/{b}/items/{k}"
            if item_id not in view.weights:
                issues.append(issue("UNKNOWN_REFERENCE", path, f"{item_id} is not an item", "known_ids_only"))
            elif item_id in placed:
                issues.append(issue("RULE_BROKEN", path, f"{item_id} is packed twice", "each_item_at_most_once"))
            placed.add(item_id)
    if not issues:
        view.solution = solution
        view.loads = [fsum(view.weights[i] for i in bin_["items"]) for bin_ in solution["bins"]]
        view.unpacked = [(i, item) for i, item in enumerate(view.input["items"]) if item["id"] not in placed]
    return issues


def value(x):
    return {"value": number(x), "reason": None}


METRICS = {
    "bins_used": lambda view, parameters: value(len(view.solution["bins"])),
    "packed_weight": lambda view, parameters: value(fsum(view.loads)),
    "max_bin_load": lambda view, parameters: value(max(view.loads, default=0)),
    "unpacked_items": lambda view, parameters: value(len(view.unpacked)),
}

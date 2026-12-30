"""Write the cases of com.example/bin-packing 0.1.0: the base's, each part's, and the lock's combination cases.

Expected responses are written by hand here, worked out from the descriptions; the definition check runs the
Evaluator on every case and compares. A base's or a part's case selects that part only, or nothing, and expects
only what it defines: validity, issues, its own metrics (an objective part's, the metric it optimizes) and its
constraint's evaluations. A combination case selects two parts or more and expects the whole response, the
combined objective included.

    uv run python make_cases.py
"""

import copy
import json
from pathlib import Path

HOME = Path(__file__).resolve().parent / "com.example" / "bin-packing"
BASE = HOME / "base" / "0.1.0"
LOCK = HOME / "0.1.0"


def part(kind: str, pid: str) -> Path:
    return HOME / kind / pid / "0.1.0"


# --- Inputs, plans and selections ------------------------------------------------------------------------------

WEIGHTS = {"a": 6, "b": 5, "c": 4, "d": 3}
PENALTIES = {"a": 5, "b": 5, "c": 3, "d": 2}
PLAIN = {"binCapacity": 10, "items": [{"id": i, "weight": w} for i, w in WEIGHTS.items()]}
"""The base's fields only, for the base's cases and for the parts that add no field."""
PRICED = {"binCapacity": 10, "currency": "EUR",
          "items": [{"id": i, "weight": w, "unpackedPenalty": PENALTIES[i]} for i, w in WEIGHTS.items()]}
"""With all_items_packed's fields: the currency and each item's penalty."""

PLAN = {"bins": [{"items": ["a", "c"]}, {"items": ["b", "d"]}]}
ONE_BIN = {"bins": [{"items": ["a", "c"]}]}
MIN_BINS = {"id": "minimize_bins_used", "weight": 1, "parameters": {"scale": 1}}


def changed(value: dict, edit) -> dict:
    out = copy.deepcopy(value)
    edit(out)
    return out


def hard(cid, **params):
    return {"id": cid, "instanceId": cid, "hardness": "hard", "weight": None, "parameters": params}


def soft(cid, weight, **params):
    return {"id": cid, "instanceId": cid, "hardness": "soft", "weight": weight, "parameters": params}


ALL_HARD = [hard("bin_capacity"), hard("all_items_packed"), hard("max_bins", limit=2)]


def request(problem, objectives=(), constraints=(), solution=None):
    out = {"input": problem, "objectives": list(objectives), "constraints": list(constraints)}
    if solution is not None:
        out["solution"] = solution
    return out


# --- Expected responses ----------------------------------------------------------------------------------------


def metric(mid, value):
    return {"id": mid, "value": value, "reason": None}


def base_metrics(bins, packed, max_load, unpacked):
    return [metric("bins_used", bins), metric("packed_weight", packed), metric("max_bin_load", max_load),
            metric("unpacked_items", unpacked)]


def con(iid, violation, penalty, locations):
    return {"instanceId": iid, "violation": violation, "penalty": penalty, "locations": locations, "reason": None}


def iss(code, path, rule=None):
    found = {"code": code, "path": path, "message": "see path"}
    if rule:
        found["rule"] = rule
    return found


def accepted(metrics=(), constraints=()):
    """What a base's or a part's case expects of an accepted request."""
    return {"valid": True, "metrics": list(metrics), "constraints": list(constraints), "issues": []}


def refused(*issues):
    return {"valid": False, "metrics": [], "constraints": [], "issues": list(issues)}


UNPACKED = [{"path": "/input/items/1", "amount": 1}, {"path": "/input/items/3", "amount": 1}]


# --- Writing ---------------------------------------------------------------------------------------------------


def write(folder: Path, kind: str, name: str, source: str, req: dict, expected: dict) -> None:
    layer = "problem_definition_evaluation" if "solution" in req else "problem_definition_input"
    document = {"kind": kind, "name": name, "layer": layer, "source": source, "request": req, "expected": expected}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.json").write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8", newline="\n")


def case(home: Path, name: str, source: str, req: dict, expected: dict) -> None:
    """A base's or a part's case, in its own cases/ folder."""
    write(home / "cases", "PackageCaseFile", name, source, req, expected)


def combination(name: str, source: str, req: dict, expected: dict) -> None:
    """A combination case of the lock, in combinations/ beside it."""
    write(LOCK / "combinations", "ProblemDefinitionCaseFile", name, source, req, expected)


# --- The base: no part selected --------------------------------------------------------------------------------

case(BASE, "valid-input", "An input with no selection and no solution: accepted", request(PLAIN), accepted())

case(BASE, "input-breaks-schema", "An item with a negative weight",
     request(changed(PLAIN, lambda p: p["items"][0].update(weight=-1))),
     refused(iss("INVALID_DATA", "/input/items/0/weight")))

case(BASE, "unsupported-selection", "A constraint the definition does not have",
     request(PLAIN, constraints=[hard("fragile_items")]),
     refused(iss("UNSUPPORTED_SELECTION", "/constraints/0/id")))

case(BASE, "duplicate-item-id", "Two items share an ID",
     request(changed(PLAIN, lambda p: p["items"][1].update(id="a"))),
     refused(iss("DUPLICATE_ID", "/input/items/1/id")))

case(BASE, "two-bins", "Every item packed in two bins: 6 + 4 and 5 + 3 kg",
     request(PLAIN, solution=PLAN), accepted(base_metrics(2, 18, 10, 0)))

case(BASE, "items-unpacked", "One bin holds a and c; b and d are in no bin",
     request(PLAIN, solution=ONE_BIN), accepted(base_metrics(1, 10, 10, 2)))

case(BASE, "no-items", "Nothing to pack: no bins",
     request(changed(PLAIN, lambda p: p.update(items=[])), solution={"bins": []}), accepted(base_metrics(0, 0, 0, 0)))

case(BASE, "unknown-item", "A bin names an item the input lacks",
     request(PLAIN, solution={"bins": [{"items": ["a", "z"]}]}),
     refused(iss("UNKNOWN_REFERENCE", "/solution/bins/0/items/1", "known_ids_only")))

case(BASE, "item-packed-twice", "Item a in two bins",
     request(PLAIN, solution={"bins": [{"items": ["a", "c"]}, {"items": ["a", "b"]}]}),
     refused(iss("RULE_BROKEN", "/solution/bins/1/items/0", "each_item_at_most_once")))

# --- The objective parts ---------------------------------------------------------------------------------------

case(part("objectives", "minimize_bins_used"), "bins-counted", "Two bins: the metric bins_used is 2",
     request(PLAIN, [MIN_BINS], solution=PLAN), accepted([metric("bins_used", 2)]))

case(part("objectives", "minimize_bins_used"), "scale-not-positive", "A scale of 0, which its schema refuses",
     request(PLAIN, [{"id": "minimize_bins_used", "weight": 1, "parameters": {"scale": 0}}]),
     refused(iss("UNSUPPORTED_SELECTION", "/objectives/0/parameters/scale")))

case(part("objectives", "maximize_packed_weight"), "weight-packed", "One bin of 6 + 4 kg: packed_weight is 10",
     request(PLAIN, [{"id": "maximize_packed_weight", "weight": 1, "parameters": {"scale": 1}}], solution=ONE_BIN),
     accepted([metric("packed_weight", 10)]))

# --- The constraint parts --------------------------------------------------------------------------------------

case(part("constraints", "bin_capacity"), "bin-over-capacity",
     "Bin 0 holds 11 kg of a 10 kg capacity; bin_capacity soft at weight 2, its penalty the excess",
     request(PLAIN, constraints=[soft("bin_capacity", 2)], solution={"bins": [{"items": ["a", "b"]}, {"items": ["c", "d"]}]}),
     accepted(constraints=[con("bin_capacity", 1, 1, [{"path": "/solution/bins/0", "amount": 1}])]))

ALL_PACKED = part("constraints", "all_items_packed")
case(ALL_PACKED, "penalty-missing-when-soft", "A soft all_items_packed with an item that has no penalty",
     request(changed(PRICED, lambda p: p["items"][2].pop("unpackedPenalty")), constraints=[soft("all_items_packed", 1)]),
     refused(iss("MISSING_REQUIRED_DATA", "/input/items/2/unpackedPenalty")))

case(ALL_PACKED, "items-unpacked-soft", "b and d unpacked, all_items_packed soft at weight 1: penalty 5 + 2",
     request(PRICED, constraints=[soft("all_items_packed", 1)], solution=ONE_BIN),
     accepted([metric("unpacked_penalty", 7)], [con("all_items_packed", 2, 7, UNPACKED)]))

case(ALL_PACKED, "items-unpacked-hard", "b and d unpacked, all_items_packed hard: violated, with no penalty",
     request(PRICED, constraints=[hard("all_items_packed")], solution=ONE_BIN),
     accepted([metric("unpacked_penalty", 7)], [con("all_items_packed", 2, None, UNPACKED)]))

case(ALL_PACKED, "currency-absent", "No currency: penalties in one unnamed unit",
     request(changed(PRICED, lambda p: p.pop("currency")), constraints=[soft("all_items_packed", 1)], solution=ONE_BIN),
     accepted([metric("unpacked_penalty", 7)], [con("all_items_packed", 2, 7, UNPACKED)]))

case(ALL_PACKED, "penalty-absent", "d has no penalty and is unpacked: it counts 0 in unpacked_penalty",
     request(changed(PRICED, lambda p: p["items"][3].pop("unpackedPenalty")), constraints=[hard("all_items_packed")],
             solution=ONE_BIN),
     accepted([metric("unpacked_penalty", 5)], [con("all_items_packed", 2, None, UNPACKED)]))

MAX_BINS = part("constraints", "max_bins")
THREE_BINS = {"bins": [{"items": ["a"]}, {"items": ["b"]}, {"items": ["c", "d"]}]}
case(MAX_BINS, "max-bins-exceeded", "Three bins with max_bins limit 2: one over, located at the list of bins",
     request(PLAIN, constraints=[hard("max_bins", limit=2)], solution=THREE_BINS),
     accepted(constraints=[con("max_bins", 1, None, [{"path": "/solution/bins", "amount": 1}])]))

case(MAX_BINS, "max-bins-without-limit", "max_bins without its limit, which has no default",
     request(PLAIN, constraints=[hard("max_bins")]),
     refused(iss("UNSUPPORTED_SELECTION", "/constraints/0/parameters/limit")))

# --- The lock's combination cases: the whole response ----------------------------------------------------------


def whole(combined, metrics, constraints):
    return {"valid": True, "combinedObjective": combined, "metrics": metrics, "constraints": constraints, "issues": []}


def all_metrics(bins, packed, max_load, unpacked, penalty):
    return base_metrics(bins, packed, max_load, unpacked) + [metric("unpacked_penalty", penalty)]


combination("every-constraint-hard", "Two bins, every item packed, every constraint hard: the combined objective is "
            "the number of bins",
            request(PRICED, [MIN_BINS], ALL_HARD, PLAN),
            whole(2, all_metrics(2, 18, 10, 0, 0),
                  [con("bin_capacity", 0, None, []), con("all_items_packed", 0, None, []), con("max_bins", 0, None, [])]))

combination("too-many-bins", "Three bins with max_bins limit 2; both objectives with scales: 3/2 - 18/18",
            request(PRICED, [{"id": "minimize_bins_used", "weight": 1, "parameters": {"scale": 2}},
                             {"id": "maximize_packed_weight", "weight": 1, "parameters": {"scale": 18}}],
                    [hard("max_bins", limit=2)], THREE_BINS),
            whole(0.5, all_metrics(3, 18, 7, 0, 0), [con("max_bins", 1, None, [{"path": "/solution/bins", "amount": 1}])]))

combination("soft-penalties", "Bin 0 over capacity by 1 kg and d unpacked, both soft: 2 bins + 2 x 1 kg + 1 x 2 EUR",
            request(PRICED, [MIN_BINS], [soft("bin_capacity", 2), soft("all_items_packed", 1)],
                    {"bins": [{"items": ["a", "b"]}, {"items": ["c"]}]}),
            whole(6, all_metrics(2, 15, 11, 1, 2),
                  [con("bin_capacity", 1, 1, [{"path": "/solution/bins/0", "amount": 1}]),
                   con("all_items_packed", 1, 2, [{"path": "/input/items/3", "amount": 1}])]))

combination("ranked", "Pack every item first, then use few bins: all_items_packed soft at rank 1, its penalty 5 + 2; "
            "minimize_bins_used at rank 2, 1 bin. It applies only to a server that lists lexicographic in its "
            "combinedObjectiveForms",
            request(PRICED, [{"id": "minimize_bins_used", "weight": 1, "parameters": {"scale": 1}, "rank": 2,
                              "resolution": 1}],
                    [{**soft("all_items_packed", 1), "rank": 1}, hard("bin_capacity")], ONE_BIN),
            whole([7, 1], all_metrics(1, 10, 10, 2, 7),
                  [con("all_items_packed", 2, 7, UNPACKED), con("bin_capacity", 0, None, [])]))

combination("nothing-to-pack", "Nothing to pack: no bins, every constraint kept",
            request(changed(PRICED, lambda p: p.update(items=[])), [MIN_BINS], ALL_HARD, {"bins": []}),
            whole(0, all_metrics(0, 0, 0, 0, 0),
                  [con("bin_capacity", 0, None, []), con("all_items_packed", 0, None, []), con("max_bins", 0, None, [])]))

print("cases written")

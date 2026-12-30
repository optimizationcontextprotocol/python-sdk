"""Write the documents of com.example/bin-packing 0.1.0, the example vendor Problem Definition the guide "Create a
Problem Definition" walks through: its base, one part per constraint and per objective, and the lock that pins them.
Write the modules (base.py, each part's measure.py) and the cases (make_cases.py) first.

    uv run python build.py              write base.json, each part's document and lock.json (needs the OCP Python SDK)
    uv run ocp-definition seal          fill in every digest: modules, cases, pins and the assembler
    uv run ocp-definition assemble      build the package beside the lock: definition.json, evaluator.py, cases/

The digests are left empty here (None, and no cases listed): `ocp-definition seal` fills them in from the files.
"""

from pathlib import Path

from ocp_sdk.assembly import write_json
from ocp_sdk.authoring import input_field, with_vendor_data

ID = "com.example/bin-packing"
VERSION = "0.1.0"
TITLE = "One-dimensional bin packing with identical bins"
HOME = Path(__file__).resolve().parent / "com.example" / "bin-packing"
BASE = {"id": ID, "version": f"^{VERSION}"}  # the base versions each part is written for

ITEM_ID = {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"}
AMOUNT = {"type": "number", "minimum": 0}
CURRENCY = {"fromInput": "/currency"}
EXACT = {"relative": 0, "absolute": 0}
NO_PARAMETERS = {"type": "object", "maxProperties": 0}


def obj(properties: dict, required: list) -> dict:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


def module(path: str) -> dict:
    return {"path": path, "digest": None, "runtime": "python3-stdlib"}


def part_input(fields=(), requires=(), requires_when_soft=()) -> dict:
    return {"fields": list(fields), "vendorData": [], "requires": list(requires),
            "requiresWhenSoft": list(requires_when_soft)}


# --- The base: what every request has, the solution, the rules and the metrics ----------------------------------

INPUT_SCHEMA = with_vendor_data({
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    **obj({
        "binCapacity": {"type": "number", "exclusiveMinimum": 0},
        "items": {"type": "array", "items": obj({"id": ITEM_ID, "weight": AMOUNT}, ["id", "weight"])},
    }, ["binCapacity", "items"]),
})

SOLUTION_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    **obj({
        "bins": {"type": "array", "items": obj({
            "items": {"type": "array", "minItems": 1, "items": ITEM_ID},
        }, ["items"])},
    }, ["bins"]),
}

BASE_DOCUMENT = {
    "kind": "BasePackage",
    "id": ID,
    "version": VERSION,
    "title": TITLE,
    "inputSchema": INPUT_SCHEMA,
    "solutionSchema": SOLUTION_SCHEMA,
    "inputFields": [
        input_field("/binCapacity", "The most weight one bin holds. Every bin is the same; bins are unlimited in "
                    "number unless max_bins is selected.", "kg"),
        input_field("/items", "The items to pack.", None, when_empty="Nothing to pack: the solution has no bins."),
        input_field("/items/-/id", "The item's ID, unique among items.", None),
        input_field("/items/-/weight", "The weight the item adds to its bin's load.", "kg"),
    ],
    "solutionFields": [
        {"path": "/bins/-/items", "description": "The IDs of the items packed in the bin. A bin with no items is not "
         "used and is not listed; the order of bins and of items carries no meaning.", "unit": None},
    ],
    "issueCodes": [],
    "rules": [
        {"id": "known_ids_only", "kind": "validity", "fields": [],
         "description": "Bins name only items in the input."},
        {"id": "each_item_at_most_once", "kind": "validity", "fields": [],
         "description": "An item is in at most one bin, once. An item in no bin is unpacked, which the constraint "
         "all_items_packed measures."},
    ],
    "metrics": [
        {"id": "bins_used", "unit": "1", "description": "The number of bins in the solution.", "tolerance": EXACT},
        {"id": "packed_weight", "unit": "kg", "description": "The sum of the weights of the items in some bin."},
        {"id": "max_bin_load", "unit": "kg",
         "description": "The largest load of any bin, the sum of its items' weights; 0 when there are no bins."},
        {"id": "unpacked_items", "unit": "1", "description": "The number of items in no bin.", "tolerance": EXACT},
    ],
    "combinedObjectiveForms": [
        {"form": "weighted_sum", "value": "number",
         "description": "The sum over selected objectives of weight times value divided by scale, negated for "
         "maximize_packed_weight, plus the sum over soft instances of weight times penalty."},
        {"form": "lexicographic", "value": "ordered_list",
         "description": "Core's ranked form, for a selection that gives its objectives and soft instances ranks, a "
         "lower rank counting first. An objective's value is rounded down to its bucket, floor(value / resolution) "
         "times the resolution, a value within Core's numeric tolerance of a bucket edge counting as on that edge; "
         "then negated when maximized; its term is its weight times that, divided by its "
         "scale. A soft instance's term is its weight times its penalty. The value lists each rank's sum of terms, "
         "one item per rank used, the lowest rank first, compared item by item."},
    ],
    "openEnums": [],
    "module": module("base.py"),
    "cases": [],
    "tolerance": {"relative": 1e-9, "absolute": 1e-6},
    "extensions": {},
}


# --- The objectives: each a part whose metric the base computes ------------------------------------------------


def objective(direction: str, metric: str, unit: str, what: str) -> dict:
    return {
        "kind": "ObjectivePackage",
        "id": f"{direction}_{metric}",
        "version": VERSION,
        "base": BASE,
        "metric": metric,
        "direction": direction,
        "parametersSchema": {"type": "object", "properties": {"scale": {"type": "number", "exclusiveMinimum": 0,
                             "default": 1}}, "additionalProperties": False},
        "parameterFields": [{"name": "scale", "unit": unit, "whenAbsent": None,
                             "description": f"What the combined objective divides {what} by. Recommended when both "
                             "objectives are selected: the value of a plan the client already has."}],
        "input": part_input(),
        "inputFields": [],
        "issueCodes": [],
        "metrics": [],
        "module": None,  # the base computes the metric, and there is nothing of its own to check
        "cases": [],
        "extensions": {},
    }


OBJECTIVES = [
    objective("minimize", "bins_used", "1", "the number of bins"),
    objective("maximize", "packed_weight", "kg", "the packed weight"),
]


# --- The constraints: each a part with the module that measures it ---------------------------------------------


def constraint(cid: str, input: dict, inputFields: list, metrics: list, **declaration) -> dict:
    return {
        "kind": "ConstraintPackage",
        "id": cid,
        "version": VERSION,
        "base": BASE,
        **declaration,
        "input": input,
        "inputFields": inputFields,
        "issueCodes": [],
        "metrics": metrics,
        "module": module("measure.py"),
        "cases": [],
        "extensions": {},
    }


CONSTRAINTS = [
    constraint(
        "bin_capacity", unit="kg",
        description="Each bin's load, the sum of its items' weights, is at most binCapacity. The violation is the "
        "sum of the excess over the bins that exceed it by more than satisfiedWithin.",
        parametersSchema=NO_PARAMETERS, parameterFields=[],
        location="A bin over capacity, with the excess.", penalty=None, satisfiedWithin=1e-9,
        input=part_input(), inputFields=[], metrics=[],
    ),
    constraint(
        "all_items_packed", unit="1", penaltyUnit=CURRENCY, tolerance=EXACT,
        description="Every item is in a bin. The violation is the number of items in no bin.",
        parametersSchema=NO_PARAMETERS, parameterFields=[],
        location="An unpacked item, at its item in the input, with amount 1.",
        penalty="The sum of the unpacked items' unpackedPenalty, in the input's currency.", satisfiedWithin=0,
        # The penalties and their currency are this part's own fields: no other part reads them.
        input=part_input(fields=[{"path": "/currency", "schema": {"type": "string", "pattern": "^[A-Z]{3}$"}},
                                 {"path": "/items/-/unpackedPenalty", "schema": AMOUNT}]),
        inputFields=[
            input_field("/currency", "The ISO 4217 code of the currency that unpacked-item penalties are in.", None,
                        when_absent="The penalties are in one unnamed unit, the same for every item."),
            input_field("/items/-/unpackedPenalty", "What leaving the item out of every bin costs.", CURRENCY,
                        required_when_soft=["all_items_packed"],
                        when_absent="0: leaving the item unpacked costs nothing. A soft all_items_packed requires a "
                        "penalty on every item."),
        ],
        metrics=[{"id": "unpacked_penalty", "unit": CURRENCY,
                  "description": "The sum of the unpacked items' penalties; an absent penalty counts 0."}],
    ),
    constraint(
        "max_bins", unit="1", tolerance=EXACT,
        description="The solution uses at most `limit` bins. The violation is the number of bins over the limit.",
        parametersSchema={"type": "object", "properties": {"limit": {"type": "integer", "minimum": 0}},
                          "required": ["limit"], "additionalProperties": False},
        parameterFields=[{"name": "limit", "unit": "1", "whenAbsent": None,
                          "description": "The most bins the solution may use. Required: there is no default."}],
        location="The plan as a whole: the list of bins, /solution/bins, with the number of bins over the limit.",
        penalty=None, satisfiedWithin=0,
        input=part_input(), inputFields=[], metrics=[],
    ),
]


# --- The lock: the definition, one exact version of the base and of each part ----------------------------------


def pin(document: dict) -> dict:
    return {"id": document["id"], "version": document["version"], "digest": None}


LOCK = {
    "kind": "ProblemDefinitionLock",
    "id": ID,
    "version": VERSION,
    "title": TITLE,
    "assembler": None,
    "base": pin(BASE_DOCUMENT),
    "constraints": [pin(c) for c in CONSTRAINTS],
    "objectives": [pin(o) for o in OBJECTIVES],
    "parts": [],
    "cases": [],
    "extensions": {},
}

if __name__ == "__main__":
    write_json(HOME / "base" / VERSION / "base.json", BASE_DOCUMENT)
    for document in OBJECTIVES:
        write_json(HOME / "objectives" / document["id"] / VERSION / "objective.json", document)
    for document in CONSTRAINTS:
        write_json(HOME / "constraints" / document["id"] / VERSION / "constraint.json", document)
    write_json(HOME / VERSION / "lock.json", LOCK)
    print(f"wrote the base, {len(OBJECTIVES)} objective parts, {len(CONSTRAINTS)} constraint parts and the lock of "
          f"{ID} {VERSION}; next: ocp-definition seal, then ocp-definition assemble")

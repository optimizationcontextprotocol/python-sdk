"""io.optimizationcontextprotocol/assembler 0.2.1: builds a Problem Definition's package from its lock, and runs
inside every Evaluator it builds. Python standard library only, one file: a lock pins it by the SHA-256 of these
bytes (`assembler.digest`), so the same lock always builds the same package, and every assembled Evaluator runs
exactly this code to check a request and combine its objectives.

Where the specification's pages and this file disagree, the pages govern, and this
version is a bug, fixed by a new version of the assembler.

What it does is specified in the specification's Problem Definitions page, sections "Assembly" (the package it
builds, field by field) and "Modules" (the interface of the `python3-stdlib` runtime: the functions a base's and
a part's module define, the dicts they are given, the globals and the view they get). scripts/packages.py finds
the documents of a lock on disk and calls build(); nothing here knows any problem.

  build(lock, documents, sources, cases, assembler_source) -> {file name: text}
      definition.json, evaluator.py and cases/{name}.json, as the specification's "Assembly" gives them.
  Assembly(lock, documents, modules).evaluate(request) -> EvaluatorResponse
      the Evaluator's contract: one EvaluatorRequest in, one EvaluatorResponse out.

The module interface of the runtime `python3-stdlib` (every function is optional unless marked; a part module
finds its base's module under the global name `base`):

  base module
    check_input(input) -> (issues, view)                   REQUIRED. view is None when nothing can read the input
    check_selection(view, objectives, instances) -> issues  checks of the whole selection
    check_solution(view, solution) -> issues                REQUIRED. the rules; binds the solution to the view
    METRICS = {id: fn(view, parameters) -> {"value", "reason"}}   REQUIRED, may be empty

  constraint part module
    check_input(view) -> issues                             the fields the part adds; only when it is selected
    check_parameters(view, parameters, path) -> issues      the parameters as sent, before defaults are filled in
    check_instance(view, instance, path) -> issues
    check_selection(view, instances) -> issues              once, when an item of the part passed its own checks
    check_needed_data(view, instances) -> issues            the same
    measure(view, parameters) -> {"violation", "locations"} REQUIRED
    penalty(view, parameters, measured) -> number           a soft instance's penalty; without it, the violation
    METRICS = {...}                                         REQUIRED, may be empty

  objective part module: as a constraint part, without measure and penalty: an objective's value is always its
  metric's, which every result reports. A part without a module has none of these.

  An applied objective, as check_selection and check_instance get it: {"kind": "objective", "id", "weight",
  "parameters" (defaults filled in), "rank", "resolution" (None without ranks), "selection" (the item as sent)}.
  A constraint instance: {"kind": "constraint", "id", "instanceId", "hardness", "weight" (None when hard),
  "rank" (None without one), "parameters" (defaults filled in), "selection"}.

Checking follows Validate's two steps. First Selection's rules, which read no input: an unknown ID, a repeated
objective or instance ID, ranks and resolutions, and a rank on a hard instance, which breaks Core's schema. A
request with an unknown ID or a hard instance's rank gets those issues and no others: none of the definition's
checks run, as a server runs none on a request whose selection fails its first step (parameters their schema
refuses are never sent to an Evaluator). Otherwise the definition's checks follow, and every issue is listed:
  1. the input: the base's check_input, then check_input of every selected part, objectives first, each in the
     lock's order;
  2. the selection, item by item in the request's order (a repeated item is left out): the part's
     check_parameters and, when it finds nothing, check_instance; then the whole selection: the base's
     check_selection, then each selected part's;
  3. the data the selection needs: first what the declarations require, MISSING_REQUIRED_DATA at every item an
     input field's path reaches that lacks the field, for each field a selected objective or constraint names in
     its `requiredBy`, or a constraint selected soft in its `requiredWhenSoft` (an open enum value there is left
     to the part's module); then each selected part's check_needed_data, whose issue at a place already reported
     takes that place, so that each place is reported once, and its vendor data keys required when read, in the
     lock's order.
A check that needs a value that failed is skipped: with no view, every function that takes the view; an item
whose own checks found issues, the checks after them. With no issues and a solution: the base's check_solution
(the rules); with none of those, the solution is measured: every metric of the base and of every pinned part,
each selected constraint instance, and the combined objective, `lexicographic` when the selection has ranks and
`weighted_sum` when it has none. When a selected objective's metric has no value (null, with its reason), the
combined objective is null too: nothing stands in for the missing value.

Changes from 0.1.0: the refusal of a field a selection requires is derived from the declarations (step 3), and a
selected objective whose metric is null gives a null combined objective instead of an error.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from decimal import Decimal
from fractions import Fraction

ID = "io.optimizationcontextprotocol/assembler"
VERSION = "0.2.1"
RUNTIME = "python3-stdlib"
SITE = "https://optimizationcontextprotocol.io/problems"
CORE_FORMS = ("weighted_sum", "lexicographic")
SELECTION_SCHEMA_PATH = re.compile(r"^/(objectives|constraints)/[0-9]+/(id|parameters(/.*)?)$")
EDGE = Fraction(1, 10**9)  # Core's numeric tolerance at a bucket edge, relative (problem-definitions.mdx, "Tolerances")


# --- RFC 8785 and SHA-256 ------------------------------------------------------------------------------------


def _number(value) -> str:
    """A number as ECMAScript's Number.prototype.toString writes it (RFC 8785, section 3.2.2.3): the shortest
    decimal that reads back as the same IEEE 754 double."""
    if isinstance(value, bool):
        raise TypeError("a boolean is not a number")
    if isinstance(value, int):
        as_float = float(value)
        if int(as_float) != value:
            raise ValueError(f"{value} cannot be represented exactly as an IEEE 754 double (RFC 7493)")
        value = as_float
    if math.isnan(value) or math.isinf(value):
        raise ValueError("NaN and the infinities have no JSON form")
    if value == 0:
        return "0"  # also -0
    sign = "-" if value < 0 else ""
    # repr gives the shortest digits that round-trip; normalize() drops trailing zeros. value = 0.digits x 10^n.
    _, digit_tuple, exp = Decimal(repr(abs(value))).normalize().as_tuple()
    digits = "".join(map(str, digit_tuple))
    k = len(digits)
    n = k + exp
    if k <= n <= 21:
        out = digits + "0" * (n - k)
    elif 0 < n <= 21:
        out = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        out = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        out = digits[0] + ("." + digits[1:] if k > 1 else "") + "e" + ("+" if e >= 0 else "-") + str(abs(e))
    return sign + out


_ESCAPES = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def _string(value: str) -> str:
    out = ['"']
    for ch in value:
        if ch in _ESCAPES:
            out.append(_ESCAPES[ch])
        elif ord(ch) < 0x20:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def canonical(value) -> str:
    """The RFC 8785 (JSON Canonicalization Scheme) form of a JSON value, as text."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return _number(value)
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(canonical(v) for v in value) + "]"
    if isinstance(value, dict):
        for k in value:
            if not isinstance(k, str):
                raise TypeError("object member names are strings")
        names = sorted(value, key=utf16)
        return "{" + ",".join(_string(k) + ":" + canonical(value[k]) for k in names) + "}"
    raise TypeError(f"not a JSON value: {type(value).__name__}")


def utf16(text: str) -> bytes:
    """A string's UTF-16 code units, big-endian: the order RFC 8785 sorts member names in."""
    return text.encode("utf-16-be")


def digest(value) -> dict:
    """A Core `Digest` of a JSON document: the SHA-256 of its RFC 8785 form."""
    return {"sha256": hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()}


def file_digest(data: bytes) -> dict:
    """A Core `Digest` of a file: the SHA-256 of its exact bytes."""
    return {"sha256": hashlib.sha256(data).hexdigest()}


def dumps(value) -> str:
    """How every JSON file of a package is written: two-space indentation, UTF-8, a final newline."""
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


# --- Building the package --------------------------------------------------------------------------------------


def _parent(schema, path):
    steps = path.strip("/").split("/")
    node = schema
    for step in steps[:-1]:
        node = node["items"] if step == "-" else node["properties"][step]
    return node, steps[-1]


def plain(identifier: str) -> bool:
    return "/" not in identifier


def merged_input_schema(documents: dict) -> dict:
    """The base's input schema with every pinned part's fields added, objectives first, each part in the lock's
    order and its fields in its own order, each as the last property of its parent object. Vendor data keys are
    not added: their schemas apply only when their part is selected."""
    schema = copy.deepcopy(documents["base"]["inputSchema"])
    for doc in documents["objectives"] + documents["constraints"]:
        for add in doc["input"]["fields"]:
            parent, name = _parent(schema, add["path"])
            if name in parent.setdefault("properties", {}):
                raise ValueError(f"{doc['id']} adds {add['path']}, which the base or another part already has")
            parent["properties"][name] = copy.deepcopy(add["schema"])
    return schema


def served_schema(lock: dict, name: str, schema: dict) -> dict:
    """A schema as the definition serves it: `$schema`, then `$id` for a definition with a plain ID, then
    `title` "{id} {version} {name}", then the base's other members in their order."""
    head = {"$schema": schema.get("$schema")}
    if plain(lock["id"]):
        head["$id"] = f"{SITE}/{lock['id']}/{lock['version']}/{name}.json"
    head["title"] = f"{lock['id']} {lock['version']} {name}"
    return {**head, **{k: v for k, v in schema.items() if k not in ("$schema", "$id", "title")}}


CONSTRAINT_KEYS = ["description", "unit", "penaltyUnit", "tolerance", "parametersSchema", "parameterFields",
                   "location", "locationDetailSchema", "penalty", "satisfiedWithin"]


def definition_document(lock: dict, documents: dict) -> dict:
    """definition.json without its `evaluator` and `cases`, which build() fills in."""
    base = documents["base"]
    parts = documents["objectives"] + documents["constraints"]
    forms = {f["form"]: f for f in base["combinedObjectiveForms"]}
    if sorted(forms) != sorted(CORE_FORMS) or len(base["combinedObjectiveForms"]) != 2:
        raise ValueError(f"base {base['id']} {base['version']} must describe weighted_sum and lexicographic, each once")
    fields = copy.deepcopy(base["inputFields"])
    by_path = {f["path"]: f for f in fields}
    for doc in parts:
        for path in doc["input"]["requires"]:
            by_path[path]["requiredBy"].append(doc["id"])
        for path in doc["input"]["requiresWhenSoft"]:
            by_path[path]["requiredWhenSoft"].append(doc["id"])
    for doc in parts:
        for f in doc["inputFields"]:
            if f["path"] in by_path:
                raise ValueError(f"{doc['id']} declares the input field {f['path']}, which is already declared")
            fields.append(copy.deepcopy(f))
            by_path[f["path"]] = fields[-1]
    issue_codes = list(base["issueCodes"])
    for doc in parts:
        for code in doc["issueCodes"]:
            if any(c["code"] == code["code"] for c in issue_codes):
                raise ValueError(f"{doc['id']} adds the issue code {code['code']}, which is already declared")
            issue_codes.append(code)
    def defined_by(kind, doc):
        return {"kind": kind, "id": doc["id"], "version": doc["version"]}

    metrics = [{**m, "definedBy": defined_by("base", base)} for m in base["metrics"]] + \
        [{**m, "definedBy": defined_by(kind, d)} for kind in ("objective", "constraint")
         for d in documents[kind + "s"] for m in d["metrics"]]
    if len({m["id"] for m in metrics}) != len(metrics):
        raise ValueError("two pinned packages define one metric")
    vendor_data = []
    for doc in parts:
        for vd in doc["input"]["vendorData"]:
            if any(x["key"] == vd["key"] and x["at"] == vd["at"] for x in vendor_data):
                raise ValueError(f"vendor data key {vd['key']} at {vd['at']} is declared twice")
            vendor_data.append({"key": vd["key"], "at": vd["at"], "definition": vd["definition"],
                                "schema": vd["schema"], "readBy": [doc["id"]],
                                "requiredWhenRead": vd["requiredWhenRead"]})
    return {
        "kind": "ProblemDefinition",
        "id": lock["id"],
        "version": lock["version"],
        "title": lock["title"],
        "lock": {"path": "lock.json", "digest": digest(lock)},
        "inputSchema": served_schema(lock, "input", merged_input_schema(documents)),
        "solutionSchema": served_schema(lock, "solution", base["solutionSchema"]),
        "inputFields": fields,
        "solutionFields": base["solutionFields"],
        "issueCodes": issue_codes,
        "rules": base["rules"],
        "metrics": metrics,
        "objectives": [{"id": d["id"], **{k: d[k] for k in ("metric", "direction", "parametersSchema", "parameterFields")},
                        "definedBy": defined_by("objective", d)} for d in documents["objectives"]],
        "constraints": [{"id": d["id"], **{k: d[k] for k in CONSTRAINT_KEYS if k in d},
                         "definedBy": defined_by("constraint", d)} for d in documents["constraints"]],
        "combinedObjective": forms["weighted_sum"],
        "combinedObjectiveForms": list(base["combinedObjectiveForms"]),
        "vendorData": vendor_data,
        "openEnums": base["openEnums"],
        "evaluator": None,
        "cases": [],
        "tolerance": base["tolerance"],
    }


EVALUATOR = '''"""The reference Evaluator of {id} {version}, built from its lock (SHA-256 of its RFC 8785 form:
{lock_digest}) by {assembler} {assembler_version}. Do not edit: change the base or a part, and build again.

Reads one EvaluatorRequest as JSON on standard input and writes one EvaluatorResponse on standard output.
Python standard library only.
"""

import hashlib
import json
import sys
import types

LOCK = json.loads({lock})
DOCUMENTS = json.loads({documents})
SOURCES = {sources}
ASSEMBLER = {assembler_source}


def _module(name, source, inject):
    module = types.ModuleType(name)
    module.__dict__.update(inject)
    sys.modules[name] = module
    exec(compile(source, f"<{{name}}>", "exec"), module.__dict__)
    return module


def _checked(name, source, pinned):
    if hashlib.sha256(source.encode("utf-8")).hexdigest() != pinned["sha256"]:
        raise SystemExit(f"{{name}}: does not match its digest")
    return source


_assembler = _module("ocp_assembler", _checked("the assembler", ASSEMBLER, LOCK["assembler"]["digest"]), {{}})
_base = _module("ocp_base", _checked("base", SOURCES["base"], DOCUMENTS["base"]["module"]["digest"]), {{}})
_modules = {{"base": _base}}
for _kind, _docs in (("objective", DOCUMENTS["objectives"]), ("constraint", DOCUMENTS["constraints"])):
    for _doc in _docs:
        _key = f"{{_kind}}:{{_doc['id']}}"
        if _doc["module"] is None:
            _modules[(_kind, _doc["id"])] = None
        else:
            _source = _checked(_key, SOURCES[_key], _doc["module"]["digest"])
            _modules[(_kind, _doc["id"])] = _module(f"ocp_{{_kind}}_{{_doc['id']}}", _source, {{"base": _base}})
evaluate = _assembler.Assembly(LOCK, DOCUMENTS, _modules).evaluate

if __name__ == "__main__":
    json.dump(evaluate(json.load(sys.stdin)), sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\\n")
'''


def evaluator_text(lock: dict, documents: dict, sources: dict, assembler_source: str) -> str:
    """evaluator.py: this file, the lock, the documents and every module's source, each checked against its
    digest when the Evaluator starts."""
    ordered = {"base": sources["base"]}
    for kind in ("objective", "constraint"):
        for doc in documents[kind + "s"]:
            if doc["module"] is not None:
                ordered[f"{kind}:{doc['id']}"] = sources[f"{kind}:{doc['id']}"]
    return EVALUATOR.format(
        id=lock["id"], version=lock["version"], lock_digest=digest(lock)["sha256"],
        assembler=lock["assembler"]["id"], assembler_version=lock["assembler"]["version"],
        lock=json.dumps(json.dumps(lock, ensure_ascii=False), ensure_ascii=False),
        documents=json.dumps(json.dumps(documents, ensure_ascii=False), ensure_ascii=False),
        sources=json.dumps(ordered, ensure_ascii=False, indent=1),
        assembler_source=json.dumps(assembler_source, ensure_ascii=False),
    )


def schema_case(case: dict) -> bool:
    """A case whose request breaks a schema: it expects INVALID_DATA, which only a schema check reports, or
    UNSUPPORTED_SELECTION at an unknown ID or inside an item's parameters. Its request fails Validate's first
    step, so none of the definition's checks answer it, and the Evaluator is not run on it (the Evaluator's
    contract)."""
    return any(i["code"] == "INVALID_DATA" or
               (i["code"] == "UNSUPPORTED_SELECTION" and SELECTION_SCHEMA_PATH.match(i["path"]))
               for i in case["expected"]["issues"])


def check_pin(lock: dict) -> None:
    """The lock pins this assembler."""
    pinned = lock["assembler"]
    if (pinned["id"], pinned["version"]) != (ID, VERSION):
        raise ValueError(f"the lock pins the assembler {pinned['id']} {pinned['version']}, not {ID} {VERSION}")


def build(lock: dict, documents: dict, sources: dict, cases: list, assembler_source: str) -> dict:
    """The package's files, {name: text}. `cases` lists (package, file name, case) in order: each base's and
    part's case, the base first, then each objective part and each constraint part in the lock's order, each
    part's cases in its own order; then each of the lock's combination cases. `package` is
    {"kind", "id", "version"} of the base, the part, or the lock."""
    check_pin(lock)
    if file_digest(assembler_source.encode("utf-8")) != lock["assembler"]["digest"]:
        raise ValueError("the assembler's source does not match the lock's assembler digest")
    for doc in [documents["base"], *documents["objectives"], *documents["constraints"]]:
        if doc.get("module") and doc["module"]["runtime"] != RUNTIME:
            raise ValueError(f"{doc['id']}: unknown module runtime {doc['module']['runtime']}")
    definition = definition_document(lock, documents)
    source = evaluator_text(lock, documents, sources, assembler_source)
    namespace = {"__name__": "ocp_bundle"}
    exec(compile(source, "<evaluator.py>", "exec"), namespace)
    evaluate = namespace["evaluate"]
    files, seen = {}, set()
    for package, name, case in cases:
        if name in seen:
            raise ValueError(f"two cases named {name}")
        seen.add(name)
        if package["kind"] == "lock":
            expected = case["expected"]
        elif schema_case(case):
            expected = {"valid": False, "combinedObjective": None, "metrics": [], "constraints": [],
                        "issues": case["expected"]["issues"]}
        else:
            expected = evaluate(json.loads(json.dumps(case["request"])))
        if package["kind"] != "lock" and "infeasible" in case["expected"]:
            expected = {**expected, "infeasible": case["expected"]["infeasible"]}  # the case's statement, kept
        files[f"cases/{name}"] = dumps({"kind": "ProblemDefinitionCaseFile", "name": case["name"],
                                        "layer": case["layer"], "source": case["source"], "package": package,
                                        "request": case["request"], "expected": expected})
    definition["evaluator"] = {"path": "evaluator.py", "digest": file_digest(source.encode("utf-8")),
                               "command": ["python3", "evaluator.py"]}
    definition["cases"] = sorted(({"path": name, "digest": file_digest(text.encode("utf-8")),
                                   "layer": json.loads(text)["layer"]} for name, text in files.items()),
                                 key=lambda c: c["path"])
    files["evaluator.py"] = source
    files["definition.json"] = dumps(definition)
    return files


# --- Running: the assembled Evaluator --------------------------------------------------------------------------


def issue(code, path, message, rule=None):
    found = {"code": code, "path": path, "message": message}
    if rule:
        found["rule"] = rule
    return found


def defaults(schema):
    """The top-level defaults a parameters schema gives."""
    if not isinstance(schema, dict):
        return {}
    return {k: v["default"] for k, v in schema.get("properties", {}).items() if isinstance(v, dict) and "default" in v}


def pointer_token(text: str) -> str:
    return text.replace("~", "~0").replace("/", "~1")


def objects_at(value, at: str, here: str = "/input"):
    """(path, object) for each object a pointer with `-` for every array item names in the input."""
    steps = [s for s in at.split("/")[1:]] if at else []

    def walk(node, rest, path):
        if not rest:
            if isinstance(node, dict):
                yield path, node
            return
        step, tail = rest[0], rest[1:]
        if step == "-":
            if isinstance(node, list):
                for i, item in enumerate(node):
                    yield from walk(item, tail, f"{path}/{i}")
        elif isinstance(node, dict) and step in node:
            yield from walk(node[step], tail, f"{path}/{step}")

    yield from walk(value, steps, here)


class Assembly:
    def __init__(self, lock, documents, modules):
        """lock: the ProblemDefinitionLock. documents: {"base": doc, "objectives": [doc], "constraints": [doc]}
        in the lock's order. modules: {"base": module, ("objective", id): module or None, ("constraint", id): module}."""
        check_pin(lock)
        self.lock = lock
        self.docs = documents
        self.base = modules["base"]
        self.part = {}
        self.doc = {}
        for kind in ("objective", "constraint"):
            for d in documents[kind + "s"]:
                self.part[(kind, d["id"])] = modules[(kind, d["id"])]
                self.doc[(kind, d["id"])] = d
        self.metrics = []
        for doc, module in [(documents["base"], self.base),
                            *[(d, self.part[("objective", d["id"])]) for d in documents["objectives"]],
                            *[(d, self.part[("constraint", d["id"])]) for d in documents["constraints"]]]:
            for m in doc.get("metrics", []):
                self.metrics.append((m, module.METRICS[m["id"]]))
        # The optional input fields a selection makes required, as definition.json declares them.
        self.required = [f for f in definition_document(lock, documents)["inputFields"]
                         if f["presence"] == "optional" and (f["requiredBy"] or f["requiredWhenSoft"])]

    def _hook(self, kind, pid, name):
        module = self.part[(kind, pid)]
        return getattr(module, name, None) if module is not None else None

    def _item_issues(self, issues, kind, pid, sent, item, path):
        """Run a selected item's own checks, adding what they find to issues; whether they found anything. An
        item that fails them is left out of the checks after it, which would read its parameters."""
        found = []
        hook = self._hook(kind, pid, "check_parameters")
        if hook:
            found += hook(self._view, sent, f"{path}/parameters")
        hook = self._hook(kind, pid, "check_instance")
        if hook and not found:
            found += hook(self._view, item, path)
        issues += found
        return bool(found)

    def _required_missing(self, value, chosen):
        """MISSING_REQUIRED_DATA at every item an input field's path reaches that lacks the field, for each field a
        selected objective or constraint names in `requiredBy`, or a constraint selected soft in `requiredWhenSoft`:
        the field is required at every item, whatever the selection's parameters. An item whose parent object is
        absent has no place for the field. An open enum value in `requiredBy` is left to the part's module."""
        selected = {pid for (kind, pid), items in chosen.items() if items}
        soft = {pid for (kind, pid), items in chosen.items()
                if kind == "constraint" and any(x["hardness"] == "soft" for x in items)}
        found = []
        for field in self.required:
            names = [n for n in field["requiredBy"] if n in selected]
            names += [f"{n} selected soft" for n in field["requiredWhenSoft"] if n in soft and n not in names]
            if not names:
                continue
            *parents, name = field["path"].split("/")[1:]
            key = name.replace("~1", "/").replace("~0", "~")
            for path, parent in objects_at(value, "/" + "/".join(parents) if parents else ""):
                if key not in parent:
                    found.append(issue("MISSING_REQUIRED_DATA", f"{path}/{name}",
                                       f"{' and '.join(names)} needs {field['path']}"))
        return found

    def _selected(self, objectives, constraints):
        """The pinned parts the request selects, objectives first, each in the lock's order."""
        chosen = {("objective", o["id"]) for o in objectives} | {("constraint", c["id"]) for c in constraints}
        return [key for key in [*[("objective", d["id"]) for d in self.docs["objectives"]],
                                *[("constraint", d["id"]) for d in self.docs["constraints"]]] if key in chosen]

    def selection_rules(self, objectives, constraints, ranked):
        """Selection's rules, which read no input: (issues, whether the request fails the first step, the items
        to check further). An unknown ID, or a rank on a hard instance, which breaks Core's schema, fails it; a
        repeated objective or instance ID is DUPLICATE_ID at the second item, which is left out; a ranked
        selection's missing rank or resolution, and a resolution without ranks, each have one issue."""
        issues, failed, kept, seen_objectives, seen_instances = [], False, [], {}, {}
        for i, o in enumerate(objectives):
            path = f"/objectives/{i}"
            if ("objective", o["id"]) not in self.part:
                issues.append(issue("UNSUPPORTED_SELECTION", f"{path}/id", f"no objective {o['id']}"))
                failed = True
                continue
            if o["id"] in seen_objectives:
                issues.append(issue("DUPLICATE_ID", path, f"{o['id']} is already selected at /objectives/{seen_objectives[o['id']]}"))
                continue
            seen_objectives[o["id"]] = i
            if ranked and ("rank" not in o or "resolution" not in o):
                lacks = " and ".join(name for name in ("rank", "resolution") if name not in o)
                issues.append(issue("UNSUPPORTED_SELECTION", path, f"a ranked selection needs every objective's {lacks}"))
            elif not ranked and "resolution" in o:
                issues.append(issue("UNSUPPORTED_SELECTION", f"{path}/resolution", "a resolution needs a rank"))
            kept.append(("objective", i, o))
        for i, c in enumerate(constraints):
            path = f"/constraints/{i}"
            if ("constraint", c["id"]) not in self.part:
                issues.append(issue("UNSUPPORTED_SELECTION", f"{path}/id", f"no constraint {c['id']}"))
                failed = True
                continue
            instance_id = c.get("instanceId") or c["id"]
            if instance_id in seen_instances:
                issues.append(issue("DUPLICATE_ID", path, f"instance ID {instance_id} is already used by /constraints/{seen_instances[instance_id]}"))
                continue
            seen_instances[instance_id] = i
            soft = c.get("hardness") == "soft"
            if "rank" in c and not soft:
                issues.append(issue("INVALID_DATA", path, "a hard instance has no rank in Core's schema"))
                failed = True
            if ranked and soft and "rank" not in c:
                issues.append(issue("UNSUPPORTED_SELECTION", path, "a ranked selection needs every soft instance's rank"))
            kept.append(("constraint", i, c))
        return issues, failed, kept

    def evaluate(self, request):
        base = self.base
        response = {"valid": False, "combinedObjective": None, "metrics": [], "constraints": [], "issues": []}
        objectives, constraints = request.get("objectives") or [], request.get("constraints") or []
        solution = request.get("solution")
        ranked = any("rank" in o for o in objectives) or any("rank" in c for c in constraints if c.get("hardness") == "soft")

        # The first step: Selection's rules. A request whose selection fails it gets none of the definition's checks.
        issues, failed, kept = self.selection_rules(objectives, constraints, ranked)
        if failed:
            response["issues"] = issues
            return response
        selected = self._selected(objectives, constraints)

        # 1. The input: the base's checks, then each selected part's.
        found, view = base.check_input(request["input"])
        issues, self._view = issues + list(found), view
        if view is not None:
            for kind, pid in selected:
                hook = self._hook(kind, pid, "check_input")
                if hook:
                    issues += hook(view)

        # 2. The selection, item by item, then as a whole.
        applied_objectives, instances = [], []
        for kind, i, item in kept:
            path = f"/{kind}s/{i}"
            sent = item.get("parameters") or {}
            doc = self.doc[(kind, item["id"])]
            if kind == "objective":
                applied = {"kind": "objective", "id": item["id"], "weight": item["weight"],
                           "parameters": {**defaults(doc["parametersSchema"]), **sent},
                           "rank": item.get("rank"), "resolution": item.get("resolution"), "selection": item}
            else:
                applied = {"kind": "constraint", "id": item["id"], "instanceId": item.get("instanceId") or item["id"],
                           "hardness": item.get("hardness"), "weight": item.get("weight"), "rank": item.get("rank"),
                           "parameters": {**defaults(doc["parametersSchema"]), **sent}, "selection": item}
            if view is not None and not self._item_issues(issues, kind, item["id"], sent, applied, path):
                (applied_objectives if kind == "objective" else instances).append(applied)
        chosen = {(kind, pid): [x for x in (applied_objectives if kind == "objective" else instances) if x["id"] == pid]
                  for kind, pid in selected}
        if view is not None:
            if hasattr(base, "check_selection"):
                issues += base.check_selection(view, applied_objectives, instances)
            for kind, pid in selected:
                hook = self._hook(kind, pid, "check_selection")
                if hook and chosen[(kind, pid)]:
                    issues += hook(view, chosen[(kind, pid)])

        # 3. The data the selection needs: what the declarations require, then each part's own checks.
        if view is not None:
            start = len(issues)
            issues += self._required_missing(request["input"], chosen)
            # A place the declarations already refuse is reported once: by the part's own issue, in its words.
            at = {(i["code"], i["path"]): start + n for n, i in enumerate(issues[start:])}
            for kind, pid in selected:
                if not chosen[(kind, pid)]:
                    continue
                hook = self._hook(kind, pid, "check_needed_data")
                if hook:
                    for found in hook(view, chosen[(kind, pid)]):
                        place = (found["code"], found["path"])
                        if place in at:
                            issues[at.pop(place)] = found
                        else:
                            issues.append(found)
                for vd in self.doc[(kind, pid)]["input"]["vendorData"]:
                    if not vd["requiredWhenRead"]:
                        continue
                    for path, item in objects_at(request["input"], vd["at"]):
                        if vd["key"] not in (item.get("vendorData") or {}):
                            issues.append(issue("MISSING_REQUIRED_DATA", f"{path}/vendorData/{pointer_token(vd['key'])}",
                                                f"{pid} needs {vd['key']} here"))
        if issues:
            response["issues"] = issues
            return response

        # 4. The rules.
        if solution is None:
            response["valid"] = True
            return response
        issues = base.check_solution(view, solution)
        if issues:
            response["issues"] = issues
            return response
        response["valid"] = True

        # Measuring. A metric with parameters is measured with each selected objective's that uses it, or with
        # its defaults when none does; each objective's value is its metric's with its own parameters.
        metrics, value_of = [], {}
        metric_of = {d["id"]: d["metric"] for d in self.docs["objectives"]}
        for m, compute in self.metrics:
            if "parametersSchema" not in m:
                got = compute(view, {})
                metrics.append({"id": m["id"], "value": got["value"], "reason": got["reason"]})
                value_of[(m["id"], None)] = got["value"]
                continue
            names = set((m["parametersSchema"] or {}).get("properties", {})) if isinstance(m["parametersSchema"], dict) else set()
            sets = [{**defaults(m["parametersSchema"]), **{k: v for k, v in o["parameters"].items() if k in names}}
                    for o in applied_objectives if metric_of[o["id"]] == m["id"]] or [defaults(m["parametersSchema"])]
            for parameters in sets:
                key = (m["id"], canonical(parameters))
                if key in value_of:
                    continue
                got = compute(view, parameters)
                metrics.append({"id": m["id"], "parameters": parameters, "value": got["value"], "reason": got["reason"]})
                value_of[key] = got["value"]
        terms = []
        for o in applied_objectives:
            m = next(x for x, _ in self.metrics if x["id"] == metric_of[o["id"]])
            if "parametersSchema" in m:
                names = set((m["parametersSchema"] or {}).get("properties", {})) if isinstance(m["parametersSchema"], dict) else set()
                own = {**defaults(m["parametersSchema"]), **{k: v for k, v in o["parameters"].items() if k in names}}
                value = value_of[(m["id"], canonical(own))]
            else:
                value = value_of[(m["id"], None)]
            terms.append({"kind": "objective", "weight": o["weight"], "value": value,
                          "maximize": self.doc[("objective", o["id"])]["direction"] == "maximize",
                          "scale": o["parameters"].get("scale", 1), "rank": o["rank"], "resolution": o["resolution"]})
        measured = []
        for inst in instances:
            part = self.part[("constraint", inst["id"])]
            got = part.measure(view, inst["parameters"])
            penalty = None
            if inst["hardness"] == "soft":
                penalty = part.penalty(view, inst["parameters"], got) if hasattr(part, "penalty") else got["violation"]
                terms.append({"kind": "constraint", "weight": inst["weight"], "value": penalty, "rank": inst["rank"]})
            measured.append({"instanceId": inst["instanceId"], "violation": got["violation"], "penalty": penalty,
                             "locations": got["locations"], "reason": None})
        # A selected objective whose metric has no value leaves nothing to combine: no value is guessed for it.
        if any(t["value"] is None for t in terms):
            response["combinedObjective"] = None
        else:
            response["combinedObjective"] = lexicographic(terms) if ranked else weighted_sum(terms)
        response["metrics"] = metrics
        response["constraints"] = measured
        return response


# --- Core's combined objective forms --------------------------------------------------------------------------
# A term is {"kind": "objective", "weight", "value" (the objective's raw value), "maximize", "scale", "rank",
# "resolution"} or {"kind": "constraint", "weight", "value" (the penalty), "rank"}, in the request's order,
# objectives first. Each term is computed in IEEE 754 double arithmetic; each sum is exact, rounded once to a
# double (math.fsum), so the order of the selection does not change it.


def term(t, value=None):
    value = t["value"] if value is None else value
    if t["kind"] == "objective":
        return t["weight"] * (-value if t["maximize"] else value) / t["scale"]
    return t["weight"] * value


def weighted_sum(terms):
    """Each objective's weight times its value, negated when maximized, divided by its `scale`; plus each soft
    instance's weight times its penalty."""
    return math.fsum(term(t) for t in terms)


def step_of(resolution) -> Fraction:
    """A resolution as every number is read: the nearest double, taken exactly, so 0.1 is the double nearest one
    tenth. A value within Core's numeric tolerance of an edge counts as on it, so 0.3 with step 0.1 is still in
    bucket 3."""
    if isinstance(resolution, bool):
        raise TypeError("a resolution is a number")
    return Fraction(float(resolution))


def bucket(value, resolution) -> int | None:
    """floor(value / step), with a value within Core's numeric tolerance of an edge counted on it: the value v is
    on the edge e = k * step, k the integer nearest v / step, when |v - e| <= 10^-9 * max(|e|, step). None for a
    resolution of 0, which keeps the value as it is."""
    if not resolution:
        return None
    step, v = step_of(resolution), Fraction(value)
    q = v / step
    k = math.floor(q + Fraction(1, 2))
    edge = k * step
    if abs(v - edge) <= EDGE * max(abs(edge), step):
        return k
    return math.floor(q)


def rounded(value, resolution):
    """The value an objective counts with in its rank: bucket times step, as a double; the value itself at 0."""
    k = bucket(value, resolution)
    return value if k is None else float(k * step_of(resolution))


def lexicographic(terms):
    """Core's ranked form: a list with one item per rank used, lowest rank first, compared item by item. An
    objective's term is its weight times its rounded value (bucketed first, negated after when maximized)
    divided by its scale; a soft instance's term is its weight times its penalty. Each item is its rank's sum."""
    levels = {}
    for t in terms:
        value = rounded(t["value"], t["resolution"]) if t["kind"] == "objective" else None
        levels.setdefault(t["rank"], []).append(term(t, value))
    return [math.fsum(levels[r]) for r in sorted(levels)]

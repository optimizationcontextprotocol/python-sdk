"""Helpers for writing a Problem Definition package's `definition.json` from a build script.

A package is a folder: `definition.json`, the Evaluator program and the case files under `cases/`.
`definition.json` lists the Evaluator and every case with its SHA-256, so it is written last, from a build script
that holds the definition as Python data. These helpers do the mechanical parts, so the script holds only what
the author decides (specification: problem-definitions.mdx, "Packages" and "Vendor data"):

- `with_vendor_data(schema)`: every object of an input schema gets its vendor data slot, which the definition
  check requires of every definition published from protocol version 2026-12-11 on;
- `input_field(...)`: an `inputFields` entry whose `presence` follows `whenAbsent` (a field that may be left out is
  `optional` and says what its absence means; one that may not is `required`);
- `write_package(folder, definition)`: fills in `evaluator` and `cases` with their digests, writes
  `definition.json`, and returns its SHA-256, the package digest.

    from ocp_sdk.authoring import input_field, with_vendor_data, write_package
    digest = write_package("com.example/bin-packing/0.1.0", {"kind": "ProblemDefinition", ...})
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

VENDOR_DATA = {"$ref": "https://optimizationcontextprotocol.io/schemas/draft/core.json#/$defs/VendorData"}


def _is_object(node: dict) -> bool:
    kind = node.get("type")
    return kind is None or kind == "object" or (isinstance(kind, list) and "object" in kind)


def with_vendor_data(schema: Any) -> Any:
    """A copy of the schema in which every object schema that declares `properties` also accepts `vendorData`
    (problem-definitions.mdx, "Vendor data")."""
    schema = copy.deepcopy(schema)

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if isinstance(node.get("properties"), dict) and _is_object(node):
                if "vendorData" in node["properties"] and node["properties"]["vendorData"] != VENDOR_DATA:
                    raise ValueError("an input field is already named vendorData")
                node["properties"] = {**node["properties"], "vendorData": VENDOR_DATA}
            for key, value in node.items():
                if key == "properties" and isinstance(value, dict):
                    for field in value.values():
                        walk(field)
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(schema)
    return schema


def input_field(
    path: str,
    description: str,
    unit: Any = None,
    *,
    when_absent: str | None = None,
    when_empty: str | None = None,
    required_by: Iterable[str] = (),
    required_when_soft: Iterable[str] = (),
) -> dict[str, Any]:
    """One `inputFields` entry. `presence` follows `when_absent`: give `when_absent` exactly when the input
    schema lets the field be left out. A field that is required only when some selection is made is optional
    (with `when_absent`) and names those selections in `required_by` or `required_when_soft`."""
    return {
        "path": path,
        "description": description,
        "unit": unit,
        "presence": "optional" if when_absent else "required",
        "requiredBy": list(required_by),
        "requiredWhenSoft": list(required_when_soft),
        "whenAbsent": when_absent,
        "whenEmpty": when_empty,
    }


def _layer(case: Path) -> str:
    return json.loads(case.read_text(encoding="utf-8"))["layer"]


def _digest(path: Path) -> dict[str, str]:
    return {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def write_package(
    folder: str | Path,
    definition: dict[str, Any],
    evaluator: str = "evaluator.py",
    command: list[str] | None = None,
) -> str:
    """Write `folder/definition.json` from `definition`, with `evaluator` and `cases` filled in from the files in
    the folder: the Evaluator at `evaluator` (run as `command`, `python3 <evaluator>` by default) and every
    `cases/*.json`, each with its SHA-256 and its layer. Returns the package digest."""
    folder = Path(folder)
    if not (folder / evaluator).is_file():
        raise FileNotFoundError(f"{folder / evaluator}: write the Evaluator before the definition")
    cases = sorted((folder / "cases").glob("*.json"))
    document = {
        **definition,
        "evaluator": {
            "path": evaluator,
            "digest": _digest(folder / evaluator),
            "command": command or ["python3", evaluator],
        },
        "cases": [{"path": f"cases/{f.name}", "digest": _digest(f), "layer": _layer(f)} for f in cases],
    }
    target = folder / "definition.json"
    target.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return _digest(target)["sha256"]

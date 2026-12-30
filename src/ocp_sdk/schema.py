"""The Core schema vendored with this package, and JSON Schema checks that report OCP issues.

`spec/core.schema.json` is a byte-for-byte copy of the specification's `schema/draft/core.schema.json`
(`scripts/sync_spec.py`). Problem definitions refer to Core types such as `TimeWindow` by the Core schema's
`$id`; the registry below resolves those references locally, so nothing is ever fetched
(basic/index.mdx, "JSON Schema usage").
"""

from __future__ import annotations

import copy
import json
import re
from datetime import UTC, datetime, timedelta
from functools import cache
from importlib.resources import files
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from .wire import pointer

CORE: dict[str, Any] = json.loads(files("ocp_sdk").joinpath("spec", "core.schema.json").read_text(encoding="utf-8"))
CORE_ID: str = CORE["$id"]
PROTOCOL_VERSION: str = CORE["$defs"]["ProtocolVersion"]["const"]
DIALECT = "https://json-schema.org/draft/2020-12/schema"

_REGISTRY = Registry().with_resource(CORE_ID, Resource.from_contents(CORE))
_FORMATS = FormatChecker()

_DATE_TIME = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2}):(\d{2})(\.\d+)?([Zz]|[+-](\d{2}):(\d{2}))", re.ASCII
)


@_FORMATS.checks("date-time")
def is_date_time(value: object) -> bool:
    """`format` is asserted: a `date-time` is an RFC 3339 date-time (section 5.6), leap seconds included
    (basic/index.mdx, "JSON Schema usage"). A leap second is `:60` at the last minute of a UTC day, as RFC 3339
    section 5.7 allows; a value that is not a string is left to `type`."""
    if not isinstance(value, str):
        return True
    match = _DATE_TIME.fullmatch(value)
    if not match:
        return False
    year, month, day, hour, minute, second = (int(match[i]) for i in range(1, 7))
    if match[8] not in ("Z", "z"):
        off_h, off_m = int(match[9]), int(match[10])
        if off_h > 23 or off_m > 59:
            return False
        offset = timedelta(hours=off_h, minutes=off_m) * (1 if match[8][0] == "+" else -1)
    else:
        offset = timedelta(0)
    try:
        moment = datetime(year, month, day, hour, minute, min(second, 59), tzinfo=UTC)
    except ValueError:
        return False
    if second < 60:
        return True
    utc = moment - offset
    return second == 60 and utc.hour == 23 and utc.minute == 59


def validator(schema: dict[str, Any] | bool) -> Draft202012Validator:
    """A JSON Schema 2020-12 validator that resolves Core references locally and checks formats."""
    return Draft202012Validator(schema, registry=_REGISTRY, format_checker=_FORMATS)


@cache
def core_validator(type_name: str) -> Draft202012Validator:
    """A validator for one Core type, such as `SolveRequest`."""
    if type_name not in CORE["$defs"]:
        raise KeyError(f"the Core schema has no type {type_name!r}")
    return validator({"$ref": f"{CORE_ID}#/$defs/{type_name}"})


def core_errors(type_name: str, instance: Any) -> list[str]:
    """Readable Core schema errors of `instance` as `type_name`; empty when it is valid."""
    found = sorted(core_validator(type_name).iter_errors(instance), key=lambda e: list(map(str, e.absolute_path)))
    return [f"{pointer(list(e.absolute_path)) or '/'}: {e.message[:200]}" for e in found]


def schema_issues(check: Draft202012Validator, instance: Any, prefix: str, code: str) -> list[dict[str, str]]:
    """One issue per place the schema rejects `instance`, with paths into the request.

    A missing property is placed at the property, and an unexpected one at itself, as the definition check
    places them (problem-definitions.mdx, "The definition check").
    """
    issues: list[dict[str, str]] = []
    seen: set[str] = set()
    for error in sorted(check.iter_errors(instance), key=lambda e: list(map(str, e.absolute_path))):
        steps = list(error.absolute_path)
        places = [(steps, error.message)]
        if isinstance(error.instance, dict):
            if error.validator == "required":
                missing = [name for name in error.validator_value if name not in error.instance]
                places = [(steps + [name], f"{name!r} is a required property") for name in missing] or places
            elif error.validator == "additionalProperties" and error.validator_value is False:
                known = error.schema.get("properties", {}) if isinstance(error.schema, dict) else {}
                extra = [name for name in error.instance if name not in known]
                places = [(steps + [name], f"Additional property {name!r} is not allowed") for name in extra] or places
        for place, message in places:
            path = prefix + pointer(place)
            if path not in seen:
                seen.add(path)
                issues.append({"code": code, "path": path, "message": message[:300]})
    return issues


def standalone(schema: dict[str, Any] | bool) -> dict[str, Any] | bool:
    """A copy of `schema` whose references are internal fragments only.

    Each reference to a Core type becomes a reference to a copy of that type in the schema's own `$defs`, with
    the Core types it uses in turn.
    """
    if isinstance(schema, bool):
        return schema
    result = copy.deepcopy(schema)
    needed: list[str] = []

    def rewrite(node: Any) -> None:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith(CORE_ID + "#/$defs/"):
                name = ref.rsplit("/", 1)[1]
                node["$ref"] = f"#/$defs/{name}"
                needed.append(name)
            for value in node.values():
                rewrite(value)
        elif isinstance(node, list):
            for value in node:
                rewrite(value)

    rewrite(result)
    if needed:
        defs = result.setdefault("$defs", {})
        while needed:
            name = needed.pop()
            if name not in defs:
                defs[name] = copy.deepcopy(CORE["$defs"][name])
                needed.extend(_internal_refs(defs[name]))
    return result


def core_type_schema(type_name: str) -> dict[str, Any]:
    """A standalone schema for one Core type, carrying only the Core types it uses."""
    return standalone({"$schema": DIALECT, "$ref": f"{CORE_ID}#/$defs/{type_name}"})  # type: ignore[return-value]


def references_outside(schema: Any) -> list[str]:
    """The `$ref`s of a schema that are not internal fragments (`#...`)."""
    found = []
    if isinstance(schema, dict):
        ref = schema.get("$ref")
        if isinstance(ref, str) and not ref.startswith("#"):
            found.append(ref)
        for value in schema.values():
            found += references_outside(value)
    elif isinstance(schema, list):
        for value in schema:
            found += references_outside(value)
    return found


def _internal_refs(node: Any) -> list[str]:
    found = []
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            found.append(ref.rsplit("/", 1)[1])
        for value in node.values():
            found += _internal_refs(value)
    elif isinstance(node, list):
        for value in node:
            found += _internal_refs(value)
    return found

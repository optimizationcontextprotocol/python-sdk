"""Small helpers for sending one request to several servers of the same definition.

limit = common_time_limit(capabilities, 2000)
for capability in capabilities:
    assert not selection_not_offered(capability, selection)
"""

from __future__ import annotations

from typing import Any

from .schema import validator


def common_time_limit(capabilities: list[dict[str, Any]], wanted_ms: int) -> int:
    """`wanted_ms` moved inside every capability's `budget` (capability.mdx, "Budget"), so that every server
    accepts it. Raises `ValueError` when the budgets do not overlap."""
    low = max(c["budget"].get("minTimeLimitMs", 1) for c in capabilities)
    high = min(c["budget"].get("maxTimeLimitMs", 2147483647) for c in capabilities)
    if low > high:
        raise ValueError(f"the servers' time limits do not overlap: none is at least {low} ms and at most {high} ms")
    return min(max(wanted_ms, low), high)


def selection_not_offered(capability: dict[str, Any], selection: dict[str, Any]) -> list[str]:
    """What a capability does not offer of a request selection (`objectives` and `constraints`), as readable lines;
    empty when the server accepts it. The capability's `selectionSchema` has the last word (capability.mdx,
    "Selection schema")."""
    objectives = {o["id"] for o in capability["objectives"]}
    hardness = {c["id"]: c["supportedHardness"] for c in capability["constraints"]}
    found = [f"objective {o['id']} is not offered" for o in selection["objectives"] if o["id"] not in objectives]
    for c in selection["constraints"]:
        if c["id"] not in hardness:
            found.append(f"constraint {c['id']} is not offered")
        elif c["hardness"] not in hardness[c["id"]]:
            found.append(f"constraint {c['id']} is offered {' or '.join(hardness[c['id']])}, not {c['hardness']}")
    if not found:
        chosen = {"objectives": selection["objectives"], "constraints": selection["constraints"]}
        found = [f"selectionSchema: {e.message}" for e in validator(capability["selectionSchema"]).iter_errors(chosen)]
    return found

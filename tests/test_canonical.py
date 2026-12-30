"""RFC 8785 canonical JSON and the digests over it (problem-definitions.mdx, "Digest"; solve.mdx, "Provenance")."""

from __future__ import annotations

import hashlib
import json

import pytest

from ocp_sdk.canonical import canonical, digest, selection_fingerprint, sha256


@pytest.mark.parametrize(
    ("number", "written"),
    [
        (0, "0"),
        (-0.0, "0"),
        (1, "1"),
        (1.0, "1"),
        (4.50, "4.5"),
        (2e-3, "0.002"),
        (0.000001, "0.000001"),
        (1e-7, "1e-7"),
        (1e20, "100000000000000000000"),
        (1e21, "1e+21"),
        (1e30, "1e+30"),
        (333333333.33333329, "333333333.3333333"),
        (-1.5e-9, "-1.5e-9"),
        (9007199254740992, "9007199254740992"),
        (5e-324, "5e-324"),
        (1.7976931348623157e308, "1.7976931348623157e+308"),
    ],
)
def test_numbers_are_written_as_ecmascript_writes_them(number, written):
    # RFC 8785, appendix B, and the shortest round-trip form of ECMAScript's Number.prototype.toString.
    assert canonical(number) == written


@pytest.mark.parametrize("number", [2**53 + 1, float("nan"), float("inf")])
def test_values_json_cannot_carry_exactly_are_refused(number):
    with pytest.raises(ValueError):
        canonical(number)


def test_members_are_sorted_by_utf16_code_units_and_strings_escaped_as_json_stringify():
    # RFC 8785, section 3.2.3: U+1F600 sorts before U+FB33 as UTF-16 (a surrogate pair), after it as code points.
    value = json.loads(
        '{"\\u20ac": 1, "\\r": 2, "\\ufb33": 3, "1": 4, "\\ud83d\\ude00": 5, "\\u0080": 6, "\\u00f6": 7, '
        '"a\\u001fb": 8}'
    )
    assert canonical(value) == '{"\\r":2,"1":4,"a\\u001fb":8,"\x80":6,"ö":7,"€":1,"😀":5,"דּ":3}'


def test_the_digest_depends_on_the_value_only():
    a = json.loads('{"b": [1.0, 2e0, "x"], "a": {"z": null, "y": true}}')
    b = json.loads('{\n  "a": {"y": true, "z": null},\n  "b": [1, 2, "x"]\n}')
    assert canonical(a) == canonical(b) == '{"a":{"y":true,"z":null},"b":[1,2,"x"]}'
    assert sha256(a) == sha256(b) == hashlib.sha256(canonical(a).encode()).hexdigest()
    assert digest(a) == {"sha256": sha256(a)}


def test_the_selection_fingerprint_orders_items_by_utf16_code_units():
    # solve.mdx, "Provenance": objectives by `id`, instances by `instanceId`, compared as UTF-16 code units, as
    # RFC 8785 sorts names; so U+1F600 comes before U+FB33, though not as code points.
    def hard(instance):
        return {"id": "c", "instanceId": instance, "hardness": "hard", "weight": None, "parameters": {}}

    first = {"objectives": [], "constraints": [hard("\ufb33"), hard("\U0001f600"), hard("a")]}
    second = {"objectives": [], "constraints": [hard("a"), hard("\U0001f600"), hard("\ufb33")]}
    assert selection_fingerprint(first) == selection_fingerprint(second)
    ordered = {"constraints": [hard("a"), hard("\U0001f600"), hard("\ufb33")], "objectives": []}
    assert selection_fingerprint(first) == digest(ordered)

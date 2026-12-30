"""Canonical JSON (RFC 8785, the JSON Canonicalization Scheme) and SHA-256 digests over it.

A digest of a JSON value must not depend on how the value was written: member order, whitespace or the spelling
of a number. RFC 8785 writes one value one way, so anyone holding the value computes the same digest. OCP uses it
for a lock's digest, which is a definition's identity, for the pins in a lock (problem-definitions.mdx, "Digest")
and for a solve result's fingerprints (solve.mdx, "Provenance"). Files that are not JSON documents, such as a
module or a case file, are pinned by their bytes instead (`file_sha256`).

The rules, as in the specification's `scripts/canonical.py`:

- objects: members sorted by their names as UTF-16 code units, no whitespace;
- strings: escaped as ECMAScript's `JSON.stringify` escapes them (`"`, `\\` and U+0000 to U+001F), the rest as UTF-8;
- numbers: IEEE 754 doubles, written as ECMAScript's `Number.prototype.toString` writes them, so `1`, `1.0`, `1e0`
  and `10e-1` all become `1`. An integer that a double cannot hold exactly is refused, as I-JSON (RFC 7493)
  requires; so are NaN and the infinities.

    canonical({"b": 1.0, "a": [1e2, "x"]})   # '{"a":[100,"x"],"b":1}'
    sha256({"b": 1.0, "a": [1e2, "x"]})      # the SHA-256 of those bytes, as lowercase hexadecimal
"""

from __future__ import annotations

import hashlib
import math
from decimal import Decimal
from typing import Any

_ESCAPES = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def _number(value: int | float) -> str:
    if isinstance(value, int):
        as_float = float(value)
        if int(as_float) != value:
            raise ValueError(f"{value} cannot be represented exactly as an IEEE 754 double (RFC 7493)")
        value = as_float
    if math.isnan(value) or math.isinf(value):
        raise ValueError("NaN and the infinities have no JSON form")
    if value == 0:
        return "0"  # -0 too
    sign = "-" if value < 0 else ""
    # repr gives the shortest digits that round-trip, as ECMAScript's algorithm asks; normalize() drops trailing
    # zeros. The value is 0.digits x 10^n.
    _, digit_tuple, exponent = Decimal(repr(abs(value))).normalize().as_tuple()
    digits = "".join(map(str, digit_tuple))
    k = len(digits)
    n = k + int(exponent)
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


def canonical(value: Any) -> str:
    """The RFC 8785 form of a JSON value (`None`, booleans, numbers, strings, lists and dicts), as text."""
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
        return "[" + ",".join([canonical(v) for v in value]) + "]"  # a list: one call for each level of nesting
    if isinstance(value, dict):
        if any(not isinstance(k, str) for k in value):
            raise TypeError("object member names are strings")
        names = sorted(value, key=utf16)
        return "{" + ",".join([_string(k) + ":" + canonical(value[k]) for k in names]) + "}"
    raise TypeError(f"not a JSON value: {type(value).__name__}")


def canonical_bytes(value: Any) -> bytes:
    """The RFC 8785 form of a JSON value, as the UTF-8 bytes a digest is taken over."""
    return canonical(value).encode("utf-8")


def sha256(value: Any) -> str:
    """The SHA-256 of a JSON value's RFC 8785 form, as lowercase hexadecimal."""
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def digest(value: Any) -> dict[str, str]:
    """A Core `Digest` of a JSON value: `{"sha256": ...}` over its RFC 8785 form."""
    return {"sha256": sha256(value)}


def file_sha256(data: bytes) -> str:
    """The SHA-256 of a file's exact bytes, for files that are not JSON documents (a module, a case file)."""
    return hashlib.sha256(data).hexdigest()


def utf16(text: str) -> bytes:
    """A string's UTF-16 code units, big-endian: the order RFC 8785 sorts member names in, and the order the selection
    fingerprint sorts IDs in."""
    return text.encode("utf-16-be")


def selection_fingerprint(applied: dict[str, Any] | None) -> dict[str, str] | None:
    """A solve result's selection fingerprint (solve.mdx, "Provenance"): the digest of the result's
    `appliedSelection`, defaults filled in, as `{objectives, constraints}`, with its objectives sorted by `id` and its
    constraint instances by `instanceId`, each compared as UTF-16 code units, as RFC 8785 sorts member names; None
    when `appliedSelection` is null."""
    if applied is None:
        return None
    return digest(
        {
            "objectives": sorted(applied["objectives"], key=lambda o: utf16(o["id"])),
            "constraints": sorted(applied["constraints"], key=lambda c: utf16(c["instanceId"])),
        }
    )

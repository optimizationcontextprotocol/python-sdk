"""JSON as OCP carries it: strict parsing, values JSON cannot carry safely, and JSON value equality.

basic/index.mdx, "Message format": every OCP message is I-JSON (RFC 7493), so a receiver rejects text that is not
UTF-8, a string or member name with a surrogate or a noncharacter, a repeated member name, a number whose nearest
double is infinite (`1e400`), an integer written without a fraction or an exponent beyond 2^53-1, and NaN, Infinity
or any other non-JSON value. Every other number is read as the nearest double and accepted: `0.1`, `1e300` and
`9007199254740993.0` are.

A message nested more than `MAX_DEPTH` levels deep is refused as one that breaks the message format, rather than
running out of stack while it is read, checked or copied.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

MAX_SAFE_INTEGER = 2**53 - 1
MAX_DEPTH = 512
"""How many arrays and objects a value of a message may be inside; the TypeScript SDK's limit too."""
TOO_DEEP = f"nesting deeper than {MAX_DEPTH} levels"


class NotJson(ValueError):
    """The bytes are not one strict JSON value nested at most `MAX_DEPTH` levels deep."""


def too_deep(value: Any, limit: int = MAX_DEPTH) -> bool:
    """Whether a value inside `value` is inside more than `limit` arrays and objects. One level at a time, without
    recursion."""
    level = [value]
    for _ in range(limit + 1):
        level = [
            item
            for container in level
            if isinstance(container, (dict, list))
            for item in (container.values() if isinstance(container, dict) else container)
        ]
        if not level:
            return False
    return True


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, value in pairs:
        if key in found:
            raise NotJson(f"duplicate key {key!r}")
        found[key] = value
    return found


def _no_constant(name: str) -> None:
    raise NotJson(f"{name} is not JSON")


def loads(data: bytes | str) -> Any:
    """Parse strict UTF-8 JSON: no duplicate keys, no NaN or Infinity, at most `MAX_DEPTH` levels. Raises
    `NotJson`."""
    try:
        text = data.decode("utf-8") if isinstance(data, bytes) else data
        value = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except RecursionError:
        raise NotJson(TOO_DEEP) from None
    except (UnicodeDecodeError, ValueError) as exc:
        raise NotJson(str(exc)) from exc
    if too_deep(value):
        raise NotJson(TOO_DEEP)
    return value


class _Members(list):
    """An object's members in the order written, a repeated name kept."""


def _last(value: Any) -> Any:
    """An object as a JSON parser that keeps the last of a repeated name reads it."""
    return dict(value) if isinstance(value, _Members) else value


def _strict(value: Any, depth: int = 0) -> Any:
    if depth > MAX_DEPTH:
        raise NotJson(TOO_DEEP)
    if isinstance(value, _Members):
        return _no_duplicates([(name, _strict(item, depth + 1)) for name, item in value])
    if isinstance(value, list):
        return [_strict(item, depth + 1) for item in value]
    return value


def tool_arguments(text: bytes | str) -> Any:
    """The `params.arguments` of a JSON-RPC message, read from the message's text by the rules of an OCP message,
    which hold on every binding (basic/index.mdx, "Message format"). An MCP transport library parses the message
    before a tool sees it, losing a repeated member name on the way; this reads the text again: `NotJson` for a
    repeated member name in the arguments, and for arguments nested more than `MAX_DEPTH` levels deep. An integer
    beyond 2^53-1, a number whose double is infinite, NaN, and the lone surrogates that bytes that are not UTF-8
    decode to are kept, for `unsafe_value` to find. The envelope around the arguments is read as the transport library
    reads it. None when the text has no `params` object."""
    try:
        data = text.decode("utf-8", "surrogateescape") if isinstance(text, bytes) else text
        envelope = _last(json.loads(data, object_pairs_hook=_Members))
    except RecursionError:
        raise NotJson(TOO_DEEP) from None
    except ValueError as exc:
        raise NotJson(str(exc)) from exc
    params = _last(envelope.get("params")) if isinstance(envelope, dict) else None
    return _strict(params.get("arguments")) if isinstance(params, dict) else None


_TOKEN = re.compile(r'"[^"\\]*+(?:\\.[^"\\]*+)*+(?:"|\\?\Z)|[\[\]{}]', re.DOTALL)
"""A string (to the end of the text when nothing closes it) or a bracket."""
ENVELOPE_DEPTH = 100


def _shallow(text: str) -> str:
    """JSON text without what is nested more than `ENVELOPE_DEPTH` levels deep: each array or object there is
    written empty."""
    kept, depth, start = [], 0, 0
    for token in _TOKEN.finditer(text):
        if token[0] in "[{":
            depth += 1
            if depth == ENVELOPE_DEPTH:
                kept.append(text[start : token.end()])
        elif token[0] in "]}":
            if depth == ENVELOPE_DEPTH:
                start = token.start()
            depth -= 1
    if depth < ENVELOPE_DEPTH:
        kept.append(text[start:])
    return "".join(kept)


def tool_call_envelope(data: bytes) -> dict[str, Any]:
    """A `tools/call` JSON-RPC message whose text an MCP library cannot read (a surrogate escape, bytes that are not
    UTF-8, deep nesting), with its arguments emptied. The library can carry it, so that the tool is called, reads the
    arguments from the message's own text (`tool_arguments`) and refuses them with the `Failure` an OCP message gets,
    instead of a JSON-RPC error or no answer. Raises `NotJson` when the text is not such a message."""
    try:
        envelope = json.loads(_shallow(data.decode("utf-8", "replace")))
    except ValueError as exc:
        raise NotJson(str(exc)) from exc
    params = envelope.get("params") if isinstance(envelope, dict) else None
    if not isinstance(params, dict) or envelope.get("method") != "tools/call" or "arguments" not in params:
        raise NotJson("not a tools/call message")
    return envelope | {"params": params | {"arguments": {}}}


def dumps(value: Any) -> str:
    """Serialize a message. Never writes NaN or Infinity."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def pointer(steps: list[str | int] | tuple[str | int, ...]) -> str:
    """A JSON Pointer (RFC 6901) from path steps."""
    return "".join("/" + str(step).replace("~", "~0").replace("/", "~1") for step in steps)


_NOT_IJSON = re.compile(
    "[\ud800-\udfff\ufdd0-\ufdef" + "".join(chr(plane << 16 | c) for plane in range(17) for c in (0xFFFE, 0xFFFF)) + "]"
)


def acceptable_string(text: str) -> bool:
    """Whether a string is one I-JSON allows (RFC 7493, section 2.1): no surrogate, which only an escape such as
    `\\ud800` can bring in, and no noncharacter."""
    return _NOT_IJSON.search(text) is None


def copied(value: Any) -> Any:
    """A copy of a JSON value. `copy.deepcopy` takes two calls for each level, so it runs out of stack on a message
    nested as deep as `MAX_DEPTH` allows."""
    if isinstance(value, dict):
        return {name: copied(item) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [copied(item) for item in value]
    return value


def unsafe_value(value: Any, path: str = "", depth: int = 0) -> str | None:
    """The JSON Pointer of the first value an I-JSON message cannot carry (NaN, Infinity, an integer beyond 2^53-1,
    a string with a surrogate or a noncharacter, or a non-JSON type) or that is nested more than `MAX_DEPTH` levels
    deep, or None. For a member name with a surrogate or a noncharacter it is the pointer of the object, since a
    message that named the member could not be carried either.

    A JSON integer, written without a fraction or an exponent, is parsed as a Python `int` and refused beyond
    2^53-1; any other number is parsed as the nearest double (`float`), refused only when that is infinite
    (basic/index.mdx, "Message format")."""
    if depth > MAX_DEPTH:
        return path
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        return None if acceptable_string(value) else path
    if isinstance(value, float):
        return None if math.isfinite(value) else path
    if isinstance(value, int):
        return None if abs(value) <= MAX_SAFE_INTEGER else path
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not acceptable_string(key):
                return path
            found = unsafe_value(item, path + pointer([key]), depth + 1)
            if found is not None:
                return found
        return None
    if isinstance(value, list):
        for i, item in enumerate(value):
            found = unsafe_value(item, f"{path}/{i}", depth + 1)
            if found is not None:
                return found
        return None
    return path


def equal(a: Any, b: Any) -> bool:
    """JSON value equality (basic/index.mdx, "Solve IDs"): member order does not matter, `1` equals `1.0`,
    and `true` is not `1`."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and False not in [equal(a[k], b[k]) for k in a]
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and False not in [equal(x, y) for x, y in zip(a, b, strict=True)]
    return type(a) is type(b) and a == b

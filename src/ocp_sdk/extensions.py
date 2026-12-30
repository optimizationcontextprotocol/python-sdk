"""The hooks an extension plugs into (basic/extensions.mdx). The SDK implements Core only; each extension is its own
package that imports this module, never the other way round.

A server extension is passed to `Server(..., extensions=[...])`. The server then lists it in its capability and
calls it at four points of every call:

1. `check_entry`: a request has an entry for the extension (under its ID, with the same `version`); the extension
   checks it. A request with an entry for an extension the server was not given, with `required: true`, is
   `UNSUPPORTED_EXTENSION`. `extensions` is keyed by identifier (basic/extensions.mdx), so an entry appears once.
2. `prepare_request`: after the call checks and before the content is validated, the extension may return the
   request changed, such as with a document fetched in place of a reference. The caller's request is kept as sent.
3. `finish_result`: the result of validate, solve, a job's solve or evaluate, before it is checked against the
   Core schema and sent; the extension may change it, such as by adding its entry.
4. `answer_too_large_hint`: a sentence added to the `LIMIT_EXCEEDED` failure sent instead of an answer over the
   binding's response limit.

For a solve, `observe_search` may return a `SearchObserver` that follows the search: the SDK tells it when the
search starts and ends, the solver reports each improving plan and bound through `SolveTask.report_plan` and
`report_bound`, and the observer finishes the result with a way to measure any plan it was given, after the search
and outside the time limit.

Two more hooks add to the MCP binding only: `mcp_tools`, tools the extension offers next to the operation tools
(each answered by the extension, not counted as an OCP operation), and `mcp_instructions`, a sentence added to the
MCP server's instructions.

`operations` are the extension's own operations (basic/extensions.mdx, "Extension operations"), offered only while
the server lists the extension: the HTTP binding answers `POST /v1/ext/{name}/{operation}` and the MCP binding offers
the tool `ocp_ext_{name}_{operation}`, where `{name}` is the part of the extension's ID after the slash. Each takes
the extension's request message and returns its answer, or a Core `Failure`.

A client extension is passed to `Client(transport, extensions=[...])`. `check_response` adds the rules the client
checks on every response; `resolve` turns a value the extension stands in for (such as a reference) into the
document it stands for, for `Client.resolve` and `Client.verify`.

Any hook may raise `Refused`: the call is answered with a `Failure` of that code, with the request's solve ID.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


class Refused(Exception):
    """An extension refuses a call: answered as a `Failure` with `code` and `issues` (`{code, path, message}`)."""

    def __init__(self, code: str, message: str, issues: list[dict[str, str]] | None = None, retryable: bool = False):
        super().__init__(message)
        self.code, self.issues, self.retryable = code, issues or [], retryable


@dataclass(frozen=True)
class ExtensionTool:
    """An MCP tool an extension adds. `call` takes the tool's arguments and returns a JSON object, sent as the
    tool's result; it runs in a worker thread."""

    name: str
    description: str
    input_schema: dict[str, Any]
    call: Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class ExtensionOperation:
    """An operation an extension defines. `name` is the operation's part of its HTTP path and MCP tool name
    (lowercase letters, digits, `-` and `_`); `call` takes the request message and returns the answer, a message of
    the extension's or a Core `Failure`, and runs in a worker thread. `input_schema` is the MCP tool's input schema."""

    name: str
    description: str
    input_schema: dict[str, Any]
    call: Callable[[dict[str, Any]], dict[str, Any]]


class ServerExtension:
    """One extension a server supports. Subclass it, set `id` and `version`, and override the hooks used; each
    default does nothing. `server` is the `ocp_sdk.Server` calling."""

    id: str = ""
    version: str = ""
    certificate_kinds: tuple[str, ...] = ()
    """The certificate kinds this extension defines, each `{vendor-prefix}/{name}`: a solver's certificate of a
    vendor's kind is reported only when an extension the server declares carries it (solve.mdx, "Statuses and
    proofs")."""

    def capability_value(self, server: Any) -> Any:
        """The `value` of the extension's entry in the capability (`required` is false there)."""
        return {}

    def limitations(self, server: Any) -> list[str]:
        """Lines added to the capability's `limitations`."""
        return []

    def operations(self, server: Any) -> list[ExtensionOperation]:
        """The extension's own operations, offered over HTTP and MCP while the server lists the extension."""
        return []

    def check_entry(self, server: Any, message: dict[str, Any], key: str) -> None:
        """Check the request's entry for this extension, `message["extensions"][key]`, where `key` is the extension's
        ID. Raise `Refused`; an issue about the entry has the path `/extensions/{key}`, with `/` written `~1`."""

    def prepare_request(self, server: Any, message: dict[str, Any]) -> dict[str, Any]:
        """The request as the server validates and solves it. Must not change `message`; return a new one."""
        return message

    def finish_result(self, server: Any, request: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        """The result to send for `request` (as `prepare_request` returned it)."""
        return result

    def answer_too_large_hint(self, server: Any) -> str:
        """A sentence for the failure sent instead of an answer over the response size limit, or ''."""
        return ""

    def observe_search(self, server: Any, request: dict[str, Any]) -> SearchObserver | None:
        """A `SearchObserver` for the solve of a valid `request` (as `prepare_request` returned it), or None to not
        follow it. Called for every solve, direct or in a job, before the search starts."""
        return None

    def mcp_tools(self, server: Any) -> list[ExtensionTool]:
        """Tools the MCP binding offers for this extension, next to the operation tools."""
        return []

    def mcp_instructions(self, server: Any) -> str:
        """A sentence added to the MCP server's instructions, or ''."""
        return ""


Measure = Callable[[dict[str, Any]], dict[str, Any]]
"""Measures a plan with the definition's reference evaluator, as for a result: `{valid, feasible, combinedObjective,
metrics, constraints, issues}`, where `valid` says it keeps every rule and `feasible` that it also keeps every hard
constraint instance selected."""


class SearchObserver:
    """Follows one solve's search. Times are `time.monotonic()` readings taken by the SDK. `plan_found` and
    `bound_found` are called from the solver's own threads, during the search: they must only record and return."""

    def search_started(self, at: float) -> None:
        """The search started: the time limit counts from `at`. Called when the solver is called, and once more,
        with a later `at`, if the solver marks the start of its search after building its model
        (`SolveTask.start_search`): the last call counts."""

    def plan_found(self, solution: dict[str, Any], bound: Any, at: float) -> None:
        """The solver reported an improving plan, and the best bound it had proved then (or None)."""

    def bound_found(self, bound: Any, at: float) -> None:
        """The solver reported a better bound on the combined objective."""

    def search_ended(self, at: float) -> None:
        """The search ended: when the solver marked it (`SolveTask.end_search`), or else when it returned. Called
        once."""

    def finish_result(self, result: dict[str, Any], measure: Measure) -> dict[str, Any]:
        """The solve result, before every extension's `finish_result`; `measure` measures a plan."""
        return result


class ClientExtension:
    """One extension a client uses. Override the hooks used; each default does nothing. Set `id` and `version`: the
    client rejects a response that requires an extension it does not know, and it knows the extensions it was given and
    those its request uses (basic/extensions.mdx)."""

    id: str = ""
    version: str = ""

    def check_response(self, operation: str, request: dict[str, Any], response: dict[str, Any]) -> list[str]:
        """Rules of the extension the response breaks, as readable lines; empty when none."""
        return []

    def resolve(self, value: Any) -> Any:
        """The document `value` stands for, or `value` itself when it is not this extension's."""
        return value


def entry_of(message: dict[str, Any], extension_id: str) -> dict[str, Any] | None:
    """The message's entry for an extension, `{version, required, value}`, if it has one."""
    found = message.get("extensions", {})
    entry = found.get(extension_id) if isinstance(found, dict) else None
    return entry if isinstance(entry, dict) else None


def with_extension(
    message: dict[str, Any], extension_id: str, version: str, value: Any, required: bool = False
) -> dict[str, Any]:
    """A copy of `message` with an entry for an extension, keyed by its ID (basic/extensions.mdx)."""
    entry = {"version": version, "required": required, "value": value}
    return message | {"extensions": {**message.get("extensions", {}), extension_id: entry}}


OPERATION_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def extension_operations(server: Any) -> dict[tuple[str, str], ExtensionOperation]:
    """Every extension operation `server` offers, by `({name}, operation)`, where `{name}` is the part of the
    extension's ID after the slash (basic/extensions.mdx, "Extension operations"). Raises `ValueError` for an
    operation name that cannot be part of a path and tool name, or one given twice."""
    found: dict[tuple[str, str], ExtensionOperation] = {}
    for extension in server.extensions:
        name = extension.id.split("/", 1)[1]
        for operation in extension.operations(server):
            if not OPERATION_NAME.match(operation.name):
                raise ValueError(f"the extension {extension.id} names an operation {operation.name!r}")
            if (name, operation.name) in found:
                raise ValueError(f"the extension {extension.id} offers the operation {operation.name} twice")
            found[(name, operation.name)] = operation
    return found

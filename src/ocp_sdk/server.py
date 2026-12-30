"""An OCP server built from a problem definition package, an `Offer` and a solver.

`Server` takes Core messages as parsed JSON and returns Core messages; the bindings only carry them. Every
call is checked in the order the error table of basic/index.mdx follows:

1. the call itself (message format, Core schema, kind, duplicate IDs, versions, extensions, budget): a
   `Failure`, because the call cannot be answered;
2. the request's content against schemas: the selection and solve parameters against what the capability
   accepts (`UNSUPPORTED_SELECTION`), the input and a solution against the definition's schemas
   (`INVALID_DATA`);
3. the definition's reference evaluator for everything else (`UNKNOWN_REFERENCE`, `MISSING_REQUIRED_DATA`,
   the definition's own codes, `RULE_BROKEN`) and for every number.

Steps 2 and 3 are issues in a result, never a `Failure`. Every message the server returns is checked against
the Core schema first; one that fails becomes an `EXECUTION_ERROR`, so a bug cannot reach a client as a
malformed answer.
"""

from __future__ import annotations

import copy
import logging
import re
import time
from collections import Counter
from collections.abc import Callable
from functools import cached_property
from pathlib import Path
from typing import Any

from .canonical import digest as canonical_digest
from .canonical import selection_fingerprint
from .definition import DefinitionPackage, EvaluatorError, published_whole, ranked
from .extensions import ExtensionOperation, Refused, ServerExtension
from .jobs import JobFailure, JobStore
from .offer import BindingLimits, Offer, Proposal, Solver, SolveTask
from .schema import (
    DIALECT,
    PROTOCOL_VERSION,
    core_errors,
    core_validator,
    references_outside,
    schema_issues,
    standalone,
    validator,
)
from .spec.assembler import objects_at
from .wire import MAX_DEPTH, copied, pointer, unsafe_value

log = logging.getLogger("ocp_sdk")

OPERATIONS = {
    "get_capability": "GetCapabilityRequest",
    "get_input_schema": "GetInputSchemaRequest",
    "validate": "ValidateRequest",
    "solve": "SolveRequest",
    "evaluate": "EvaluateRequest",
    "start_solve_job": "SolveRequest",
    "get_solve_job": "GetJobRequest",
    "cancel_solve_job": "CancelJobRequest",
}
PROVEN = ("completed", "search_exhausted")


class CallFailed(Exception):
    """A call that cannot be answered; carries its `Failure` message."""

    def __init__(self, failure: dict[str, Any]) -> None:
        super().__init__(failure["error"]["message"])
        self.failure = failure


def failure(
    code: str, message: str, solve_id: str | None = None, issues: list[dict] | None = None, retryable: bool = False
) -> dict[str, Any]:
    """A `Failure` message. `message` is for people and never carries secrets or tracebacks."""
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "kind": "Failure",
        "solveId": solve_id,
        "error": {"code": code, "message": message, "retryable": retryable, "issues": issues or []},
    }


NOT_STRICT_JSON = f"not strict UTF-8 JSON nested at most {MAX_DEPTH} levels deep"


def solve_id_of(message: Any) -> str | None:
    """The solve ID a `Failure` for `message` carries: null when the message has none a message can carry."""
    solve_id = message.get("solveId") if isinstance(message, dict) else None
    return solve_id if isinstance(solve_id, str) and solve_id and unsafe_value(solve_id) is None else None


def not_ijson(message: Any) -> dict[str, Any] | None:
    """The `Failure` for a message that is not I-JSON, naming the place, or None when it is (basic/index.mdx,
    "Message format"). It comes before every other check, since a Failure that quotes the value could not be sent."""
    bad = unsafe_value(message)
    if bad is None:
        return None
    reason = (
        "not I-JSON: NaN, Infinity, an integer beyond 2^53-1, a surrogate or noncharacter in a string or member name, "
        f"or nesting deeper than {MAX_DEPTH} levels"
    )
    return failure(
        "INVALID_REQUEST",
        "The message holds a value JSON cannot carry",
        solve_id_of(message),
        [_issue("INVALID_DATA", bad, reason)],
    )


def call_extension_operation(operation: ExtensionOperation, message: Any) -> dict[str, Any]:
    """The answer to an extension operation's request: the message rules hold for it and for its answer too
    (basic/index.mdx, "Message format")."""
    if not isinstance(message, dict):
        return failure("INVALID_REQUEST", "A request is a JSON object")
    refused = not_ijson(message)
    if refused is not None:
        return refused
    answer = operation.call(message)
    bad = unsafe_value(answer)
    if bad is not None:
        log.error("the extension operation %s answered with a value JSON cannot carry at %s", operation.name, bad)
        return failure("EXECUTION_ERROR", "The server built an answer that is not valid OCP", solve_id_of(message))
    return answer


def without_vendor_data(value: Any, keep: frozenset[tuple[str, str]] = frozenset(), at: str = "") -> Any:
    """A copy without vendor data, but for the keys in `keep`, `(pointer, key)` with `-` for every array item. A
    server declares no vendor data keys of its own with this SDK, so its solver sees only the keys a vendor part of
    the definition reads (its `vendorData` declarations, `readBy`), and only while that part is selected; the same
    input with or without other vendor data is solved the same (problem-definitions.mdx, "Vendor data")."""
    if isinstance(value, dict):
        out = {k: without_vendor_data(v, keep, f"{at}/{k}") for k, v in value.items() if k != "vendorData"}
        slot = value.get("vendorData")
        if isinstance(slot, dict):
            kept = {k: v for k, v in slot.items() if (at, k) in keep}
            if kept:
                out["vendorData"] = copied(kept)
        return out
    if isinstance(value, list):
        return [without_vendor_data(v, keep, f"{at}/-") for v in value]
    return value


def fingerprints(message: dict[str, Any], applied: dict[str, Any] | None) -> dict[str, Any]:
    """A solve result's `provenance.fingerprints` (solve.mdx, "Provenance"): the SHA-256 of the RFC 8785 form of the
    input as the server received it, a document reference resolved and before any data it fetches, and of the
    applied selection (null when none was applied). The definition's fingerprint is `problemDefinition.digest`."""
    return {"input": canonical_digest(message["input"]), "selection": selection_fingerprint(applied)}


def _issue(code: str, path: str, message: str) -> dict[str, str]:
    return {"code": code, "path": path, "message": message}


def _refused(refused: Refused, solve_id: str | None) -> dict[str, Any]:
    return failure(refused.code, str(refused), solve_id, refused.issues, refused.retryable)


BINDING_NAMES = {"http": "HTTP", "mcp": "MCP"}


def request_too_large(binding: str, size: int, limit: int) -> dict[str, Any]:
    """The `Failure` for a request over a binding's declared limit: unread, so its solve ID is null, and naming the
    limit (capability.mdx, "Size limits")."""
    name = BINDING_NAMES[binding]
    return failure(
        "LIMIT_EXCEEDED",
        f"The request is larger than this server accepts over {name}",
        None,
        [
            _issue(
                "LIMIT_EXCEEDED",
                "",
                f"The request is {size} bytes; this server accepts at most {limit} bytes over {name} "
                f"(sizeLimits.{binding}.maxRequestBytes)",
            )
        ],
    )


def response_too_large(server: Server, binding: str, size: int, limit: int, solve_id: str | None) -> dict[str, Any]:
    """The `Failure` sent instead of an answer over a binding's declared response limit, naming the limit and adding
    what the server's extensions suggest instead, such as asking for the solution by reference."""
    name = BINDING_NAMES[binding]
    hint = "".join(f" {h}" for e in server.extensions if (h := e.answer_too_large_hint(server)))
    return failure(
        "LIMIT_EXCEEDED",
        f"The answer is larger than this server sends over {name}.{hint}",
        solve_id if isinstance(solve_id, str) else None,
        [
            _issue(
                "LIMIT_EXCEEDED",
                "",
                f"The answer is {size} bytes; this server sends at most {limit} bytes over {name} "
                f"(sizeLimits.{binding}.maxResponseBytes)",
            )
        ],
    )


def _defaults(schema: Any) -> dict[str, Any]:
    """The top-level `default`s and `const`s of an object schema."""
    found: dict[str, Any] = {}
    if isinstance(schema, dict):
        for name, prop in schema.get("properties", {}).items():
            if isinstance(prop, dict) and "default" in prop:
                found[name] = copy.deepcopy(prop["default"])
            elif isinstance(prop, dict) and "const" in prop:
                found[name] = copy.deepcopy(prop["const"])
    return found


def _embedded(schema: Any) -> Any:
    """A schema for use inside another schema: without its own `$schema` and `$id`."""
    if isinstance(schema, dict):
        return {k: v for k, v in schema.items() if k not in ("$schema", "$id")}
    return schema


def _check_extension_names(extensions: list[ServerExtension]) -> None:
    """A server must not support two extensions whose identifiers have the same part after the slash, which names their
    HTTP paths and MCP tools (basic/extensions.mdx, "Extension operations")."""
    named: dict[str, str] = {}
    for extension in extensions:
        other = named.setdefault(extension.id.split("/", 1)[-1], extension.id)
        if other != extension.id:
            raise ValueError(f"the extensions {other} and {extension.id} have the same name after the slash")


NULL_COMBINED = "its plan's combined objective is null, since a selected objective's metric has no value for it"
"""Why an optimal claim is not reported for a plan whose combined objective is null: nothing to compare it with."""


class Server:
    """One OCP server: the protocol around one problem definition and one solver."""

    def __init__(
        self,
        package: str | Path | DefinitionPackage,
        offer: Offer,
        solver: Solver,
        extensions: tuple[ServerExtension, ...] | list[ServerExtension] = (),
    ) -> None:
        """`extensions` are the extensions the server supports, each from its own package (see
        `ocp_sdk.extensions`); none by default, so a server lists none until it opts in."""
        self.package = package if isinstance(package, DefinitionPackage) else DefinitionPackage(package)
        self.package.check_assembler()
        if self.package.lock is None and not published_whole(
            self.package.id, self.package.version, self.package.digest
        ):
            # Every new version is built from a lock; only the versions published whole before the first release
            # are served without one (problem-definitions.mdx, "Versions published whole").
            raise ValueError(
                f"{self.package.id} {self.package.version} is written whole, without a lock, and is not a version "
                "published whole before the first release (problems/published-whole.json): build it from a base and "
                "parts pinned by a lock (ocp-definition seal, then assemble) and serve the package assembled from "
                "the lock"
            )
        self.offer = offer
        self.solver = solver
        self.extensions: list[ServerExtension] = list(extensions)
        ids = [e.id for e in self.extensions]
        if len(set(ids)) != len(ids):
            raise ValueError(f"an extension is given twice: {ids}")
        _check_extension_names(self.extensions)
        self.served_versions: list[dict[str, Any]] = [self.package.served_entry]
        """Every Problem Definition version the server serves, each with its digest and lock, as its capability lists
        them; `Servers` sets it when one process serves several (capability.mdx, "Served definition")."""
        if offer.lexicographic and "lexicographic" not in self.package.combined_forms:
            raise ValueError(
                f"{self.package.id} {self.package.version} does not offer the lexicographic form; a definition "
                "assembled from a lock does (problem-definitions.mdx, 'Combined objective')"
            )
        unknown = [o for o in offer.objectives if o not in self.package.objectives] + [
            c.id for c in offer.constraints if c.id not in self.package.constraints
        ]
        if unknown:
            raise ValueError(f"the definition does not define {unknown}; this SDK offers the definition's own only")
        self._objectives = {oid: self.package.objectives[oid] for oid in offer.objectives}
        self._constraints = {c.id: c for c in offer.constraints}
        self._parameters = {("objectives", o): validator(d["parametersSchema"]) for o, d in self._objectives.items()}
        self._parameters |= {
            ("constraints", c): validator(self.package.constraints[c]["parametersSchema"]) for c in self._constraints
        }
        self._solve_parameters = validator(offer.solve_parameters_schema)
        self._selection = validator(self.selection_schema)
        self.jobs = (
            JobStore(offer.job_ttl_s, offer.max_unfinished_jobs, offer.job_workers)
            if offer.job_support != "forbidden"
            else None
        )
        self._check_offer()

    # ------------------------------------------------------------------------------------------------------
    # Dispatch

    def offers(self, operation: str) -> bool:
        """Whether this server offers an operation: jobs only when `jobSupport` allows them, and a direct
        solve only when it is not `required` (capability.mdx, "Job support")."""
        if operation in ("start_solve_job", "get_solve_job", "cancel_solve_job"):
            return self.offer.job_support != "forbidden"
        if operation == "solve":
            return self.offer.job_support != "required"
        return operation in OPERATIONS

    def handle(self, operation: str, message: Any) -> dict[str, Any]:
        """Answer one call. `operation` is a key of `OPERATIONS`; `message` is the parsed request."""
        solve_id = solve_id_of(message)
        if not self.offers(operation):
            return failure("NOT_FOUND", f"This server does not offer {operation}", solve_id)
        try:
            answer = getattr(self, operation)(message)
        except CallFailed as failed:
            answer = failed.failure
        except Refused as refused:
            answer = _refused(refused, solve_id)
        except JobFailure as exc:
            answer = failure(exc.code, str(exc), solve_id, retryable=exc.retryable)
        except EvaluatorError as exc:
            log.error("the reference evaluator failed: %s", exc)
            answer = failure("EXECUTION_ERROR", "The problem definition's reference evaluator failed", solve_id)
        except Exception:  # a fault is a Failure, without its traceback (basic/index.mdx, "Failures")
            log.exception("%s failed", operation)
            answer = failure("EXECUTION_ERROR", "The server failed while answering", solve_id)
        return self._checked(answer, solve_id)

    def _checked(self, answer: dict[str, Any], solve_id: str | None) -> dict[str, Any]:
        problems = core_errors(answer.get("kind", "Message"), answer) if answer.get("kind") else ["no kind"]
        bad = unsafe_value(answer)
        if bad is not None:
            problems.append(f"{bad}: a value JSON cannot carry")
        if problems:
            log.error("the server built a message the Core schema rejects: %s", problems[:3])
            return failure("EXECUTION_ERROR", "The server built an answer that is not valid OCP", solve_id)
        return answer

    # ------------------------------------------------------------------------------------------------------
    # Get capability

    @cached_property
    def capability(self) -> dict[str, Any]:
        offer, package = self.offer, self.package
        limitations = list(offer.limitations)
        for extension in self.extensions:
            limitations += extension.limitations(self)
        # Keyed by each extension's identifier (basic/extensions.mdx, "Extension objects").
        listed = {
            e.id: {"version": e.version, "required": False, "value": e.capability_value(self)} for e in self.extensions
        }
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "kind": "GetCapabilityResult",
            "serverInfo": dict(offer.server_info),
            "problemDefinitions": copy.deepcopy(self.served_versions),
            "problemDefinition": package.served(),
            "objectives": [
                {
                    "id": oid,
                    "direction": d["direction"],
                    "parametersSchema": d["parametersSchema"],
                    "unit": package.metrics[d["metric"]]["unit"],
                }
                for oid, d in self._objectives.items()
            ],
            "constraints": [
                {
                    "id": c.id,
                    "supportedHardness": list(c.hardness),
                    "weighted": c.weighted,
                    "multipleInstances": c.multiple_instances,
                    "parametersSchema": package.constraints[c.id]["parametersSchema"],
                    "unit": package.constraints[c.id]["unit"],
                }
                for c in offer.constraints
            ],
            "combinedObjectiveForms": list(self.combined_objective_forms),
            "certificateKinds": list(self.certificate_kinds),
            "metrics": [],
            "openEnums": [
                {"field": e["field"], "values": [{"value": v["value"]} for v in e["knownValues"]]}
                for e in package.definition["openEnums"]
            ],
            # This SDK offers the definition's own objectives and constraints only, so nothing reads vendor data.
            "vendorData": [],
            "selectionSchema": self.selection_schema,
            "suggestedSelection": copy.deepcopy(offer.suggested_selection),
            "solveParametersSchema": offer.solve_parameters_schema,
            "repeatable": offer.repeatable,
            "budget": dict(offer.budget),
            # Each binding adds its own limits when it starts serving (`serve_on`): a server lists the network
            # bindings it serves (capability.mdx, "Size limits").
            "sizeLimits": {},
            "jobSupport": offer.job_support,
            "jobs": self.jobs.policy() if self.jobs is not None else None,
            "limitations": limitations,
        } | ({"extensions": listed} if listed else {})

    @cached_property
    def combined_objective_forms(self) -> tuple[str, ...]:
        """The combined objective forms this server computes (capability.mdx, "Combined objective forms"): the
        definition's `combinedObjective`, the weighted sum for one assembled from a lock, and `lexicographic` when the
        offer takes ranked selections."""
        form = self.package.definition["combinedObjective"]["form"]
        return (form, "lexicographic") if self.offer.lexicographic and form != "lexicographic" else (form,)

    @property
    def lexicographic(self) -> bool:
        """Whether this server takes ranked selections (selection.mdx, "Selected objectives and constraints")."""
        return "lexicographic" in self.combined_objective_forms

    @cached_property
    def selection_schema(self) -> dict[str, Any]:
        """A standalone JSON Schema for the selections this server accepts (capability.mdx, "Selection schema")."""
        # With `lexicographic`, a selection is either without ranks, or ranked: every objective with a rank and a
        # resolution, every soft instance with a rank. A hard instance never has a rank (selection.mdx).
        ranks = self.lexicographic
        rank = {"rank": {"type": "integer", "minimum": 1}} if ranks else {}
        resolution = {"resolution": {"type": "number", "minimum": 0}} if ranks else {}
        objective_items = [
            {
                "type": "object",
                "properties": {
                    "id": {"const": oid},
                    "weight": {"type": "number", "minimum": 0},
                    **rank,
                    **resolution,
                    "parameters": _embedded(d["parametersSchema"]),
                },
                "required": ["id", "weight"],
                "additionalProperties": False,
            }
            for oid, d in self._objectives.items()
        ]
        constraint_items: list[dict[str, Any]] = []
        once: list[dict[str, Any]] = []
        for c in self.offer.constraints:
            base = {
                "id": {"const": c.id},
                "instanceId": {"type": "string", "minLength": 1},
                "parameters": _embedded(self.package.constraints[c.id]["parametersSchema"]),
            }
            if "hard" in c.hardness:
                constraint_items.append(
                    {
                        "type": "object",
                        "properties": base | {"hardness": {"const": "hard"}},
                        "required": ["id", "hardness"],
                        "additionalProperties": False,
                    }
                )
            if "soft" in c.hardness:
                weight = {"type": "number", "minimum": 0} if c.weighted else {"const": 1}
                constraint_items.append(
                    {
                        "type": "object",
                        "properties": base | {"hardness": {"const": "soft"}, "weight": weight} | rank,
                        "required": ["id", "hardness", "weight"],
                        "additionalProperties": False,
                    }
                )
            if not c.multiple_instances:
                once.append({"contains": {"properties": {"id": {"const": c.id}}}, "minContains": 0, "maxContains": 1})
        objectives: dict[str, Any] = {"type": "array", "items": {"anyOf": objective_items}}
        if self.offer.require_objective:
            objectives["minItems"] = 1
        constraints: dict[str, Any] = {
            "type": "array",
            "items": {"anyOf": constraint_items} if constraint_items else False,
        }
        if once:
            constraints["allOf"] = once
        schema: dict[str, Any] = {
            "$schema": DIALECT,
            "type": "object",
            "properties": {"objectives": objectives, "constraints": constraints},
            "required": ["objectives", "constraints"],
        }
        if ranks:
            schema["anyOf"] = [
                {
                    "$comment": "Without ranks: no rank and no resolution anywhere; combined as the weighted sum.",
                    "properties": {
                        "objectives": {
                            "items": {"not": {"anyOf": [{"required": ["rank"]}, {"required": ["resolution"]}]}}
                        },
                        "constraints": {"items": {"not": {"required": ["rank"]}}},
                    },
                },
                {
                    "$comment": "Ranked: every objective has a rank and a resolution, every soft instance a rank; "
                    "combined lexicographic.",
                    "properties": {
                        "objectives": {"items": {"required": ["rank", "resolution"]}},
                        "constraints": {
                            "items": {
                                "if": {"properties": {"hardness": {"const": "soft"}}},
                                "then": {"required": ["rank"]},
                            }
                        },
                    },
                },
            ]
        return standalone(schema)  # type: ignore[return-value]

    def limits_on(self, binding: str) -> BindingLimits:
        """The offer's size limits for a network binding."""
        return {"http": self.offer.http_limits, "mcp": self.offer.mcp_limits}[binding]

    def serve_on(self, binding: str, limits: BindingLimits | None = None) -> BindingLimits:
        """Called by a network binding as it starts: its size limits (the offer's, or those `Servers` gives) join the
        capability, and the binding enforces them (capability.mdx, "Size limits")."""
        limits = limits or self.limits_on(binding)
        self.capability["sizeLimits"][binding] = limits.declared()
        problems = core_errors("GetCapabilityResult", self.capability)
        if problems:  # below the specification's floor of 128 KiB and 1 MiB
            del self.capability["sizeLimits"][binding]
            raise ValueError(f"the {binding} size limits are not valid: {problems[:2]}")
        return limits

    def get_capability(self, message: Any) -> dict[str, Any]:
        self._check_call(message, "GetCapabilityRequest")
        return copy.deepcopy(self.capability)

    def _check_offer(self) -> None:
        """Honest by construction: refuse to start with a capability the SDK could not keep."""
        problems = core_errors("GetCapabilityResult", self.capability)
        if problems:
            raise ValueError(f"the capability is not valid: {problems[:3]}")
        if list(self._solve_parameters.iter_errors({})):
            raise ValueError("solve_parameters_schema must accept {} (capability.mdx, 'Solve parameters')")
        if references_outside(self.offer.solve_parameters_schema):
            raise ValueError("solve_parameters_schema must be standalone: internal references only")
        issues = self._selection_issues(self.offer.suggested_selection)
        if issues:
            raise ValueError(f"suggested_selection is not one this server accepts: {issues}")

    # ------------------------------------------------------------------------------------------------------
    # Checks of the call: a Failure when they fail

    def _check_call(self, message: Any, kind: str) -> None:
        if not isinstance(message, dict):
            raise CallFailed(failure("INVALID_REQUEST", "A request is a JSON object"))
        # An issue for a place where the message breaks Core (its schema, or I-JSON, which every message is) carries
        # INVALID_DATA, its path a JSON Pointer into the message (schema.mdx, "Issue"; conformance.mdx, "How checks
        # are judged").
        refused = not_ijson(message)
        if refused is not None:
            raise CallFailed(refused)
        solve_id = solve_id_of(message)
        version = message.get("protocolVersion")
        # The protocol version is checked before the Core schema, which is the schema of one protocol version
        # (basic/index.mdx, "Failures", VERSION_MISMATCH).
        if isinstance(version, str) and version != PROTOCOL_VERSION:
            mismatch = failure(
                "VERSION_MISMATCH",
                f"This server supports protocol version {PROTOCOL_VERSION} only",
                solve_id,
                [_issue("VERSION_MISMATCH", "/protocolVersion", f"{version} is not supported")],
            )
            mismatch["error"]["supportedProtocolVersions"] = [PROTOCOL_VERSION]
            raise CallFailed(mismatch)
        # A message without its kind or protocol version gets a Failure naming exactly what is missing and the value
        # to send, so that a caller (an agent over MCP, say) can correct the next call from the error alone.
        wanted = {"kind": kind, "protocolVersion": PROTOCOL_VERSION}
        missing = [name for name in wanted if name not in message]
        if missing:
            add = " and ".join(f'"{name}": "{wanted[name]}"' for name in missing)
            text = f"This operation takes a {kind}; the message has no {' and no '.join(missing)}: add {add}"
            wrapped = [k for k, v in message.items() if isinstance(v, dict) and v.get("kind") == kind]
            if wrapped:
                text += f'. Send the {kind} itself, not wrapped in "{wrapped[0]}"'
            raise CallFailed(
                failure(
                    "INVALID_REQUEST",
                    text,
                    solve_id,
                    [_issue("INVALID_DATA", f"/{name}", f"missing; expected {wanted[name]}") for name in missing],
                )
            )
        if message["kind"] != kind:
            raise CallFailed(
                failure(
                    "INVALID_REQUEST",
                    f"This operation takes a {kind}, not {message['kind']!r}",
                    solve_id,
                    [_issue("INVALID_DATA", "/kind", f"expected {kind}")],
                )
            )
        issues = schema_issues(core_validator(kind), message, "", "INVALID_DATA")
        if issues:
            raise CallFailed(failure("INVALID_REQUEST", f"The message is not a valid {kind}", solve_id, issues))
        # `extensions` is keyed by identifier, so an extension appears once; a message that repeats a key is refused
        # when it is parsed (basic/extensions.mdx; `ocp_sdk.wire.loads`).
        reference = message.get("problemDefinition")
        if reference is not None and not self.package.matches(reference):
            raise CallFailed(
                failure(
                    "VERSION_MISMATCH",
                    "This server implements "
                    + ", ".join(f"{v['id']} {v['version']}" for v in self.served_versions)
                    + " only",
                    solve_id,
                    [
                        _issue(
                            "VERSION_MISMATCH",
                            "/problemDefinition",
                            f"{reference['id']} {reference['version']} is not supported",
                        )
                    ],
                )
            )
        supported = {(e.id, e.version): e for e in self.extensions}
        for key, extension in message.get("extensions", {}).items():
            # An extension's version is matched exactly (basic/extensions.mdx).
            found = supported.get((key, extension["version"]))
            if found is not None:
                found.check_entry(self, message, key)
            elif extension["required"]:
                raise CallFailed(
                    failure(
                        "UNSUPPORTED_EXTENSION",
                        "The message requires an extension this server does not support",
                        solve_id,
                        [
                            _issue(
                                "UNSUPPORTED_EXTENSION",
                                "/extensions" + pointer([key]),
                                f"{key} {extension['version']} is not supported",
                            )
                        ],
                    )
                )

    def _budget_issues(self, message: dict[str, Any]) -> list[dict[str, str]]:
        """A time limit outside the capability's `budget` is an issue in the result, never adjusted
        (capability.mdx, "Budget")."""
        if "budget" not in message:
            return []
        limit = message["budget"]["timeLimitMs"]
        low, high = self.offer.budget.get("minTimeLimitMs"), self.offer.budget.get("maxTimeLimitMs")
        problem = None
        if low is not None and limit < low:
            problem = f"{limit} ms is below this server's minimum of {low} ms"
        if high is not None and limit > high:
            problem = f"{limit} ms is above this server's maximum of {high} ms"
        return [_issue("UNSUPPORTED_SELECTION", "/budget/timeLimitMs", problem)] if problem else []

    def _prepared(self, message: dict[str, Any]) -> dict[str, Any]:
        """The request as each extension prepares it for validation, such as with a document fetched in place of a
        reference. The caller's message is left as it is, so a job is still compared with the request as sent."""
        for extension in self.extensions:
            message = extension.prepare_request(self, message)
        return message

    def _finished(self, request: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        """The result as each extension finishes it, such as with its solution kept and sent by reference."""
        for extension in self.extensions:
            result = extension.finish_result(self, request, result)
        return result

    # ------------------------------------------------------------------------------------------------------
    # Checks of the content: issues in a result

    def _item_checks(self, message: dict[str, Any]) -> tuple[list[dict[str, str]], bool]:
        """Every issue of the selection's form, in the request's order, objectives first, as the definition checks
        them (problem-definitions.mdx, "Assembly"; selection.mdx, "Selected objectives and constraints"): an ID the
        capability does not offer is UNSUPPORTED_SELECTION at its `id`; an objective selected again, or an instance ID
        used again, DUPLICATE_ID at the second item; then ranks and resolutions, one issue for each item that lacks
        either or both, hardness and weight, and the parameters against their schema. An unknown or repeated item's
        other checks are skipped.

        Also whether the selection breaks a schema, the capability's or a parameters schema: Selection's own rules,
        which read no input (a repeated ID, ranks and resolutions), do not, so the definition's checks still run after
        them (validate.mdx, "Rules"). These are the protocol's rules, checked here before the definition's for every
        definition served, one published for an earlier protocol version included (selection.mdx)."""
        issues: list[dict[str, str]] = []
        broken = False

        def against_schema(issue: dict[str, str]) -> None:
            nonlocal broken
            issues.append(issue)
            broken = True

        is_ranked = ranked(message)
        if is_ranked and not self.lexicographic:
            # One issue, at the first rank in the request (selection.mdx, the table of rank mistakes).
            first = [f"/objectives/{i}/rank" for i, o in enumerate(message["objectives"]) if "rank" in o] + [
                f"/constraints/{i}/rank"
                for i, c in enumerate(message["constraints"])
                if "rank" in c and c["hardness"] == "soft"
            ]
            forms = " and ".join(self.combined_objective_forms)
            against_schema(_issue("UNSUPPORTED_SELECTION", first[0], f"This server computes {forms} only, not ranks"))
        rank_items = is_ranked and self.lexicographic
        seen: dict[str, int] = {}
        for i, objective in enumerate(message["objectives"]):
            path = f"/objectives/{i}"
            if objective["id"] not in self._objectives:
                against_schema(
                    _issue("UNSUPPORTED_SELECTION", f"{path}/id", f"Objective {objective['id']} is not offered")
                )
                continue
            if objective["id"] in seen:
                used = f"{objective['id']} is already selected at /objectives/{seen[objective['id']]}"
                issues.append(_issue("DUPLICATE_ID", path, used))
                continue
            seen[objective["id"]] = i
            if rank_items and ("rank" not in objective or "resolution" not in objective):
                # One issue at the item, though both are missing (problem-definitions.mdx, "Assembly").
                lacks = " and ".join(name for name in ("rank", "resolution") if name not in objective)
                issues.append(_issue("UNSUPPORTED_SELECTION", path, f"A ranked selection needs its {lacks}"))
            elif not is_ranked and "resolution" in objective:
                issues.append(_issue("UNSUPPORTED_SELECTION", f"{path}/resolution", "A resolution needs ranks"))
            for issue in schema_issues(
                self._parameters["objectives", objective["id"]],
                objective.get("parameters", {}),
                f"{path}/parameters",
                "UNSUPPORTED_SELECTION",
            ):
                against_schema(issue)
        if self.offer.require_objective and not message["objectives"]:
            against_schema(_issue("UNSUPPORTED_SELECTION", "/objectives", "This server needs an objective"))
        instances: dict[str, int] = {}
        selected: set[str] = set()
        for i, constraint in enumerate(message["constraints"]):
            path = f"/constraints/{i}"
            offered = self._constraints.get(constraint["id"])
            if offered is None:
                against_schema(
                    _issue("UNSUPPORTED_SELECTION", f"{path}/id", f"Constraint {constraint['id']} is not offered")
                )
                continue
            instance = constraint.get("instanceId", constraint["id"])
            if instance in instances:
                used = f"instance ID {instance} is already used by /constraints/{instances[instance]}"
                issues.append(_issue("DUPLICATE_ID", path, used))
                continue
            instances[instance] = i
            soft = constraint["hardness"] == "soft"
            if constraint["hardness"] not in offered.hardness:
                hardness = f"{constraint['id']} can be {' or '.join(offered.hardness)} only"
                against_schema(_issue("UNSUPPORTED_SELECTION", f"{path}/hardness", hardness))
            elif soft and not offered.weighted and constraint["weight"] != 1:
                weight = f"{constraint['id']} takes weight 1 only"
                against_schema(_issue("UNSUPPORTED_SELECTION", f"{path}/weight", weight))
            if rank_items and soft and "rank" not in constraint:
                issues.append(
                    _issue("UNSUPPORTED_SELECTION", path, "A ranked selection needs every soft instance's rank")
                )
            if constraint["id"] in selected and not offered.multiple_instances:
                once = f"{constraint['id']} can be selected once only"
                against_schema(_issue("UNSUPPORTED_SELECTION", path, once))
            selected.add(constraint["id"])
            for issue in schema_issues(
                self._parameters["constraints", constraint["id"]],
                constraint.get("parameters", {}),
                f"{path}/parameters",
                "UNSUPPORTED_SELECTION",
            ):
                against_schema(issue)
        if not issues:  # the served selection schema has the last word, so the two can never disagree
            selection = {"objectives": message["objectives"], "constraints": message["constraints"]}
            for issue in schema_issues(self._selection, selection, "", "UNSUPPORTED_SELECTION"):
                against_schema(issue)
        return issues, broken

    def _selection_issues(self, message: dict[str, Any]) -> list[dict[str, str]]:
        return self._item_checks(message)[0]

    def _applied_objective(self, objective: dict[str, Any]) -> dict[str, Any]:
        """An objective as applied: its parameters' defaults filled in, and its rank and resolution as sent when this
        server takes ranks (`AppliedObjective`)."""
        ranks = {k: objective[k] for k in ("rank", "resolution") if k in objective} if self.lexicographic else {}
        defaults = _defaults(self._objectives[objective["id"]]["parametersSchema"])
        return (
            {"id": objective["id"], "weight": objective["weight"]}
            | ranks
            | {"parameters": defaults | objective.get("parameters", {})}
        )

    def _applied_constraint(self, constraint: dict[str, Any]) -> dict[str, Any]:
        """A constraint instance as applied: its instance ID and its parameters' defaults filled in, and a soft
        instance's rank as sent when this server takes ranks (`AppliedConstraint`)."""
        soft = constraint["hardness"] == "soft"
        ranks = {"rank": constraint["rank"]} if self.lexicographic and soft and "rank" in constraint else {}
        defaults = _defaults(self.package.constraints[constraint["id"]]["parametersSchema"])
        return (
            {
                "id": constraint["id"],
                "instanceId": constraint.get("instanceId", constraint["id"]),
                "hardness": constraint["hardness"],
                "weight": constraint["weight"] if soft else None,
            }
            | ranks
            | {"parameters": defaults | constraint.get("parameters", {})}
        )

    def _applied(self, message: dict[str, Any]) -> dict[str, Any]:
        """The selection with every default filled in (input-schema.mdx, "Applied selection"), for a selection without
        issues: in a ranked one every objective has its rank and resolution and every soft instance its rank, in one
        without ranks none has either (AppliedObjective).

        A parameter default the parameters schema gives is written out; a parameter whose absence the
        definition describes in words (`whenAbsent`) stays absent, with the definition's meaning
        (basic/index.mdx, "Defaults").
        """
        return {
            "objectives": [self._applied_objective(o) for o in message["objectives"]],
            "constraints": [self._applied_constraint(c) for c in message["constraints"]],
        }

    def _definition_checks(self, message: dict[str, Any], selection: list[dict[str, str]]) -> list[dict[str, str]]:
        """The reference evaluator's issues for a request whose selection broke Selection's rules only. A repeated
        objective or instance ID is DUPLICATE_ID at the second item, which the definition's checks leave out
        (problem-definitions.mdx, "Assembly"), so the evaluator gets the selection without it and its issues' paths
        are those of the request. Selection's rules are the protocol's and are checked here first, so what an
        evaluator written for an earlier protocol version answers about a repeat, such as `scheduling.shifts` 0.2.0's
        UNSUPPORTED_SELECTION, is superseded (selection.mdx, "Selected objectives and constraints")."""
        repeated = {i["path"] for i in selection if i["code"] == "DUPLICATE_ID"}
        kept: dict[str, list[int]] = {
            kind: [n for n in range(len(message[kind])) if f"/{kind}/{n}" not in repeated]
            for kind in ("objectives", "constraints")
        }
        sent = {kind: [message[kind][n] for n in kept[kind]] for kind in kept}
        answer = self.package.evaluate({"input": message["input"], **self._applied(sent)})

        def at_request(issue: dict[str, str]) -> dict[str, str]:
            match = ITEM_PATH.match(issue["path"])
            if match is None or int(match["index"]) >= len(kept[match["kind"]]):
                return issue
            index = kept[match["kind"]][int(match["index"])]
            return issue | {"path": f"/{match['kind']}/{index}{match['rest']}"}

        return [at_request(i) for i in answer["issues"]]

    def _request_issues(self, message: dict[str, Any]) -> tuple[list[dict[str, str]], dict[str, Any] | None]:
        """Every issue with a validate, solve or evaluate request; and its applied selection when it has none.

        Validation lists every issue it finds, in two steps (validate.mdx, "Rules"). First, always, the schemas and the
        selection's form: the input against the input schema, each selected item against the capability and its
        parameters against their schema, the keys of selected vendor parts against theirs, and Selection's rules,
        which read no input; with them, the solve parameters, the budget and an evaluate request's solution against
        the solution schema. Then the Problem Definition's own checks, the reference evaluator's without a solution,
        only when the input, the selection, the vendor data keys and a solution pass the first step, since they may
        rely on what those schemas accept: a request that breaks one gets the first step's issues and no others. A
        refused solve parameter or time limit holds back nothing, since no definition check reads it. The evaluator
        checks Selection's rules again; each issue is reported once. With a solution and no issue, measuring it
        checks the rest (`_measure`).
        """
        selection, broken = self._item_checks(message)
        data = schema_issues(self.package.input_validator, message["input"], "/input", "INVALID_DATA")
        data += self._vendor_data_issues(message)
        rest = self._budget_issues(message)
        if "solveParameters" in message:
            rest += schema_issues(
                self._solve_parameters, message["solveParameters"], "/solveParameters", "UNSUPPORTED_SELECTION"
            )
        shape = []
        if "solution" in message:
            shape = schema_issues(self.package.solution_validator, message["solution"], "/solution", "INVALID_DATA")
        if not (selection or data or rest or shape):
            applied = self._applied(message)
            if "solution" not in message:
                answer = self.package.evaluate({"input": message["input"], **applied})
                if answer["issues"]:
                    return answer["issues"], None
            return [], applied
        found: list[dict[str, str]] = []
        if not (data or broken or shape):
            found = _once(selection, self._definition_checks(message, selection))
        # The order carries no meaning (validate.mdx, "Rules"): the input's issues first, the selection's, the rest.
        lead = next((n for n, i in enumerate(found) if not i["path"].startswith("/input")), len(found))
        return data + found[:lead] + selection + found[lead:] + rest + shape, None

    # ------------------------------------------------------------------------------------------------------
    # Get input schema and validate

    def get_input_schema(self, message: Any) -> dict[str, Any]:
        self._check_call(message, "GetInputSchemaRequest")
        result = {
            "protocolVersion": PROTOCOL_VERSION,
            "kind": "GetInputSchemaResult",
            "problemDefinition": self.package.version_entry,
        }
        issues = self._selection_issues(message)
        if issues:
            return result | {
                "valid": False,
                "appliedSelection": None,
                "inputSchema": None,
                "requiredFields": [],
                "recommendedFields": [],
                "issues": issues,
            }
        applied = self._applied(message)
        return result | {
            "valid": True,
            "appliedSelection": applied,
            "inputSchema": self._input_schema_for(applied),
            "requiredFields": [
                {"path": "/input" + f["path"], "reason": f["description"], "unit": f["unit"]}
                for f in self.package.definition["inputFields"]
                if f["presence"] == "required" or self._needed_by(f, applied)
            ]
            # A selected vendor part's key marked `requiredWhenRead` (input-schema.mdx, "Input schema").
            + [
                {
                    "path": f"/input{vd['at']}/vendorData" + pointer([vd["key"]]),
                    "reason": vd["definition"],
                    "unit": None,
                }
                for vd in self._vendor_data_read(applied)
                if vd["requiredWhenRead"]
            ],
            "recommendedFields": self._recommended_fields(applied),
            "issues": [],
        }

    @staticmethod
    def _needed_by(field: dict[str, Any], applied: dict[str, Any]) -> bool:
        chosen = {o["id"] for o in applied["objectives"]} | {c["id"] for c in applied["constraints"]}
        soft = {c["id"] for c in applied["constraints"] if c["hardness"] == "soft"}
        return bool(set(field["requiredBy"]) & chosen or set(field["requiredWhenSoft"]) & soft)

    def _recommended_fields(self, applied: dict[str, Any]) -> list[dict[str, Any]]:
        """Objective parameters with a default, such as scales, when several objectives are selected
        (problem-definitions.mdx, "Combined objective")."""
        found = []
        if len(applied["objectives"]) > 1:
            for i, objective in enumerate(applied["objectives"]):
                definition = self._objectives[objective["id"]]
                defaults = _defaults(definition["parametersSchema"])
                for field in definition["parameterFields"]:
                    if field["name"] in defaults:
                        found.append(
                            {
                                "path": f"/objectives/{i}/parameters/{field['name']}",
                                "reason": field["description"],
                                "unit": field["unit"],
                                "default": defaults[field["name"]],
                            }
                        )
        return found

    def _input_schema_for(self, applied: dict[str, Any]) -> dict[str, Any] | bool:
        """The definition's input schema, made standalone, with the fields this selection needs made required.

        Every input it accepts is valid against the definition's input schema, and it requires nothing the definition
        leaves optional for the selection, as input-schema.mdx asks: a server that needs more serves a refinement.
        """
        schema = standalone(self.package.definition["inputSchema"])
        changed = schema != self.package.definition["inputSchema"]
        for field in self.package.definition["inputFields"]:
            if field["presence"] == "required" or not self._needed_by(field, applied):
                continue
            *parents, name = field["path"].split("/")[1:]
            node: Any = schema
            for step in parents:
                node = node.get("items") if step == "-" else node.get("properties", {}).get(step)
                if not isinstance(node, dict):
                    break
            else:
                if name not in node.setdefault("required", []):
                    node["required"].append(name)
                    changed = True
        # A selected vendor part's keys: their schemas apply, and a key marked `requiredWhenRead` is required at every
        # object it is declared at (problem-definitions.mdx, "Vendor data").
        for vd in self._vendor_data_read(applied):
            node = schema
            for step in [s for s in vd["at"].split("/")[1:] if s]:
                node = node.get("items") if step == "-" else node.get("properties", {}).get(step)
                if not isinstance(node, dict):
                    break
            else:
                slot = node.get("properties", {}).get("vendorData")
                if isinstance(slot, dict):
                    slot.setdefault("properties", {})[vd["key"]] = _embedded(vd["schema"])
                    if vd["requiredWhenRead"]:
                        slot.setdefault("required", []).append(vd["key"])
                    changed = True
        if changed and isinstance(schema, dict):
            schema.pop("$id", None)  # no longer the definition's schema
        return schema

    def validate(self, message: Any) -> dict[str, Any]:
        self._check_call(message, "ValidateRequest")
        message = self._prepared(message)
        issues, _ = self._request_issues(message)
        return self._finished(
            message,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "kind": "ValidateResult",
                "solveId": message["solveId"],
                "valid": not issues,
                "issues": issues,
            },
        )

    # ------------------------------------------------------------------------------------------------------
    # Measuring a plan with the reference evaluator

    def _measure(self, message: dict[str, Any], applied: dict[str, Any], solution: dict[str, Any]) -> dict[str, Any]:
        """The evaluator's response for a plan, as Core metrics and constraint evaluations.

        The numbers come from the definition's reference evaluator, run by this server; the limitations name the
        evaluator.
        """
        answer = self.package.evaluate({"input": message["input"], **applied, "solution": solution})
        id_of = {c["instanceId"]: c["id"] for c in applied["constraints"]}
        metrics = []
        for m in answer["metrics"]:
            metric = {"id": m["id"], "unit": self.package.metrics[m["id"]]["unit"]}
            if "parameters" in m:
                metric["parameters"] = m["parameters"]
            metrics.append(metric | {"value": m["value"], "reason": m["reason"]})
        constraints = []
        for c in answer["constraints"]:
            cid = id_of[c["instanceId"]]
            entry = {
                "id": cid,
                "instanceId": c["instanceId"],
                "unit": self.package.constraints[cid]["unit"],
                "violation": c["violation"],
                "penalty": c["penalty"],
                "reason": c["reason"],
            }
            if c["violation"] is not None:
                entry["locations"] = c["locations"]
            constraints.append(entry)
        return answer | {"metrics": metrics, "constraints": constraints}

    def _vendor_data_read(self, selection: dict[str, Any]) -> list[dict[str, Any]]:
        """The definition's vendor data keys (`definition.json`'s `vendorData`) that a selected objective or
        constraint reads (`readBy`). A server declares no keys of its own with this SDK (problem-definitions.mdx,
        "Vendor data")."""
        chosen = {x["id"] for x in [*selection["objectives"], *selection["constraints"]]}
        return [vd for vd in self.package.definition.get("vendorData", []) if chosen & set(vd["readBy"])]

    def _read_vendor_data(self, applied: dict[str, Any]) -> frozenset[tuple[str, str]]:
        """The vendor data keys the solver may read for this selection, `(at, key)`: those of the selected vendor
        parts."""
        return frozenset((vd["at"], vd["key"]) for vd in self._vendor_data_read(applied))

    @cached_property
    def _vendor_data_validators(self) -> dict[tuple[str, str], Any]:
        return {(vd["at"], vd["key"]): validator(vd["schema"]) for vd in self.package.definition.get("vendorData", [])}

    def _vendor_data_issues(self, message: dict[str, Any]) -> list[dict[str, str]]:
        """A selected vendor part's keys against their schemas: INVALID_DATA at the key. Without its reader selected,
        a key's value is opaque, even one its schema refuses (problem-definitions.mdx, "Vendor data")."""
        issues = []
        for vd in self._vendor_data_read(message):
            check = self._vendor_data_validators[(vd["at"], vd["key"])]
            for path, item in objects_at(message["input"], vd["at"]):
                slot = item.get("vendorData")
                if isinstance(slot, dict) and vd["key"] in slot:
                    at = f"{path}/vendorData" + pointer([vd["key"]])
                    issues += schema_issues(check, slot[vd["key"]], at, "INVALID_DATA")
        return issues

    def _evaluator_limitations(self) -> list[str]:
        return [
            f"Metrics and constraint evaluations are computed by the reference evaluator of {self.package.id} "
            f"{self.package.version} (definition sha256 {self.package.digest}), run by this server",
        ]

    def _keeps_hard(self, applied: dict[str, Any], evaluations: list[dict[str, Any]]) -> bool:
        """Whether every hard instance is measured and satisfied within its constraint's `satisfiedWithin`."""
        hard = {c["instanceId"]: c["id"] for c in applied["constraints"] if c["hardness"] == "hard"}
        measured = {e["instanceId"]: e for e in evaluations}
        return all(
            (e := measured.get(instance)) is not None
            and e["violation"] is not None
            and e["violation"] <= self.package.constraints[cid]["satisfiedWithin"]
            for instance, cid in hard.items()
        )

    def _within(self, a: Any, b: Any, form: str | None = None) -> bool:
        """Two numbers equal within a combined objective form's agreement tolerance (problem-definitions.mdx,
        "Tolerances")."""
        if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
            return False
        tol = self.package.tolerance(form=form)
        return abs(a - b) <= max(tol["absolute"], tol["relative"] * max(abs(a), abs(b)))

    def _close(self, a: Any, b: Any) -> bool:
        """Equal within the combined objective's tolerance: the weighted sum's, or for the lists of `lexicographic`,
        that form's, item by item. A solver's ranked list may also agree by its raw values (`_objective_agrees`)."""
        if isinstance(a, list) and isinstance(b, list):
            return len(a) == len(b) and all(self._within(x, y, "lexicographic") for x, y in zip(a, b, strict=True))
        return self._within(a, b)

    def _objective_agrees(self, objective: Any, combined: Any, applied: dict[str, Any], answer: Any) -> bool:
        """Whether a solver report's `objective` is the plan's combined objective. Under lexicographic, a list agrees
        when each item does within the form's tolerance, or when the bucket rule gives it from raw values that agree
        with the evaluator's metrics; the report then carries the result's list, since a solver's own rounding may
        put an agreeing value across a bucket's edge (solve.mdx, "Ranked objectives", "Agreement")."""
        if isinstance(combined, list):
            return self.package.ranked_agrees(objective, applied, answer)
        return self._close(objective, combined)

    def _not_better(self, bound: Any, objective: Any) -> bool:
        """Whether a bound is no better than an objective value: no lower, within tolerance. Under `lexicographic`,
        item i of a bound bounds the i-th distinct rank used, in increasing order, among the plans equal to the result
        on every earlier item, the result's own plan among them, and the bound may stop early (solve.mdx, "Bound, gap
        and optimal"): so each item it has is no lower than the objective's item i."""
        if isinstance(bound, list) and isinstance(objective, list):
            return len(bound) <= len(objective) and all(
                self._within(b, o, "lexicographic")
                or (isinstance(b, (int, float)) and isinstance(o, (int, float)) and b <= o)
                for b, o in zip(bound, objective, strict=False)
            )
        if self._close(bound, objective):
            return True
        return isinstance(bound, (int, float)) and isinstance(objective, (int, float)) and bound <= objective

    def _gap_within(
        self, objective: Any, bound: Any, relative: float, absolute: float, form: str | None = None
    ) -> bool:
        """Whether the gap `objective - bound` is within the gap tolerances an optimality report states, those at which
        the solver stops and reports optimal (solve.mdx, "Statuses and proofs"): at most the absolute tolerance, or at
        most the relative one times |objective|, as Gurobi's `MIPGapAbs` and `MIPGap` stop a search when either
        holds, allowing the combined objective's agreement tolerance. Under `lexicographic`, every rank is bounded
        and each rank's gap is within them (solve.mdx, "Bound, gap and optimal")."""
        if isinstance(objective, list) and isinstance(bound, list):
            return len(objective) == len(bound) and all(
                self._gap_within(o, b, relative, absolute, "lexicographic")
                for o, b in zip(objective, bound, strict=True)
            )
        if not isinstance(objective, (int, float)) or not isinstance(bound, (int, float)):
            return False
        tol = self.package.tolerance(form=form)
        slack = max(tol["absolute"], tol["relative"] * max(abs(objective), abs(bound)))
        return objective - bound <= max(absolute, relative * abs(objective)) + slack

    # ------------------------------------------------------------------------------------------------------
    # Solve

    def solve(self, message: Any) -> dict[str, Any]:
        self._check_call(message, "SolveRequest")
        return self._solve_checked(self._prepared(message))

    def _solve_checked(
        self, message: dict[str, Any], stop_requested: Callable[[], bool] | None = None
    ) -> dict[str, Any]:
        """Solve a request whose call checks passed: validate its content again, run the solver, judge."""
        issues, applied = self._request_issues(message)
        result = self._solve_result_base(message, applied)
        if issues:
            return self._finished(message, result | self._unsolved(issues))
        observers = tuple(o for e in self.extensions if (o := e.observe_search(self, message)) is not None)
        started = time.monotonic()
        limit_ms = message["budget"]["timeLimitMs"]
        task = SolveTask(
            input=without_vendor_data(message["input"], self._read_vendor_data(applied)),
            # Copies: a solver may change what it is given, and the result reports what was applied.
            objectives=copied(applied["objectives"]),
            constraints=copied(applied["constraints"]),
            solve_parameters=copied(result["provenance"]["solveParameters"]),
            time_limit_ms=limit_ms,
            deadline=started + limit_ms / 1000,
            stop_requested=stop_requested or (lambda: False),
            started=started,
            observers=observers,
            stop_margin_s=max(0.0, self.offer.stop_margin_ms(limit_ms)) / 1000,
            measurer=lambda plan: self.measure_plan(message, applied, plan),
        )
        for observer in observers:
            observer.search_started(started)
        proposal = self.solver(task)
        # The search ends when the solver says so (`SolveTask.end_search`), or else when it returns.
        task.end_search()
        judged, dropped = self._judge(message, applied, proposal)
        # A limitation is Text, never empty (schema.mdx, "Provenance"): an empty note says nothing and is left out.
        result["provenance"]["limitations"] += [*(n for n in proposal.notes if n), *dropped]
        result = result | {"appliedSelection": applied, "issues": []} | judged
        for observer in observers:
            result = observer.finish_result(result, lambda plan: self.measure_plan(message, applied, plan))
        return self._finished(message, result)

    def measure_plan(
        self, message: dict[str, Any], applied: dict[str, Any], solution: dict[str, Any]
    ) -> dict[str, Any]:
        """A plan for `message`'s input and the applied selection, measured as a result's would be (see
        `ocp_sdk.extensions.Measure`). A plan that breaks the solution schema is neither valid nor feasible."""
        issues = schema_issues(self.package.solution_validator, solution, "/solution", "INVALID_DATA")
        if issues:
            return {
                "valid": False,
                "feasible": False,
                "combinedObjective": None,
                "metrics": [],
                "constraints": [],
                "issues": issues,
            }
        answer = self._measure(message, applied, solution)
        feasible = bool(answer["valid"]) and self._keeps_hard(applied, answer["constraints"])
        return {
            "valid": bool(answer["valid"]),
            "feasible": feasible,
            "combinedObjective": answer["combinedObjective"] if answer["valid"] else None,
            "metrics": answer["metrics"],
            "constraints": answer["constraints"],
            "issues": answer.get("issues", []),
        }

    def _solve_result_base(self, message: dict[str, Any], applied: dict[str, Any] | None) -> dict[str, Any]:
        """What every solve result carries; `message` is the request as read, references resolved, and `applied` its
        applied selection, or None when it has issues."""
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "kind": "SolveResult",
            "solveId": message["solveId"],
            "problemDefinition": self.package.version_entry,
            "provenance": {
                "implementation": dict(self.offer.server_info),
                "solver": dict(self.offer.solver_info),
                "solveId": message["solveId"],
                "solveParameters": _defaults(self.offer.solve_parameters_schema) | message["solveParameters"],
                "limitations": list(self.offer.limitations) + self._evaluator_limitations(),
                "fingerprints": fingerprints(message, applied),
            },
        }

    @staticmethod
    def _unsolved(issues: list[dict[str, str]]) -> dict[str, Any]:
        return {
            "appliedSelection": None,
            "issues": issues,
            "status": "unknown",
            "termination": "invalid_request",
            "solution": None,
            "combinedObjective": None,
            "proof": None,
            "metrics": [],
            "constraints": [],
            "objectiveBound": None,
        }

    def _judge(
        self, message: dict[str, Any], applied: dict[str, Any], proposal: Proposal
    ) -> tuple[dict[str, Any], list[str]]:
        """Status, plan and numbers for a proposal, as the reference evaluator measures it (solve.mdx,
        "Statuses and proofs" and "Termination"), and a note for the result's limitations when the solver's claim
        is not reported."""
        if proposal.termination not in ("completed", "time_limit", "search_limit", "cancelled", "search_exhausted"):
            raise ValueError(f"the solver returned termination {proposal.termination!r}")
        solution, answer = proposal.solution, None
        if solution is not None:
            if schema_issues(self.package.solution_validator, solution, "/solution", "INVALID_DATA"):
                raise CallFailed(
                    failure(
                        "EXECUTION_ERROR",
                        "The solver proposed a plan that breaks the solution schema",
                        message["solveId"],
                    )
                )
            answer = self._measure(message, applied, solution)
            # A plan that breaks a rule is not a solution and is never returned: the solve fails with
            # EXECUTION_ERROR (problem-definitions.mdx, "Rules").
            if not answer["valid"]:
                log.error("the solver proposed a plan that breaks a rule: %s", answer["issues"])
                raise CallFailed(
                    failure(
                        "EXECUTION_ERROR",
                        "The solver proposed a plan that breaks a rule of the problem",
                        message["solveId"],
                    )
                )
        proven = proposal.termination in PROVEN
        feasible = answer is not None and self._keeps_hard(applied, answer["constraints"])
        combined = answer["combinedObjective"] if answer else None
        tol = self.package.tolerance(form="lexicographic" if isinstance(combined, list) else None)
        within = f"the definition's agreement tolerance (absolute {tol['absolute']}, relative {tol['relative']})"
        bound, bound_dropped = proposal.bound, None
        # The combined objective is minimized, so a bound is a lower bound: a result's combinedObjective is never below
        # its objectiveBound by more than the agreement tolerance, rank by rank under lexicographic (solve.mdx,
        # "Statuses and proofs", "Bound, gap and optimal"). A bound the plan returned beats is not reported.
        if bound is not None and combined is not None and not self._not_better(bound, combined):
            bound_dropped = f"its bound {bound} is beaten by its plan's combined objective {combined} beyond {within}"
            log.warning("the solver's %s; the bound is not reported", bound_dropped)
            bound = None
        status, proof = ("feasible" if feasible else "unknown"), None
        dropped = None  # why the solver's claim is not reported, said in the result's limitations
        certificate = self._certificate(proposal)
        notes = []
        if proposal.certificate is not None and certificate is None:
            # A certificate the server cannot carry: the claim is reported as the solver's own, without it (solve.mdx,
            # "Statuses and proofs", "A certificate the server cannot carry").
            kind = proposal.certificate.get("kind")
            notes.append(
                f"The solver's certificate of kind {kind} is left out, since this server's certificateKinds does not "
                "list it; its claim is judged as the solver's own report"
            )
            log.warning(notes[0])
        if proposal.claim == "optimal" and certificate is not None:
            # A certificate a named checker checks (solve.mdx, "Statuses and proofs"); this server cannot check it, so
            # it reports it when nothing it measured contradicts the claim, as it does a solver's report.
            if not feasible:
                dropped = "its plan is not feasible"
            elif not proven:
                dropped = f"its search ended {proposal.termination}, not completed or search_exhausted"
            elif combined is None:
                # Nothing to compare another plan with: a selected objective's metric has no value for this plan
                # (problem-definitions.mdx, "Combined objective"; solve.mdx, "Statuses and proofs").
                dropped = NULL_COMBINED
            elif bound_dropped:
                dropped = bound_dropped
            else:
                status, proof = "optimal", certificate
        elif proposal.claim == "optimal":
            # An optimality report's `objective` equals the result's combinedObjective, its `bound` is not above
            # `objective`, and their gap is within the report's gap tolerances, each allowing the agreement tolerance
            # and, under lexicographic, rank by rank (solve.mdx, "Statuses and proofs").
            reported = proposal.objective if proposal.objective is not None else combined
            objective = (
                combined if isinstance(combined, list) else reported
            )  # a ranked report carries the result's list
            gaps = (proposal.relative_gap_tolerance, proposal.absolute_gap_tolerance)
            if not feasible:
                dropped = "its plan is not feasible"
            elif not proven:
                dropped = f"its search ended {proposal.termination}, not completed or search_exhausted"
            elif combined is None:
                # Nothing to compare another plan with: a selected objective's metric has no value for this plan
                # (problem-definitions.mdx, "Combined objective"; solve.mdx, "Statuses and proofs").
                dropped = NULL_COMBINED
            elif bound is None:
                dropped = bound_dropped or "it gave no bound"
            elif not self._objective_agrees(reported, combined, applied, answer):
                dropped = f"its objective {reported} is not the plan's combined objective {combined} within {within}"
            elif not self._not_better(bound, objective):
                dropped = f"its bound {bound} is above its objective {objective} beyond {within}"
            elif not self._gap_within(objective, bound, *gaps):
                dropped = (
                    f"its gap {objective} - {bound} is over its own gap tolerances (relative {gaps[0]}, "
                    f"absolute {gaps[1]}) and {within}"
                )
            else:
                status = "optimal"
                proof = {
                    "claim": "optimal",
                    "kind": "solver_reported",
                    "objective": objective,
                    "bound": bound,
                    "relativeGapTolerance": proposal.relative_gap_tolerance,
                    "absoluteGapTolerance": proposal.absolute_gap_tolerance,
                }
        elif proposal.claim == "infeasible":
            if feasible:
                dropped = "its plan keeps every hard constraint selected"
            elif not proven:
                dropped = f"its search ended {proposal.termination}, not completed or search_exhausted"
            elif certificate is not None and (stray := self._outside_conflict_set(applied, certificate)):
                # Every member of a conflict set is a hard instance of the applied selection; a soft member, or an ID
                # the applied selection does not have, makes the certificate invalid (solve.mdx, "Statuses and
                # proofs"), so it is not reported.
                dropped = f"its conflict set names {', '.join(stray)}, not hard instances of the applied selection"
            else:
                status = "infeasible"
                proof = certificate if certificate is not None else {"claim": "infeasible", "kind": "solver_reported"}
        if dropped:
            notes.append(f"The solver claimed {proposal.claim}; reported {status}, because {dropped}")
            log.warning(notes[-1])
        return {
            "status": status,
            "termination": proposal.termination,
            "solution": solution,
            "combinedObjective": combined,
            "proof": proof,
            "metrics": answer["metrics"] if answer else [],
            "constraints": answer["constraints"] if answer else [],
            "objectiveBound": bound,
        }, notes

    @cached_property
    def certificate_kinds(self) -> tuple[str, ...]:
        """The certificate kinds this server may return, as its capability lists them (capability.mdx, "Certificate
        kinds"): `conflict_set` when the offer says the solver gives conflict sets, then each vendor's kind an
        extension the server has carries. `solver_reported` is not a certificate and needs no entry."""
        kinds = ["conflict_set"] if self.offer.conflict_sets else []
        for extension in self.extensions:
            kinds += [k for k in extension.certificate_kinds if k not in kinds]
        return tuple(kinds)

    def _certificate(self, proposal: Proposal) -> dict[str, Any] | None:
        """The proposal's certificate as a proof (solve.mdx, "Statuses and proofs"): `conflict_set` for `infeasible`,
        or a vendor's kind, with its `checker` and `data`. A certificate that is not a valid proof of the claim is the
        solver's error. One of a kind the capability does not list is left out (None): the claim is then judged and
        reported as the solver's own, `solver_reported` (`_judge`)."""
        if proposal.certificate is None:
            return None
        if proposal.claim is None:
            raise ValueError("the solver gave a certificate without a claim")
        proof = {"claim": proposal.claim, **copied(proposal.certificate)}
        type_name = "OptimalityProof" if proposal.claim == "optimal" else "InfeasibilityProof"
        problems = core_errors(type_name, proof)
        if problems or proof["kind"] == "solver_reported" or proof["claim"] != proposal.claim:
            raise ValueError(f"the solver's certificate is not a valid {type_name}: {problems[:3]}")
        return proof if proof["kind"] in self.certificate_kinds else None

    @staticmethod
    def _outside_conflict_set(applied: dict[str, Any], proof: dict[str, Any]) -> list[str]:
        """The instance IDs a conflict set names that are not hard instances of the applied selection."""
        if proof["kind"] != "conflict_set":
            return []
        hard = {c["instanceId"] for c in applied["constraints"] if c["hardness"] == "hard"}
        return [i for i in proof["data"]["instances"] if i not in hard]

    # ------------------------------------------------------------------------------------------------------
    # Solve jobs (solve.mdx, "Solve jobs")

    def start_solve_job(self, message: Any) -> dict[str, Any]:
        self._check_call(message, "SolveRequest")
        assert self.jobs is not None
        existing = self.jobs.find(message)  # SOLVE_ID_CONFLICT is raised here, before anything else runs
        if existing is not None:
            return existing
        resolved = self._prepared(message)  # references are resolved before the job is returned
        issues, _ = self._request_issues(resolved)
        if issues:  # a request with issues gets its SolveResult directly, and no job
            return self._solve_result_base(resolved, None) | self._unsolved(issues)
        # Finds the job again before creating one: this call held no lock while it prepared and checked the request.
        return self.jobs.start(message, lambda stop: self._job_outcome(resolved, stop))

    def _job_outcome(self, message: dict[str, Any], stop: Callable[[], bool]) -> dict[str, Any]:
        try:
            return self._checked(self._solve_checked(message, stop), message["solveId"])
        except CallFailed as failed:
            return failed.failure
        except Refused as refused:
            return _refused(refused, message["solveId"])
        except EvaluatorError:
            return failure("EXECUTION_ERROR", "The problem definition's reference evaluator failed", message["solveId"])
        except Exception:
            log.exception("a solve job failed")
            return failure("EXECUTION_ERROR", "The server failed while solving", message["solveId"])

    def get_solve_job(self, message: Any) -> dict[str, Any]:
        self._check_call(message, "GetJobRequest")
        assert self.jobs is not None
        return self.jobs.get(message["jobId"])

    def cancel_solve_job(self, message: Any) -> dict[str, Any]:
        self._check_call(message, "CancelJobRequest")
        assert self.jobs is not None
        return self.jobs.cancel(message["jobId"])

    # ------------------------------------------------------------------------------------------------------
    # Evaluate

    def evaluate(self, message: Any) -> dict[str, Any]:
        self._check_call(message, "EvaluateRequest")
        message = self._prepared(message)
        result = {
            "protocolVersion": PROTOCOL_VERSION,
            "kind": "EvaluateResult",
            # A plan made by hand has no solve ID; the result then carries null (evaluate.mdx).
            "solveId": message.get("solveId"),
            "problemDefinition": self.package.version_entry,
            "evaluator": {"name": f"{self.package.id} reference evaluator", "version": self.package.version},
            "limitations": [
                "Measures the one solution given; not a proof of optimality",
                *self._evaluator_limitations(),
            ],
        }
        issues, applied = self._request_issues(message)
        answer = None if issues else self._measure(message, applied, message["solution"])
        # The selection applied, defaults filled in; null when the input or selection has issues (evaluate.mdx).
        result["appliedSelection"] = None if issues else applied
        if answer is None or not answer["valid"]:
            return self._finished(
                message,
                result
                | {
                    "valid": False,
                    "combinedObjective": None,
                    "metrics": [],
                    "constraints": [],
                    "issues": issues or answer["issues"],
                },
            )
        return self._finished(
            message,
            result
            | {
                "valid": True,
                "combinedObjective": answer["combinedObjective"],
                "metrics": answer["metrics"],
                "constraints": answer["constraints"],
                "issues": [],
            },
        )

    # ------------------------------------------------------------------------------------------------------
    # The request guide of the MCP binding (http-mcp.mdx, "Request guide")


class Servers:
    """Several Problem Definition versions served by one process (basic/versioning.mdx, "How a server matches a
    version"). Each `Server` serves one package; every capability lists all of them, and a request goes to the
    server whose package matches its `problemDefinition`. A capability request without one describes the first.
    Bindings take a `Servers` wherever they take a `Server`."""

    def __init__(self, servers: list[Server]) -> None:
        if not servers:
            raise ValueError("Servers needs at least one Server")
        _check_extension_names([e for s in servers for e in s.extensions])
        entries = [s.package.served_entry for s in servers]
        keys = [(e["id"], e["version"]) for e in entries]
        if len(set(keys)) != len(keys):
            raise ValueError(f"a version is served twice: {keys}")
        for s in servers:
            s.__dict__.pop("capability", None)  # recomputed with every served version
            s.served_versions = copy.deepcopy(entries)
            s._check_offer()
        # A solve ID names one request whichever version it is for, so every version sees every job (basic/index.mdx,
        # "Solve IDs").
        stores = [s.jobs for s in servers if s.jobs is not None]
        for store in stores[1:]:
            store.join(stores[0])
        self.servers = servers

    @property
    def first(self) -> Server:
        return self.servers[0]

    @property
    def package(self) -> DefinitionPackage:
        return self.first.package

    @property
    def offer(self) -> Offer:
        return self.first.offer

    @property
    def capability(self) -> dict[str, Any]:
        return self.first.capability

    @property
    def extensions(self) -> list[ServerExtension]:
        return self.first.extensions

    def offers(self, operation: str) -> bool:
        return any(s.offers(operation) for s in self.servers)

    def serve_on(self, binding: str) -> BindingLimits:
        """Every version declares, and the binding enforces, the smallest limits among the offers: a request over the
        limit is not read, so the version it is for is unknown (capability.mdx, "Size limits")."""
        offered = [s.limits_on(binding) for s in self.servers]
        limits = BindingLimits(
            max_request_bytes=min(lim.max_request_bytes for lim in offered),
            max_response_bytes=min(lim.max_response_bytes for lim in offered),
        )
        for s in self.servers:
            s.serve_on(binding, limits)
        return limits

    def _for(self, message: Any) -> Server:
        reference = message.get("problemDefinition") if isinstance(message, dict) else None
        if reference is None:
            return self.first
        # The highest matching version; the first server answers a version none serves, with VERSION_MISMATCH.
        matching = [s for s in self.servers if s.package.matches(reference)]
        return max(matching, key=lambda s: _version_key(s.package.version)) if matching else self.first

    def handle(self, operation: str, message: Any) -> dict[str, Any]:
        if operation in ("get_solve_job", "cancel_solve_job"):
            answer: dict[str, Any] | None = None
            for s in self.servers:
                answer = s.handle(operation, message)
                if not (answer.get("kind") == "Failure" and answer["error"]["code"] == "NOT_FOUND"):
                    return answer
            assert answer is not None
            return answer
        return self._for(message).handle(operation, message)


ITEM_PATH = re.compile(r"^/(?P<kind>objectives|constraints)/(?P<index>[0-9]+)(?P<rest>(/.*)?)$")


def _once(own: list[dict[str, str]], found: list[dict[str, str]]) -> list[dict[str, str]]:
    """The reference evaluator's issues without those of Selection's rules the server already reported at the same
    place: both check them, and each issue is reported once (validate.mdx, "Rules")."""
    pending = Counter((i["code"], i["path"]) for i in own)
    out = []
    for issue in found:
        key = (issue["code"], issue["path"])
        if pending[key] > 0:
            pending[key] -= 1
            continue
        out.append(issue)
    return out


def _version_key(version: str) -> tuple[int, ...]:
    core = version.split("-")[0].split("+")[0]
    return tuple(int(p) for p in core.split(".") if p.isdigit())

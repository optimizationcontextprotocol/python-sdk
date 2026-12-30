"""A small OCP client: one class for every binding, which checks each response against the request it sent.

A transport carries one call: `transport.call(operation, message)` returns the answer as parsed JSON. The
transports are `InProcessTransport` (below), `ocp_sdk.http_binding.HttpTransport` and
`ocp_sdk.mcp_binding.McpTransport`.

The client checks what the specification asks a client to check (basic/index.mdx, "Results" and "Solve
IDs"; http-mcp.mdx, "Reference server and clients"): the response is valid Core and of the kind the operation
returns, and one a message can carry (I-JSON); it requires no extension the client does not know; it keeps the
request's solve ID and problem definition version; the applied selection is the one sent, with the definition's
defaults filled in; a job is the one asked for. It does not retry, and it never sends a direct solve again on its own.

Nor does it send what the specification says a client must not: an extension the server's capability does not list,
or a job request when it says jobs are `forbidden`. It reads the capability for that, once for each version, and
raises `NotOffered`.
"""

from __future__ import annotations

import platform
import re
import uuid
from collections.abc import Mapping
from importlib.metadata import PackageNotFoundError, version
from typing import Any, Protocol

from .canonical import selection_fingerprint
from .canonical import sha256 as canonical_sha256
from .definition import DefinitionPackage
from .extensions import ClientExtension
from .schema import PROTOCOL_VERSION, core_errors
from .verification import Verification, served_version, verify
from .wire import copied, equal, unsafe_value


def _sdk_version() -> str:
    try:
        return version("ocp-sdk")
    except PackageNotFoundError:  # run from a source tree that was never installed
        return "unknown"


_HEADER_NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
_HEADER_VALUE = re.compile(r"[\x21-\x7e](?:[\t\x20-\x7e]*[\x21-\x7e])?")
_OWN_HEADERS = {"accept", "connection", "content-length", "content-type", "host", "transfer-encoding"}
"""What the transports set themselves, with MCP's own `Mcp-*`."""


def request_headers(headers: Mapping[str, str] | None) -> dict[str, str]:
    """The headers of a transport's every request: this SDK's User-Agent and the caller's `headers`, such as
    `{"Authorization": "Bearer ..."}`. Raises `ValueError` for one the transport sets itself, or one HTTP cannot
    carry; the message names the header and never holds its value, which may be a credential."""
    own = {"User-Agent": USER_AGENT}
    for name, value in (headers or {}).items():
        if not _HEADER_NAME.fullmatch(name):
            raise ValueError("a header's name is not one HTTP allows")
        if name.lower() in _OWN_HEADERS or name.lower().startswith("mcp-"):
            raise ValueError(f"the header {name} is set by the transport")
        if not _HEADER_VALUE.fullmatch(value):
            raise ValueError(f"the value of the header {name} is empty, or has a character HTTP does not allow there")
        if name.lower() == "user-agent":
            own.clear()
        own[name] = value
    return own


USER_AGENT = f"ocp-sdk-python/{_sdk_version()} {platform.python_implementation()}/{platform.python_version()}"
"""Sent as `User-Agent` on every HTTP request the SDK makes (the HTTP binding, MCP over Streamable HTTP, a
registry), so that a server's operator can tell clients apart (RFC 9110, "User-Agent")."""

CALL_TIMEOUT_S = 120.0
"""How long a client waits for the answer to a call that runs no search (capability, validate, evaluate, jobs)."""
SOLVE_MARGIN_S = 120.0
"""How long a client waits for a solve's answer beyond its time limit, which bounds the search only: checking the
request, building the model and measuring the plan come on top (solve.mdx, "Time budget")."""


def answer_timeout_s(operation: str, message: dict[str, Any]) -> float:
    """Seconds to wait for the answer to one call: a solve's time limit plus `SOLVE_MARGIN_S`, else `CALL_TIMEOUT_S`.
    Starting a solve job waits as long as a solve, since a server may answer it with the finished SolveResult."""
    if operation in ("solve", "start_solve_job"):
        budget = message.get("budget") if isinstance(message, dict) else None
        limit = budget.get("timeLimitMs") if isinstance(budget, dict) else None
        if isinstance(limit, (int, float)) and not isinstance(limit, bool) and limit > 0:
            return limit / 1000 + SOLVE_MARGIN_S
    return CALL_TIMEOUT_S


RESULT_KINDS = {
    "get_capability": ("GetCapabilityResult",),
    "get_input_schema": ("GetInputSchemaResult",),
    "validate": ("ValidateResult",),
    "solve": ("SolveResult",),
    "evaluate": ("EvaluateResult",),
    "start_solve_job": ("SolveJob", "SolveResult"),
    "get_solve_job": ("SolveJob",),
    "cancel_solve_job": ("SolveJob",),
}


class Transport(Protocol):
    def call(self, operation: str, message: dict[str, Any]) -> dict[str, Any]: ...


class OcpFailure(Exception):
    """The server answered with a `Failure`: the call was not answered."""

    def __init__(self, message: dict[str, Any]) -> None:
        super().__init__(f"{message['error']['code']}: {message['error']['message']}")
        self.message: dict[str, Any] | None = message
        self.code: str = message["error"]["code"]
        self.retryable: bool = message["error"]["retryable"]


class RequestTooLarge(OcpFailure):
    """A request larger than the server's declared size limit for the binding: the client did not send it, or the
    server closed the connection while the client was still sending it, so no `Failure` arrived. It carries the
    code `LIMIT_EXCEEDED`, as the `Failure` the binding prescribes would, so a caller handles both with one
    `except OcpFailure`; `message` is None. A server that supports the document references extension takes the
    input by reference instead."""

    def __init__(self, size: int, limit: int) -> None:
        Exception.__init__(
            self,
            f"LIMIT_EXCEEDED: the request is {size} bytes; this server accepts at most {limit} bytes over this "
            "binding (the capability's sizeLimits)",
        )
        self.message = None
        self.code, self.retryable = "LIMIT_EXCEEDED", False
        self.size, self.limit = size, limit


class ResponseMismatch(Exception):
    """The response breaks a rule the client checks: it is not valid OCP or does not answer the request sent."""


class NotOffered(ValueError):
    """The request was not sent: it uses an extension the server's capability does not list with that version, or
    asks for a job when the capability says jobs are `forbidden` (basic/extensions.mdx, "Support"; capability.mdx,
    "Job support")."""


class InProcessTransport:
    """Calls a `ocp_sdk.Server` in the same process (bindings/python-port.mdx)."""

    def __init__(self, server: Any) -> None:
        self.server = server

    def call(self, operation: str, message: dict[str, Any]) -> dict[str, Any]:
        return self.server.handle(operation, message)


def check_response(
    operation: str,
    request: dict[str, Any],
    response: Any,
    extensions: tuple[ClientExtension, ...] = (),
    capability: dict[str, Any] | None = None,
) -> list[str]:
    """Every rule the response breaks, as readable lines; empty when it answers the request. `extensions` add the
    rules of the extensions the client uses. With `capability`, the one for the request's Problem Definition, a
    parameter the server added to the applied selection must be a default of its schema."""
    if not isinstance(response, dict) or response.get("kind") not in (*RESULT_KINDS[operation], "Failure"):
        kind = response.get("kind") if isinstance(response, dict) else type(response).__name__
        return [f"{operation} answers {' or '.join(RESULT_KINDS[operation])} or Failure, not {kind}"]
    bad = unsafe_value(response)
    if bad is not None:
        return [f"not an I-JSON message: a value at {bad or '/'} no message can carry"]
    problems = core_errors(response["kind"], response)
    if problems:
        return [f"not a valid {response['kind']}: {p}" for p in problems[:5]]
    unknown = _unknown_required(request, response, extensions)
    if unknown:
        return unknown
    solve_id = request.get("solveId")
    if response["kind"] == "Failure":
        # A server that could not read the request, such as one over the size limit, cannot know its solve ID
        # and sends null (basic/index.mdx, "Failures"). Any other solve ID must be the request's.
        if response["solveId"] is not None and response["solveId"] != solve_id:
            return [f"the Failure's solveId is {response['solveId']!r}, the request's {solve_id!r}"]
        return []
    if response["kind"] == "SolveJob":
        found = []
        if "jobId" in request and response["jobId"] != request["jobId"]:
            found.append(f"the job is {response['jobId']!r}, the request's {request['jobId']!r}")
        if solve_id is not None and response["solveId"] != solve_id:
            found.append(f"the job's solveId is {response['solveId']!r}, the request's {solve_id!r}")
        if response["outcome"] is not None:
            if solve_id is not None:
                found += check_response("solve", request, response["outcome"], extensions, capability)
            else:
                found += _unknown_required(request, response["outcome"], extensions)
        return found
    found = [line for extension in extensions for line in extension.check_response(operation, request, response)]
    if "solveId" in response and response["solveId"] != solve_id:
        found.append(f"solveId is {response['solveId']!r}, the request's {solve_id!r}")
    # A result names the version it applied: the request's ID, major and minor version; the patch may differ
    # (basic/versioning.mdx, "How a server matches a version"). A capability asked for one version describes it.
    both = "problemDefinition" in response and "problemDefinition" in request
    if both and not _same_minor(response["problemDefinition"], request["problemDefinition"]):
        found.append("problemDefinition is not the version the request names")
    if response.get("appliedSelection"):
        found += _selection_differences(request, response["appliedSelection"], capability)
    provenance = response.get("provenance")
    if provenance and provenance["solveId"] != solve_id:
        found.append(f"provenance.solveId is {provenance['solveId']!r}, the request's {solve_id!r}")
    if provenance and "fingerprints" in provenance:
        found += _fingerprint_differences(response)
    if response["kind"] == "GetCapabilityResult":
        found += [f"problemDefinition: {d}" for d in _lock_differences(response["problemDefinition"])]
        for i, listed in enumerate(response["problemDefinitions"]):
            found += [f"problemDefinitions[{i}]: {d}" for d in _lock_differences(listed)]
            same = (listed["id"], listed["version"]) == (
                response["problemDefinition"]["id"],
                response["problemDefinition"]["version"],
            )
            if same and listed["lock"] != response["problemDefinition"]["lock"]:
                found.append(f"problemDefinitions[{i}].lock is not problemDefinition.lock")
    return found


def _unknown_required(
    request: dict[str, Any], message: dict[str, Any], extensions: tuple[ClientExtension, ...]
) -> list[str]:
    """The message's extensions marked `required: true` that the client does not know: a receiver must reject the
    message (basic/extensions.mdx). It knows the extensions it was given and those its own request uses."""
    known = {(e.id, e.version) for e in extensions}
    known |= {(key, entry["version"]) for key, entry in request.get("extensions", {}).items()}
    return [
        f"UNSUPPORTED_EXTENSION: the {message['kind']} requires the extension {key} {entry['version']}, which this "
        "client does not know"
        for key, entry in message.get("extensions", {}).items()
        if entry["required"] and (key, entry["version"]) not in known
    ]


def _fingerprint_differences(result: dict[str, Any]) -> list[str]:
    """A solve result's selection fingerprint (solve.mdx, "Provenance"). The input's is checked by `verify`, which
    reads the input as the server read it, references resolved; the definition's is `problemDefinition.digest`."""
    found = []
    prints = result["provenance"]["fingerprints"]
    applied = result["appliedSelection"]
    if applied is None and prints["selection"] is not None:
        found.append("provenance.fingerprints.selection is not null, though no selection was applied")
    if applied is not None and prints["selection"] != selection_fingerprint(applied):
        found.append("provenance.fingerprints.selection is not the digest of appliedSelection")
    return found


def _lock_differences(served: dict[str, Any]) -> list[str]:
    """A served definition's lock, described or listed: its RFC 8785 SHA-256 is the definition's digest
    (capability.mdx, "Served definition")."""
    lock = served.get("lock")
    if lock is None:
        return []
    found = []
    if canonical_sha256(lock) != served["digest"]["sha256"]:
        found.append("the lock does not have the definition's digest as its RFC 8785 SHA-256")
    if (lock["id"], lock["version"]) != (served["id"], served["version"]):
        found.append(f"the lock is for {lock['id']} {lock['version']}")
    return found


def _same_minor(applied: Any, requested: Any) -> bool:
    def minor(version: Any) -> Any:
        return tuple(version.split("-")[0].split(".")[:2]) if isinstance(version, str) else None

    return (
        isinstance(applied, dict)
        and isinstance(requested, dict)
        and applied.get("id") == requested.get("id")
        and minor(applied.get("version")) == minor(requested.get("version"))
    )


def _is_default(schema: Any, name: str, value: Any) -> bool:
    """Whether a parameters schema gives a parameter this value when it is left out."""
    prop = schema.get("properties", {}).get(name) if isinstance(schema, dict) else None
    return isinstance(prop, dict) and any(k in prop and equal(prop[k], value) for k in ("default", "const"))


def _added_parameters(request: dict[str, Any], applied: dict[str, Any]) -> bool:
    """Whether the server filled in a parameter the request left out."""
    return any(
        name not in s.get("parameters", {})
        for field in ("objectives", "constraints")
        for s, u in zip(request.get(field, []), applied[field], strict=False)
        for name in u["parameters"]
    )


def _selection_differences(
    request: dict[str, Any], applied: dict[str, Any], capability: dict[str, Any] | None
) -> list[str]:
    """The applied selection must be the one sent, every value the same and only the defaults the parameters schemas
    give added: a server fills in nothing else (basic/selection.mdx, "Applied selection")."""
    found = []
    for field in ("objectives", "constraints"):
        sent, used = request.get(field, []), applied[field]
        schemas = {item["id"]: item["parametersSchema"] for item in capability[field]} if capability else None
        if len(sent) != len(used):
            found.append(f"appliedSelection.{field} has {len(used)} items, the request {len(sent)}")
            continue
        for i, (s, u) in enumerate(zip(sent, used, strict=True)):
            expected = {"id": s["id"], "weight": s.get("weight")}
            if field == "constraints":
                expected |= {"instanceId": s.get("instanceId", s["id"]), "hardness": s["hardness"]}
            expected |= {name: s.get(name) for name in ("rank", "resolution") if name in s or name in u}
            for key, value in expected.items():
                if u.get(key) != value:
                    found.append(f"appliedSelection.{field}[{i}].{key} is {u.get(key)!r}, the request's {value!r}")
            for name, value in s.get("parameters", {}).items():
                if u["parameters"].get(name) != value:
                    found.append(f"appliedSelection.{field}[{i}].parameters.{name} differs from the request's")
            for name, value in u["parameters"].items():
                added = name not in s.get("parameters", {})
                if added and schemas is not None and not _is_default(schemas.get(s["id"]), name, value):
                    found.append(
                        f"appliedSelection.{field}[{i}].parameters.{name} is {value!r}, which the request does not "
                        "have and the parameters schema gives no such default for"
                    )
    return found


def _key(reference: dict[str, Any] | None) -> tuple[str, str] | None:
    return (reference["id"], reference["version"]) if reference else None


class Client:
    """Calls one OCP server through a transport and checks every answer."""

    def __init__(
        self,
        transport: Transport,
        extensions: tuple[ClientExtension, ...] | list[ClientExtension] = (),
        *,
        check_capability: bool = True,
    ):
        """`extensions` are the extensions this client uses, each from its own package (see `ocp_sdk.extensions`):
        they add their checks to every response and resolve the values they stand in for.

        `check_capability=False` is for testing how a server answers what a client must not send: the client then
        sends a request whatever the capability says, and never reads the capability on its own."""
        self.transport = transport
        self.extensions = tuple(extensions)
        self.check_capability = check_capability
        self._job_requests: dict[str, dict[str, Any]] = {}
        self._capabilities: dict[tuple[str, str] | None, dict[str, Any]] = {}

    def resolve(self, value: Any) -> Any:
        """The document a value stands for, as the client's extensions resolve it (such as a reference fetched and
        checked), or the value itself."""
        for extension in self.extensions:
            value = extension.resolve(value)
        return value

    def _capability_for(self, reference: dict[str, Any] | None) -> dict[str, Any]:
        """The capability for a request's Problem Definition, read once."""
        key = _key(reference)
        if key not in self._capabilities:
            self.get_capability({"id": reference["id"], "version": reference["version"]} if reference else None)
        return self._capabilities[key]

    def _refuse_not_offered(self, operation: str, request: dict[str, Any]) -> None:
        """Raise `NotOffered` for a request a client must not send this server. Only a request that uses an extension
        or starts a job needs the capability."""
        entries = request.get("extensions", {})
        if not self.check_capability or not (entries or operation == "start_solve_job"):
            return
        capability = self._capability_for(request.get("problemDefinition"))
        listed = capability.get("extensions", {})
        for key, entry in entries.items():
            if key not in listed or listed[key]["version"] != entry["version"]:
                has = f"version {listed[key]['version']} only" if key in listed else "no such extension"
                raise NotOffered(f"not sent: the request uses {key} {entry['version']}, and the server lists {has}")
        if operation == "start_solve_job" and capability["jobSupport"] == "forbidden":
            raise NotOffered("not sent: the server's jobSupport is forbidden, so it takes no job requests; use solve")

    def _check_added(self, request: dict[str, Any], response: dict[str, Any]) -> list[str]:
        """Check the parameters a server filled in when the capability, whose schemas give the defaults, has not been
        read yet: it is read now. If it cannot be, the answer is not lost over that."""
        result = response["outcome"] if response["kind"] == "SolveJob" else response
        applied = result.get("appliedSelection") if result else None
        if not applied or not _added_parameters(request, applied):
            return []
        try:
            capability = self._capability_for(request.get("problemDefinition"))
        except Exception:
            return []
        return _selection_differences(request, applied, capability)

    def _call(self, operation: str, request: dict[str, Any], original: dict[str, Any] | None = None) -> dict[str, Any]:
        """One call, checked. `original` is the solve request a job was started with, when the client knows it: the job
        and its outcome must answer it."""
        problems = core_errors(request["kind"], request)
        if problems:
            raise ValueError(f"not a valid {request['kind']}: {problems[:3]}")
        self._refuse_not_offered(operation, request)
        response = self.transport.call(operation, request)
        answered = original or request
        capability = self._capabilities.get(_key(answered.get("problemDefinition")))
        asked = request | {"extensions": original["extensions"]} if original and "extensions" in original else request
        problems = check_response(operation, asked, response, self.extensions, capability)
        if original is not None and not problems:
            problems = check_response("start_solve_job", original, response, self.extensions, capability)
        if capability is None and self.check_capability and not problems:
            problems = self._check_added(answered, response)
        if problems:
            raise ResponseMismatch("; ".join(problems))
        if response["kind"] == "Failure":
            raise OcpFailure(response)
        return response

    # The operations. Each takes and returns Core messages.

    def get_capability(self, problem_definition: dict[str, str] | None = None) -> dict[str, Any]:
        """The server's capability; for a server that serves several Problem Definition versions, the one
        `problem_definition` (`{id, version}`) names, or else the first it lists in `problemDefinitions`."""
        request: dict[str, Any] = {"protocolVersion": PROTOCOL_VERSION, "kind": "GetCapabilityRequest"}
        if problem_definition is not None:
            request["problemDefinition"] = dict(problem_definition)
        capability = self._call("get_capability", request)
        # Kept to check later requests and results against; a later read replaces it.
        for reference in (request.get("problemDefinition"), capability["problemDefinition"]):
            self._capabilities[_key(reference)] = copied(capability)
        return capability

    def get_input_schema(self, request: dict[str, Any]) -> dict[str, Any]:
        return self._call("get_input_schema", request)

    def validate(self, request: dict[str, Any]) -> dict[str, Any]:
        return self._call("validate", request)

    def solve(self, request: dict[str, Any]) -> dict[str, Any]:
        return self._call("solve", request)

    def evaluate(self, request: dict[str, Any]) -> dict[str, Any]:
        return self._call("evaluate", request)

    def start_solve_job(self, request: dict[str, Any]) -> dict[str, Any]:
        """Start a solve as a job. Returns a `SolveJob`, or a `SolveResult` when the request has issues. Sending
        the same request again after a lost response is safe: it returns the same job."""
        answer = self._call("start_solve_job", request)
        if answer["kind"] == "SolveJob":
            self._job_requests[answer["jobId"]] = request
        return answer

    def get_solve_job(self, job_id: str) -> dict[str, Any]:
        return self._job_call("get_solve_job", "GetJobRequest", job_id)

    def cancel_solve_job(self, job_id: str) -> dict[str, Any]:
        return self._job_call("cancel_solve_job", "CancelJobRequest", job_id)

    def _job_call(self, operation: str, kind: str, job_id: str) -> dict[str, Any]:
        request = {"protocolVersion": PROTOCOL_VERSION, "kind": kind, "jobId": job_id}
        return self._call(operation, request, self._job_requests.get(job_id))

    # Checking results yourself

    def verify(self, result: dict[str, Any], package: DefinitionPackage, request: dict[str, Any]) -> Verification:
        """Check a `SolveResult` with the client's own copy of the definition's reference evaluator: which of its
        numbers and claims the evaluator confirms, contradicts or cannot check (see `ocp_sdk.verification`). `request`
        is the `SolveRequest` sent; `package` is the client's copy of its definition, such as `definition_for`
        finds."""
        if dict(package.reference) != request["problemDefinition"]:
            raise ValueError(f"the request is for {request['problemDefinition']}, the package is {package.reference}")
        if result.get("kind") == "SolveJob":
            result = result["outcome"]
        if result is None or result.get("kind") != "SolveResult":
            raise ValueError("verify takes a SolveResult, or a SolveJob that is done with one")
        result = result | {"solution": self.resolve(result["solution"])}
        return verify(package, result, self.resolve(request["input"]))

    # Building requests

    @staticmethod
    def solve_request(
        capability: dict[str, Any],
        input: dict[str, Any],
        selection: dict[str, Any] | None = None,
        time_limit_ms: int = 1000,
        solve_parameters: dict[str, Any] | None = None,
        solve_id: str | None = None,
        kind: str = "SolveRequest",
        extensions: dict[str, dict[str, Any]] | None = None,
        definition: Any = None,
    ) -> dict[str, Any]:
        """An explicit `SolveRequest` (or `ValidateRequest`) for a capability: its problem definition, the
        selection given or the capability's suggested one, and a new random solve ID. `extensions` are the
        request's extension entries, keyed by extension ID (`{id: {version, required, value}}`), as an extension's
        package builds them (`ocp_sdk.extensions.with_extension`).

        `definition` (`(id, version)` or `{id, version}`) names one of the versions the server lists in
        `problemDefinitions`; without it, the version the capability describes. The suggested selection belongs to
        the described version, so another version needs a `selection`, or the capability for that version
        (`get_capability({"id": ..., "version": ...})`)."""
        described = capability["problemDefinition"]
        definition = served_version(capability, definition)
        other = (definition["id"], definition["version"]) != (described["id"], described["version"])
        if selection is None and other:
            raise ValueError(
                f"the capability describes {described['id']}@{described['version']}; give a selection for "
                f"{definition['id']}@{definition['version']}, or get the capability for that version"
            )
        selection = selection if selection is not None else capability["suggestedSelection"]
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "kind": kind,
            "solveId": solve_id or str(uuid.uuid4()),
            "problemDefinition": {"id": definition["id"], "version": definition["version"]},
            "input": input,
            "objectives": selection["objectives"],
            "constraints": selection["constraints"],
            "solveParameters": solve_parameters or {},
            "budget": {"timeLimitMs": time_limit_ms},
        } | ({"extensions": dict(extensions)} if extensions else {})

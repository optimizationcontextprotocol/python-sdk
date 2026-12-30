"""Python SDK for the Optimization Context Protocol (OCP).

A server author writes a solver and an `Offer`; `Server` does everything the specification requires around it.
The bindings are `ocp_sdk.http_binding` (standard library) and `ocp_sdk.mcp_binding` (the `mcp` extra).
"""

from .client import (
    Client,
    InProcessTransport,
    NotOffered,
    OcpFailure,
    RequestTooLarge,
    ResponseMismatch,
    check_response,
)
from .compare import common_time_limit, selection_not_offered
from .definition import DefinitionPackage, EvaluatorError
from .offer import ConstraintOffer, Offer, Proposal, SolveTask
from .schema import PROTOCOL_VERSION
from .server import Server, Servers
from .verification import Check, DefinitionNotFound, Verification, definition_for, digest_differs, verify

__all__ = [
    "PROTOCOL_VERSION",
    "Check",
    "Client",
    "ConstraintOffer",
    "DefinitionNotFound",
    "DefinitionPackage",
    "EvaluatorError",
    "InProcessTransport",
    "NotOffered",
    "Offer",
    "OcpFailure",
    "Proposal",
    "RequestTooLarge",
    "ResponseMismatch",
    "Server",
    "Servers",
    "SolveTask",
    "Verification",
    "check_response",
    "common_time_limit",
    "definition_for",
    "digest_differs",
    "selection_not_offered",
    "verify",
]

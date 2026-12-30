# Python SDK reference

[Quickstart](../README.md#quickstart) · [Servers](#write-a-server) · [Clients](#call-a-server) · [Verification](#check-a-result-yourself) · [Commands](#commands)

Paths in the examples are relative to the SDK repository root. A path such as `../specification` stands
for your own copy of the OCP specification. The quickstart and bundled routing example work without it.

## Write a server

A server is built from a problem definition package (a folder with `definition.json`, its evaluator and
cases, and `lock.json` for a definition assembled from a base and parts), an `Offer` and a solver. From [`examples/routing_vehicles/server.py`](../examples/routing_vehicles/server.py),
shortened:

```python
from ocp_sdk import ConstraintOffer, Offer, Proposal, Server, SolveTask

OFFER = Offer(
    server_info={"name": "routing-vehicles-example", "version": "0.1.0"},
    solver_info={"name": "greedy-insertion", "version": "0.1.0"},
    objectives=["minimize_total_distance", "minimize_total_duration", "minimize_vehicles_used"],
    constraints=[ConstraintOffer("weight_capacity", ("hard", "soft")), ...],
    suggested_selection={"objectives": [{"id": "minimize_total_distance", "weight": 1}], "constraints": [...]},
    budget={"minTimeLimitMs": 1, "maxTimeLimitMs": 60000},
    job_support="optional",
    limitations=["Greedy insertion heuristic: plans are never claimed optimal", ...],
)

def solve(task: SolveTask) -> Proposal:
    # task.input, task.objectives and task.constraints (every default filled in), task.solve_parameters;
    # stop when task.should_stop() turns true (time limit reached, or the job was cancelled).
    ...
    return Proposal(solution={"routes": routes}, termination="completed")

server = Server("examples/routing_vehicles/routing.vehicles/0.3.0", OFFER, solve)
```

`Server` serves a package assembled from a lock, or a version published whole before OCP 0.1 (listed in
`ocp_sdk/spec/published-whole.json`, such as `routing.vehicles` 0.2.0). Any other package without a lock is refused
when the server is made, with a `ValueError` that says to build it from a base and parts pinned by a lock
(problem-definitions.mdx, "Versions published whole"), as the definition check refuses it.

A `Proposal` never says whether a plan is feasible. To claim `optimal`, a solver sets `claim="optimal"` with its
proven `bound` (and, optionally, its `objective` and gap tolerances); to claim `infeasible`, `claim="infeasible"`.
In place of its own word, a solver may give a `certificate` that a named checker can check: a conflict set for
`infeasible`, `{"kind": "conflict_set", "checker": {"id": "com.example/my-checker", "version": "1.0.0", "digest":
{"sha256": "<SHA-256 of the checker's program>"}}, "data":
{"instances": [...], "minimal": true}}`, naming hard instances of the applied selection, or a kind of its own under
its prefix (`com.example/drat`). The capability lists the kinds the server may return in `certificateKinds`:
`conflict_set` with `Offer(..., conflict_sets=True)`, and a vendor's kind when an extension the server has lists it in
`certificate_kinds`. A certificate of a kind not listed is left out, and the claim judged and reported as the
solver's own, `solver_reported`, with a note in `provenance.limitations`. The SDK cannot check a certificate; it
reports it as it reports a claim.
The SDK reports a claim only when the search ended `completed` or `search_exhausted` and the evaluation agrees.
When it does not report a claim, the result's `provenance.limitations` says why ("The solver claimed optimal;
reported feasible, because ...").

**Claiming optimal.** The proof is about the definition's combined objective (signs, scales, soft constraints'
weights and penalties), not the solver's model objective. Do not re-implement that formula: `task.measure(plan)`
returns the reference Evaluator's measurement of a plan under the request's applied selection, `{valid, feasible,
combinedObjective, metrics, constraints, issues}`, the same numbers the result will carry. A solver whose model
minimizes exactly the combined objective (up to a known scale) and that proved its plan optimal reports:

```python
task.end_search()                      # measuring is not search
measured = task.measure(plan)
gap = solver_objective - solver_bound  # the solver's own, on the combined objective's scale
return Proposal(plan, "completed", claim="optimal", bound=measured["combinedObjective"] - gap,
                relative_gap_tolerance=1e-4)   # the gap the solver stops at
```

The combined objective is always minimized (a maximized objective enters it negated), so the bound is a lower bound:
`bound` is not above `objective`, and the gap `objective - bound` is at most the stated absolute gap tolerance or at
most the relative one times |objective| (a MIP at its default relative gap of 10⁻⁴ states 1e-4). A solver that
maximizes gives its objective and bound negated. Every comparison allows the agreement tolerance of the combined
objective, so a bound a float's last digit off is the same value (solve.mdx, "Statuses and proofs"). A result's
`objectiveBound` is never above its combined objective. A claim that fails is not reported: the
result is `feasible`, with the bound as `objectiveBound` when the plan does not beat it, and the note in
`provenance.limitations` says why. A solver that minimizes something else, such as rounded or integer-scaled terms,
never claims `optimal`.

**The time limit** (`budget.timeLimitMs`) bounds the search only (solve.mdx, "Time budget"): checking the request,
building the model, the reference Evaluator and serialization come on top. The clock starts when the solver is
called; a solver that builds its model first calls `task.start_search()` when the search begins, and the limit then
counts from there. A solver that measures its plan afterwards calls `task.end_search()` first.

Solvers treat their own time limits as targets: CP-SAT and HiGHS were seen to stop 3 to 130 ms late (presolve,
worker shutdown), later still on a busy machine. So `task.should_stop()` turns true, and `task.time_left_s()`
reaches 0, a margin before the limit: a tenth of it, at least 100 ms (never more than half the limit) and at most 2 s (`ocp_sdk.offer.default_stop_margin_ms`; set `Offer(stop_margin_ms=...)`
for another, `lambda limit: 0` for none). Pass `task.time_left_s()` to a solver's own time limit, and stop when
`task.should_stop()` turns true; `task.deadline` is the limit itself, which the search must never pass.
`task.stop_requested()` is true once the client asked to cancel the job.

**`termination`** says why the search ended: `completed` (the solver finished on its own), `time_limit`,
`search_limit` (a solver limit other than time, such as iterations or nodes), `cancelled` (the client cancelled the
job), or `search_exhausted` (the whole search space was explored).

**Choose one binding**

Each call runs in the foreground. To use MCP, install the optional `mcp` extra, remove the HTTP
call and uncomment the MCP import and one of the two alternatives.

```python
from ocp_sdk.http_binding import serve_http

# from ocp_sdk.mcp_binding import serve_mcp, serve_mcp_http

serve_http(server, 8000)   # HTTP on 127.0.0.1:8000
# serve_mcp(server)          # MCP over stdio
# serve_mcp_http(server, 8001)   # Streamable HTTP at http://127.0.0.1:8001/mcp
```

On a port that is in use, `serve_http` exits with status 1 and one line: `✗ port 8000 is in use; pass another with
--http PORT` (`serve_http(..., port_option=...)` names your command's own option).

The HTTP server listens on loopback only, checks Host and rejects any Origin, and logs no bodies. Authentication,
TLS and quotas for a server reachable beyond loopback belong to how it is deployed.

**The message rules on every binding.** A request with a repeated member name, a lone surrogate or a noncharacter,
an integer beyond 2^53-1 or a number whose double is infinite, bytes that are not UTF-8, or nesting deeper than 512
levels (this SDK's limit, the TypeScript SDK's too) gets a `Failure` with `INVALID_REQUEST`, over HTTP and over MCP
alike (basic/index.mdx, "Message format"); its `solveId` is null when the request's own cannot be carried. The
`mcp` library parses each JSON-RPC message before a tool sees it, keeping only the last of a repeated name and
refusing some text itself, so the SDK gives it a message it can read and the MCP tools read their arguments from
the message's own text: the line on stdio, the body over HTTP. Over stdio the SDK carries the lines itself, reading
and writing them through its own copies of stdin and stdout, so a solver's `print` or a child process writes to
stderr and never reaches the wire. The library cannot write an answer nested more than about 250 levels deep: one
beyond 200 gets `EXECUTION_ERROR` over MCP.

**MCP over HTTP.** `serve_mcp_http(server, port)` serves the same tools as stdio over MCP's Streamable HTTP
transport, with the `mcp` library's own server: one endpoint, `/mcp` (`path=` for another), stateless (no MCP
session; each POST stands alone) and answering with JSON. An MCP client, an AI assistant's included, is given that
one URL. It listens on 127.0.0.1 and keeps the library's DNS-rebinding protection on: Host must be
`127.0.0.1:PORT`, `localhost:PORT` or `[::1]:PORT` (else 421), and a request carrying an Origin is refused (403).
Behind a reverse proxy at a path prefix, such as `https://ocp.example.org/routing-vehicles/mcp`, let the proxy strip
the prefix (or pass the full path as `path=`) and either rewrite Host to the loopback address or allow the public
name with `allowed_hosts=["ocp.example.org"]` (`"ocp.example.org:*"` for any port); `allowed_origins=[...]` lets
browser clients from those origins in. To serve the HTTP binding and MCP over HTTP from one process, start HTTP in
the background on its own port, then MCP in the foreground; both reach the same server, jobs included:

```python
from ocp_sdk.http_binding import start_http
from ocp_sdk.mcp_binding import serve_mcp_http

start_http(server, 8000)        # HTTP on 127.0.0.1:8000, in a background thread
serve_mcp_http(server, 8001)    # MCP over Streamable HTTP on 127.0.0.1:8001/mcp, until interrupted
```

A long solve keeps its POST open until it ends: give the proxy no read timeout shorter than the longest solve, or
offer solve jobs.

**Size limits.** Each binding declares its limits in the capability's `sizeLimits` as it starts, and enforces them:
by default 16 MiB for a request and 16 MiB for a response, over HTTP and over MCP. Set others in the offer:

```python
from ocp_sdk.offer import BindingLimits

Offer(..., http_limits=BindingLimits(max_request_bytes=4 * 2**20, max_response_bytes=8 * 2**20))
```

The specification's floor is 128 KiB and 1 MiB; a smaller value fails the capability's check at start-up. A request
over the limit gets `LIMIT_EXCEEDED` unread (HTTP 413, a null `solveId`), and an answer over it gets
`LIMIT_EXCEEDED` naming the limit instead; over MCP both hold for an extension's tools too. An HTTP body may come
with `Content-Length` or `Transfer-Encoding: chunked`. With several versions served (`Servers`), every version
declares and enforces the smallest limits among their offers, since a request over the limit is not read and so
names no version. Over MCP the limit counts the message as compact JSON; the text around it may be up to six times
as long, room for a client that escapes every character, and a longer HTTP body gets the `mcp` library's own 413.

**Solve jobs** (`job_support="optional"` or `"required"`) run in worker threads and are kept in memory for
`job_ttl_s` after they are done; until then a job's `expiresAt` is that long from the moment it is read, and it
never moves earlier. A solve ID names one request: the same request sent again, at the same moment or for as long
as the job is kept, gets the same job, and a different one gets `SOLVE_ID_CONFLICT`, whichever served version it is
for. Job IDs are random UUIDs and callers are not identified, so anyone holding a job ID can read and cancel the
job; the SDK states this, the job limits and the in-memory store in the capability's `jobs` policy (`access:
"anyone_with_job_id"`, `retentionSeconds`, `maxUnfinishedPerCaller`, `keptAcrossRestart: false`).

**Several versions.** `Servers([Server(package_a, ...), Server(package_b, ...)])` serves several Problem Definition
versions from one process: every capability lists them all in `problemDefinitions`, a capability request may name
one, and each request goes to the version it names. A request naming another patch of a served version is answered
with the served one, and the result names the version and digest applied. Every binding takes a `Servers` wherever
it takes a `Server`. A definition names no protocol version, so a new one does not change it. `Server` refuses a
package whose Evaluator does not hold the assembler its lock pins (`DefinitionPackage.check_assembler`).
Selection's rules are the protocol's: they hold for a definition published for an earlier protocol version too,
such as `routing.vehicles` 0.2.0, and what its Evaluator answers about a repeated item is superseded.

**Vendor data.** Definitions from 0.2.0 on have a `vendorData` slot on every input object. The SDK offers the
definition's own objectives and constraints only, so it declares no vendor data keys of the server's own. A vendor
part pinned in the definition's lock declares keys under its prefix (`definition.json`'s `vendorData`, each with the
parts that read it): while one of those parts is selected, the key's schema applies (`INVALID_DATA` at the key), a key
marked `requiredWhenRead` is a required field in get input schema, and the solver sees the key (`task.input`). It
sees no other vendor data, so the same input with or without other vendor data is solved the same.

**Ranked objectives.** A selection with any `rank` is ranked and combined `lexicographic`: every objective then has a
`rank` and a `resolution`, and every soft instance a `rank`. A definition assembled from a lock offers both forms; set
`Offer(..., lexicographic=True)` to take ranked selections too, and the capability's `combinedObjectiveForms` lists
`lexicographic`. The SDK then gives one issue for each item missing its rank or resolution, passes them to the solver in
`task.objectives` and `task.constraints`, and reports the combined objective, the bound and a proof's numbers as lists,
one item per distinct rank used, lowest first (ranks 10 and 20 give two items): an optimum needs every rank bounded and
each rank's gap within the solver's tolerances. A ranked list agrees with the reference evaluator's when each item does,
or when it is the list the bucket rule gives from raw values (each objective's metric) that agree with the evaluator's,
since two computations can put a value on either side of a bucket's edge; a proof's `objective` is then the result's
list. Without it, the first rank in a request is `UNSUPPORTED_SELECTION`. A rank on a hard instance is an
`INVALID_REQUEST` failure, with an `INVALID_DATA` issue at the item, as every place where a message breaks Core's schema
is.

**Validation lists every issue, in two steps.** First, always: the input against its schema, each selected item
against the capability and its parameters against their schema, selected vendor parts' keys against theirs, and
Selection's rules, which read no input (a repeated ID, ranks and resolutions), with the solve parameters and the
budget. Then the definition's own checks, the reference evaluator's, only when the input, the selection, the vendor
data keys and, for evaluate, the solution pass the first step: a request that breaks one, such as an unknown ID, gets
the first step's issues and no others. A refused solve parameter or time limit holds back nothing. The definition's
checks leave a repeated item out, and their issues keep the request's paths. The order of the issues carries no
meaning: a client reads them by path and code.

## Call a server

For the [routing example](../examples/routing_vehicles/server.py) running on port 8000, start with a valid input
from a definition case. Run this from the repository root.

```python
from ocp_sdk import Client
from ocp_sdk.http_binding import HttpTransport

import json
from pathlib import Path

case = Path("examples/routing_vehicles/routing.vehicles/0.3.0/cases/page-example.json")
my_input = json.loads(case.read_text())["request"]["input"]
client = Client(HttpTransport("http://127.0.0.1:8000"))
capability = client.get_capability()
request = Client.solve_request(capability, input=my_input)   # the suggested selection, a new solve ID
result = client.solve(request)
```

Use `McpTransport([...command...])` (as a context manager) for a server run as an MCP process,
`McpTransport(url="https://.../mcp")` for one served over MCP's Streamable HTTP, or `InProcessTransport(server)`
within one process. The client checks every answer: it is valid Core and I-JSON, of the kind the operation returns,
requires no extension the client does not know (those it was given, and those the request uses), keeps the request's
solve ID and problem definition version, is the job asked for, its applied selection is the one sent with nothing
added but the defaults of the parameters schemas, each served lock (described or listed) has its definition's digest,
and a solve result's selection fingerprint is that of the applied selection. A `Failure` raises `OcpFailure`; an
answer that breaks a check raises `ResponseMismatch`. The client never retries and never follows redirects.

For a server behind a login, both HTTP transports take `headers`, sent on every request:
`HttpTransport("https://ocp.example.org", headers={"Authorization": f"Bearer {token}"})`, and the same with
`McpTransport(url=...)`. `ocp-call` takes `--header "Authorization: Bearer $TOKEN"`. Send a credential over HTTPS only.

The client does not send what the specification says a client must not: a request that uses an extension the
capability does not list with that version, or a job request when `jobSupport` is `forbidden`. It raises `NotOffered`
instead. For this, and for the defaults above, it reads the capability itself, once for each definition version, when
a request uses an extension or starts a job or a result has a parameter the request left out; call `get_capability()`
again after the server changed. To test how a server answers such a request, turn this off:
`Client(transport, check_capability=False)`.

**Make sure it is the server you meant.** Another server can hold the port you expected. The capability names the
definition served: compare `capability["problemDefinition"]["id"]` with yours before solving, or name the version
when building the request, `Client.solve_request(capability, my_input, definition=("routing.vehicles", "0.2.0"))`,
which raises `DefinitionNotFound` ("the server does not serve ...; it lists [...]") when the server does not serve it.
`ocp-call --definition ID[@VERSION]` does the same check before it sends anything.

A request too large for the binding raises `OcpFailure` with the code `LIMIT_EXCEEDED`, so it can be told apart
from a broken server. Once the client has read the capability, it knows the server's `sizeLimits` and does not
send a larger request: it raises `RequestTooLarge`, an `OcpFailure` with the same code that names the limit. Before
that, over HTTP, it is the server's 413 answer, whose `solveId` is null because the server never read the request,
or `RequestTooLarge` if the server closes the connection instead. Over HTTP the client reads a response up to the
server's declared `maxResponseBytes` (1 MiB until it has read the capability; at most `max_read_bytes`, 256 MiB).

## Fit your data to the input

The definition's input schema decides the shape, the units and the allowed values. Read it from the capability
(`capability["problemDefinition"]["inputSchema"]`, or for one selection `ocp-call --http URL input-schema request.json`,
with a `GetInputSchemaRequest`), or from `definition.json`; its `inputFields`
say what each field means and its unit.

**IDs.** The allowed IDs come from the input schema's `pattern` on each ID field. `routing.vehicles` allows 1 to 64
letters, digits, `_`, `.` and `-`, starting with a letter or digit (`^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`), the
same for the depot, vehicles, visits, skills and matrix nodes. Keep your IDs where they fit; otherwise give each
record an ID of that form and map the plan back:

```python
to_ocp = {own: f"v{i}" for i, own in enumerate(my_stop_ids)}   # always of the allowed form
from_ocp = {ocp: own for own, ocp in to_ocp.items()}
...
stops = [(from_ocp[s["visit"]], s["start"]) for route in result["solution"]["routes"] for s in route["stops"]]
```

**Travel data by location.** `routing.vehicles` takes one matrix with a row and a column per node: the depot and
each visit (`matrix.nodes`), distances in metres and durations in whole seconds. Travel data by location (legs between
addresses, a routing engine's table) becomes that matrix by looking each node's location up; two visits at the same
address get 0 between them:

```python
where = {depot_id: depot_location} | {visit["id"]: location_of[visit["id"]] for visit in visits}
nodes = [depot_id] + [visit["id"] for visit in visits]

def leg(a, b, field):   # legs[(from_location, to_location)] = {"km": ..., "minutes": ...}
    return 0 if where[a] == where[b] else legs[(where[a], where[b])][field]

matrix = {
    "nodes": nodes,
    "distances": [[round(leg(a, b, "km") * 1000) for b in nodes] for a in nodes],    # metres
    "durations": [[round(leg(a, b, "minutes") * 60) for b in nodes] for a in nodes], # whole seconds
}
```

**Times** are RFC 3339 date-times with seconds (`2030-01-01T08:00:00Z`). Keep the seconds when you print a plan and
read it back: a stop shown as `HH:MM` can start before the van arrives once it is read again.

## Check the plan your app writes

`client.verify` checks the server's result. What your app shows or saves is that result after your own conversion
(IDs mapped back, times formatted, routes merged), and a conversion can break what the server kept. Measure the
plan you write with the definition's reference evaluator, in the definition's shape. From the command line, on a saved
input and plan:

```sh
ocp-call --http http://127.0.0.1:8000 evaluate --input problem.json --solution plan.json
```

or in code, with your own copy of the definition and no server, under the selection the server applied:

```python
from ocp_sdk import DefinitionPackage

package = DefinitionPackage("path/to/routing.vehicles/0.2.0")   # or definition_for(capability, ...)
measured = package.evaluate({"input": problem, **result["appliedSelection"], "solution": my_plan_as_ocp})
assert measured["valid"], measured["issues"]               # rules kept, fields well-formed
broken = [c["instanceId"] for c in measured["constraints"] if c["violation"]]   # 0 when kept
```

`my_plan_as_ocp` is your app's output turned back into the solution schema's shape (OCP IDs, RFC 3339 times). The
answer is the evaluator's own (`EvaluatorResponse`): `valid` and `issues`, each metric, each constraint's
violation, and the combined objective.

## Extensions

The SDK implements Core only. Each [extension](https://preview.optimizationcontextprotocol.io/specification/draft/basic/extensions)
ships as its own package, from its own `ext-` repository, and depends on this SDK; the SDK never imports one. A
server lists an extension, and
acts on it, only when it is given one:

```python
Server(package, offer, solver)                                   # no extensions (default)
Server(package, offer, solver, extensions=[SomeExtension(...)])  # listed in the capability's `extensions`
Client(transport, extensions=[SomeClientExtension(...)])
```

`ocp_sdk.extensions` holds the hooks an extension package implements, each a no-op by default:

| Hook | Called |
| --- | --- |
| `ServerExtension.certificate_kinds` | The certificate kinds the extension defines, each `{vendor-prefix}/{name}`: a solver's certificate of a vendor's kind is reported only when an extension the server has lists it |
| `ServerExtension.capability_value(server)`, `limitations(server)` | Building the capability: the entry's `value` (under the extension's `id`, with its `version` and `required: false`), and lines added to `limitations` |
| `ServerExtension.check_entry(server, message, key)` | A request has an entry under the extension's ID, `version` matched exactly; the extension checks `message["extensions"][key]`. A required entry the server was not given is `UNSUPPORTED_EXTENSION` |
| `ServerExtension.prepare_request(server, message)` | After the call checks, before validate, solve, a job or evaluate checks the content: returns the request to use, such as with a fetched document in place of a reference |
| `ServerExtension.finish_result(server, request, result)` | Before a validate, solve, job or evaluate result is checked against the Core schema and sent: returns the result to send |
| `ServerExtension.answer_too_large_hint(server)` | A sentence added to the `LIMIT_EXCEEDED` sent instead of an answer over a response size limit |
| `ServerExtension.observe_search(server, request)` | Before each solve's search, direct or in a job: a `SearchObserver` that follows it, or None. It hears `search_started(at)` and `search_ended(at)`, and each `plan_found(solution, bound, at)` and `bound_found(bound, at)` the solver reports with `SolveTask.report_plan(solution, bound)` and `report_bound(bound)` (times are `time.monotonic()`); after the search it gets `finish_result(result, measure)`, where `measure(plan)` measures any plan with the reference evaluator, outside the time limit. A solver reports from its improving-solution callback, and may skip building plans while `task.observed` is false |
| `ServerExtension.operations(server)` | Serving: the extension's own operations, offered over HTTP and MCP while the server lists the extension |
| `ServerExtension.mcp_tools(server)`, `mcp_instructions(server)` | Serving MCP: extra tools (`ExtensionTool(name, description, input_schema, call)`) next to the operation tools, and a sentence added to the server's instructions |
| `ClientExtension.check_response(operation, request, response)` | Every response the client checks: the extension's rules it breaks |
| `ClientExtension.id`, `version` | The extension the client knows: an answer may then require it |
| `ClientExtension.resolve(value)` | `Client.resolve` and `Client.verify`: the document a value stands for, such as a fetched reference |

Any hook may raise `Refused(code, message, issues)`: the call is answered with that `Failure` and the request's
solve ID. `extensions` is an object keyed by each extension's identifier, in messages and the capability alike, so
an extension appears once: `with_extension(message, id, version, value, required=False)` adds an entry,
`entry_of(message, id)` reads one, and `Client.solve_request(..., extensions={id: {version, required, value}})`
builds a request with them.

The protocol preview describes [document references](https://preview.optimizationcontextprotocol.io/extensions/document-references),
[agent guidance](https://preview.optimizationcontextprotocol.io/extensions/agent-guidance) and
[solve progress](https://preview.optimizationcontextprotocol.io/extensions/solve-progress).
The Core SDK works independently of these optional extensions.

## Check a result yourself

A result's numbers and status are the server's claims. The problem definition ships a reference evaluator, so a
client can measure the returned plan itself, with its own copy of the definition:

```python
from ocp_sdk import Client, definition_for

capability = client.get_capability()
# Your copy of the definition: a specification checkout, or a folder `ocp_sdk.sync` wrote. Raises
# DefinitionNotFound unless its digest is the one the server serves. With no copy of the package but the bases and
# parts the served lock pins, it assembles the package from them.
package = definition_for(capability, "examples/routing_vehicles/routing.vehicles")
result = client.solve(request)
report = client.verify(result, package, request)
if not report.ok:
    for check in report.contradicted:
        print(check)      # e.g. "contradicted: metric total_distance (reported 82262, measured 88238)"
```

A server can serve several versions of a definition, listed in the capability's `problemDefinitions`; the capability
describes the first unless you ask for another. To use another one, ask for it by name and pass the same name on:

```python
older = {"id": "routing.vehicles", "version": "0.2.0"}
capability = client.get_capability(older)                     # that version's schemas and suggested selection
request = Client.solve_request(capability, my_input, definition=older)
package = definition_for(capability, "tests/data/routing.vehicles", definition=older)
```

`definition=` takes `{id, version}` or `(id, version)`. It raises `DefinitionNotFound` when the server does not list
that version, and `solve_request` refuses to use the suggested selection of a different version than the one the
capability describes.

`report.checks` lists every claim with its verdict, `confirmed`, `contradicted` or `not_checkable`: the result's
fingerprints are the digests of your input and of the applied selection, and its `problemDefinition.digest` that of
your copy of the definition; the plan
keeps the definition's rules; the combined objective (a list under `lexicographic`), each of the definition's
metrics and each constraint's violation are the evaluator's within the definition's tolerances (a ranked list by the raw objective values it comes from, since two
computations can fall on either side of a bucket's edge); the status fits the
plan (`feasible` only when every hard constraint holds); a solver's optimality report's objective is the plan's and
its bound is within its gap tolerances; a conflict set names hard instances of the applied selection.
`report.evaluation` is the evaluator's own measurement.

What it cannot check: an `optimal` (or `infeasible`) claim is the solver's word. The evaluator measures one plan
and cannot show that no better plan exists, so `optimal` is always listed in `report.not_checkable`, as "not
checkable from one plan". A better plan from another server is what refutes it. A certificate names the checker
that checks it; the SDK runs none, so it lists the certificate as not checkable, naming that checker.

**Comparing servers.** `common_time_limit(capabilities, wanted_ms)` moves a time limit inside every server's
declared budget, and `selection_not_offered(capability, selection)` lists what a server does not offer of a
selection (empty when it does), with the capability's `selectionSchema` as the last word. The time limit bounds
each server's search only, not the call: checks, the evaluator and serialization come on top, so time a call with
your own clock when you compare.

## Commands

The package installs two commands, named for their job (run them with `uv run` inside a project that depends on
the SDK, or after `uv tool install path/to/this/repository`):

```text
ocp-definition check [PATH ...]                         the definition check, on a package or every one under PATH,
                                                        and on the bases, parts and locks there
ocp-definition seal [PATH]                              fill the module, case and pin digests of bases, parts, locks
ocp-definition assemble [PATH] [--check] [--root DIR]   assemble each lock into its package, or check the package
ocp-definition bump-check OLD NEW [--lock DIR] [--old-lock DIR]
                                                        the bump two versions of a base, part or lock need
ocp-definition sync SOURCE ID@VERSION FOLDER [--check]  copy a package into a server or client, or check a copy
ocp-definition fetch REGISTRY ID@VERSION [--into DIR] [--documents]
                                                        download a package from a registry, every file checked;
                                                        with --documents, the documents its lock pins too
ocp-definition init FOLDER [--id ID]                    start from the com.example/bin-packing example
ocp-definition new-version FOLDER VERSION [--lock DIR] [--parts] [--base-range RANGE]
                                                        a new version of a base, part or lock beside the old one
ocp-definition draft-expected [LOCK] [--write] [--case NAME]
                                                        each case's expected response from the assembled Evaluator:
                                                        the numbers that changed, written only with --write
ocp-definition view [FOLDER] [--out FILE] [--labels FILE] [--root DIR]
                                                        a definition as a page to read: its pieces, each alone, and
                                                        the whole, with its cases drawn; opened in the browser, or
                                                        written to FILE
ocp-call (--http URL | --mcp COMMAND | --mcp-url URL) OPERATION [REQUEST] [--input FILE [--solution FILE]]
         [--header "NAME: VALUE"] [--definition ID[@VERSION]] [--verify DIR]
         [--selection FILE] [--without ID] [--objective ID=WEIGHT[:RANK:RESOLUTION]]
         [--constraint ID=hard|ID=soft:WEIGHT[:RANK]] [--param ID NAME=VALUE]
```

Of `ocp-definition`'s commands, servers and clients use `sync` and `fetch`. The others are for people who write Problem
Definitions, and may move to a package of their own in a later version.

- **`ocp-definition check`** runs the definition check (problem-definitions.mdx, "The definition check"): the Core
  schema, digests, every case against the schemas and the reference evaluator, vendor data, the patch and minor
  version rules, and coverage; for a definition assembled from a lock, coverage includes a case for each selection
  a field's `requiredBy` or `requiredWhenSoft` names, expecting `MISSING_REQUIRED_DATA` at the field when it is left
  out. It is the Python form of the specification repository's
  `scripts/check-definitions.mjs` and gives the same verdicts (a test holds it to the reference's recorded verdicts
  on every package this repository carries); it needs neither the specification checkout nor Node. An input field's
  path must reach its schema through `properties` and `items` alone, and its declared `presence` must match its
  object's `required` list (`declared required, but the input schema lets an input leave it out`); a case's request
  must write out every parameter default. Every new definition version is built from a lock: a definition without
  `lock.json` passes only when it is a version published whole before OCP 0.1, listed by ID, version and digest in
  the specification's `problems/published-whole.json` (vendored as `ocp_sdk/spec/published-whole.json`), such as
  `routing.vehicles` 0.2.0 (problem-definitions.mdx, "Versions published whole"). For a definition assembled from a
  lock, `lock.json` must name the same definition and have the digest `definition.json` gives it, and every metric, objective and
  constraint names the base or part that defines it in `definedBy`. A case that states its input admits no plan
  (`expected.infeasible`) gives a conflict set of hard instances or a reason, one of them. Where bases or parts lie under PATH
  (laid out as the specification's `problems/` and `examples/definitions/`), or around the lock in PATH, it also runs
  their items of the check, as the specification's `scripts/packages.py check` does, with the same messages (a test
  holds it to the reference's recorded verdicts): every digest and pin, each lock assembled again with its pinned
  assembler and compared (the Evaluator byte for byte, `definition.json` and the cases equal in their RFC 8785 form,
  the digests of the files set aside), each base's and part's cases against the
  Evaluator of the locks that pin it, each conflict set a case states against every solution of its input the base's
  `solutions(view)` lists (at most 100,000), the input and vendor data rules of parts, version bumps, any
  `definition.json` without a lock that is not on the list, and any lock on the minor line of a version published
  whole (its next version is at least a new minor version). Hidden folders such as `.venv`, and a server's copy of
  a package (a lock outside its own `<id>/<version>/` folder), are not searched. Exits 1 if any package fails.
- **`ocp-definition seal`**, **`assemble`** and **`bump-check`** are the authoring steps for bases, parts and locks
  (problem-definitions.mdx, "Bases, parts and locks"): `seal` fills every module, case and pin digest; `assemble`
  writes each lock's package beside it (`definition.json`, one `evaluator.py` built from the parts, the cases) and
  lists the base and part cases it fails, or with `--check` compares instead of writing; `bump-check` compares two
  versions of a base or part through the Evaluator of the lock in `--lock` assembled with each (for a part whose old
  version is written for another base, the old one under `--old-lock`, or a lock found that pins it, and the new one
  under `--lock`; a part whose only change is its base range is a patch when every answer stays the same), or two
  versions of a lock, each pin that moves checked against the version the old lock pinned, and prints the bump the
  change needs, exiting 1 when the new version's is smaller. In code:
  `ocp_sdk.assembly` (`Layout`, `Resolved`, `seal`, `assemble`), `ocp_sdk.assembly_check` and `ocp_sdk.bump_check`;
  `DefinitionPackage.from_lock(lock_dir, *roots)` assembles a package into a folder and loads it. A lock finds the
  base and parts it pins in the folder above its own `<id>/<version>/` first, then in the other roots.
- **`ocp-definition init FOLDER`** copies the example vendor definition the guide "Create a Problem Definition"
  walks through, built from a lock: its base (`com.example/bin-packing/base/0.1.0/`: `base.json`, `base.py`,
  cases), a part per constraint (`constraints/<id>/0.1.0/`: `constraint.json`, `measure.py`, cases) and per
  objective (`objectives/<id>/0.1.0/`), the lock with its combination cases and the package assembled from it
  (`com.example/bin-packing/0.1.0/`), `make_cases.py` and `build.py`, which write the cases and the documents, a
  server and a client, and the server's copy of the package. It prints the guide's next steps (`cd`, `uv init
  --bare`, `uv add`, then `uv run ...`) and the commands to run after each change: `make_cases.py` and `build.py`,
  `ocp-definition seal`, `ocp-definition assemble`, then `ocp-definition check` on the lock's folder.
  `--id com.acme/knapsack` writes it under your own ID instead: the ID in every document, module, case and script,
  the folders (`com.acme/knapsack/...`), the server's copy (`knapsack/`), every digest sealed again and the package
  assembled again, so the starter passes the check under the new name. The content is still bin packing until you
  change it.
- **`ocp-definition new-version FOLDER VERSION`** writes a new version of the base, part or lock in FOLDER into a
  folder beside it, as a change needs (problem-definitions.mdx, "Changing a definition"): VERSION is `patch`, `minor`,
  `major` or the version itself. The copy keeps the module and carries every case byte for byte, so the bump check
  sees each old case kept; it is sealed, and you then make the change in it. For a lock, its combination cases are
  carried and the package is assembled again. `--lock DIR` pins the new base or part in that lock (the definition's
  newest, since it is changed in place; make one first with `new-version` on the previous lock), seals the lock and
  assembles it; a part whose base range does not take the base the lock pins gets the range `^` that base, or the
  one `--base-range` gives. `--parts`, with a base, also writes a new version of each part whose base range does not
  take the new base: those the lock pins with `--lock`, else the newest version of each part of that base. Before
  1.0 every minor version of a base needs this, since `^0.1.0` takes 0.1.x only. Each such part is released as a
  patch with the range `^NEW`: a part whose only change is its base range, with its module, declarations and every
  case's answer the same, is a patch version (problem-definitions.mdx, "Changing a definition"). Nothing is written
  when a folder exists already or the lock would pin a part whose range does not take its base. A round that moves
  the base before 1.0 is two commands:

  ```sh
  ocp-definition new-version com.acme/routes/0.5.0 minor                  # lock 0.6.0, pinning what 0.5.0 pins
  ocp-definition new-version com.acme/routes/base/0.1.1 minor --lock com.acme/routes/0.6.0 --parts
  ```

  If you then change what one of those parts means, its patch is no longer enough, and `ocp-definition bump-check`
  says which version it needs. Remove the patch's folder and write that version from the old one, giving it
  explicitly; `--lock` moves the pin to it:

  ```sh
  rm -r com.acme/routes/constraints/max_bins/0.1.1
  ocp-definition new-version com.acme/routes/constraints/max_bins/0.1.0 0.2.0 --lock com.acme/routes/0.6.0
  ```

- **`ocp-definition draft-expected [LOCK]`** runs the assembled Evaluator of the lock in LOCK on each of its cases
  (the base's, each part's and the combination cases) and prints, for each case whose expected response differs,
  only what changed: `+ metric bins_over_capacity = 1`, `metric packed_weight: 12 → 14`, `constraint max_bins violation: 1 →
  2`, `+ issue MISSING_REQUIRED_DATA at '/input/currency'`, `combinedObjective: 6 → 7`. It is for a change whose
  effect you already know, such as a metric added to a part, which every case that measures a plan then reports. It
  never writes on its own and exits 1 while a case differs: check each number against your own calculation, since a
  case copied from the Evaluator tests nothing, then accept with `--write`, which writes the case files, seals and
  assembles the lock; `--case NAME` (a file name, a path, or a glob such as `combinations/*`; may repeat) takes some
  cases only. A base's or a part's case is drafted with what it defines and never `combinedObjective`
  (problem-definitions.mdx, "Cases of a base or part"); a field that did not change is kept as written, the issues'
  messages included, and `expected.infeasible` is always kept. A case of a base or part that another lock pins too
  is not written, since that would change a version the other lock is built from: give it a new version first.
- **`ocp-definition view [FOLDER]`** shows the definition in FOLDER as a page a person can read: the base, the
  constraints, the objectives and the lock, each alone, then the whole definition, with each constraint beside a case
  that breaks it. It writes one HTML file, which needs no server and no network, opens it in the browser and prints
  its path; with `--out FILE` it writes that file and opens nothing. The page is the specification's viewer
  ([bundled viewer](../src/ocp_sdk/spec/viewer/)), the one a registry's
  definition page uses. A package copied without the base and parts its lock pins shows whole, unless `--root DIR`
  names where they are. `--labels FILE` adds names and descriptions in another language above the definition's own.
- **Errors while handling a case.** When `check`, `assemble`, `seal`, `new-version` or `draft-expected` meets an
  exception in a case, it prints one line per case instead of a traceback, naming the case file, the base, part or
  lock it belongs to, and the rule: a base's or a part's case whose expected response asserts `combinedObjective`; an
  expected response that lacks a required field; or the module file and line that raised, with the Evaluator's
  contract. A lock that pins a base or part whose folder is missing gets one line per pin: the lock, the pin, and the
  document's path. Set `OCP_TRACEBACK=1` to print the traceback too.
- **`ocp-call`** sends `capability`, `input-schema`, `validate`, `solve` or `evaluate` to a server (over HTTP, MCP
  over stdio, or MCP over Streamable HTTP with `--mcp-url`) and prints the answer to stdout, after checking it against the Core schema and the request. `REQUEST` is a Core request message
  (a JSON file, or `-` for stdin); `--input FILE` builds a validate, solve or evaluate request from an input and the
  capability's suggested selection, and evaluate takes the plan with `--solution FILE` (a bare solution, or a
  result holding one, such as a saved `SolveResult`), so a plan obtained elsewhere can be checked. `--verify DIR`
  re-measures a solve result with your own copy of the definition's reference evaluator (`Client.verify`). DIR is
  the package, the folder `ocp-definition sync` wrote (`FOLDER/<version>/`) or any folder above it, `<id>/<version>/`
  folders, or a specification checkout; a copy up to four levels below DIR is found. When none is the served
  version and digest, ocp-call names the places it looked and every definition it found there.
  ocp-call reads the capability before solving and checks it is the server you meant: with `--definition
  ID[@VERSION]`, it sends nothing when the server does not serve that definition; with `--verify DIR`, it does not
  solve when the server serves another definition, version or digest than the copy under DIR, and says what each
  holds; with `--input` alone, it says which definition it built the request for. For a what-if, change the
  selection the request carries (the suggested one with `--input`, the request file's otherwise) from the command
  line, in this order: `--selection FILE` replaces it (a `{objectives, constraints}` file, or a saved result whose
  `appliedSelection` to reuse), `--without ID` leaves out an objective or constraint instance, `--objective
  ID=WEIGHT` and `--constraint ID=hard` or `ID=soft:WEIGHT` select one or change it (`ID=WEIGHT:RANK:RESOLUTION` and
  `ID=soft:WEIGHT:RANK` for a ranked selection, such as `--objective minimize_vehicles_used=1:1:1`; a RESOLUTION of 0
  compares exact values), and `--param ID
  NAME=VALUE` sets one parameter (VALUE read as JSON when it parses). ocp-call says on stderr what it changed; the server still
  judges the selection, so an ID or parameter its capability does not offer comes back as `UNSUPPORTED_SELECTION`.
  Messages and the verify verdict
  go to stderr. Exits 1 on a `Failure`, a contradicted claim or a server that is not the one named.

`serve_http` on a port that is in use exits with status 1 and one line: `✗ port 8765 is in use; pass another with
--http PORT`.

For a complete walkthrough, follow the [quickstart](../README.md#quickstart).
To change the selection on the command line, keep its server running and run these commands
in a second terminal from the repository root.

```sh
echo '{"binCapacity":10,"currency":"EUR","items":[{"id":"a","weight":6,"unpackedPenalty":4},{"id":"b","weight":5,"unpackedPenalty":4}]}' > packing-demo/input.json
uv run ocp-call --http http://127.0.0.1:8765 solve --input packing-demo/input.json --verify packing-demo/bin-packing > packing-demo/solve.json
uv run ocp-call --http http://127.0.0.1:8765 solve --input packing-demo/input.json --without all_items_packed
uv run ocp-call --http http://127.0.0.1:8765 evaluate --input packing-demo/input.json --solution packing-demo/solve.json
uv run ocp-call --mcp "python packing-demo/server.py" capability
```

## Vendor the definition and test against its cases

A server serves a copy of its problem definition package, never edited by hand. Copy it from where it is
published: a specification checkout (with the Core schema, recording the commit), a folder holding the package (a
vendor definition you wrote), or an OCP Registry (every file checked against its SHA-256 and the definition's
digest against the record's: the RFC 8785 SHA-256 of `lock.json` for a definition assembled from a lock, of
`definition.json`'s bytes for a version published whole). `SOURCE.json` records where it came from, never as an absolute local path (a
source folder at most two levels up is recorded relative to the copy; one further away only by its ID, version and
digest), and `--check` exits 1 when the copy is stale (run it from a test):

```sh
ocp-definition sync ../specification routing.vehicles@0.3.0 my_server/routing.vehicles
ocp-definition sync ../bin-packing com.example/bin-packing@0.1.0 my_server/bin-packing
ocp-definition sync https://registry.example.org com.example/bin-packing@0.1.0 my_server/bin-packing
ocp-definition sync ../specification routing.vehicles@0.3.0 my_server/routing.vehicles --check
```

`python -m ocp_sdk.sync` takes the same arguments.

A client gets its own copy the same way, or in code: `ocp_sdk.registry.fetch_definition(registry, id, version,
"definitions")` downloads it into `definitions/<id>/<version>/`, where `definition_for(capability, "definitions")`
finds it. With `documents=True` (`ocp-definition fetch --documents`), it also fetches every document the lock pins,
published beside `lock.json` at `documents/{digest}`: the assembler, the base and each part with their modules and
cases, and the combination cases, each checked against the digest that names it. The base and parts are laid out
under `definitions/<base id>/` as the specification lays out `problems/`, and the combination cases beside the lock,
so `ocp-definition check definitions/<id>/<version>` runs the whole definition check, assembly included.

The package is then `my_server/routing.vehicles/0.3.0`. `ocp_sdk.testing` compares a server's answers with the
definition's cases as the definition check and conformance do: `request_message` turns a case into a request,
`issues_differ` compares issues (any order; schema paths by containment), `measurements_differ` compares numbers
within the definition's tolerances and locations in any order, and `check_solve` judges a `SolveResult` with the
reference evaluator run apart from the server, `optimal` proofs and their gaps, conflict sets and the fingerprints
included. `below` compares combined objective values, ranked lists lexicographically on the ranks both have, as an
extension that follows incumbents and bounds needs. It needs no pytest. A definition assembled from parts has the cases of its base and each part, each
selecting one part; test a request that selects several at once with a case of your own.

## Routing example

`examples/routing_vehicles/` serves `routing.vehicles` 0.3.0, assembled from its base and parts, with a greedy
insertion heuristic that never claims optimal or infeasible. Run one of these server commands from the repository root.

```sh
uv run python examples/routing_vehicles/server.py --http 8000
uv run python examples/routing_vehicles/server.py --mcp
uv run python examples/routing_vehicles/server.py --http 8000 --mcp-http 8001   # HTTP, and MCP at :8001/mcp
```

For the last command, call the MCP endpoint from a second terminal.

```sh
uv run ocp-call --mcp-url http://127.0.0.1:8001/mcp capability
```

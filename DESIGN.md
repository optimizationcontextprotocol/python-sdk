# Design

The principles and practices this SDK follows, each with the reason for it.

## What the SDK promises

- **A server author writes only the solver and the offer.** Everything the specification requires around a
  solver is the same for every problem, so it is written once, here, and cannot be forgotten by one server.
- **The definition's reference evaluator does all measuring.** Validate runs it without a solution, evaluate with
  the client's, solve on the solver's plan; so no server's number can drift from what the definition means.
- **A solver proposes; the SDK judges.** The solver never states feasibility: `feasible` comes from the
  evaluator, and `optimal` or `infeasible` only from the solver's own claim with a proof the evaluation does not
  contradict. Claims carry their basis, and a wrong claim is downgraded, never passed on. A certificate the SDK
  cannot check (a conflict set, a vendor kind) is held to the same: reported only where nothing measured
  contradicts it, and named with its checker so a client can check it.
- **A plan that is not a solution is never returned.** A plan that breaks a rule or the solution schema is a solver
  fault (`EXECUTION_ERROR`), not a result, so a bug is visible instead of looking like `unknown`.
- **Honest by construction.** A capability the SDK could not keep (an unknown objective, a suggested selection
  the server rejects, solve parameters that refuse `{}`) stops the server at start-up, before any client sees it.
- **Every message is checked against the Core schema both ways.** Requests on arrival; answers before they leave,
  where a failure becomes `EXECUTION_ERROR`. A bug cannot reach a client as malformed OCP.

- **A client can check what a server claims.** `Client.verify` runs the client's own copy of the definition's
  evaluator on a returned plan and reports each number and claim as confirmed, contradicted or not checkable. An
  `optimal` claim is never reported as confirmed: one plan cannot show that no better plan exists.

## How checks are ordered

- **Call checks, then schema checks, then the evaluator,** in the order of the error table. One order gives one
  answer for the same request on every binding, and matches what the definition check expects of a server.
- **A `Failure` only for a call that cannot be answered.** Problems with input, selection or solution are issues
  in the operation's result, so a client always learns what to fix.
- **Schema issues are placed where the definition check places them** (a missing property at the property). The
  conformance comparison then needs no special cases for this SDK.
- **The served selection schema has the last word.** The selection checks give precise paths, and the generated
  `selectionSchema` is run after them, so the capability and the checks can never disagree.

## Shape of the code

- **One implementation, every binding.** `Server.handle(operation, message)` is the only entry; HTTP, MCP and the
  in-process transport only carry messages. The same request gets the same answer everywhere, and the tests run
  every definition case over all three to show it.
- **Core messages are plain JSON dicts.** The Core schema is the source of truth, so the SDK does not restate it
  in classes that could drift from it.
- **Vendored spec files are copied, never edited,** by `scripts/sync_spec.py`, and a test compares them with a
  checkout next to this repository. The SDK cannot quietly follow a different specification.
- **Assembly runs the specification's own assembler.** A definition's identity is its lock's digest and its package
  is a reproducible build. The lock pins the assembler by the SHA-256 of its one file, which builds the package and
  runs inside every Evaluator it builds, so the SDK vendors that file and calls it, and refuses a lock that pins
  another. A different byte would be a different definition.
- **Few dependencies.** `jsonschema` for the server and client (the SDK checks `date-time` itself); the
  HTTP binding uses the standard library; MCP is an optional extra on the official MCP SDK. Fewer things to
  trust, audit and pin.
- **Small and readable over clever.** These files are the first OCP code outside engineers read; each module
  holds one concern and names the specification section it implements.

## Where the specification is unclear

- **Choose what every reading permits, mark it, and report it.** Each such choice is an "Interim" code comment
  naming its entry in `SPEC_FEEDBACK.md`, so it can be found and removed when the specification decides.
- **The smaller claim when two readings differ,** such as `feasible` rather than `optimal` when the proof is not
  the definition's own: a smaller claim is never false.

## Tests

- **The definition's cases are the main test.** Every case runs through the example server over every binding, as
  the conformance layers compare (numbers within tolerances, issues by code, path and rule, locations in any
  order), and every solve is re-measured with the evaluator outside the server.
- **Each judging rule has a test with a fake solver** that proposes exactly the plan or claim to judge, so the
  rules are tested without depending on a real solver's behaviour.
- **The checks are held to the reference checks' verdicts.** `scripts/sync_spec.py` records what the
  specification's `check-definitions.mjs` says of every vendored package, and what its `packages.py check` says of
  the vendored bases, parts and locks as published and after each change in `tests/part_mutations.py`; the
  Python checks must say the same, so a rule changed on one side fails here until the other follows.

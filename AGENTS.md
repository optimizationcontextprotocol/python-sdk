# Agent rules

Rules for AI coding agents (and humans) working in this repository. `CLAUDE.md` imports this file. The
principles behind them are in `DESIGN.md`.

## Layout

| Path | What | Edit by hand? |
| --- | --- | --- |
| `src/ocp_sdk/server.py` | `Server`: the operations, checks and judging around a solver | yes |
| `src/ocp_sdk/offer.py` | What an author writes: `Offer`, `ConstraintOffer`, `SolveTask`, `Proposal` | yes |
| `src/ocp_sdk/definition.py` | A definition package, its lock, its digest and its reference evaluator | yes |
| `src/ocp_sdk/canonical.py` | RFC 8785 canonical JSON, the SHA-256 digests over it, the selection fingerprint | yes |
| `src/ocp_sdk/assembly.py` | Bases, parts and locks: find, check digests, seal, assemble a package (the specification's `scripts/packages.py`) | yes |
| `src/ocp_sdk/assembly_check.py` | The definition check for bases, parts and locks, as `scripts/packages.py check` runs it | yes |
| `src/ocp_sdk/bump_check.py` | The bump a change of a base, part or lock needs (the specification's `scripts/bump_check.py`) | yes |
| `src/ocp_sdk/jobs.py` | Solve jobs, in memory | yes |
| `src/ocp_sdk/client.py` | `Client`, response checks, in-process transport | yes |
| `src/ocp_sdk/http_binding.py` | HTTP server and transport (standard library) | yes |
| `src/ocp_sdk/mcp_binding.py` | MCP server and transport, over stdio and Streamable HTTP (`mcp` extra) | yes |
| `src/ocp_sdk/extensions.py` | The hooks an extension package implements (`ServerExtension`, `ClientExtension`, `Refused`); no extension's code lives in this SDK | yes |
| `src/ocp_sdk/schema.py`, `wire.py` | Core schema checks; strict JSON | yes |
| `src/ocp_sdk/sync.py` | Copies a definition package from a specification checkout, a folder or a registry, or checks a copy (`ocp-definition sync`, `python -m ocp_sdk.sync`) | yes |
| `src/ocp_sdk/commands.py` | The installed commands `ocp-definition` (check, seal, assemble, bump-check, sync, fetch, init, new-version, draft-expected, view) and `ocp-call` | yes |
| `src/ocp_sdk/new_version.py` | `ocp-definition new-version`: a new version of a base, part or lock beside the old one, pinned, sealed and assembled | yes |
| `src/ocp_sdk/draft_expected.py` | `ocp-definition draft-expected`: each case's expected response from the assembled Evaluator, the changes shown, written with `--write` | yes |
| `src/ocp_sdk/view.py` | `ocp-definition view`: a definition as one HTML page to read, with the specification's viewer inside it | yes |
| `src/ocp_sdk/case_errors.py` | One line per case for an exception raised while a command handles it: the case file, its base, part or lock, and the rule | yes |
| `src/ocp_sdk/definition_check.py` | The definition check in Python, the same rules as the specification's `scripts/check-definitions.mjs` | yes |
| `src/ocp_sdk/starter/` | Copy of the specification's `examples/definitions/bin-packing/`, for `ocp-definition init` | **no**: `scripts/sync_spec.py` |
| `src/ocp_sdk/authoring.py` | Build-script helpers for a definition package: vendor data slots, input fields, `write_package` | yes |
| `src/ocp_sdk/registry.py` | `fetch_definition`: a package from an OCP Registry, every file checked against its digest | yes |
| `src/ocp_sdk/verification.py` | `verify` and `Client.verify`: a result re-measured with the definition's evaluator; `definition_for` | yes |
| `src/ocp_sdk/compare.py` | Helpers for one request to several servers: a common time limit, a selection's offer | yes |
| `src/ocp_sdk/testing.py` | Comparison helpers for servers' tests, as the definition check compares | yes |
| `src/ocp_sdk/spec/` | Copy of the Core schema, the assembler a lock pins, which builds a package and runs inside every Evaluator it builds (`scripts/assembler.py`, `io.optimizationcontextprotocol/assembler`), the list of versions published whole (`problems/published-whole.json`), the definition viewer (`viewer/`), and `SOURCE.json` | **no**: `scripts/sync_spec.py` |
| `examples/routing_vehicles/server.py` | The example server for `routing.vehicles` 0.3.0 | yes |
| `examples/routing_vehicles/routing.vehicles/` | Copy of the definition package, assembled from its lock | **no**: `scripts/sync_spec.py` |
| `tests/` | Unit tests, and every definition case over every binding; `tests/replay.py` serves a definition with a solver that replays its cases' plans | yes |
| `tests/data/routing.vehicles/` | Copy of `routing.vehicles` 0.2.0, a version published whole, with vendor data slots, for the version tests | **no**: `scripts/sync_spec.py` |
| `tests/data/spec/` | Copy of the bases, parts and locks of `routing.vehicles` and `scheduling.shifts` 0.3.0 (with their locks' combination cases), the example vendor part and the example lock `com.example/shifts-with-hours` | **no**: `scripts/sync_spec.py` |
| `tests/data/definition_check_expected.json` | The reference checks' verdicts: `scripts/check-definitions.mjs` on every vendored package (`tests/test_definition_check_parity.py`), and `scripts/packages.py check` on `tests/data/spec/` after each change in `tests/part_mutations.py` (`tests/test_assembly.py`) | **no**: `scripts/sync_spec.py` |
| `tests/part_mutations.py` | The changes to the bases, parts and locks both checks are run on | yes, then re-run `scripts/sync_spec.py` |
| `CHANGELOG.md` | What each version of the package changes; its newest entry matches `pyproject.toml` | yes |
| `SPEC_FEEDBACK.md` | Where the specification was unclear, and what the SDK does meanwhile | yes |
| `DESIGN.md` | The principles and practices followed, each with its reason | yes |

## Rules

- **The specification decides.** Every behaviour enforces a rule of the specification's pages or schema; code
  comments name the page and section. Never contradict an explicit MUST. Where it is unclear, choose what every
  reading permits, mark it "Interim" in a code comment naming its `SPEC_FEEDBACK.md` entry, and add the entry
  (page, line, quote, suggested wording). Do not open issues; the specification's maintainers turn entries into
  changes.
- **Protocol only.** No company names, no vendor services, open-source dependencies only.
- **Honest by construction.** No `optimal` or `infeasible` without a proof the evaluation supports, no plan that
  breaks a rule, no number the reference evaluator did not compute, no 0 for an unevaluated value.
- **One implementation, every binding.** Protocol checks live in `Server`; bindings carry messages to
  `Server.handle` and add only their own transport rules (HTTP's Host, Origin and size limits; MCP over HTTP's are
  the `mcp` library's).
- **MCP stays optional.** Only `ocp_sdk.mcp_binding` imports `mcp`.
- **Core only.** Each extension's code is its own package, importing this SDK through
  `ocp_sdk.extensions`; the SDK never imports an extension.
- **Never edit vendored files.** Run `uv run python scripts/sync_spec.py ../specification`.
- **License:** code is Apache-2.0, documentation CC-BY-4.0 (`LICENSE`, `NOTICE`). No per-file license headers.
- **Which branch:** `main` is the last release and its fixes; `draft` is the next release. Before you edit, ask
  whether a server and an app built on the last release would still work unchanged, with messages that look and mean
  the same. Yes: `main`. No, or not sure: `draft`. Tell the maintainer the answer first. The specification's
  `AGENTS.md` has the examples. Until the tag `2026-12-31` exists there, all work is on `main`.
- **Git:** conventional commit messages, signed off (`git commit -s`).

## Checks before you say "done"

```sh
uv run pytest
uv run ruff check && uv run ruff format --check
```

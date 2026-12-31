# Changelog

Versions of the `ocp-sdk` package. The protocol version it implements is separate, and so is the version of each
problem definition.

## Unreleased

### Fixed

- Long-running MCP solves could block capability lookups and requests to check or cancel jobs.
  Direct solves now share a separate limit per event loop, sized from AnyIO's worker limit at the
  first solve. Other operations can use additional worker threads while solves are running.

## 0.1.1 (2026-12-30)

Implements protocol version `2026-12-31`, as 0.1.0 does. Messages and the Python API are unchanged.

### Fixed

- The HTTP server refused or delayed requests that arrived at the same moment. At 8 requests at once, some
  connections were reset on macOS and some waited about a second on Linux. It now lets up to 128 connections wait to be
  accepted.

### Documentation

- The quickstart needs only `pip install ocp-sdk`: no clone and no uv.
- Mentions of packages that are not published are removed.

## 0.1.0 (2026-12-30)

The first release, for protocol version `2026-12-31` and Python 3.12 or newer.

- Servers: write an offer and a solver; the SDK checks each request, measures each plan with the definition's
  reference evaluator and decides the status. Solve jobs are kept in memory.
- Clients: every answer is checked, and `Client.verify` measures a result again with your own copy of the definition.
- Bindings: HTTP, in-process, and MCP over stdio and Streamable HTTP (the `mcp` extra).
- Commands: `ocp-definition` to create, check, copy and view problem definitions, and `ocp-call` to call a server.

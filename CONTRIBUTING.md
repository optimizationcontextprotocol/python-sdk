# Contributing to the OCP Python SDK

Use [issues](https://github.com/optimizationcontextprotocol/python-sdk/issues) for bugs and
feature requests. Include the SDK version, protocol date, Python version and a small example with
synthetic data. For sensitive reports, follow the [security policy](SECURITY.md).

## Local checks

From the repository root, with Python 3.12 or newer and uv installed, run

```sh
uv sync --locked --all-extras
uv run --locked pytest
uv run --locked ruff check
uv run --locked ruff format --check
```

The SDK includes the protocol schemas and example packages. Two additional checks use a
matching specification checkout and skip when it is absent. To enable them, install the
specification's Node dependencies there and set `OCP_SPEC_DIR` to that checkout's absolute path.

## Propose a change

1. Start a branch from `main`. Explain changes to wire compatibility before changing behavior.
2. Keep protocol checks in the shared server and client. Keep transport behavior in the bindings.
3. Add a test that exercises the change. For a protocol rule, link the relevant section of the
   [specification preview](https://preview.optimizationcontextprotocol.io/specification/draft).
4. If users would notice the change, add a line for them to `CHANGELOG.md` under `## Unreleased`.
5. Sign off commits with `git commit -s` and describe how you tested the change in your pull request.

The [design notes](DESIGN.md) explain how the SDK separates solver behavior from protocol checks.
The [repository guide](AGENTS.md) lists generated files. To refresh those files from a matching
specification checkout, maintainers use `uv run python scripts/sync_spec.py "$OCP_SPEC_DIR"`.
Review the generated diff and run the tests again.

## Pull requests

Every change to `main` goes through a pull request, the maintainers' own included, and its checks must pass. Keep one
topic to a pull request: a fix, a documentation rewrite and a version bump are three.

## Versions

The package's version is its own; it is neither the protocol's date nor a problem definition's version. While it is
0.x, a patch (0.1.2) fixes without breaking code that uses the SDK, and a minor (0.2.0) adds a feature or may break
such code. The changelog says what to change in that case.

## Publishing a release

1. Open a pull request that only sets the version in `pyproject.toml` (then `uv lock`) and turns `## Unreleased` in
   `CHANGELOG.md` into the version and its date. Merge it.
2. Wait for CI on that commit of `main`. It runs on Linux, macOS and Windows, and the publish workflow refuses a commit
   it has not passed.
3. Run the [publish workflow](https://github.com/optimizationcontextprotocol/python-sdk/actions/workflows/publish.yml)
   on `main` with the exact version. Leave the publish option unchecked for a rehearsal. It builds the source archive
   and wheel, checks their metadata, and tests the installed CLI in a clean environment. Only the upload job can request
   a short-lived identity token. PyPI must trust `optimizationcontextprotocol/python-sdk`, workflow `publish.yml`,
   environment `pypi`.
4. Compare the files on PyPI with the workflow summary, and test a fresh installation.
5. Tag the published commit `v` and the version, such as `v0.1.1`, and create a GitHub release with that version's
   changelog entry.

A version on PyPI cannot be replaced. If one is broken, yank it and publish a new one.

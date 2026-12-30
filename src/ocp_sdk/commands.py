"""The SDK's developer commands, installed with the package: `ocp-definition` and `ocp-call`.

ocp-definition check [PATH ...]                       the definition check, on a package or every one under PATH,
                                                      and on the bases, parts and locks there
ocp-definition seal [PATH]                            fill the module, case and pin digests of bases, parts, locks
ocp-definition assemble [PATH] [--check]              assemble each lock under PATH into its package
ocp-definition bump-check OLD NEW [--lock DIR] [--old-lock DIR]
                                                      the bump two versions of a base, part or lock need
ocp-definition sync SOURCE ID@VERSION FOLDER [--check] copy a package into a server (python -m ocp_sdk.sync)
ocp-definition fetch REGISTRY ID@VERSION [--into DIR] [--documents]  download a package from a registry, every file
                                                      checked; with --documents, what its lock pins too
ocp-definition init FOLDER [--id ID]                  a starter: the com.example/bin-packing example
ocp-definition new-version FOLDER VERSION [--lock DIR] [--parts] [--base-range RANGE]
                                                      a new version of a base, part or lock beside the old one,
                                                      pinned, sealed and assembled (ocp_sdk.new_version)
ocp-definition draft-expected [LOCK] [--write] [--case NAME]  each case's expected response from the assembled
                                                      Evaluator: the numbers that changed, written with --write
                                                      (ocp_sdk.draft_expected)
ocp-definition view [FOLDER] [--out FILE] [--labels FILE] [--root DIR]
                                                      a definition as a page to read, opened in the browser or
                                                      written to FILE (ocp_sdk.view)
ocp-call (--http URL | --mcp COMMAND | --mcp-url URL) OPERATION ...  send one request to a server, print the answer
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import sys
from importlib import resources
from pathlib import Path
from typing import Any

from . import sync as sync_module
from .definition_check import check_package, find_packages

STARTER = "com.example/bin-packing@0.1.0"


def _split_command(command: str) -> list[str]:
    """A command line as its arguments, split as the platform's shell would.

    POSIX quoting treats a backslash as an escape, which drops every separator from a Windows path such as
    `C:\\venv\\python.exe`, so on Windows the line is split as Windows splits it: on whitespace outside double
    quotes, with the quotes removed.
    """
    if sys.platform != "win32":
        return shlex.split(command)
    return [
        part[1:-1] if len(part) > 1 and part[0] == part[-1] == '"' else part
        for part in shlex.split(command, posix=False)
    ]


def _check(args: argparse.Namespace) -> int:
    from .assembly_check import has_documents

    failed = 0
    for root in args.paths:
        found = find_packages(root)
        parts = has_documents(Path(root))
        if not found and not parts:
            print(f"✗ {root}: no definition.json here or below", file=sys.stderr)
            failed += 1
        for folder in found:
            report = check_package(folder, expect_folder_name=folder != Path(root))
            print(report)
            failed += not report.ok
        if parts:
            failed += not _check_parts(Path(root))
    return 1 if failed else 0


def _check_parts(root: Path) -> bool:
    """The definition check's items for bases, parts and locks (problem-definitions.mdx, "The definition check"), as
    the specification's `scripts/packages.py check` runs them: under `root`, or, for a lock's own folder, that lock
    with the bases and parts around it."""
    from .assembly import Layout
    from .assembly_check import check, check_lock, summary

    layout = None
    try:
        if (root / "lock.json").is_file():
            layout = Layout.around(root)
            problems, _ = check_lock(root, layout)
            said = f"{layout.relative(root / 'lock.json')}: digests, assembly, cases and input rules hold"
        else:
            layout = Layout.at(root)
            problems, said = check(layout), summary(layout)
    except Exception as exc:  # noqa: BLE001  one line per case that raises, instead of a traceback
        problems, said = _explained(exc, root, layout), ""
    if problems:
        print(f"✗ bases, parts and locks under {root}:")
        print("\n".join(f"  - {p}" for p in problems))
        return False
    print(f"✓ {said}")
    return True


def _explained(error: BaseException, root: Path, layout: Any) -> list[str]:
    """What `check` or `assemble` says for an exception raised under `root`: a line per case that raises
    (`ocp_sdk.case_errors`)."""
    from .assembly import Layout
    from .case_errors import explain

    try:
        locks = [root] if (root / "lock.json").is_file() else (layout or Layout.at(root)).all_locks()
    except Exception:  # noqa: BLE001  the locks cannot be read either: the error says why
        locks = []
    return explain(error, locks, layout)


def _seal(args: argparse.Namespace) -> int:
    from .assembly import Layout, seal

    layout = Layout.at(args.path)
    try:
        sealed = seal(layout)
    except Exception as exc:  # noqa: BLE001  one line per problem, instead of a traceback
        print("\n".join(f"✗ {line}" for line in _explained(exc, args.path, layout)), file=sys.stderr)
        return 1
    for line in sealed:
        print(f"sealed {line}")
    return 0


def _assemble(args: argparse.Namespace) -> int:
    from .assembly import Layout, assemble

    root: Path = args.path
    locks = [root] if (root / "lock.json").is_file() else Layout.at(root).all_locks()
    if not locks:
        print(f"✗ {root}: no lock.json here or below", file=sys.stderr)
        return 1
    failed = 0
    for lock_dir in locks:
        layout = Layout.around(lock_dir, *args.root)
        try:
            problems = assemble(lock_dir, layout, check=args.check)
        except Exception as exc:  # noqa: BLE001  one line per case that raises, instead of a traceback
            problems = _explained(exc, lock_dir, layout)
        name = layout.relative(lock_dir)
        if problems:
            print(f"✗ {name}:")
            print("\n".join(f"  - {p}" for p in problems))
        else:
            print(f"✓ {name}: {'the package is what the lock assembles to' if args.check else 'assembled'}")
        failed += bool(problems)
    return 1 if failed else 0


def _bump_check(args: argparse.Namespace) -> int:
    from .assembly import Layout, read_json
    from .bump_check import compare, lock_compare

    old, new = Path(args.old), Path(args.new)
    try:
        if (old / "lock.json").is_file() and (new / "lock.json").is_file():
            # Each pin that moves is checked against the version the old lock pinned (bump_check.lock_compare), with
            # the documents found where either lock finds its own.
            layout = Layout.around(new, *Layout.around(old).roots)
            report = lock_compare(read_json(old / "lock.json"), read_json(new / "lock.json"), old, new, layout=layout)
        elif args.lock is None:
            print(
                "✗ two versions of a base or a part are run through a lock that pins one of them: give --lock",
                file=sys.stderr,
            )
            return 2
        else:
            report = compare(old, new, args.lock, Layout.around(args.lock), args.old_lock)
    except (OSError, ValueError, KeyError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["accepted"] else 1


def _sync(args: argparse.Namespace) -> int:
    argv = [str(args.source), args.definition, str(args.folder)] + (["--check"] if args.check else [])
    try:
        return sync_module.main(argv, prog="ocp-definition sync")
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1


def _fetch(args: argparse.Namespace) -> int:
    from .registry import RegistryError, fetch_definition

    problem, _, version = args.definition.partition("@")
    if not problem or not version:
        print(f"name the definition as id@version, not {args.definition!r}", file=sys.stderr)
        return 2
    try:
        package = fetch_definition(args.registry, problem, version, args.into, documents=args.documents)
    except (RegistryError, OSError, ValueError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    print(f"fetched {package.id}@{package.version} into {package.folder} (digest sha256 {package.digest})")
    if args.documents and package.lock is not None:
        print(f"with the documents its lock pins, under {args.into}: run ocp-definition check {package.folder}")
    return 0


# A vendor definition's ID: `{vendor-prefix}/{name}`, the prefix a reversed domain name the vendor controls
# (problem-definitions.mdx, "Identity"), the same shape as an extension's or a vendor data key's (Core schema).
VENDOR_ID = re.compile(
    r"^[a-z]([a-z0-9-]*[a-z0-9])?(\.[a-z]([a-z0-9-]*[a-z0-9])?)+/[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?$"
)
STARTER_ID, STARTER_VERSION = STARTER.split("@")


def _renamed(text: str, problem: str) -> str:
    """A starter file with the ID, and the folders named after it, changed to `problem`; and its run lines the
    guide's (`uv run ...`)."""
    prefix, name = problem.split("/", 1)
    text = text.replace('"com.example" / "bin-packing"', f'"{prefix}" / "{name}"')
    text = text.replace('"bin-packing" / "0.1.0"', f'"{name}" / "0.1.0"')
    text = text.replace(
        "python -m ocp_sdk.sync <source> com.example/bin-packing@0.1.0 bin-packing",
        f"uv run ocp-definition sync . {problem}@0.1.0 {name}",
    )
    text = text.replace("\n    python server.py", "\n    uv run python server.py")
    text = text.replace("\n    python client.py", "\n    uv run python client.py")
    return text.replace(STARTER_ID, problem)


def _init(args: argparse.Namespace) -> int:
    target: Path = args.folder
    problem: str = args.id or STARTER_ID
    if not VENDOR_ID.match(problem):
        print(
            f"✗ --id {problem}: a vendor definition's ID is {{vendor-prefix}}/{{name}}, the prefix a reversed "
            "domain name you control, such as com.acme/knapsack",
            file=sys.stderr,
        )
        return 2
    if target.exists() and any(target.iterdir()):
        print(f"✗ {target} is not empty", file=sys.stderr)
        return 1
    prefix, name = problem.split("/", 1)
    starter = resources.files("ocp_sdk") / "starter" / "bin-packing"
    with resources.as_file(starter) as source:
        shutil.copytree(source, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    home = target / prefix / name
    if problem != STARTER_ID:
        # The base, its parts and the lock move to the new ID's folder; every document, module and case names the
        # new ID; then every digest is pinned again and the package assembled again, as `ocp-definition seal` and
        # `ocp-definition assemble` do after any change.
        from .assembly import Layout, assemble, seal

        home.parent.mkdir(parents=True, exist_ok=True)
        (target / STARTER_ID).rename(home)
        for empty in (target / "com.example",):
            if empty.exists() and not any(empty.iterdir()):
                empty.rmdir()
        for path in sorted(home.rglob("*")):
            if path.suffix in (".json", ".py") and path.is_file():
                path.write_text(_renamed(path.read_text(encoding="utf-8"), problem), encoding="utf-8", newline="\n")
        seal(Layout.at(target))
        lock_dir = home / STARTER_VERSION
        if failed := assemble(lock_dir, Layout.around(lock_dir)):
            print("\n".join(f"✗ {line}" for line in failed), file=sys.stderr)
            return 1
    for path in (target / "build.py", target / "make_cases.py", target / "server.py", target / "client.py"):
        path.write_text(_renamed(path.read_text(encoding="utf-8"), problem), encoding="utf-8", newline="\n")
    # The server reads its own copy of the package, as any server does (`ocp-definition sync`).
    sync_module.sync(target, f"{problem}@{STARTER_VERSION}", target / name)
    lock_folder = f"{problem}/{STARTER_VERSION}"
    lines = [
        f"wrote the {STARTER} starter to {target}" + (f", renamed {problem}:" if problem != STARTER_ID else ":"),
        _row(f"{problem}/base/{STARTER_VERSION}/", "the base: base.json, base.py (input, rules, metrics), cases/"),
        _row(f"{problem}/constraints/", "a part per constraint: constraint.json, measure.py, cases/"),
        _row(f"{problem}/objectives/", "a part per objective: objective.json, cases/"),
        _row(f"{lock_folder}/", "the lock, its combinations/, and the package assembled from them"),
        _row("make_cases.py, build.py", "write the cases, then the documents and the lock"),
        _row("server.py, client.py", "a server built with the SDK, and a client that calls it"),
        _row(f"{name}/", "the server's copy of the package"),
        'next (as the guide "Create a Problem Definition" does):',
        f"  cd {target}",
        _row("uv init --bare", "make it a project that uses the SDK, unless it is one already"),
        f'  uv add "{_sdk_requirement(target)}"',
        f"  uv run ocp-definition check {lock_folder}",
        "  uv run python server.py --http 8765",
        _row("uv run ocp-call --http http://127.0.0.1:8765 capability", "from another terminal"),
        "then make it yours: the title, schemas, rules, metrics, constraints and objectives in build.py, the base's",
        "module base.py, each constraint's measure.py, the cases in make_cases.py, the solver in server.py. After",
        "each change:",
        _row("uv run python make_cases.py && uv run python build.py", "write the cases and the documents"),
        _row("uv run ocp-definition seal", "pin every digest again"),
        _row("uv run ocp-definition assemble", "assemble the package from the lock"),
        f"  uv run ocp-definition check {lock_folder}",
        _row(f"uv run ocp-definition sync . {problem}@{STARTER_VERSION} {name}", "refresh the server's copy"),
        "Port 8765 taken? Give server.py and ocp-call another; `ocp-call --definition "
        f"{problem}` stops if another server answers.",
    ]
    print("\n".join(lines))
    return 0


def _row(command: str, note: str) -> str:
    return f"  {command:<40}{note}" if len(command) < 40 else f"  {command}   {note}"


def _sdk_requirement(target: Path) -> str:
    """How `uv add` names this SDK from `target`: the local folder it was installed from, relative to `target`, when
    there is one (`uvx --from ./python-sdk`), else the package name."""
    from importlib.metadata import PackageNotFoundError, distribution
    from urllib.parse import unquote, urlsplit

    try:
        found = json.loads(distribution("ocp-sdk").read_text("direct_url.json") or "{}")
    except (PackageNotFoundError, ValueError):
        found = {}
    url = urlsplit(found.get("url", ""))
    if url.scheme != "file" or "dir_info" not in found:
        return "ocp-sdk[mcp]"
    source = Path(unquote(url.path))
    try:
        relative = Path(os.path.relpath(source, target.resolve()))
    except ValueError:  # another drive
        relative = source
    near = not relative.is_absolute() and relative.parts[:4] != ("..", "..", "..", "..")
    return f"ocp-sdk[mcp] @ {(relative if near else source).as_posix()}"


def definition_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ocp-definition", description="Check, copy, fetch and start OCP Problem Definition packages."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser(
        "check",
        help="run the definition check",
        description="The definition check: schemas, digests, cases against the reference evaluator, versions and "
        "coverage. Exits 1 if any package fails.",
    )
    check.add_argument(
        "paths",
        nargs="*",
        type=Path,
        default=[Path()],
        help="a package folder, or a folder above packages laid out as <id>/<version>/ (default: the current folder)",
    )
    check.set_defaults(run=_check)
    seal = commands.add_parser(
        "seal",
        help="fill the digests of bases, parts and locks",
        description="Fill every module and case digest of the bases and parts under PATH, and every pin digest of "
        'its locks (problem-definitions.mdx, "Bases, parts and locks").',
    )
    seal.add_argument(
        "path", nargs="?", type=Path, default=Path(), help="a specification checkout or a folder of bases and parts"
    )
    seal.set_defaults(run=_seal)
    assemble = commands.add_parser(
        "assemble",
        help="assemble each lock into its package",
        description="Assemble each lock under PATH (or the lock in PATH) into the package beside it: definition.json, "
        'one Evaluator built from its parts, and the cases (problem-definitions.mdx, "Assembly").',
    )
    assemble.add_argument("path", nargs="?", type=Path, default=Path(), help="a lock's folder, or a folder above locks")
    assemble.add_argument("--root", type=Path, action="append", default=[], help="another folder of bases and parts")
    assemble.add_argument("--check", action="store_true", help="write nothing; exit 1 if a package differs")
    assemble.set_defaults(run=_assemble)
    bump = commands.add_parser(
        "bump-check",
        help="the bump two versions of a base, part or lock need",
        description="Compare two versions of one base or part, run through the Evaluator of the lock in --lock "
        "assembled with each, or two versions of one lock; exit 1 if the new version's bump is smaller than the "
        'change needs (problem-definitions.mdx, "Changing a definition").',
    )
    bump.add_argument("old", type=Path, help="the older version's folder")
    bump.add_argument("new", type=Path, help="the newer version's folder")
    bump.add_argument("--lock", type=Path, help="a lock's folder, for a base or a part: the lock that pins it")
    bump.add_argument(
        "--old-lock",
        type=Path,
        help="for a part whose old version does not take the base --lock pins: a lock that pins the old version "
        "(default: one found beside --lock)",
    )
    bump.set_defaults(run=_bump_check)
    sync = commands.add_parser(
        "sync",
        help="copy a package into a server or client, or check a copy",
        description=sync_module.__doc__.splitlines()[0],
    )
    sync.add_argument("source", help="a specification checkout, a folder holding the package, or a registry URL")
    sync.add_argument("definition", help="the Problem Definition as id@version, such as routing.vehicles@0.2.0")
    sync.add_argument("folder", type=Path, help="the folder to copy into")
    sync.add_argument("--check", action="store_true", help="exit 1 if a copy differs")
    sync.set_defaults(run=_sync)
    fetch = commands.add_parser(
        "fetch",
        help="download a package from an OCP registry",
        description="Download id@version from a registry into DIR/<id>/<version>/, every "
        "file checked against its SHA-256 and definition.json against the record's digest.",
    )
    fetch.add_argument("registry", help="the registry's base URL (https://...)")
    fetch.add_argument("definition", help="the Problem Definition as id@version")
    fetch.add_argument("--into", type=Path, default=Path(), help="where to put <id>/<version>/ (default: here)")
    fetch.add_argument(
        "--documents",
        action="store_true",
        help="also fetch the documents the lock pins (documents/{digest} beside lock.json), each checked, and lay out "
        "the base and parts under --into, for the whole definition check",
    )
    fetch.set_defaults(run=_fetch)
    init = commands.add_parser(
        "init",
        help="start a Problem Definition from the bin-packing example",
        description=f"Copy the {STARTER} example (package, build scripts, a server and a "
        "client) into FOLDER, to rename and change.",
    )
    init.add_argument("folder", type=Path, help="a new or empty folder")
    init.add_argument(
        "--id",
        metavar="ID",
        help="your definition's ID, {vendor-prefix}/{name} such as com.acme/knapsack: the starter's ID, its folders "
        "and the server's copy are renamed to it, and its digests pinned again (default: com.example/bin-packing)",
    )
    init.set_defaults(run=_init)
    from . import draft_expected, new_version, view

    new_version.add_parser(commands)
    draft_expected.add_parser(commands)
    view.add_parser(commands)
    args = parser.parse_args(argv)
    return args.run(args)


OPERATIONS = {
    "capability": ("get_capability", "GetCapabilityRequest"),
    "input-schema": ("get_input_schema", "GetInputSchemaRequest"),
    "validate": ("validate", "ValidateRequest"),
    "solve": ("solve", "SolveRequest"),
    "evaluate": ("evaluate", "EvaluateRequest"),
}


def _read(path: str) -> Any:
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    return json.loads(text)


def _built_request(capability: dict[str, Any], args: argparse.Namespace, kind: str) -> dict[str, Any]:
    """A request from `--input` (and `--solution`) and the capability's suggested selection."""
    from .client import Client

    request = Client.solve_request(capability, _read(args.input), time_limit_ms=args.time_limit_ms, kind=kind)
    if kind != "EvaluateRequest":
        return request
    plan = _read(args.solution)
    if isinstance(plan, dict) and plan.get("kind") in ("SolveResult", "EvaluateRequest") and "solution" in plan:
        plan = plan["solution"]
    if not isinstance(plan, dict):
        raise ValueError(f"{args.solution} holds no solution object")
    # An EvaluateRequest has no budget and no solve parameters (schema, EvaluateRequest).
    return {k: v for k, v in request.items() if k not in ("budget", "solveParameters")} | {"solution": plan}


SELECTION_FLAGS = ("selection", "without", "objective", "constraint", "param")


def _value(text: str) -> Any:
    """A command-line value: JSON when it parses (`0.95`, `true`, `[1, 2]`, `"text"`), else the text itself."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def _number(text: str) -> bool:
    value = _value(text)
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _rank(text: str) -> bool:
    value = _value(text)
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _instance_id(chosen: dict[str, Any]) -> str:
    """A selected constraint's instance ID: its `instanceId`, else its `id` (selection.mdx, "Selected objectives
    and constraints")."""
    return chosen.get("instanceId", chosen["id"])


def _selection_from(path: str) -> dict[str, Any]:
    """The selection a `--selection` file holds: a `Selection` (`{objectives, constraints}`), a request carrying
    one, or a result's `appliedSelection` (a result ocp-call printed)."""
    document = _read(path)
    if isinstance(document, dict) and isinstance(document.get("appliedSelection"), dict):
        document = document["appliedSelection"]
    if not (
        isinstance(document, dict)
        and isinstance(document.get("objectives"), list)
        and isinstance(document.get("constraints"), list)
    ):
        raise ValueError(f"{path} holds no selection: an object with `objectives` and `constraints` arrays")
    return {"objectives": document["objectives"], "constraints": document["constraints"]}


def _edited(request: dict[str, Any], args: argparse.Namespace) -> list[str]:
    """Apply the selection flags to `request`'s objectives and constraints, in this order: `--selection` replaces
    them, `--without` drops, `--objective` and `--constraint` set or add, `--param` sets a parameter. Returns what
    changed, one phrase each, for the message on stderr. Raises ValueError for a flag that names nothing it can
    change. The server still judges the result: an ID or parameter its capability does not offer is its
    `UNSUPPORTED_SELECTION`."""
    said: list[str] = []
    if args.selection:
        chosen = _selection_from(args.selection)
        request["objectives"], request["constraints"] = chosen["objectives"], chosen["constraints"]
        said.append(f"the selection in {args.selection}")
    objectives = [dict(o) for o in request["objectives"]]
    constraints = [dict(c) for c in request["constraints"]]

    def named() -> str:
        listed = [o["id"] for o in objectives] + [_instance_id(c) for c in constraints]
        return ", ".join(listed) or "nothing"

    for gone in args.without or []:
        kept_o = [o for o in objectives if o["id"] != gone]
        kept_c = [c for c in constraints if _instance_id(c) != gone]
        if len(kept_o) == len(objectives) and len(kept_c) == len(constraints):
            raise ValueError(f"--without {gone}: the selection has no objective or constraint {gone}; it has {named()}")
        objectives, constraints = kept_o, kept_c
        said.append(f"without {gone}")
    for text in args.objective or []:
        oid, sep, how = text.rpartition("=")
        parts = how.split(":")
        weight, rank, resolution = (parts + ["", ""])[:3]
        usage = f"--objective {text}: give ID=WEIGHT, or ID=WEIGHT:RANK:RESOLUTION, such as minimize_cost=1:1:100"
        if not sep or not oid or len(parts) not in (1, 3) or not _number(weight):
            raise ValueError(usage)
        if rank and not (_rank(rank) and _number(resolution) and _value(resolution) >= 0):
            raise ValueError(
                f"{usage}; RANK is an integer from 1, RESOLUTION a number from 0 (0 compares exact values)"
            )
        found = next((o for o in objectives if o["id"] == oid), None)
        if found is None:
            found = {"id": oid}
            objectives.append(found)
        found["weight"] = _value(weight)
        if rank:  # a ranked selection (selection.mdx, "Ranked objectives")
            found["rank"], found["resolution"] = _value(rank), _value(resolution)
        said.append(f"objective {oid} weight {weight}" + (f" rank {rank} resolution {resolution}" if rank else ""))
    for text in args.constraint or []:
        cid, sep, how = text.rpartition("=")
        hardness, _, rest = how.partition(":")
        weight, _, rank = rest.partition(":")
        usage = (
            f"--constraint {text}: give ID=hard, ID=soft:WEIGHT or ID=soft:WEIGHT:RANK, such as truck_capacity=soft:10"
        )
        if not sep or not cid or hardness not in ("hard", "soft") or (hardness == "hard" and rest):
            raise ValueError(usage)
        if rank and not _rank(rank):
            raise ValueError(f"{usage}; RANK is an integer from 1")
        found = next((c for c in constraints if _instance_id(c) == cid), None)
        if found is None:
            found = {"id": cid}
            constraints.append(found)
        found["hardness"] = hardness
        if hardness == "hard":
            found.pop("weight", None)  # a hard instance has no weight and no rank (selection.mdx)
            found.pop("rank", None)
        elif weight:
            if not _number(weight):
                raise ValueError(f"--constraint {text}: the weight {weight} is not a number")
            found["weight"] = _value(weight)
        elif "weight" not in found:
            raise ValueError(f"--constraint {text}: a soft instance has a weight; give {cid}=soft:WEIGHT")
        if rank:
            found["rank"] = _value(rank)
        said.append(
            f"constraint {cid} {hardness}"
            + (f" weight {found['weight']}" if hardness == "soft" else "")
            + (f" rank {rank}" if rank else "")
        )
    for target, setting in args.param or []:
        name, sep, value = setting.partition("=")
        if not sep or not name:
            raise ValueError(f"--param {target} {setting}: give the parameter as NAME=VALUE, such as limit=2000")
        found = next((o for o in objectives if o["id"] == target), None) or next(
            (c for c in constraints if _instance_id(c) == target), None
        )
        if found is None:
            raise ValueError(
                f"--param {target}: the selection has no objective or constraint {target}; it has {named()}"
            )
        found["parameters"] = {**(found.get("parameters") or {}), name: _value(value)}
        said.append(f"{target} {name}={value}")
    request["objectives"], request["constraints"] = objectives, constraints
    return said


def _served_name(capability: dict[str, Any]) -> str:
    served = capability.get("problemDefinition") or {}
    digest = ((served.get("digest") or {}).get("sha256") or "")[:12]
    return f"the server serves {served.get('id')}@{served.get('version')}" + (f" (sha256 {digest})" if digest else "")


def _served(capability: dict[str, Any]) -> list[dict[str, Any]]:
    """Every version the server serves: the one the capability describes, then the rest it lists."""
    described = capability.get("problemDefinition") or {}
    listed = [
        v
        for v in capability.get("problemDefinitions", [])
        if (v["id"], v["version"]) != (described.get("id"), described.get("version"))
    ]
    return [described, *listed]


def _minor(version: str) -> tuple[str, ...]:
    return tuple(version.split("-")[0].split(".")[:2])


def _not_served(capability: dict[str, Any], named: str) -> str | None:
    """Why the server does not serve `named` (`id` or `id@version`), or None when it does. A version matches ignoring
    its patch number, as a server matches one (basic/versioning.mdx, "How a server matches a version")."""
    problem, _, version = named.partition("@")
    for served in _served(capability):
        if served.get("id") == problem and (not version or _minor(served["version"]) == _minor(version)):
            return None
    serves = ", ".join(f"{v.get('id')}@{v.get('version')}" for v in _served(capability))
    return f"the server serves {serves}, not {named}"


def call_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ocp-call",
        description="Send one OCP request to a server over HTTP or MCP, check the answer against the Core schema "
        "and the request, and print it to stdout. Messages, and --verify's verdict, go to stderr. Exits 1 on a "
        "Failure or a contradicted verification.",
        epilog="Examples: ocp-call --http http://127.0.0.1:8765 capability; ocp-call --http URL solve --input "
        "input.json --verify ./bin-packing; ocp-call --http URL solve --input input.json --without truck_capacity; "
        "ocp-call --http URL solve --input input.json --param no_shortage_chance minimum=0.95; "
        "ocp-call --http URL evaluate --input input.json --solution result.json; "
        "ocp-call --mcp 'python server.py --mcp' evaluate request.json; ocp-call --mcp-url "
        "https://ocp.example.org/routing-vehicles/mcp capability",
    )
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--http", metavar="URL", help="the server's base URL")
    where.add_argument("--mcp", metavar="COMMAND", help="a command that serves MCP over stdio")
    where.add_argument("--mcp-url", metavar="URL", help="the endpoint of a server serving MCP over Streamable HTTP")
    parser.add_argument(
        "--header",
        metavar="'NAME: VALUE'",
        action="append",
        default=[],
        help="with --http or --mcp-url: send this HTTP header on every request, such as "
        '--header "Authorization: Bearer $TOKEN" for a server behind a login; may repeat',
    )
    parser.add_argument("operation", choices=list(OPERATIONS))
    parser.add_argument("request", nargs="?", help="the Core request message as a JSON file, or - for stdin")
    parser.add_argument(
        "--input",
        metavar="FILE",
        help="validate, solve or evaluate: build the request from this input and "
        "the capability's suggested selection, instead of a request file",
    )
    parser.add_argument(
        "--solution",
        metavar="FILE",
        help="evaluate, with --input: the plan to measure, as a JSON file holding the solution, or a result "
        "holding it in `solution` (a SolveResult ocp-call printed)",
    )
    parser.add_argument("--time-limit-ms", type=int, default=1000, help="with --input: the time limit (default 1000)")
    chosen = parser.add_argument_group(
        "selection",
        "validate, solve or evaluate: change the selection the request carries (the capability's suggested one "
        "with --input, the request file's otherwise), applied in this order",
    )
    chosen.add_argument(
        "--selection",
        metavar="FILE",
        help="use this selection instead: a JSON file with `objectives` and `constraints`, or a result whose "
        "`appliedSelection` to reuse",
    )
    chosen.add_argument(
        "--without",
        metavar="ID",
        action="append",
        help="leave out this objective, or this constraint instance (its instanceId, or its id); may repeat",
    )
    chosen.add_argument(
        "--objective",
        metavar="ID=WEIGHT[:RANK:RESOLUTION]",
        action="append",
        help="select this objective with this weight, or change its weight; with RANK and RESOLUTION, its rank in a "
        "ranked selection and the step its values are rounded to; may repeat",
    )
    chosen.add_argument(
        "--constraint",
        metavar="ID=hard|ID=soft:WEIGHT[:RANK]",
        action="append",
        help="select this constraint instance hard, or soft with this weight (and its rank in a ranked selection), "
        "or change it; may repeat",
    )
    chosen.add_argument(
        "--param",
        nargs=2,
        metavar=("ID", "NAME=VALUE"),
        action="append",
        help="set a parameter of a selected objective or constraint instance, such as --param truck_capacity "
        "limit=2000; VALUE is read as JSON when it parses, else as text; may repeat",
    )
    parser.add_argument(
        "--definition",
        metavar="ID[@VERSION]",
        help="the Problem Definition you mean to reach, such as com.example/knapsack or routing.vehicles@0.2.0: "
        "ocp-call reads the capability first and sends nothing when the server does not serve it (another server "
        "on the port, say). With --input, the request is built for that version",
    )
    parser.add_argument(
        "--verify",
        metavar="DIR",
        action="append",
        type=Path,
        help="solve: re-measure the result with your own copy of the definition's reference evaluator under DIR "
        "(a package, the folder ocp-definition sync wrote or one above it, a specification checkout, or packages by "
        "<id>/<version>/; packages up to 4 levels below DIR count); may repeat. The "
        "verdict goes to stderr, the result to stdout",
    )
    args = parser.parse_args(argv)
    if args.request and args.input:
        parser.error("give a request file or --input, not both")
    if args.operation not in ("capability",) and not (args.request or args.input):
        parser.error(f"{args.operation} needs a request file, or --input")
    if args.input and args.operation not in ("validate", "solve", "evaluate"):
        parser.error("--input builds a ValidateRequest, SolveRequest or EvaluateRequest only")
    if args.operation == "evaluate" and args.input and not args.solution:
        parser.error("evaluate --input needs --solution FILE, the plan to measure")
    if args.solution and not (args.operation == "evaluate" and args.input):
        parser.error("--solution goes with evaluate --input")
    if any(getattr(args, f) for f in SELECTION_FLAGS) and args.operation not in ("validate", "solve", "evaluate"):
        parser.error(
            "--selection, --without, --objective, --constraint and --param change a validate, solve or evaluate request"
        )
    if args.verify and args.operation != "solve":
        parser.error("--verify checks a solve result")
    if args.definition and not args.definition.partition("@")[0]:
        parser.error("--definition takes ID or ID@VERSION, such as routing.vehicles@0.2.0")

    from .client import Client, OcpFailure, ResponseMismatch, request_headers

    if args.header and args.mcp:
        parser.error("--header goes with --http or --mcp-url")
    headers: dict[str, str] = {}
    for given in args.header:
        name, colon, value = given.partition(":")
        if not colon:
            parser.error("--header takes 'NAME: VALUE'")
        headers[name.strip()] = value.strip()
    try:
        request_headers(headers)
    except ValueError as exc:
        parser.error(f"--header: {exc}")

    faults: tuple[type[BaseException], ...] = (ResponseMismatch, ValueError, OSError)
    if args.http:
        from .http_binding import HttpTransport

        transport: Any = HttpTransport(args.http, headers=headers)
        closing = None
    else:
        from .mcp_binding import MCP_FAULTS, McpTransport

        faults += MCP_FAULTS
        closing = (
            McpTransport(url=args.mcp_url, headers=headers) if args.mcp_url else McpTransport(_split_command(args.mcp))
        )
        try:
            transport = closing.__enter__()
        except faults as exc:
            print(f"✗ no MCP server at {args.mcp_url or args.mcp}: {_one_line(exc)}", file=sys.stderr)
            return 1
    where_to = args.http or f"the MCP server ({args.mcp_url or args.mcp})"
    try:
        client = Client(transport)
        capability = None
        if args.definition:
            # Checked before anything else is sent: a different server on the expected port answers too.
            capability = client.get_capability()
            wrong = _not_served(capability, args.definition)
            if wrong:
                print(f"✗ {where_to}: {wrong}. Is another server on that port? Nothing sent.", file=sys.stderr)
                return 1
            problem, _, version = args.definition.partition("@")
            served = next(
                v
                for v in _served(capability)
                if v["id"] == problem and (not version or _minor(v["version"]) == _minor(version))
            )
            if served is not _served(capability)[0]:
                capability = client.get_capability({"id": served["id"], "version": served["version"]})
        if args.operation == "capability":
            request = _read(args.request) if args.request else None
            named = request.get("problemDefinition") if request else None
            answer = capability if capability is not None and named is None else client.get_capability(named)
        else:
            operation, kind = OPERATIONS[args.operation]
            if args.input:
                capability = capability or client.get_capability()
                request = _built_request(capability, args, kind)
                if not args.definition:  # built for whatever the server serves: say what that is
                    print(f"→ {where_to}: {_served_name(capability)}; the request is for it", file=sys.stderr)
            else:
                request = _read(args.request)
            if any(getattr(args, f) for f in SELECTION_FLAGS):
                said = _edited(request, args)
                print(f"→ selection: {'; '.join(said)}", file=sys.stderr)
            package = None
            if args.verify:
                from .verification import DefinitionNotFound, definition_for

                capability = capability or client.get_capability(request["problemDefinition"])
                try:
                    package = definition_for(capability, *args.verify)
                except DefinitionNotFound as exc:
                    # Said before the solve, which is not sent: its result could not be verified.
                    print(
                        f"✗ {where_to}: {_served_name(capability)}, but --verify has no copy of it: {exc}. Is this "
                        "the server you meant? Not solved: point --verify at a copy of the served definition, or "
                        "leave it out.",
                        file=sys.stderr,
                    )
                    return 1
            answer = getattr(client, operation)(request)
        print(json.dumps(answer, indent=2, ensure_ascii=False))
        if args.verify and package is not None:
            verification = client.verify(answer, package, request)
            print(verification, file=sys.stderr)
            return 0 if verification.ok else 1
        return 0
    except OcpFailure as failure:
        if failure.message is None:  # refused before sending: over the server's request size limit
            print(f"✗ {failure}", file=sys.stderr)
        else:
            print(json.dumps(failure.message, indent=2, ensure_ascii=False))
        return 1
    except faults as exc:
        print(f"✗ {_one_line(exc)}", file=sys.stderr)
        return 1
    finally:
        if closing is not None:
            closing.__exit__(None, None, None)


def _one_line(exc: BaseException) -> str:
    """The error's name and message; for a group, as an async library raises, its first error's."""
    while isinstance(exc, BaseExceptionGroup):
        exc = exc.exceptions[0]
    return f"{type(exc).__name__}: {' '.join(str(exc).split())}"


def _definition() -> None:
    sys.exit(definition_main())


def _call() -> None:
    sys.exit(call_main())

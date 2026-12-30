"""Copy a Problem Definition package into a server or client, or check that a copy is current.

A server vendors the definition package it serves and never edits it by hand. The source is one of:

- **a specification checkout**: copies `problems/{id}/{version}/` to `{folder}/{version}/` and the Core schema the
  package's schemas reference by `$id` to `{folder}/core.schema.json`, and records the commit;
- **a folder** holding the package (its `definition.json` names `id@version`) or packages by ID
  (`<id>/<version>/`): copies the package to `{folder}/{version}/` and records the definition's digest (the
  RFC 8785 SHA-256 of its `lock.json` for a definition assembled from a lock, which must be the digest
  `definition.json` names; the SHA-256 of `definition.json` for one published without a lock);
- **a registry URL**: downloads the package with `ocp_sdk.registry.fetch_definition`, checking every file against
  its SHA-256 and `definition.json` against the record's digest, and records the registry and digest.

The record is `{folder}/SOURCE.json`. It holds no absolute local path: a source folder is recorded relative to
`{folder}`, and only when it is at most two levels up.

    python -m ocp_sdk.sync ../specification routing.vehicles@0.2.0 my_server/routing.vehicles
    python -m ocp_sdk.sync ../bin-packing com.example/bin-packing@0.1.0 my_server/bin-packing
    python -m ocp_sdk.sync https://registry.example.org com.example/bin-packing@0.1.0 my_server/bin-packing
    python -m ocp_sdk.sync <same arguments> --check

`--check` exits 1 when a copy differs from its source, so a test can keep the copy current.
"""

from __future__ import annotations

import argparse
import filecmp
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CORE_SCHEMA = "schema/draft/core.schema.json"


def copies(definition: str) -> list[tuple[str, str]]:
    """(path in the specification, path in the folder) for `id@version`; a folder is copied whole."""
    problem, sep, version = definition.partition("@")
    if not sep or not problem or not version:
        raise ValueError(f"name the definition as id@version, not {definition!r}")
    return [(f"problems/{problem}/{version}", version), (CORE_SCHEMA, "core.schema.json")]


def _files(path: Path) -> list[Path]:
    if path.is_file():
        return [Path()]
    if not path.exists():
        return []
    return sorted(p.relative_to(path) for p in path.rglob("*") if p.is_file() and "__pycache__" not in p.parts)


def compare(spec: str | Path, pairs: list[tuple[str, Path]]) -> list[str]:
    """Every difference between specification paths and their copies, as readable lines."""
    found = []
    for source, target in pairs:
        a = Path(spec) / source
        if not a.exists():
            found.append(f"{source}: not in the specification checkout")
            continue
        names = _files(a)
        if names != _files(target):
            found.append(f"{target}: the files differ from {source}")
            continue
        found += [
            f"{target / name}: differs from {source}/{name}".replace("/.", "")
            for name in names
            if not filecmp.cmp(a / name, target / name, shallow=False)
        ]
    return found


def copy(spec: str | Path, pairs: list[tuple[str, Path]], record: Path, base: Path | None = None) -> str:
    """Copy each specification path to its target, replacing what is there, and write `record` with the commit
    and each copy's path relative to `base` (the record's folder by default). Returns the commit."""
    base = (base or record.parent).resolve()
    spec = Path(spec)
    for source, target in pairs:
        a = spec / source
        if not a.exists():
            raise FileNotFoundError(f"{source}: not in the specification checkout {spec}")
        if target.is_dir():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        if a.is_dir():
            shutil.copytree(a, target, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copyfile(a, target)
    commit = subprocess.run(
        ["git", "-C", str(spec), "log", "-1", "--format=%H"], capture_output=True, text=True, check=True
    ).stdout.strip()
    record.parent.mkdir(parents=True, exist_ok=True)
    entries = [{"from": s, "to": t.resolve().relative_to(base).as_posix()} for s, t in pairs]
    text = json.dumps({"commit": commit, "copies": entries}, indent=2) + "\n"
    record.write_text(text, encoding="utf-8", newline="\n")
    return commit


def is_registry(source: str | Path) -> bool:
    return str(source).startswith(("http://", "https://"))


def is_spec_checkout(source: str | Path) -> bool:
    return (Path(source) / CORE_SCHEMA).is_file()


def _split(definition: str) -> tuple[str, str]:
    problem, sep, version = definition.partition("@")
    if not sep or not problem or not version:
        raise ValueError(f"name the definition as id@version, not {definition!r}")
    return problem, version


def package_in(source: str | Path, definition: str) -> Path:
    """The package folder for `id@version` in a local folder: the folder itself, or `<id>/<version>/` under it."""
    problem, version = _split(definition)
    for folder in (Path(source), Path(source) / problem / version):
        manifest = folder / "definition.json"
        if manifest.is_file():
            named = json.loads(manifest.read_text(encoding="utf-8"))
            if (named.get("id"), named.get("version")) == (problem, version):
                return folder
    raise FileNotFoundError(
        f"no package of {definition} in {source} (looked for definition.json there and in {problem}/{version}/)"
    )


def _digest(folder: Path) -> str:
    """The definition's digest (problem-definitions.mdx, "Digest"): the RFC 8785 SHA-256 of its lock, or, for a
    definition published without one, the SHA-256 of `definition.json`. A lock that is not the one named is refused."""
    from .canonical import sha256
    from .wire import loads

    raw = (folder / "definition.json").read_bytes()
    named = loads(raw).get("lock")
    if named is None:
        return hashlib.sha256(raw).hexdigest()
    found = sha256(loads((folder / named["path"]).read_bytes()))
    if found != named["digest"]["sha256"]:
        raise ValueError(f"{folder / named['path']}: its RFC 8785 SHA-256 is not the lock digest definition.json gives")
    return found


def _copy_package(package: Path, folder: Path, record: dict) -> None:
    target = folder / _split(f"{record['id']}@{record['version']}")[1]
    if target.is_dir():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(package, target, ignore=shutil.ignore_patterns("__pycache__"))
    (folder / "SOURCE.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")


def _fetched(registry: str, definition: str, into: Path) -> Path:
    from ocp_sdk.registry import fetch_definition

    problem, version = _split(definition)
    return fetch_definition(registry, problem, version, into).folder


def sync(source: str | Path, definition: str, folder: str | Path) -> str:
    """Copy `id@version` from a specification checkout, a folder or a registry into `folder`. Returns what was
    recorded: the specification commit, or the package digest."""
    folder = Path(folder)
    problem, version = _split(definition)
    if is_registry(source):
        with tempfile.TemporaryDirectory() as tmp:
            package = _fetched(str(source), definition, Path(tmp))
            digest = _digest(package)
            _copy_package(
                package,
                folder,
                {"registry": str(source), "id": problem, "version": version, "digest": {"sha256": digest}},
            )
        return digest
    if is_spec_checkout(source):
        pairs = [(s, folder / t) for s, t in copies(definition)]
        return copy(source, pairs, folder / "SOURCE.json")
    package = package_in(source, definition)
    digest = _digest(package)
    where = _near(package, folder)
    _copy_package(
        package,
        folder,
        ({"folder": where} if where else {}) | {"id": problem, "version": version, "digest": {"sha256": digest}},
    )
    return digest


def _near(source: Path, folder: Path) -> str | None:
    """`source` relative to `folder`, where `SOURCE.json` is written, when it is at most two levels up: an absolute
    local path would mean nothing on another machine and would publish the local folder names with the copy. A
    source further away is not recorded; the id, version and digest name the package."""
    try:
        relative = Path(os.path.relpath(source.resolve(), folder.resolve()))
    except ValueError:  # another drive
        return None
    return relative.as_posix() if relative.parts[:3] != ("..", "..", "..") else None


def _compare_package(package: Path, copy_: Path) -> list[str]:
    names = _files(package)
    if names != _files(copy_):
        return [f"{copy_}: the files differ from {package}"]
    return [
        f"{copy_ / name}: differs from the source"
        for name in names
        if not filecmp.cmp(package / name, copy_ / name, shallow=False)
    ]


def differences(source: str | Path, definition: str, folder: str | Path) -> list[str]:
    """Where the copy of `id@version` in `folder` differs from its source."""
    folder = Path(folder)
    problem, version = _split(definition)
    if is_registry(source):
        with tempfile.TemporaryDirectory() as tmp:
            return _compare_package(_fetched(str(source), definition, Path(tmp)), folder / version)
    if is_spec_checkout(source):
        return compare(source, [(s, folder / t) for s, t in copies(definition)])
    return _compare_package(package_in(source, definition), folder / version)


def main(argv: list[str] | None = None, prog: str = "python -m ocp_sdk.sync") -> int:
    """`ocp-definition sync`; `python -m ocp_sdk.sync` is the same command."""
    parser = argparse.ArgumentParser(prog=prog, description=__doc__.splitlines()[0])
    parser.add_argument(
        "source", help="a specification checkout, a folder holding the package, or a registry URL (https://...)"
    )
    parser.add_argument("definition", help="the Problem Definition as id@version, such as routing.vehicles@0.2.0")
    parser.add_argument("folder", type=Path, help="the folder to copy into")
    parser.add_argument("--check", action="store_true", help="exit 1 if a copy differs")
    args = parser.parse_args(argv)
    if args.check:
        found = differences(args.source, args.definition, args.folder)
        for line in found:
            print(f"stale: {line}", file=sys.stderr)
        if found:
            print(
                f"run: {prog} {args.source} {args.definition} {args.folder}",
                file=sys.stderr,
            )
        return 1 if found else 0
    recorded = sync(args.source, args.definition, args.folder)
    if is_spec_checkout(args.source) and not is_registry(args.source):
        print(f"copied {args.definition} from the specification at {recorded[:12]}")
    else:
        print(f"copied {args.definition} (digest sha256 {recorded[:12]}) from {args.source}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

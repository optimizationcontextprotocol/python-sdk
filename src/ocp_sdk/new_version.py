"""`ocp-definition new-version`: a new version of a base, a part or a lock, written beside the old one, then pinned,
sealed and assembled as `ocp-definition seal` and `assemble` do.

A published version is never changed: a change is a new version, in a folder of its own beside the old one
(problem-definitions.mdx, "Changing a definition"), laid out as the specification lays out `problems/`:

    {base id}/base/{version}/                      base.json, base.py, cases/
    {base id}/constraints/{part id}/{version}/     constraint.json, measure.py, cases/
    {base id}/objectives/{part id}/{version}/      objective.json, cases/
    {definition id}/{version}/                     lock.json, combinations/ (and the package assembled from them)

The new version starts as a copy of the old one with its version changed: the module as it was, every case carried
byte for byte, so the bump check sees every old case kept; a part's base range set when asked; a lock's combination
cases carried, and its package assembled again. The author then makes the change itself.

    write(plan(Path("com.acme/routes/base/0.1.1"), "minor", lock=Path("com.acme/routes/0.6.0"), parts=True))

Before 1.0, every minor version of a base moves out of its parts' caret ranges (`^0.1.0` takes 0.1.x only), so each
part pinned with it needs a new version whose range takes the new base. `parts=True` writes those versions too, each
a patch: a part whose only change is its base range, its module, declarations and case answers the same, is a patch
version (problem-definitions.mdx, "Changing a definition"). A part whose meaning then changes too needs more, which
`ocp-definition bump-check` says; its author writes that version instead, with the version given explicitly.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .assembly import (
    DOC_NAME,
    KIND_FOLDER,
    Layout,
    assemble,
    caret,
    document,
    read_json,
    seal_lock,
    seal_package,
    write_json,
)

BUMPS = ("patch", "minor", "major")
VERSION = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
ASSEMBLED = {"definition.json", "evaluator.py", "cases", "documents", "__pycache__"}
"""What a lock's folder holds besides the lock and its combination cases: the package assembled from them, and the
documents `ocp-definition fetch --documents` puts there. A new lock's are assembled again, never copied."""


class NewVersionError(ValueError):
    """A new version that cannot be written, with the reason and what to do instead."""


def _numbers(version: str) -> list[int]:
    return [int(x) for x in version.split("-")[0].split(".")]


def bumped(version: str, how: str) -> str:
    """The version after `version` that `how` names: `patch`, `minor`, `major`, or an exact version above it."""
    major, minor, patch = _numbers(version)
    if how == "major":
        return f"{major + 1}.0.0"
    if how == "minor":
        return f"{major}.{minor + 1}.0"
    if how == "patch":
        return f"{major}.{minor}.{patch + 1}"
    if not VERSION.match(how):
        raise NewVersionError(f"{how}: give patch, minor, major or a version such as 0.2.0")
    if _numbers(how) <= _numbers(version):
        raise NewVersionError(f"{how} is not above {version}")
    return how


def range_bump(version: str) -> str:
    """The bump a part needs whose only change is its base range, its module, declarations and every case's answer
    the same: a patch, before 1.0 and from 1.0 (problem-definitions.mdx, "Changing a definition"). `version` is the
    part's old version."""
    return "patch"


@dataclass
class Version:
    """A base, a part or a lock in its folder."""

    kind: str  # "base", "objective", "constraint" or "lock"
    folder: Path
    doc: dict[str, Any]

    @classmethod
    def at(cls, folder: Path) -> Version:
        folder = Path(folder)
        if (folder / "lock.json").is_file():
            version = cls("lock", folder, read_json(folder / "lock.json"))
        else:
            try:
                kind, doc = document(folder)
            except FileNotFoundError:
                raise NewVersionError(
                    f"{folder} holds no base.json, constraint.json, objective.json or lock.json"
                ) from None
            version = cls(kind, folder, doc)
        if version.folder.resolve().parts[-len(version.tail()) :] != version.tail():
            where = "/".join(version.tail())
            raise NewVersionError(f"{folder} holds {version.name}; its folder is laid out as .../{where}")
        return version

    @property
    def id(self) -> str:
        return self.doc["id"]

    @property
    def version(self) -> str:
        return self.doc["version"]

    @property
    def name(self) -> str:
        return f"{'definition' if self.kind == 'lock' else self.kind} {self.id} {self.version}"

    def tail(self, version: str | None = None) -> tuple[str, ...]:
        """The folders from the root to this version's folder."""
        version = version or self.version
        if self.kind == "lock":
            return (*self.id.split("/"), version)
        if self.kind == "base":
            return (*self.id.split("/"), "base", version)
        return (*self.doc["base"]["id"].split("/"), KIND_FOLDER[self.kind], *self.id.split("/"), version)

    def root(self) -> Path:
        return self.folder.resolve().parents[len(self.tail()) - 1]

    def sibling(self, version: str) -> Path:
        return self.folder.parent / version


@dataclass
class Made:
    """A new version written, and what changed besides its version."""

    old: Version
    new_version: str
    folder: Path
    base_range: str | None = None  # a part's new base range, when it changed
    notes: list[str] = field(default_factory=list)

    def line(self, relative: Any) -> str:
        cases = len(self.old.doc.get("cases") or [])
        said = [f"base range {self.base_range}"] if self.base_range else []
        said.append(f"{cases} {'combination ' if self.old.kind == 'lock' else ''}case{'s' * (cases != 1)} carried")
        return (
            f"made {self.old.kind} {self.old.id} {self.new_version} from {self.old.version} "
            f"({relative(self.folder)}): {', '.join(said + self.notes)}"
        )


def _copy(made: Made) -> None:
    """Write the new version's folder: the old one's files, its version and base range changed."""
    old = made.old
    if old.kind == "lock":
        made.folder.mkdir(parents=True)
        for item in old.folder.iterdir():
            if item.name in ASSEMBLED:
                continue
            if item.is_dir():
                shutil.copytree(item, made.folder / item.name, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy2(item, made.folder / item.name)
        name = "lock.json"
    else:
        shutil.copytree(old.folder, made.folder, ignore=shutil.ignore_patterns("__pycache__"))
        name = DOC_NAME[old.kind]
    doc = read_json(made.folder / name)
    doc["version"] = made.new_version
    if made.base_range:
        doc["base"]["version"] = made.base_range
    write_json(made.folder / name, doc)


@dataclass
class Plan:
    """What `new-version` writes: the new versions, and the lock whose pins it moves to them."""

    made: list[Made]
    lock: Version | None
    pins: list[tuple[str, str, str, str]] = field(default_factory=list)  # (kind, id, old version, new version)
    notes: list[str] = field(default_factory=list)


def _parts_of(layout: Layout, base_id: str) -> list[Version]:
    """The latest version of each part written for the base `base_id` under the layout's roots."""
    latest: dict[tuple[str, str], Version] = {}
    for folder in layout.all_packages():
        kind, doc = document(folder)
        if kind == "base" or doc["base"]["id"] != base_id:
            continue
        key = (kind, doc["id"])
        if key not in latest or _numbers(doc["version"]) > _numbers(latest[key].version):
            latest[key] = Version(kind, folder, doc)
    return [latest[k] for k in sorted(latest)]


def _lock_versions(lock: Version) -> list[str]:
    """The versions of the lock's definition in the folders beside its own."""
    found = []
    for folder in lock.folder.parent.iterdir():
        path = folder / "lock.json"
        if path.is_file():
            try:
                doc = read_json(path)
            except ValueError:
                continue
            if doc.get("id") == lock.id and VERSION.match(str(doc.get("version"))):
                found.append(doc["version"])
    return found


def _pinned_parts(lock: Version, layout: Layout) -> list[Version]:
    """Each part the lock pins, in its folder."""
    base_id = lock.doc["base"]["id"]
    found = []
    for kind, key in (("objective", "objectives"), ("constraint", "constraints")):
        for pin in lock.doc[key]:
            folder = layout.package_dir(kind, base_id, pin["id"], pin["version"])
            found.append(Version(kind, folder, read_json(folder / DOC_NAME[kind])))
    return found


def plan(folder: Path, how: str, lock: Path | None = None, parts: bool = False, base_range: str | None = None) -> Plan:
    """What making a new version of the base, part or lock in `folder` writes. Raises NewVersionError, before
    anything is written, when it cannot."""
    old = Version.at(folder)
    new_version = bumped(old.version, how)
    target = Version.at(lock) if lock is not None else None
    if target is not None and target.kind != "lock":
        raise NewVersionError(f"--lock {lock}: give a lock's folder, the one holding lock.json")
    if target is not None:
        # --lock changes the lock in place, so it is the definition's newest version, the one being written; an
        # older one has been published, and is changed only by a new version.
        newer = sorted((v for v in _lock_versions(target) if _numbers(v) > _numbers(target.version)), key=_numbers)
        if newer:
            raise NewVersionError(
                f"--lock {lock}: {target.name} is not the newest version of its definition ({newer[-1]} is), and "
                f"--lock changes the lock it names; make a new one with ocp-definition new-version {lock} minor"
            )
    if old.kind == "lock" and (target or parts or base_range):
        raise NewVersionError("a new version of a lock takes no --lock, --parts or --base-range")
    if parts and old.kind != "base":
        raise NewVersionError("--parts goes with a new version of a base: it moves the parts written for it")
    if base_range is not None and old.kind in ("base", "lock"):
        raise NewVersionError("--base-range goes with a new version of a part")
    if base_range is not None and not re.match(r"^\^?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$", base_range):
        raise NewVersionError(f"--base-range {base_range}: give a caret range such as ^0.2.0, or one exact version")
    result = Plan([Made(old, new_version, old.sibling(new_version))], target)

    if old.kind == "base":
        base_id = old.id
        if target is not None:
            if target.doc["base"]["id"] != base_id:
                raise NewVersionError(f"{target.name} pins the base {target.doc['base']['id']}, not {base_id}")
            layout = Layout.around(target.folder)
            candidates = _pinned_parts(target, layout)
            result.pins.append(("base", base_id, target.doc["base"]["version"], new_version))
        else:
            candidates = _parts_of(Layout.at(old.root()), base_id)
        behind = [p for p in candidates if not caret(p.doc["base"]["version"], new_version)]
        if behind and parts:
            for part in behind:
                version = bumped(part.version, range_bump(part.version))
                result.made.append(Made(part, version, part.sibling(version), base_range=f"^{new_version}"))
                if target is not None:
                    result.pins.append((part.kind, part.id, part.version, version))
        elif behind:
            listed = ", ".join(f"{p.kind} {p.id} {p.version} ({p.doc['base']['version']})" for p in behind)
            if target is not None:
                raise NewVersionError(
                    f"base {new_version} is outside the base range of {listed}, which {target.name} pins: add "
                    "--parts to write a new version of each with a range that takes it"
                )
            result.notes.append(
                f"base {new_version} is outside the base range of {listed}: add --parts to write a new version of "
                "each, or give each a new version with --base-range"
            )
    elif old.kind != "lock":
        made = result.made[0]
        made.base_range = base_range
        if target is not None:
            pins = {
                (k, p["id"]): p
                for k, key in (("objective", "objectives"), ("constraint", "constraints"))
                for p in target.doc[key]
            }
            pin = pins.get((old.kind, old.id))
            if pin is None:
                raise NewVersionError(
                    f"{target.name} does not pin {old.kind} {old.id}: add it to the lock's {KIND_FOLDER[old.kind]}"
                )
            if target.doc["base"]["id"] != old.doc["base"]["id"]:
                raise NewVersionError(
                    f"{target.name} pins the base {target.doc['base']['id']}, not {old.doc['base']['id']}"
                )
            base_version = target.doc["base"]["version"]
            wanted = base_range or old.doc["base"]["version"]
            if not caret(wanted, base_version):
                if base_range is not None:
                    raise NewVersionError(
                        f"--base-range {base_range} does not take base {base_version}, which {target.name} pins"
                    )
                made.base_range = f"^{base_version}"
            result.pins.append((old.kind, old.id, pin["version"], new_version))
        if made.base_range == old.doc["base"]["version"]:
            made.base_range = None

    taken = [m.folder for m in result.made if m.folder.exists()]
    if taken:
        raise NewVersionError(f"{', '.join(map(str, taken))} already exists; give another version, or remove it")
    return result


def write(result: Plan) -> list[str]:
    """Write the plan's new versions, move the lock's pins, seal what changed and assemble the lock. Returns the lines
    to print; the last is the assembly's verdict, with each case it fails."""
    for made in result.made:
        _copy(made)
    lock = result.lock
    if lock is None and result.made[0].old.kind == "lock":
        lock = Version("lock", result.made[0].folder, read_json(result.made[0].folder / "lock.json"))
    layout = Layout.around(lock.folder) if lock is not None else Layout.at(result.made[0].old.root())
    lines = [m.line(layout.relative) for m in result.made] + result.notes
    for made in result.made:
        if made.old.kind != "lock":
            seal_package(made.folder, layout, check=False)
    if lock is None:
        return lines
    if result.pins:
        doc = read_json(lock.folder / "lock.json")
        for kind, pid, before, after in result.pins:
            pin = doc["base"] if kind == "base" else next(p for p in doc[KIND_FOLDER[kind]] if p["id"] == pid)
            pin["version"] = after
            lines.append(f"{layout.relative(lock.folder / 'lock.json')} pins {kind} {pid} {after} (was {before})")
        write_json(lock.folder / "lock.json", doc)
    seal_lock(lock.folder, layout, check=False)
    problems = assemble(lock.folder, layout)
    name = layout.relative(lock.folder)
    if problems:
        lines.append(f"✗ {name}: sealed, but its assembly fails:")
        lines += [f"  - {p}" for p in problems]
    else:
        lines.append(f"✓ {name}: sealed and assembled")
    return lines


def add_parser(commands: Any) -> None:
    parser = commands.add_parser(
        "new-version",
        help="a new version of a base, part or lock, beside the old one",
        description="Copy a base, part or lock into a new version's folder beside it: the version changed, the module "
        "and every case carried byte for byte, a part's base range set; then seal it and, with a lock, pin it and "
        'assemble the lock (problem-definitions.mdx, "Changing a definition"). Make the change itself afterwards.',
        epilog="Examples: ocp-definition new-version com.acme/routes/0.5.0 minor (a new lock, 0.6.0, pinning what "
        "0.5.0 pins); ocp-definition new-version com.acme/routes/base/0.1.1 minor --lock com.acme/routes/0.6.0 "
        "--parts (base 0.2.0, and a new version of each part the lock pins whose range does not take it); "
        "ocp-definition new-version com.acme/routes/constraints/max_bins/0.1.0 minor --lock com.acme/routes/0.6.0",
    )
    parser.add_argument("folder", type=Path, help="the folder of the version to start from")
    parser.add_argument("version", help="patch, minor, major, or the new version itself, such as 0.2.0")
    parser.add_argument(
        "--lock",
        type=Path,
        metavar="DIR",
        help="a lock's folder: pin the new version (and the parts --parts writes) in it, seal it and assemble it",
    )
    parser.add_argument(
        "--parts",
        action="store_true",
        help="with a base: also write a new version of each part (those --lock pins, else the latest of each) whose "
        "base range does not take the new base, as a patch with the range ^NEW",
    )
    parser.add_argument(
        "--base-range",
        metavar="RANGE",
        help="with a part: its new base range, such as ^0.2.0 (default: the old one, or ^ the base --lock pins when "
        "the old one does not take it)",
    )
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    try:
        result = plan(args.folder, args.version, lock=args.lock, parts=args.parts, base_range=args.base_range)
    except (NewVersionError, FileNotFoundError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    try:
        lines = write(result)
    except Exception as exc:  # noqa: BLE001  one line per case that raises, instead of a traceback
        from .case_errors import explain

        lock = result.lock.folder if result.lock else result.made[0].folder
        for line in explain(exc, [lock] if (lock / "lock.json").is_file() else []):
            print(f"✗ {line}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    if any(line.startswith("✗") for line in lines):
        return 1
    print(
        "next: make the change in the new version, then ocp-definition seal, assemble and check; bump-check OLD NEW "
        "--lock DIR says whether its bump is enough"
    )
    return 0

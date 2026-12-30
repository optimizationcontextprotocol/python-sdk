"""`ocp-definition view`: one Problem Definition as a page a person can read, from the files on this machine.

The page is one HTML file that needs no server and no network: the specification's viewer (`viewer/` there, copied to
`spec/viewer/`), with the definition, its lock, its cases and the base and parts the lock pins inside it. It is the
viewer a registry's definition page uses, for a definition that is not published.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import tempfile
import webbrowser
from importlib import resources
from pathlib import Path
from typing import Any

from .assembly import DOC_NAME, Layout, pins, read_json
from .canonical import digest


def documents(folder: Path, lock: dict[str, Any], roots: list[Path]) -> tuple[dict[str, Any] | None, list, list[str]]:
    """The base and parts a lock pins, the published parts it does not take, and what a reader should know: a
    document that is not the one pinned. None when a document is not on this machine: a package copied without its
    pieces (`ocp-definition sync`) still shows whole."""
    try:
        layout = Layout.around(folder, *roots).for_lock(folder, lock)
    except IndexError:  # a copy that is not in its own <id>/<version>/ folder
        layout = Layout(folder, roots)
    base = lock["base"]
    found: dict[str, Any] = {"base": None, "constraints": [], "objectives": []}
    notes = []
    for kind, pin in pins(lock):
        try:
            doc = read_json(layout.package_dir(kind, base["id"], pin["id"], pin["version"]) / DOC_NAME[kind])
        except FileNotFoundError as exc:
            return None, [], [f"{exc}: only the whole definition and its lock are shown (--root names their folder)"]
        if digest(doc) != pin["digest"]:
            notes.append(f"{kind} {pin['id']} {pin['version']} is not the document the lock pins: seal and assemble")
        if kind == "base":
            found["base"] = doc
        else:
            found[f"{kind}s"].append(doc)
    if base["id"] == lock["id"]:
        return found, [], notes
    taken = {pin["id"] for _, pin in pins(lock)}
    published = next((p for r in layout.roots if (p := r / base["id"] / base["version"] / "lock.json").exists()), None)
    rest = [pin for kind, pin in pins(read_json(published)) if kind != "base"] if published else []
    return found, [pin for pin in rest if pin["id"] not in taken], notes


def package(folder: str | Path, labels: dict[str, Any] | None = None, roots: list[Path] | None = None) -> dict:
    """What the viewer reads (`viewer/README.md` in the specification), with `notes` for the person who ran it."""
    folder = Path(folder)
    if not (folder / "definition.json").exists():
        wrong = "its lock is not assembled yet: ocp-definition assemble" if (folder / "lock.json").exists() else ""
        raise FileNotFoundError(f"no definition.json in {folder}" + (f" ({wrong})" if wrong else ""))
    definition = read_json(folder / "definition.json")
    of = (labels or {}).get("for") or {}
    if of and (of.get("id"), of.get("version")) != (definition["id"], definition["version"]):
        raise ValueError(
            f"the labels are for {of.get('id')} {of.get('version')}, not {definition['id']} {definition['version']}"
        )
    lock = read_json(folder / "lock.json") if definition.get("lock") else None
    found, rest, notes = documents(folder, lock, roots or []) if lock else (None, [], [])
    cases = [read_json(folder / c["path"]) for c in definition["cases"]]
    return {
        "definition": definition,
        "lock": lock,
        "documents": found,
        "notTaken": rest,
        "cases": {c["name"]: c for c in cases},
        "labels": labels,
        "notes": notes,
    }


def page(shown: dict[str, Any]) -> str:
    """The HTML file. The definition is inside it as JSON with `<` escaped, so none of its text can end the script."""
    files = resources.files("ocp_sdk") / "spec" / "viewer"
    definition, labels = shown["definition"], shown["labels"] or {}
    problem = (labels.get("labels") or {}).get("problem") or {}
    data = json.dumps({k: v for k, v in shown.items() if k != "notes"}, ensure_ascii=False, separators=(",", ":"))
    values = {
        "language": html.escape(labels.get("language") or "en"),
        "title": html.escape(problem.get("title") or definition["title"]),
        "lead": html.escape(problem.get("summary") or ""),
        "id": html.escape(definition["id"]),
        "version": html.escape(definition["version"]),
        "css": (files / "definition-viewer.css").read_text(encoding="utf-8"),
        "js": (files / "definition-viewer.js").read_text(encoding="utf-8"),
        "package": data.replace("<", "\\u003c"),
    }
    template = (files / "page.html").read_text(encoding="utf-8")
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m[1]], template)


def _view(args: argparse.Namespace) -> int:
    try:
        labels = read_json(args.labels) if args.labels else None
        shown = package(args.folder, labels, args.root)
        made = page(shown)
    except (OSError, ValueError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    for note in shown["notes"]:
        print(f"note: {note}", file=sys.stderr)
    definition = shown["definition"]
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(made, encoding="utf-8")
        print(f"wrote {args.out}: {definition['id']} {definition['version']}")
        return 0
    name = f"{definition['id'].replace('/', '-')}-{definition['version']}.html"
    path = Path(tempfile.mkdtemp(prefix="ocp-definition-")) / name
    path.write_text(made, encoding="utf-8")
    opened = webbrowser.open(path.as_uri())
    print(f"{'opened' if opened else 'open this in a browser:'} {path}")
    return 0


def add_parser(commands: Any) -> None:
    parser = commands.add_parser(
        "view",
        help="read a Problem Definition in the browser",
        description="Show the Problem Definition in FOLDER as a page: its base, constraints, objectives and lock, each "
        "alone, and the whole, with its cases drawn. The page is one file and needs no network; it opens in the "
        "browser, or is written to --out.",
    )
    parser.add_argument("folder", nargs="?", type=Path, default=Path(), help="a package folder (default: this one)")
    parser.add_argument("--out", type=Path, help="write the page to this file and do not open it")
    parser.add_argument(
        "--labels", type=Path, help="names and descriptions in another language (JSON, viewer/README.md there)"
    )
    parser.add_argument("--root", type=Path, action="append", default=[], help="another folder of bases and parts")
    parser.set_defaults(run=_view)

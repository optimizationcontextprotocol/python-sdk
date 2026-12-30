"""Copy the files this repository vendors from a specification checkout, or check that they match.

Vendored files are never edited by hand:

- `src/ocp_sdk/spec/core.schema.json`: the Core JSON Schema (`schema/draft/core.schema.json`), and
  `src/ocp_sdk/spec/assembler.py`: the assembler `io.optimizationcontextprotocol/assembler` (`scripts/assembler.py`),
  which locks pin by the SHA-256 of its bytes and every assembled Evaluator runs, so `ocp_sdk.assembly` builds
  packages with it unchanged; and `src/ocp_sdk/spec/published-whole.json`, the versions published whole before the
  first release (`problems/published-whole.json`), the only definitions without a lock the definition check accepts; and
  `src/ocp_sdk/spec/viewer/`, the definition viewer (`viewer/`), which `ocp-definition view` puts in its page; with
  the commit in `src/ocp_sdk/spec/SOURCE.json`;
- `examples/routing_vehicles/routing.vehicles/`: the problem definition package the example serves
  (`problems/routing.vehicles/0.3.0`, assembled from its lock) and the Core schema, copied by
  `python -m ocp_sdk.sync` as any server copies its own;
- `tests/data/routing.vehicles/`: `problems/routing.vehicles/0.2.0`, a version published whole, with vendor data
  slots, for the tests;
- `tests/data/spec/`: the bases, parts and locks of `routing.vehicles` and `scheduling.shifts` 0.3.0, with the locks'
  combination cases, the example vendor part `com.example/max_hours_per_week` and the example lock
  `com.example/shifts-with-hours`, laid out as in the specification (`problems/`, `examples/definitions/`), for the
  assembly, the parts check and the ranked objectives;
- `src/ocp_sdk/starter/bin-packing/`: the example vendor definition `examples/definitions/bin-packing/` (its base,
  parts and lock with the package assembled from them, the scripts that write them, a server and a client), which
  `ocp-definition init` copies; its commit in `src/ocp_sdk/starter/SOURCE.json`;
- `tests/data/definition_check_expected.json`: what the specification's `scripts/check-definitions.mjs` (the
  reference definition check) says of each package above: verdict, case counts and coverage. The Python port
  (`ocp_sdk.definition_check`) must say the same (`tests/test_definition_check_parity.py`), so a rule changed on
  one side fails this repository's tests until the other follows. Needs Node and the checkout's `npm install`.
  Beside them, what the specification's `scripts/packages.py check` says of `tests/data/spec/` as published and
  after each change in `tests/part_mutations.py`, sealed and assembled by the specification's `packages.py`;
  `ocp_sdk.assembly_check` must print the same lines (`tests/test_assembly.py`).

    uv run python scripts/sync_spec.py ../specification          # copy, record the commit
    uv run python scripts/sync_spec.py ../specification --check  # exit 1 if a copy differs

`tests/test_vendored.py` runs the check when the specification checkout sits next to this repository.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from part_mutations import MUTATIONS  # noqa: E402

from ocp_sdk import sync  # noqa: E402
from ocp_sdk.definition_check import find_packages  # noqa: E402

VIEWER = ("definition-viewer.js", "definition-viewer.css", "page.html")
CORE = [
    (sync.CORE_SCHEMA, ROOT / "src/ocp_sdk/spec/core.schema.json"),
    ("scripts/assembler.py", ROOT / "src/ocp_sdk/spec/assembler.py"),
    ("problems/published-whole.json", ROOT / "src/ocp_sdk/spec/published-whole.json"),
    *((f"viewer/{name}", ROOT / "src/ocp_sdk/spec/viewer" / name) for name in VIEWER),
]
EXAMPLE = ("routing.vehicles@0.3.0", ROOT / "examples/routing_vehicles/routing.vehicles")
SLOTTED = ("routing.vehicles@0.2.0", ROOT / "tests/data/routing.vehicles")
"""A version published whole, with vendor data slots, for the tests of serving several versions
(tests/test_versions.py)."""
PARTS_HOME = ROOT / "tests/data/spec"
PARTS = [
    (f"problems/{problem}/{folder}", PARTS_HOME / "problems" / problem / folder)
    for problem in ("routing.vehicles", "scheduling.shifts")
    for folder in ("base", "constraints", "objectives", "0.3.0")
] + [
    (f"examples/definitions/{path}", PARTS_HOME / "examples/definitions" / path)
    for path in ("scheduling.shifts", "com.example/shifts-with-hours")
]
"""Bases, parts and locks with their combination cases, laid out as in the specification."""
REFERENCE_SCRIPTS = ("packages.py", "bump_check.py", "canonical.py", "assembler.py")
STARTER = [("examples/definitions/bin-packing", ROOT / "src/ocp_sdk/starter/bin-packing")]
VERDICTS = ROOT / "tests/data/definition_check_expected.json"
CHECKED_ROOTS = [ROOT / "examples", ROOT / "tests/data", ROOT / "src/ocp_sdk/starter"]
STATS = re.compile(r"^  (\d+) cases \((.*)\); (\d+) run through the Evaluator, (\d+) confirmed by the schemas alone$")


def checked_packages() -> list[Path]:
    """Every definition package this repository vendors, the starter included."""
    return [p for r in CHECKED_ROOTS for p in find_packages(r)]


def node_verdict(spec_dir: Path, folder: Path) -> dict:
    """The reference check's verdict on one package: `node scripts/check-definitions.mjs <folder>`, parsed."""
    run = subprocess.run(
        ["node", str(spec_dir / "scripts/check-definitions.mjs"), str(folder)], capture_output=True, text=True
    )
    lines = run.stdout.splitlines()
    if not lines or lines[0][:1] not in "✓✗" or run.returncode not in (0, 1):
        raise RuntimeError(f"check-definitions.mjs on {folder} failed: {run.stderr or run.stdout}")
    verdict: dict = {"ok": lines[0].startswith("✓"), "name": lines[0][2:].split(" (")[0]}
    for line in lines[1:]:
        if m := STATS.match(line):
            layers = [part.split(" ", 1) for part in m[2].split(", ")] if m[2] else []
            verdict |= {
                "cases": int(m[1]),
                "layers": {layer: int(n) for n, layer in layers},
                "evaluatorRuns": int(m[3]),
                "schemaOnly": int(m[4]),
            }
        elif line.startswith("  coverage: "):
            verdict["coverage"] = line.removeprefix("  coverage: ").split("; ")
    return verdict


def node_verdicts(spec_dir: Path) -> dict[str, dict]:
    return {p.relative_to(ROOT).as_posix(): node_verdict(spec_dir, p) for p in checked_packages()}


class ReferenceTools:
    """Sealing and assembling with the specification's own `scripts/packages.py`, copied beside the tree."""

    def seal(self, root: Path) -> None:
        _packages(root, "seal")

    def assemble(self, root: Path) -> None:
        _packages(root, "assemble")


def _packages(root: Path, command: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(root / "scripts" / "packages.py"), command], capture_output=True, text=True, cwd=root
    )


def parts_verdicts(spec_dir: Path) -> dict[str, dict]:
    """What `scripts/packages.py check` says of `tests/data/spec/` as published and after each change in
    `tests/part_mutations.py`: whether it passes, and the lines it prints."""
    found = {}
    for name, mutate in MUTATIONS.items():
        with tempfile.TemporaryDirectory(prefix="ocp-parts-") as tmp:
            root = Path(tmp)
            shutil.copytree(PARTS_HOME / "problems", root / "problems")
            shutil.copytree(PARTS_HOME / "examples", root / "examples")
            (root / "scripts").mkdir()
            for script in REFERENCE_SCRIPTS:
                shutil.copyfile(spec_dir / "scripts" / script, root / "scripts" / script)
            mutate(root, ReferenceTools())
            run = _packages(root, "check")
            if run.returncode not in (0, 1):
                raise RuntimeError(f"packages.py check after {name} failed: {run.stderr or run.stdout}")
            found[name] = {"ok": run.returncode == 0, "lines": run.stdout.splitlines()}
    return found


def verdict_differences(spec_dir: Path) -> list[str]:
    """Where the recorded verdicts differ from what the reference check says now."""
    if shutil.which("node") is None:
        print("note: no node; the recorded definition check verdicts were not compared", file=sys.stderr)
        return []
    recorded = json.loads(VERDICTS.read_text(encoding="utf-8")) if VERDICTS.exists() else {}
    now = node_verdicts(spec_dir)
    found = [
        f"{VERDICTS.relative_to(ROOT)}: {path}: recorded {recorded.get('packages', {}).get(path)}, "
        f"check-definitions.mjs says {now.get(path)}"
        for path in sorted(set(recorded.get("packages", {})) | set(now))
        if recorded.get("packages", {}).get(path) != now.get(path)
    ]
    parts = parts_verdicts(spec_dir)
    found += [
        f"{VERDICTS.relative_to(ROOT)}: parts after {name}: recorded {recorded.get('parts', {}).get(name)}, "
        f"packages.py check says {parts.get(name)}"
        for name in sorted(set(recorded.get("parts", {})) | set(parts))
        if recorded.get("parts", {}).get(name) != parts.get(name)
    ]
    return found


def record_verdicts(spec_dir: Path, commit: str) -> None:
    VERDICTS.write_text(
        json.dumps(
            {
                "generatedBy": "scripts/sync_spec.py: node scripts/check-definitions.mjs <package>, per package; "
                "python3 scripts/packages.py check on tests/data/spec, as published and after each change in "
                "tests/part_mutations.py",
                "commit": commit,
                "packages": node_verdicts(spec_dir),
                "parts": parts_verdicts(spec_dir),
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("spec_dir", type=Path, help="a checkout of the specification repository")
    parser.add_argument("--check", action="store_true", help="exit 1 if a vendored copy differs")
    args = parser.parse_args()
    if args.check:
        found = (
            sync.compare(args.spec_dir, CORE)
            + sync.compare(args.spec_dir, STARTER)
            + sync.compare(args.spec_dir, PARTS)
            + sync.differences(args.spec_dir, *EXAMPLE)
            + sync.differences(args.spec_dir, *SLOTTED)
        )
        found += verdict_differences(args.spec_dir)
        for line in found:
            print(f"stale: {line}", file=sys.stderr)
        if found:
            print(f"run: uv run python scripts/sync_spec.py {args.spec_dir}", file=sys.stderr)
        return 1 if found else 0
    commit = sync.copy(args.spec_dir, CORE, ROOT / "src/ocp_sdk/spec/SOURCE.json", base=ROOT)
    sync.copy(args.spec_dir, STARTER, ROOT / "src/ocp_sdk/starter/SOURCE.json", base=ROOT)
    sync.copy(args.spec_dir, PARTS, PARTS_HOME / "SOURCE.json", base=ROOT)
    sync.sync(args.spec_dir, *EXAMPLE)
    sync.sync(args.spec_dir, *SLOTTED)
    record_verdicts(args.spec_dir, commit)
    print(f"copied from the specification at {commit[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

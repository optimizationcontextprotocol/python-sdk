"""Copying a definition package from a folder or a registry, and fetching one with its digests checked."""

from __future__ import annotations

import hashlib
import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from ocp_sdk import sync
from ocp_sdk.canonical import sha256 as canonical_sha256
from ocp_sdk.registry import RegistryError, fetch_definition

PACKAGE = Path(__file__).parent / "data" / "routing.vehicles" / "0.2.0"
LOCKED = Path(__file__).parents[1] / "examples" / "routing_vehicles" / "routing.vehicles" / "0.3.0"
"""A definition assembled from a lock: its digest is the lock's RFC 8785 SHA-256."""


def _registry_files(package: Path) -> dict[str, bytes]:
    definition = json.loads((package / "definition.json").read_text())
    paths = ["definition.json", definition["evaluator"]["path"], *(c["path"] for c in definition["cases"])]
    paths += [definition["lock"]["path"]] if definition.get("lock") else []
    return {p: (package / p).read_bytes() for p in paths}


class FakeRegistry:
    """The three GET routes a registry serves for one definition version."""

    def __init__(self, package: Path) -> None:
        definition = json.loads((package / "definition.json").read_text())
        self.id, self.version = definition["id"], definition["version"]
        self.files = _registry_files(package)
        if definition.get("lock"):
            self.digest = canonical_sha256(json.loads(self.files[definition["lock"]["path"]]))
        else:
            self.digest = hashlib.sha256(self.files["definition.json"]).hexdigest()
        self.base = f"https://registry.test/v0/definitions/{self.id}/versions/{self.version}"

    def __call__(self, url: str) -> bytes:
        if url == self.base:
            return json.dumps(
                {"definition": {"id": self.id, "version": self.version, "digest": {"sha256": self.digest}}}
            ).encode()
        if url == f"{self.base}/files/":
            return json.dumps(
                {"files": [{"path": p, "sha256": hashlib.sha256(b).hexdigest()} for p, b in self.files.items()]}
            ).encode()
        prefix = f"{self.base}/files/"
        if url.startswith(prefix) and url[len(prefix) :] in self.files:
            return self.files[url[len(prefix) :]]
        raise RegistryError(f"404 {url}")


def test_fetch_definition_writes_the_package_where_definition_for_looks(tmp_path: Path) -> None:
    fake = FakeRegistry(PACKAGE)
    package = fetch_definition("https://registry.test", fake.id, fake.version, tmp_path, opener=fake)
    assert package.folder == tmp_path / fake.id / fake.version
    assert package.digest == fake.digest


def test_fetch_definition_takes_a_locked_definition_by_its_lock_digest(tmp_path: Path) -> None:
    fake = FakeRegistry(LOCKED)
    package = fetch_definition("https://registry.test", fake.id, fake.version, tmp_path, opener=fake)
    assert package.digest == fake.digest == json.loads(fake.files["definition.json"])["lock"]["digest"]["sha256"]
    assert package.lock == json.loads(fake.files["lock.json"])
    # The record's digest is the lock's, not definition.json's bytes.
    fake.digest = hashlib.sha256(fake.files["definition.json"]).hexdigest()
    with pytest.raises(RegistryError, match="lock digest"):
        fetch_definition("https://registry.test", fake.id, fake.version, tmp_path / "again", opener=fake)


SPEC_PARTS = Path(__file__).parent / "data" / "spec" / "problems" / "routing.vehicles"


def _documents() -> dict[str, bytes]:
    """What a registry serves at `documents/{digest}` for routing.vehicles 0.3.0: the assembler, the base and parts
    (by their RFC 8785 digest), their modules and cases, and the lock's combination cases (by their bytes)."""
    from ocp_sdk.assembly import assembler_source

    found = {hashlib.sha256(assembler_source().encode()).hexdigest(): assembler_source().encode()}
    for path in SPEC_PARTS.rglob("*"):
        lock_folder = path.relative_to(SPEC_PARTS).parts[0] == "0.3.0"
        if not path.is_file() or lock_folder and "combinations" not in path.parts:
            continue
        data = path.read_bytes()
        if path.name in ("base.json", "constraint.json", "objective.json"):
            found[canonical_sha256(json.loads(data))] = data
        found[hashlib.sha256(data).hexdigest()] = data
    return found


def test_fetch_definition_with_documents_lays_out_what_the_lock_pins_for_the_whole_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # problem-definitions.mdx, "Where the documents come from": beside lock.json, each at documents/{digest}.
    from ocp_sdk.commands import definition_main

    fake, served = FakeRegistry(LOCKED), _documents()
    asked: list[str] = []

    def opener(url: str) -> bytes:
        prefix = f"{fake.base}/files/documents/"
        if url.startswith(prefix):
            asked.append(url)
            return served[url[len(prefix) :]]
        return fake(url)

    package = fetch_definition("https://registry.test", fake.id, fake.version, tmp_path, opener=opener, documents=True)
    lock = package.lock
    assert len(asked) == 1 + len(lock["cases"]) + 1 + len(lock["objectives"]) + len(lock["constraints"]) + sum(
        len(json.loads(served[p["digest"]["sha256"]]).get("cases", []))
        + bool(json.loads(served[p["digest"]["sha256"]]).get("module"))
        for p in [lock["base"], *lock["objectives"], *lock["constraints"]]
    )
    assert (tmp_path / "routing.vehicles" / "base" / "0.3.0" / "base.json").is_file()
    assert (package.folder / "combinations").is_dir()
    assert definition_main(["check", str(package.folder)]) == 0  # the whole check: the lock assembled again
    assert "lock.json: digests, assembly, cases and input rules hold" in capsys.readouterr().out

    # A document whose bytes are not the ones its digest names is refused, and nothing is written.
    digest = lock["constraints"][0]["digest"]["sha256"]
    served[digest] = json.dumps({**json.loads(served[digest]), "description": "changed"}).encode()
    with pytest.raises(RegistryError, match="do not match the digest"):
        fetch_definition("https://registry.test", fake.id, fake.version, tmp_path / "x", opener=opener, documents=True)
    assert not (tmp_path / "x").exists()


def test_fetch_definition_refuses_a_lock_that_is_not_the_one_named(tmp_path: Path) -> None:
    fake = FakeRegistry(LOCKED)
    lock = json.loads(fake.files["lock.json"])
    lock["title"] += " (changed)"
    fake.files["lock.json"] = json.dumps(lock).encode()
    with pytest.raises(RegistryError, match="RFC 8785"):
        fetch_definition("https://registry.test", fake.id, fake.version, tmp_path, opener=fake)


def test_sync_records_the_lock_digest_of_a_locked_definition(tmp_path: Path) -> None:
    digest = sync.sync(LOCKED, "routing.vehicles@0.3.0", tmp_path / "copy")
    assert digest == json.loads((LOCKED / "definition.json").read_text())["lock"]["digest"]["sha256"]
    recorded = json.loads((tmp_path / "copy" / "SOURCE.json").read_text())
    assert recorded["digest"] == {"sha256": digest}
    assert (tmp_path / "copy" / "0.3.0" / "lock.json").is_file()


def test_fetch_definition_refuses_bytes_that_differ_from_the_listed_digest(tmp_path: Path) -> None:
    fake = FakeRegistry(PACKAGE)
    case = next(p for p in fake.files if p.startswith("cases/"))
    listing = json.loads(fake(f"{fake.base}/files/"))
    fake.files[case] = fake.files[case] + b" "

    def opener(url: str) -> bytes:
        return json.dumps(listing).encode() if url.endswith("/files/") else fake(url)

    with pytest.raises(RegistryError, match="do not match"):
        fetch_definition("https://registry.test", fake.id, fake.version, tmp_path, opener=opener)
    assert not (tmp_path / fake.id).exists()


def test_fetch_definition_refuses_a_definition_that_differs_from_the_record(tmp_path: Path) -> None:
    fake = FakeRegistry(PACKAGE)
    fake.digest = "0" * 64
    with pytest.raises(RegistryError, match="record's digest"):
        fetch_definition("https://registry.test", fake.id, fake.version, tmp_path, opener=fake)


def test_fetch_definition_refuses_files_definition_json_does_not_list(tmp_path: Path) -> None:
    fake = FakeRegistry(PACKAGE)
    fake.files["extra.py"] = b"print('hi')\n"
    with pytest.raises(RegistryError, match="extra"):
        fetch_definition("https://registry.test", fake.id, fake.version, tmp_path, opener=fake)


def test_sync_copies_from_a_package_folder_and_check_finds_a_stale_copy(tmp_path: Path) -> None:
    source = tmp_path / "src"
    shutil.copytree(PACKAGE, source)
    target = tmp_path / "server" / "routing.vehicles"
    assert sync.main([str(source), "routing.vehicles@0.2.0", str(target)]) == 0
    record = json.loads((target / "SOURCE.json").read_text())
    assert record["digest"]["sha256"] == hashlib.sha256((PACKAGE / "definition.json").read_bytes()).hexdigest()
    assert record["folder"] == "../../src"  # relative to the copy: no absolute local path is recorded
    assert sync.main([str(source), "routing.vehicles@0.2.0", str(target), "--check"]) == 0
    (target / "0.2.0" / "definition.json").write_text("{}")
    assert sync.main([str(source), "routing.vehicles@0.2.0", str(target), "--check"]) == 1


def test_sync_finds_a_package_by_id_and_version_under_a_folder(tmp_path: Path) -> None:
    shutil.copytree(PACKAGE, tmp_path / "defs" / "routing.vehicles" / "0.2.0")
    assert (
        sync.package_in(tmp_path / "defs", "routing.vehicles@0.2.0") == tmp_path / "defs" / "routing.vehicles" / "0.2.0"
    )
    with pytest.raises(FileNotFoundError):
        sync.package_in(tmp_path / "defs", "routing.vehicles@9.9.9")


def test_sync_from_a_registry_over_http(tmp_path: Path) -> None:
    fake = FakeRegistry(PACKAGE)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            try:
                body = fake("https://registry.test" + self.path)
            except RegistryError:
                self.send_error(404)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{httpd.server_address[1]}"
        target = tmp_path / "routing.vehicles"
        assert sync.main([url, "routing.vehicles@0.2.0", str(target)]) == 0
        assert json.loads((target / "SOURCE.json").read_text())["registry"] == url
        assert sync.main([url, "routing.vehicles@0.2.0", str(target), "--check"]) == 0
        (target / "0.2.0" / "evaluator.py").write_text("# edited\n")
        assert sync.main([url, "routing.vehicles@0.2.0", str(target), "--check"]) == 1
    finally:
        httpd.shutdown()


def test_sync_records_no_folder_for_a_source_far_away(tmp_path: Path) -> None:
    source = tmp_path / "src"
    shutil.copytree(PACKAGE, source)
    target = tmp_path / "a" / "b" / "server" / "routing.vehicles"  # the source is four levels up
    assert sync.main([str(source), "routing.vehicles@0.2.0", str(target)]) == 0
    record = json.loads((target / "SOURCE.json").read_text())
    assert "folder" not in record and str(tmp_path) not in (target / "SOURCE.json").read_text()
    assert set(record) == {"id", "version", "digest"}

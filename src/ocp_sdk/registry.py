"""Fetch a Problem Definition package from an OCP Registry, checking every byte against its digest.

A registry serves each published definition version's package files as published:

- `GET {registry}/v0/definitions/{id}/versions/{version}` gives the record, whose `digest` is the definition's
  digest (problem-definitions.mdx, "Digest"): the RFC 8785 SHA-256 of its `lock.json` for a definition assembled
  from a lock, else the SHA-256 of `definition.json`;
- `GET .../files/` lists every file with its SHA-256;
- `GET .../files/{path}` serves one file.

`fetch_definition` downloads them into a folder and returns the loaded `DefinitionPackage`. It refuses the package
when any file's bytes differ from the SHA-256 the list gives, when the definition's digest differs from the record's,
or when the files are not exactly the ones `definition.json` lists (with its lock). The registry is trusted only to
serve bytes; the digest decides what they are.

With `documents=True`, for a definition built from a lock, it also fetches every document the lock pins, which are
published beside `lock.json` at `documents/{digest}` (problem-definitions.mdx, "Where the documents come from"): the
assembler, the base and each part (by the SHA-256 of the document's RFC 8785 form), each base's and part's module and
cases, and the lock's combination cases (by the SHA-256 of their bytes), each checked against its digest. The base
and the parts are laid out as the specification lays out `problems/`, under `into/{base id}/`, and the combination
cases beside the lock, so `ocp-definition check into/{id}/{version}` runs the whole definition check, assembly
included.

    from ocp_sdk.registry import fetch_definition
    package = fetch_definition("http://127.0.0.1:8080", "com.example/bin-packing", "0.1.0", "definitions")
    package = fetch_definition(registry, "com.example/bin-packing", "0.1.0", "definitions", documents=True)
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import shutil
import tempfile
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ocp_sdk.canonical import sha256 as canonical_sha256
from ocp_sdk.client import USER_AGENT
from ocp_sdk.definition import DefinitionPackage

Opener = Callable[[str], bytes]


class RegistryError(RuntimeError):
    """The registry did not serve the package, or served bytes that do not match their digests."""


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"Accept": "application/json, */*", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - http(s) URLs only, below
            return response.read()
    except OSError as e:
        raise RegistryError(f"GET {url}: {e}") from None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def version_url(registry: str, definition_id: str, version: str) -> str:
    """The registry's URL for one definition version. An ID with a namespace keeps its slash in the path."""
    if not registry.startswith(("http://", "https://")):
        raise ValueError(f"a registry URL starts with http:// or https://, not {registry!r}")
    quoted = urllib.parse.quote(definition_id, safe="/")
    return f"{registry.rstrip('/')}/v0/definitions/{quoted}/versions/{urllib.parse.quote(version, safe='')}"


def record(registry: str, definition_id: str, version: str, opener: Opener = _get) -> dict[str, Any]:
    """The published definition record of one version (`{id, version, title, digest, ...}`)."""
    body = json.loads(opener(version_url(registry, definition_id, version)))
    found = body.get("definition", body)
    if found.get("id") != definition_id or found.get("version") != version:
        raise RegistryError(
            f"the registry answered {found.get('id')}@{found.get('version')}, not {definition_id}@{version}"
        )
    return found


def _safe(path: str) -> str:
    if not path or path.startswith("/") or ".." in Path(path).parts:
        raise RegistryError(f"an unsafe path {path!r}")
    return path


def _document(url: str, digest: str, opener: Opener, canonical: bool) -> bytes:
    """One document at `documents/{digest}`, its bytes checked against the digest that names it: of its RFC 8785
    form for a base or a part, of its bytes otherwise."""
    data = opener(f"{url}/{digest}")
    if canonical:
        try:
            found = canonical_sha256(json.loads(data))
        except ValueError:
            raise RegistryError(f"documents/{digest}: not JSON") from None
    else:
        found = _sha256(data)
    if found != digest:
        raise RegistryError(f"documents/{digest}: the bytes served do not match the digest that names them")
    return data


def fetch_documents(
    files_url: str, lock_path: str, lock: dict[str, Any], package: Path, root: Path, opener: Opener = _get
) -> dict[Path, bytes]:
    """Every document `lock` pins, fetched from `documents/{digest}` beside `lock.json` (served at `files_url` +
    `lock_path`), each checked: `{where it goes: bytes}`, the base and the parts under `root` laid out as the
    specification lays out `problems/`, the combination cases beside the lock in `package`. The assembler is checked
    and not written: the SDK builds with its own copy, and the check refuses a lock that pins another."""
    from ocp_sdk.assembly import DOC_NAME, KIND_FOLDER, pins

    url = posixpath.join(files_url.rstrip("/"), posixpath.dirname(lock_path), "documents")
    if lock.get("parts"):
        raise RegistryError("the lock pins a part of a kind this SDK does not know")
    _document(url, lock["assembler"]["digest"]["sha256"], opener, canonical=False)
    found: dict[Path, bytes] = {}
    for case in lock.get("cases", []):
        found[package / _safe(case["path"])] = _document(url, case["digest"]["sha256"], opener, canonical=False)
    base_id = _safe(lock["base"]["id"])
    for kind, pin in pins(lock):
        folder = root / base_id / "base" if kind == "base" else root / base_id / KIND_FOLDER[kind] / _safe(pin["id"])
        folder = folder / _safe(pin["version"])
        data = _document(url, pin["digest"]["sha256"], opener, canonical=True)
        doc = json.loads(data)
        if (doc.get("id"), doc.get("version")) != (pin["id"], pin["version"]):
            raise RegistryError(f"documents/{pin['digest']['sha256']}: names {doc.get('id')} {doc.get('version')}")
        found[folder / DOC_NAME[kind]] = data
        for named in [doc.get("module"), *doc.get("cases", [])]:
            if named:
                found[folder / _safe(named["path"])] = _document(
                    url, named["digest"]["sha256"], opener, canonical=False
                )
    return found


def fetch_definition(
    registry: str,
    definition_id: str,
    version: str,
    into: str | Path,
    opener: Opener = _get,
    documents: bool = False,
) -> DefinitionPackage:
    """Download `definition_id@version` into `into/<id>/<version>/` (the layout `definition_for` searches) and
    return it loaded. Replaces an earlier copy only once every file has been checked. With `documents`, also the
    documents its lock pins (`fetch_documents`), for the whole definition check."""
    base = version_url(registry, definition_id, version)
    digest = record(registry, definition_id, version, opener)["digest"]["sha256"]
    listing = json.loads(opener(f"{base}/files/"))["files"]
    target = Path(into) / definition_id / version
    with tempfile.TemporaryDirectory(prefix="ocp-definition-") as tmp:
        staged = Path(tmp) / "package"
        for entry in listing:
            path = entry["path"]
            if path.startswith("/") or ".." in Path(path).parts:
                raise RegistryError(f"the registry listed an unsafe path {path!r}")
            data = opener(f"{base}/files/{urllib.parse.quote(path)}")
            if _sha256(data) != entry["sha256"]:
                raise RegistryError(f"{path}: the bytes served do not match the SHA-256 the registry lists")
            (staged / path).parent.mkdir(parents=True, exist_ok=True)
            (staged / path).write_bytes(data)
        definition_bytes = (staged / "definition.json").read_bytes() if (staged / "definition.json").is_file() else b""
        try:
            definition = json.loads(definition_bytes)
        except ValueError:
            raise RegistryError("definition.json is not JSON") from None
        named = definition.get("lock") if isinstance(definition, dict) else None
        if named is None and _sha256(definition_bytes) != digest:
            raise RegistryError(f"definition.json does not match the record's digest {digest}")
        if named is not None and digest != named["digest"]["sha256"]:
            raise RegistryError(f"the definition's lock digest is not the record's digest {digest}")
        listed = {"definition.json", definition["evaluator"]["path"], *(c["path"] for c in definition["cases"])}
        listed |= {named["path"]} if named is not None else set()
        served = {entry["path"] for entry in listing}
        if served != listed:
            extra, missing = sorted(served - listed), sorted(listed - served)
            raise RegistryError(
                f"the package files differ from definition.json's list: extra {extra}, missing {missing}"
            )
        try:  # checks the Evaluator's and each case's digest, and that the lock is the one named
            package = DefinitionPackage(staged)
        except ValueError as e:
            raise RegistryError(str(e)) from None
        if (package.id, package.version) != (definition_id, version):
            raise RegistryError(f"definition.json names {package.id}@{package.version}")
        fetched: dict[Path, bytes] = {}
        if documents and named is not None:
            fetched = fetch_documents(f"{base}/files/", named["path"], package.lock, target, Path(into), opener)
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(staged, target)
        for path, data in fetched.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    return DefinitionPackage(target)

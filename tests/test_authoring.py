"""The build-script helpers write a package the definition loader accepts."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from ocp_sdk.authoring import VENDOR_DATA, input_field, with_vendor_data, write_package
from ocp_sdk.definition import DefinitionPackage

PACKAGE = Path(__file__).parent / "data" / "routing.vehicles" / "0.2.0"


def test_with_vendor_data_gives_every_object_its_slot_and_leaves_the_original() -> None:
    schema = {
        "type": "object",
        "properties": {
            "items": {"type": "array", "items": {"type": "object", "properties": {"id": {"type": "string"}}}}
        },
    }
    slotted = with_vendor_data(schema)
    assert slotted["properties"]["vendorData"] == VENDOR_DATA
    assert slotted["properties"]["items"]["items"]["properties"]["vendorData"] == VENDOR_DATA
    assert "vendorData" not in schema["properties"]


def test_input_field_presence_follows_when_absent() -> None:
    assert input_field("/a", "A.", "kg")["presence"] == "required"
    soft = input_field("/b", "B.", None, when_absent="0.", required_when_soft=["c"])
    assert (soft["presence"], soft["requiredWhenSoft"]) == ("optional", ["c"])


def test_write_package_fills_in_the_evaluator_and_cases_with_their_digests(tmp_path: Path) -> None:
    folder = tmp_path / "pkg"
    shutil.copytree(PACKAGE, folder)
    definition = json.loads((folder / "definition.json").read_text())
    for key in ("evaluator", "cases"):
        definition.pop(key)
    digest = write_package(folder, definition)
    loaded = DefinitionPackage(folder)
    assert loaded.digest == digest
    assert len(loaded.definition["cases"]) == len(list((folder / "cases").glob("*.json")))

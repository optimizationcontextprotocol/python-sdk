"""`ocp-definition view`: a definition as one page that needs no server and no network."""

from __future__ import annotations

import json
import re
import shutil
import webbrowser

import pytest
from conftest import EXAMPLE, ROOT

from ocp_sdk import view
from ocp_sdk.commands import definition_main

SPEC = ROOT / "tests" / "data" / "spec"
SHIFTS = SPEC / "problems" / "scheduling.shifts" / "0.3.0"
VENDOR = SPEC / "examples" / "definitions" / "com.example" / "shifts-with-hours" / "0.1.0"
COPY = EXAMPLE / "routing.vehicles" / "0.3.0"


def inside(page: str) -> dict:
    """The package a page holds, as the browser reads it."""
    [data] = re.findall(r'<script type="application/json" id="package">(.*?)</script>', page, re.S)
    return json.loads(data)


def test_the_page_holds_the_definition_its_pieces_and_the_viewer(tmp_path, capsys):
    out = tmp_path / "pages" / "shifts.html"
    assert definition_main(["view", str(SHIFTS), "--out", str(out)]) == 0
    captured = capsys.readouterr()
    assert captured.out == f"wrote {out}: scheduling.shifts 0.3.0\n" and captured.err == ""
    page = out.read_text(encoding="utf-8")
    shown = inside(page)
    definition = json.loads((SHIFTS / "definition.json").read_text(encoding="utf-8"))
    assert shown["definition"] == definition
    assert len(shown["cases"]) == len(definition["cases"])
    assert shown["documents"]["base"]["id"] == "scheduling.shifts"
    assert [c["id"] for c in shown["documents"]["constraints"]] == [c["id"] for c in shown["lock"]["constraints"]]
    assert "mount(document.getElementById" in page and "{{" not in re.sub(r"<script.*?</script>", "", page, flags=re.S)
    # Nothing is fetched: no other file, no other site.
    assert not re.findall(r"<(?:script|link|img)[^>]+(?:src|href)=", page)


def test_a_vendor_definition_names_the_published_parts_it_does_not_take():
    shown = view.package(VENDOR)
    assert shown["notes"] == []
    ids = {x["id"] for kind in ("constraints", "objectives") for x in shown["documents"][kind]}
    published = json.loads((SHIFTS / "lock.json").read_text(encoding="utf-8"))
    every = {x["id"] for kind in ("constraints", "objectives") for x in published[kind]}
    assert {x["id"] for x in shown["notTaken"]} == every - ids
    assert any("/" in i for i in ids)


def test_a_copy_without_its_pieces_still_shows_and_says_so(tmp_path, capsys):
    copy = tmp_path / "copy"
    shutil.copytree(COPY, copy)
    assert definition_main(["view", str(copy), "--out", str(tmp_path / "x.html")]) == 0
    assert "only the whole definition and its lock are shown" in capsys.readouterr().err
    assert inside((tmp_path / "x.html").read_text(encoding="utf-8"))["documents"] is None
    # --root names where the pieces are
    assert view.package(copy, roots=[SPEC / "problems"])["documents"]["base"]["id"] == "routing.vehicles"


def test_a_piece_changed_since_it_was_pinned_is_named(tmp_path):
    shutil.copytree(SPEC / "problems" / "scheduling.shifts", tmp_path / "scheduling.shifts")
    part = tmp_path / "scheduling.shifts" / "constraints" / "coverage" / "0.1.0" / "constraint.json"
    part.write_text(part.read_text(encoding="utf-8").replace("On each of", "On every one of", 1), encoding="utf-8")
    [note] = view.package(tmp_path / "scheduling.shifts" / "0.3.0")["notes"]
    assert "constraint coverage 0.1.0 is not the document the lock pins" in note


def test_a_publishers_text_cannot_end_the_script_or_the_title(tmp_path):
    shutil.copytree(COPY, tmp_path / "copy")
    path = tmp_path / "copy" / "definition.json"
    definition = json.loads(path.read_text(encoding="utf-8"))
    definition["title"] = "</title><script>alert(1)</script>"
    definition["rules"][0]["description"] = "</script><script>alert(2)</script>"
    path.write_text(json.dumps(definition), encoding="utf-8")
    page = view.page(view.package(tmp_path / "copy"))
    assert "<script>alert" not in page
    assert inside(page)["definition"]["rules"][0]["description"] == "</script><script>alert(2)</script>"


def test_labels_are_for_one_definition(tmp_path, capsys):
    labels = tmp_path / "labels.json"
    label = {"language": "ko", "labels": {"problem": {"title": "근무표", "summary": "누가 언제 일하는지"}}}
    labels.write_text(json.dumps(label | {"for": {"id": "scheduling.shifts", "version": "0.3.0"}}), encoding="utf-8")
    out = tmp_path / "x.html"
    assert definition_main(["view", str(SHIFTS), "--labels", str(labels), "--out", str(out)]) == 0
    page = out.read_text(encoding="utf-8")
    assert '<html lang="ko">' in page and "<h1>근무표</h1>" in page and "누가 언제 일하는지" in page
    capsys.readouterr()
    assert definition_main(["view", str(COPY), "--labels", str(labels), "--out", str(out)]) == 1
    assert "the labels are for scheduling.shifts 0.3.0, not routing.vehicles 0.3.0" in capsys.readouterr().err


@pytest.mark.parametrize(("opens", "said"), [(True, "opened "), (False, "open this in a browser: ")])
def test_without_out_the_page_opens_in_the_browser(monkeypatch, capsys, opens, said):
    asked = []
    monkeypatch.setattr(webbrowser, "open", lambda url: asked.append(url) or opens)
    assert definition_main(["view", str(SHIFTS)]) == 0
    assert capsys.readouterr().out.startswith(said)
    [url] = asked
    assert url.startswith("file://") and url.endswith("/scheduling.shifts-0.3.0.html")


def test_a_folder_without_an_assembled_definition_is_refused(tmp_path, capsys):
    assert definition_main(["view", str(tmp_path)]) == 1
    assert "no definition.json in" in capsys.readouterr().err
    shutil.copy(SHIFTS / "lock.json", tmp_path)
    assert definition_main(["view", str(tmp_path)]) == 1
    assert "its lock is not assembled yet: ocp-definition assemble" in capsys.readouterr().err

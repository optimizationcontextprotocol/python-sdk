"""The vendored copies of the specification's files match it when a checkout sits next to this repository."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import ROOT

SPEC = Path(os.environ.get("OCP_SPEC_DIR", ROOT.parent / "specification"))


@pytest.mark.skipif(not (SPEC / "schema" / "draft" / "core.schema.json").exists(), reason="no specification checkout")
def test_vendored_files_match_the_specification():
    run = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "sync_spec.py"), str(SPEC), "--check"], capture_output=True, text=True
    )
    assert run.returncode == 0, run.stderr

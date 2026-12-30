"""End-to-end: Memos SPA twin vs the real Memos binary, scored per step in the same browser. Run: pytest -m e2e"""

import json
import os
import subprocess  # nosec B404
import sys
from pathlib import Path

import pytest

from sandtwin.recorder import chromium_path
from sandtwin.serve import ROOT

MEMOS = Path(os.environ.get("MEMOS_BIN", ROOT.parent / "tools" / "memos" / "memos"))
pytestmark = [pytest.mark.e2e, pytest.mark.skipif(chromium_path() is None, reason="needs chromium"),
              pytest.mark.skipif(not MEMOS.exists(), reason="needs the Memos binary (MEMOS_BIN)")]
TRAIN = "examples/memos/spa/train/recording/traffic"


def _replay(out, *extra):
    p = subprocess.run([sys.executable, "-m", "sandtwin.spa", "replay", "--build", TRAIN, "--out", str(out), *extra],  # nosec B603
                       capture_output=True, text=True, timeout=110)
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads((out / "fidelity.json").read_text())


def test_memos_spa_twin_held_out_all_steps_and_backend_state(tmp_path):
    """Twin built from the training workflow (ada, 2 memos); scored on another user, 3 other memos and a reload."""
    rep = _replay(tmp_path / "ho", "--workflow", "demo_apps/memos_workflow_heldout.json", "--live-reference", "--held-out")
    s = rep["summary"]
    assert s["steps"] == 13 and s["all_pass"] == 13, [st for st in rep["steps"] if not st["passed"]]
    assert s["coverage_gaps"] == []
    memos = [r["4"].strip() for r in s["twin_state"]["collections"]["memos"]]
    assert memos == ["Book the dentist for Tuesday morning.", "Renew the passport before March.", "Call the bank about the card limit."]

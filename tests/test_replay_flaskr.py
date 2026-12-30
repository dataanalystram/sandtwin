"""End-to-end: replay the recorded Flaskr workflow on its twin (Playwright in a child process)."""

import json
import subprocess  # nosec B404
import sys

import pytest

from sandtwin.recorder import chromium_path

pytestmark = pytest.mark.skipif(chromium_path() is None, reason="needs chromium")


def test_flaskr_twin_replays_all_20_steps(tmp_path):
    out = tmp_path / "rp"
    p = subprocess.run([sys.executable, "-m", "sandtwin.replay", "--rec", "examples/flaskr/recording",  # nosec B603
                        "--workflow", "demo_apps/flaskr_workflow.json", "--out", str(out)],
                       capture_output=True, text=True, timeout=80)
    assert p.returncode == 0, p.stderr[-2000:]
    s = json.loads((out / "fidelity.json").read_text())["summary"]
    assert s["steps"] == 20 and s["replayed"] == 20
    assert s["all_pass"] == 20, s

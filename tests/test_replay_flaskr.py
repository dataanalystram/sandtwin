"""End-to-end: replay Flaskr workflows on the twin (Playwright in a child process). Run: pytest -m e2e"""

import json
import subprocess  # nosec B404
import sys

import pytest

from sandtwin.recorder import chromium_path

pytestmark = [pytest.mark.e2e, pytest.mark.skipif(chromium_path() is None, reason="needs chromium")]


def _replay(out, *extra):
    p = subprocess.run([sys.executable, "-m", "sandtwin.replay", *extra, "--out", str(out)],  # nosec B603
                       capture_output=True, text=True, timeout=80)
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads((out / "fidelity.json").read_text())


# --live-reference: real Flaskr is re-recorded in the same browser first, so SSIM compares real vs twin, not
# machine vs machine (stored arm64 screenshots scored 3/20 on the x86 CI runner purely from font rendering).


def test_in_sample_flaskr_replay_all_20_steps(tmp_path):
    rep = _replay(tmp_path / "rp", "--rec", "examples/flaskr/recording", "--workflow", "demo_apps/flaskr_workflow.json", "--live-reference")
    s = rep["summary"]
    assert s["steps"] == 20 and s["all_pass"] == 20 and s["held_out"] is False, s


def test_held_out_flaskr_replay_24_of_25_and_the_miss_is_the_unseen_anon_home(tmp_path):
    """Twin built from workflow A, scored on workflow B recorded on real Flaskr (different user, 3 posts)."""
    rep = _replay(tmp_path / "rp", "--rec", "examples/flaskr/heldout/recording", "--build-rec", "examples/flaskr/recording",
                  "--workflow", "demo_apps/flaskr_workflow_heldout.json", "--live-reference")
    s = rep["summary"]
    assert s["held_out"] is True and s["steps"] == 25 and s["all_pass"] >= 24, s
    misses = [st for st in rep["steps"] if not st["passed"]]
    # known gap: the anonymous home page was never recorded, so after logout the twin sends you to /auth/login
    assert all(m["index"] == 24 and m["twin_route"] == "/auth/login" for m in misses), misses


def test_browser_oracle_passes_and_browser_fake_success_fails(tmp_path):
    out = tmp_path / "suite"
    p = subprocess.run([sys.executable, "-m", "sandtwin.tasks", "--rec", "examples/flaskr/recording", "--out", str(out),  # nosec B603
                        "--browser"], capture_output=True, text=True, timeout=85)
    assert p.returncode == 0, p.stderr[-2000:]
    suite = json.loads((out / "suite.json").read_text())
    assert len(suite["tasks"]) == 12 and suite["rejected"] == []
    b = suite["browser"]
    assert len(b) == 6
    assert all(e["passed"] for e in b if e["actor"].startswith("oracle-"))
    assert not any(e["passed"] for e in b if e["actor"].startswith("ui_only-"))


def test_agent_runner_recorded_mode_pass_false_pass_and_recovery(tmp_path):
    """Scripted placeholder responses (NOT model output): correct run, a false pass, and recovery from a bad action."""
    out = tmp_path / "ag"
    p = subprocess.run([sys.executable, "-m", "sandtwin.agent", "--rec", "examples/flaskr/recording", "--out", str(out),  # nosec B603
                        "--responses", "examples/flaskr/agent/placeholder-responses.jsonl",
                        "--tasks", "flaskr-create-0,flaskr-update-0,flaskr-delete-0"], capture_output=True, text=True, timeout=85)
    assert p.returncode == 0, p.stderr[-2000:]
    eps = {e["task_id"]: e for e in json.loads((out / "episodes.json").read_text())}
    assert eps["flaskr-create-0"]["verified"] and not eps["flaskr-create-0"]["false_pass"]
    assert eps["flaskr-update-0"]["claimed_done"] and not eps["flaskr-update-0"]["verified"] and eps["flaskr-update-0"]["false_pass"]
    d = eps["flaskr-delete-0"]
    assert d["verified"] and any(not s["ok"] and "does not exist" in s["error"] for s in d["steps"])
    assert all(s["source"] == "scripted-placeholder" for e in eps.values() for s in e["steps"])

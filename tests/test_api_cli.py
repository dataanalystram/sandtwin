"""HTTP API (read-only, allow-listed, rate-limited) and the unified CLI."""

import subprocess  # nosec B404
import sys

from fastapi.testclient import TestClient

from sandtwin.api import create_api


def test_subjects_report_real_numbers_with_sources():
    c = TestClient(create_api("."))
    rows = {r["subject"]: r for r in c.get("/api/subjects").json()}
    pick = lambda r: {k: r[k] for k in ("passed", "steps")}  # noqa: E731
    assert pick(rows["flaskr"]["in_sample"]) == {"passed": 20, "steps": 20}
    assert pick(rows["flaskr"]["held_out"]) == {"passed": 24, "steps": 25}
    assert rows["flaskr"]["tasks"] == {"sound": 12, "rejected": 0}
    m = rows["memos"]
    assert pick(m["form_twin"]) == {"passed": 0, "steps": 10}  # the honest "before"
    assert pick(m["held_out"]) == {"passed": 13, "steps": 13} and m["held_out"]["text_exact"] == 13
    assert pick(m["ablation_replay_only"]) == {"passed": 7, "steps": 13} and m["ablation_replay_only"]["text_exact"] == 3
    assert rows["flaskr"]["sources"]["held_out"] == "examples/flaskr/heldout/fidelity-replay.json"


def test_endpoints_and_input_validation():
    c = TestClient(create_api("."))
    assert c.get("/api/fidelity/flaskr/held_out").json()["summary"]["held_out"] is True
    assert c.get("/api/fidelity/flaskr/everything").status_code == 400
    assert c.get("/api/fidelity/..%2F..%2Fetc/in_sample").status_code == 404
    assert c.get("/api/tasks/memos").status_code == 404
    eps = c.get("/api/episodes/flaskr").json()
    assert {e["task_id"] for e in eps} == {"flaskr-create-0", "flaskr-update-0", "flaskr-delete-0"}
    assert "3 cases passed" in c.get("/api/export/flaskr").text
    assert c.post("/api/health").status_code == 405


def test_rate_limit_returns_429_with_retry_after():
    c = TestClient(create_api(".", per_minute=3))
    codes = [c.get("/api/health").status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[3] == 429
    assert int(c.get("/api/health").headers["retry-after"]) >= 1


def test_rate_limit_meters_only_the_api():
    c = TestClient(create_api(".", per_minute=2))
    assert [c.get("/api/health").status_code for _ in range(3)][-1] == 429
    assert all(c.get("/media/no-such/x.jpg").status_code != 429 for _ in range(5))


def test_cli_help_and_build(tmp_path):
    out = subprocess.run([sys.executable, "-m", "sandtwin", "--help"], capture_output=True, text=True, timeout=30)  # nosec B603
    assert out.returncode == 0 and "replay" in out.stdout
    b = subprocess.run([sys.executable, "-m", "sandtwin", "build", "--rec", "examples/flaskr/recording", "--out", str(tmp_path / "t")],  # nosec B603
                       capture_output=True, text=True, timeout=60)
    assert b.returncode == 0 and '"actions": ["create", "delete", "login", "register", "update"]' in b.stdout
    assert subprocess.run([sys.executable, "-m", "sandtwin", "nope"], capture_output=True, timeout=30).returncode == 2  # nosec B603

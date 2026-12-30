"""The committed NeMo Gym export scores exactly like Sandtwin (same verifier source, cases agree)."""

import json
from pathlib import Path

from sandtwin.verifier_core import verify_state

RS = Path("exports/nemo_gym/sandtwin_flaskr/resources_servers/sandtwin_flaskr")
ENV = Path("exports/nemo_gym/sandtwin_flaskr/environments/sandtwin_flaskr")


def test_exported_verifier_is_a_verbatim_copy():
    assert (RS / "sandtwin_verifier_core.py").read_text() == Path("sandtwin/verifier_core.py").read_text()


def test_fixture_cases_have_the_three_required_kinds_and_agree_with_verify_state():
    cases = [json.loads(x) for x in (RS / "tests" / "verifier_cases.jsonl").read_text().splitlines() if x.strip()]
    assert sorted(c["kind"] for c in cases) == ["full_reward", "malformed", "zero_reward"]
    for c in cases:
        if c["kind"] == "malformed":
            assert "sandtwin_episode" not in c["request"]
            continue
        t, ep = c["request"]["sandtwin_task"], c["request"]["sandtwin_episode"]
        ok, _ = verify_state(t["kind"], t["expect"], ep["before"], ep["after"])
        assert float(ok) == c["expected_reward"], c["name"]


def test_dataset_rows_and_manifest_have_no_scaffold_placeholders():
    rows = [json.loads(x) for x in (ENV / "data" / "example.jsonl").read_text().splitlines() if x.strip()]
    assert len(rows) == 12 and all(r["responses_create_params"]["input"][0]["content"] for r in rows)
    m = (ENV / "manifest.yaml").read_text()
    assert "TODO" not in m and "licensing: MIT" in m and "integration_profile: custom-gym-verifier" in m

# SPDX-License-Identifier: MIT
import asyncio
import json
from pathlib import Path

from nemo_gym.verification import exercise_verifier_fixture

from ..app import VERIFIER_FIXTURE, SandtwinFlaskrVerifier, SandtwinFlaskrVerifyRequest

CASES = [json.loads(x) for x in (Path(__file__).parent / "verifier_cases.jsonl").read_text().splitlines() if x.strip()]


def test_verifier_fixture() -> None:
    asyncio.run(exercise_verifier_fixture(VERIFIER_FIXTURE, reward_range=(0.0, 1.0), higher_is_better=True,
                                          determinism="unknown"))


def test_agent_claim_is_ignored_false_pass_scores_zero() -> None:
    case = next(c for c in CASES if c["name"] == "false_pass_agent_says_done")
    text = case["request"]["response"]["output"][0]["content"][0]["text"]
    assert "done" in text.lower()
    out = asyncio.run(SandtwinFlaskrVerifier().verify(SandtwinFlaskrVerifyRequest(**case["request"])))
    assert out.reward == 0.0 and out.sandtwin_reason == "no new record was created"

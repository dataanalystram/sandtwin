"""Nemotron jobs, each gated by deterministic checks: task synthesis, transfer agreement, visual judge, Memos checkers.

Model responses come from fixtures recorded from live calls (examples/flaskr/nemotron/fixtures); nothing here
touches the network.
"""

import json
from pathlib import Path

import httpx
import pytest

import sandtwin.memos_tasks as M
import sandtwin.synth as S
from sandtwin import llm as L
from sandtwin.infer import infer
from sandtwin.serve import start_twin
from sandtwin.transfer import kappa, summarise
from sandtwin.twin import compile_twin

REC = "examples/flaskr/recording"
FX = Path("examples/flaskr/nemotron/fixtures")


@pytest.fixture(scope="module")
def twin(tmp_path_factory):
    d = tmp_path_factory.mktemp("synth")
    spec = infer(REC)
    compile_twin(REC, spec, d)
    srv = start_twin(d, data_dir=d / "data", log_dir=d)
    yield srv, spec
    srv.stop()


def test_recorded_nemotron_synthesis_replays_and_every_kept_task_is_sound(twin, tmp_path, monkeypatch):
    monkeypatch.setenv("SANDTWIN_LLM_BASE_URL", "https://integrate.api.nvidia.com/v1/")
    srv, spec = twin
    client = L.NemotronClient(api_key="", mode="fixture", fixtures_dir=FX, ledger=L.Ledger(tmp_path / "l.jsonl", 1.0))
    res = S.run(client, spec, srv.url, srv.control_headers, n_seeds=4)
    assert res["proposed"] == 12 and res["kept"] == 12, res["proposals"][0]
    assert res["provider"] == "nvidia-api-catalog" and res["mode"] == "fixture"
    for row in res["proposals"]:
        eps = row["soundness"]["episodes"]
        assert [e["passed"] for e in eps if e["actor"] == "oracle"] == [True]
        assert not any(e["passed"] for e in eps if e["actor"] != "oracle")
    stored = json.loads(Path("examples/flaskr/nemotron/synth.json").read_text())
    assert [t["instruction"] for t in stored["tasks"]] == [t["instruction"] for t in res["tasks"]]


@pytest.mark.parametrize("prop,why", [
    ({"kind": "create", "instruction": "Log in as ada (password pw-1) and post 'A' with body 'B'.", "target_title": "",
      "fields": {"title": "A", "body": "C"}}, "quote"),
    ({"kind": "update", "instruction": "Log in as ada (password pw-1); set body of 'Nope' to 'X'.", "target_title": "Nope",
      "fields": {"body": "X"}}, "not in the seed"),
    ({"kind": "create", "instruction": "Log in as ada (password pw-1), post 'Groceries' body 'Z'.", "target_title": "",
      "fields": {"title": "Groceries", "body": "Z"}}, "already present"),
    ({"kind": "update", "instruction": "Log in as ada (password pw-1); 'Groceries' body 'X' title 'Y'.", "target_title": "Groceries",
      "fields": {"body": "X", "title": "Y"}}, "exactly one"),
    ({"kind": "archive", "instruction": "x", "target_title": "", "fields": {}}, "not observed"),
    ({"kind": "delete", "instruction": "Log in as someone else and delete 'Groceries'.", "target_title": "Groceries", "fields": {}}, "login"),
])
def test_consistency_gate_rejects_bad_proposals(twin, prop, why):
    _, spec = twin
    seed = {"users": [{"username": "ada", "password": "pw-1"}],
            "records": [{"id": 1, "title": "Groceries", "body": "Rice.", "author": "ada", "created": "2026-12-01"}]}
    task, reason = S.to_task(spec, prop, "ada", "pw-1", seed, "t")
    assert task is None and why in reason


def test_kappa_and_agreement_summary():
    assert kappa([(True, True), (False, False)]) == 1.0
    assert kappa([(True, True), (True, True)]) is None
    rows = [{"task_id": "a", "twin": {"verified": True, "false_pass": False, "steps": []}, "real": {"verified": True, "false_pass": False, "steps": []}},
            {"task_id": "b", "twin": {"verified": False, "false_pass": True, "steps": []}, "real": {"verified": True, "false_pass": False, "steps": []}}]
    s = summarise(rows)
    assert s["outcome_agreement"] == "1/2" and s["table"]["real_only"] == 1 and s["false_pass"] == {"twin": 1, "real": 0, "agree": "1/2"}


def test_vjudge_records_provider_refusal_instead_of_inventing_a_verdict(tmp_path):
    from sandtwin.vjudge import judge_dir

    d = tmp_path / "c"
    d.mkdir()
    (d / "step-024.jpg").write_bytes(Path("examples/flaskr/heldout/composites/step-024.jpg").read_bytes())
    fid = json.loads(Path("examples/flaskr/heldout/fidelity-replay-live.json").read_text())
    c = L.NemotronClient(api_key="k", mode="live", fixtures_dir=tmp_path / "fx", ledger=L.Ledger(tmp_path / "l", 1.0),
                         transport=httpx.MockTransport(lambda r: httpx.Response(503, json={"error": {"message": "content safety screening is temporarily unavailable"}})))
    res = judge_dir(c, d, fid, "t")
    assert res["judged"] == 0 and "content safety" in res["vision_unavailable"] and res["rows"][0]["deterministic"] == "mismatch"


def test_vjudge_compares_model_verdict_with_deterministic(tmp_path):
    from sandtwin.vjudge import judge_dir

    d = tmp_path / "c"
    d.mkdir()
    (d / "step-024.jpg").write_bytes(Path("examples/flaskr/heldout/composites/step-024.jpg").read_bytes())
    fid = json.loads(Path("examples/flaskr/heldout/fidelity-replay-live.json").read_text())
    seen = {}

    def h(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"model": "m", "usage": {"prompt_tokens": 900, "completion_tokens": 20},
                                         "choices": [{"message": {"content": '{"verdict": "mismatch", "functional_difference": "login form instead of posts", "confidence": 0.9}'}}]})

    c = L.NemotronClient(api_key="k", mode="live", fixtures_dir=tmp_path / "fx", ledger=L.Ledger(tmp_path / "l", 1.0), transport=httpx.MockTransport(h))
    res = judge_dir(c, d, fid, "t")
    assert res["agreement"] == "1/1"
    img = [p for p in seen["body"]["messages"][1]["content"] if p["type"] == "image_url"]
    assert len(img) == 1 and img[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def _st(rows):
    return {"collections": {"memos": [{"1": n, "2": "users/radia", "4": t + "\n", "15": t} for n, t in rows]}}


def test_memos_checker_learns_text_field_and_judges_create():
    t = M.TASKS[0]
    before = _st([("memos/a", M.SEED[0]), ("memos/b", M.SEED[1]), ("memos/c", M.SEED[2])])
    assert M.text_field(before, M.SEED) == "4"
    good = _st([("memos/a", M.SEED[0]), ("memos/b", M.SEED[1]), ("memos/c", M.SEED[2]), ("memos/d", t.text)])
    dup = _st([("memos/a", M.SEED[0]), ("memos/b", M.SEED[1]), ("memos/c", M.SEED[2]), ("memos/d", t.text), ("memos/e", t.text)])
    assert M.check(t, before, good)[0] and not M.check(t, before, dup)[0] and not M.check(t, before, before)[0]


def test_mutation_strength_counts_killed_mutants():
    t = M.TASKS[2]  # delete
    before = _st([("memos/a", M.SEED[0]), ("memos/b", M.SEED[1]), ("memos/c", M.SEED[2])])
    eps = [{"actor": "oracle", "before": before, "after": _st([("memos/a", M.SEED[0]), ("memos/b", M.SEED[1])])},
           {"actor": "wrong_target", "before": before, "after": _st([("memos/a", M.SEED[0]), ("memos/c", M.SEED[2])])},
           {"actor": "collateral", "before": before, "after": _st([("memos/a", M.SEED[0])])}]
    st = M.strength(t, eps)
    rows = {r["mutant"]: r["killed"] for r in st["rows"]}
    # wrong_target is also caught by others_unchanged, so dropping target_gone survives this episode set
    assert rows["drop:others_unchanged"] and not rows["drop:target_gone"] and not rows["drop:no_new"]
    assert st["killed"] == sum(rows.values())

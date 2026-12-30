"""SPA twin unit tests (no browser): wire format, scrubbing, learning, and the faked backend driven in-process with
requests shaped like a DIFFERENT user's session (the held-out case)."""

import json
from pathlib import Path

import pytest

from sandtwin import protowire as pw
from sandtwin.spa_twin import SpaTwin, apply_subst, build, noun_matches, subst_str
from sandtwin.traffic import scrub_tokens

TRAFFIC = Path("examples/memos/spa/train/recording/traffic")
ENTRIES = json.loads((TRAFFIC / "traffic.json").read_text())["entries"]
RPC = [e for e in ENTRIES if e["path"].startswith("/memos.api")]


def blob(k):
    return (TRAFFIC / "blobs" / k).read_bytes() if k else b""


def test_every_recorded_proto_body_round_trips_byte_exact():
    n = 0
    for e in RPC:
        if "proto" not in e["resp_headers"].get("content-type", ""):
            continue
        for k in (e["req"], e["resp"]):
            if k:
                b = blob(k)
                assert pw.encode(pw.decode(b)) == b, e["path"]
                n += 1
    assert n >= 40


def test_wire_edit_changes_lengths_correctly():
    m = pw.Message([pw.Field(1, pw.LEN, [pw.Field(4, pw.LEN, "short", "str")], "msg")])
    b = pw.encode(m)
    m2 = pw.decode(b)
    m2.fields[0].value[0].value = "a much longer string than before"
    assert pw.decode(pw.encode(m2)).fields[0].value[0].value == "a much longer string than before"


def test_garbage_is_rejected_not_misparsed():
    with pytest.raises(ValueError):
        pw.decode(b"\x0a\x50abc")  # length 80 but 3 bytes


def test_same_length_scrub_keeps_protobuf_valid():
    m = pw.Message([pw.Field(1, pw.LEN, [pw.Field(2, pw.LEN, "ada", "str"), pw.Field(7, pw.LEN, "hunter2-secret", "str")], "msg")])
    raw, n = pw.same_length_scrub(pw.encode(m), ["hunter2-secret"])
    assert n == 1 and b"hunter2" not in raw
    assert pw.decode(raw).fields[0].value[1].value == "x" * len("hunter2-secret")


def test_recorded_traffic_holds_no_password_or_live_token():
    raw = b"".join(blob(e["req"]) + blob(e["resp"]) for e in ENTRIES)
    assert b"correct-horse-42" not in raw
    assert scrub_tokens(raw)[1] == 0  # no JWT left anywhere
    cookies = [c for e in ENTRIES for c in e["set_cookie"]]
    assert cookies and all(set(c.split("=", 1)[1].split(";")[0]) <= {"A"} for c in cookies)


def test_subst_rules_do_not_touch_unrelated_words():
    m = {"ada": "grace"}
    assert subst_str("users/ada/settings/GENERAL", m) == "users/grace/settings/GENERAL"
    assert subst_str('((creator == "users/ada"))', m) == '((creator == "users/grace"))'
    assert subst_str("metadata", m) == "metadata" and subst_str("users/adam", m) == "users/adam"


def test_noun_matching_keeps_stats_calls_away_from_the_user_store():
    assert noun_matches("/memos.api.MemoService/GetMemo", "memos")
    assert not noun_matches("/memos.api.UserService/GetUserStats", "users")


@pytest.fixture(scope="module")
def twin(tmp_path_factory):
    d = tmp_path_factory.mktemp("spa")
    model = build(TRAFFIC, d / "twin")
    return SpaTwin(d / "twin"), model


def test_learned_model(twin):
    _, m = twin
    assert m["list_fields"]["/memos.api.MemoService/ListMemos"] == {"field": 1, "collection": "memos"}
    assert m["list_order"]["/memos.api.MemoService/ListMemos"] == "newest_first"
    assert "ada" in m["global_values"]
    kinds = {(a["path"].rsplit("/", 1)[1], a["kind"]) for a in m["aggregates"]}
    assert ("GetUserStats", "count") in kinds and ("ListUserStats", "per_item_timestamp") in kinds
    # 0→1 users only: must NOT be learned as a count (it would rewrite the role/state enums)
    assert not any(a["collection"] == "users" for a in m["aggregates"])


def _replay_as(t, user, memos):
    """Drive the twin with the recorded request sequence rewritten for another user and other memo texts."""
    t.reset()
    texts = iter(memos)
    out = []
    for e in RPC:
        req = pw.decode(blob(e["req"])) if e["req"] else pw.Message()
        apply_subst(req.fields, {"ada": user})
        if e["path"].endswith("CreateMemo"):
            for _, f in pw.walk(req.fields):
                if f.kind == "str" and f.value.endswith("\n"):
                    f.value = next(texts) + "\n"
        out.append((e["path"], *t.rpc(e["path"], pw.encode(req))))
    return out


def test_held_out_style_session_other_user_other_memos(twin):
    t, _ = twin
    out = _replay_as(t, "grace", ["Book the dentist.", "Renew the passport."])
    bodies = b"".join(b for _, _, _, b in out)
    assert b"ada" not in bodies.replace(b"metadata", b"")  # the recorded user never leaks into this session
    st = t.state()
    assert [r["4"] for r in st["collections"]["memos"]] == ["Book the dentist.\n", "Renew the passport.\n"]
    assert {r["1"] for r in st["collections"]["users"]} == {"users/grace"}
    assert len({r["1"] for r in st["collections"]["memos"]}) == 2  # fresh, distinct ids
    stats = [pw.decode(b) for p, s, _, b in out if p.endswith("GetUserStats") and s == 200]
    assert max(int(f.value) for m in stats for f in m.fields if f.num == 2) == 2  # learned count = store size
    last_list = [b for p, _, _, b in out if p.endswith("ListMemos")][-1]
    assert [f.value[2].value for f in pw.decode(last_list).fields if f.num == 1] == ["Renew the passport.\n", "Book the dentist.\n"]


def test_unknown_call_is_a_reported_gap_not_an_invention(twin):
    t, _ = twin
    t.reset()
    status, headers, body = t.rpc("/memos.api.MemoService/DeleteMemo", b"")
    assert status == 501 and json.loads(body)["code"] == "unimplemented"
    assert t.gaps and t.gaps[-1]["path"].endswith("DeleteMemo")


def test_replay_only_ablation_leaks_the_recorded_user(twin, tmp_path):
    t = SpaTwin(twin[0].dir, mode="replay_only")
    out = _replay_as(t, "grace", ["x one.", "x two."])
    assert b"users/ada" in b"".join(b for _, _, _, b in out)  # why the ablation scores 7/13 on the held-out run


def test_public_twin_isolates_visitors(twin):
    from starlette.testclient import TestClient

    from sandtwin.spa_twin import create_app

    app = create_app(twin[0].dir, control_token="tok", single_session=False)
    create = next(e for e in RPC if e["path"].endswith("CreateMemo"))
    a, b = TestClient(app), TestClient(app)
    assert a.get("/").status_code == 200 and b.get("/").status_code == 200  # each gets its own sdtw_sid cookie
    hdr = {"content-type": "application/proto"}
    assert a.post(create["path"], content=blob(create["req"]), headers=hdr).status_code == 200
    sa = a.get("/__twin/state", headers={"x-twin-control": "tok"}).json()["collections"]
    sb = b.get("/__twin/state", headers={"x-twin-control": "tok"}).json()["collections"]
    assert len(sa.get("memos", [])) == 1 and sb.get("memos", []) == []
    assert a.get("/__twin/state").status_code == 403  # verifier state needs the control token
    assert a.get("/some/client/route", headers={"accept": "text/html"}).text == b.get("/").text  # SPA fallback


def test_judge_bar_is_opt_in_and_resets_only_this_session(monkeypatch, tmp_path):
    from starlette.testclient import TestClient

    from sandtwin import spa_twin as ST

    tw = tmp_path / "tw"
    ST.build("examples/memos/spa/crud_train/recording/traffic", tw)
    for flag, want in (("0", False), ("1", True)):
        monkeypatch.setenv("SANDTWIN_JUDGE_BAR", flag)
        monkeypatch.setenv("SANDTWIN_SINGLE_SESSION", "0")
        c = TestClient(ST.create_app(tw, control_token="t"))
        html = c.get("/", headers={"accept": "text/html"}).text
        assert ("sandtwin-reset" in html) is want
    assert c.post("/__twin/reset", json={}).json() == {"ok": True}


def test_search_filter_is_learned_from_one_recorded_example(tmp_path):
    from sandtwin import spa_twin as ST

    m = ST.build("examples/memos/spa/crud_train/recording/traffic", tmp_path / "tw")
    (flt,) = m["list_filters"]["/memos.api.MemoService/ListMemos"]
    assert flt["learned_from"] == "basil"
    import re

    got = re.search(flt["regex"], '((creator == "users/x")) && ((parent == null) && (content.contains("passport")))')
    assert got and got.group(1) == "passport"

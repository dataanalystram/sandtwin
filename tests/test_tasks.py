"""Generated tasks + verifier soundness on the Flaskr twin (HTTP-level episodes against a real twin process)."""

import pytest

import sandtwin.tasks as T
from sandtwin.infer import infer
from sandtwin.serve import start_twin
from sandtwin.twin import compile_twin

REC = "examples/flaskr/recording"


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("tasks")
    spec = infer(REC)
    compile_twin(REC, spec, d)
    srv = start_twin(d, data_dir=d / "data", log_dir=d)
    yield srv, spec
    srv.stop()


def test_generation_covers_every_mutating_action_and_is_deterministic():
    spec = infer(REC)
    a, b = T.generate(spec, 4, seed=7), T.generate(spec, 4, seed=7)
    assert [t.to_dict() for t in a] == [t.to_dict() for t in b]
    assert sorted({t.kind for t in a}) == ["create", "delete", "update"] and len(a) == 12
    assert len({t.id for t in a}) == 12


def test_every_generated_task_is_sound_on_the_flaskr_twin(env):
    srv, spec = env
    suite = T.build_suite(srv.url, srv.control_headers, spec, 4, seed=7)
    assert suite["rejected"] == [], suite["checks"]
    assert len(suite["tasks"]) == 12
    for c in suite["checks"]:
        eps = {e["actor"]: e for e in c["episodes"]}
        assert eps["oracle"]["passed"], c
        assert not eps["noop"]["passed"], c
        fakes = [e for e in c["episodes"] if e["actor"] not in ("oracle", "noop")]
        assert fakes and not any(e["passed"] for e in fakes), c


def test_stale_confirmation_false_pass_is_caught(env):
    """The r/aiagents failure: success screen left over from an earlier run. A matching row exists; nothing new created."""
    srv, spec = env
    t = next(t for t in T.generate(spec, 1) if t.kind == "create")
    ep = T.run_episode(srv.url, srv.control_headers, t, spec, "stale", T.stale_seed(t))
    assert not ep.passed and ep.reason == "no new record was created"


def test_a_weak_verifier_is_rejected_by_the_gate(env, monkeypatch):
    """A pixel/text-style check ("a record with that title exists") must not survive the soundness gate."""
    srv, spec = env

    def weak(task, before, after):
        want = task.expect.get("fields", {}).get("title")
        return any(r.get("title") == want for r in after["records"]), "title present"

    monkeypatch.setattr(T, "verify", weak)
    t = next(t for t in T.generate(spec, 1) if t.kind == "create")
    assert not T.check_task(srv.url, srv.control_headers, t, spec).sound


def test_verify_is_pure_and_explains_failures():
    t = T.Task("x", "update", "", "ada", "p", {}, {"target_id": 1, "fields": {"body": "new"}})
    before = {"records": [{"id": 1, "title": "a", "body": "old"}, {"id": 2, "title": "b", "body": "keep"}], "log": []}
    after_wrong = {"records": [{"id": 1, "title": "a", "body": "old"}, {"id": 2, "title": "b", "body": "new"}],
                   "log": [{"seq": 1, "action": "update", "record_id": 2}]}
    ok, why = T.verify(t, before, after_wrong)
    assert not ok and "target not updated" in why
    after_ok = {"records": [{"id": 1, "title": "a", "body": "new"}, {"id": 2, "title": "b", "body": "keep"}],
                "log": [{"seq": 1, "action": "update", "record_id": 1}]}
    assert T.verify(t, before, after_ok) == (True, "record 1 updated")

"""Twin runs as its own process; HTTP register → login → create → state, reset, sid isolation."""

import httpx
import pytest

from sandtwin.infer import infer
from sandtwin.serve import start_flaskr, start_twin
from sandtwin.twin import compile_twin

REC = "examples/flaskr/recording"


@pytest.fixture(scope="module")
def twin(tmp_path_factory):
    d = tmp_path_factory.mktemp("twin")
    compile_twin(REC, infer(REC), d)
    srv = start_twin(d, data_dir=d / "data", log_dir=d)
    yield srv
    srv.stop()
    assert srv.proc.poll() is not None


def _client(srv, sid):
    return httpx.Client(base_url=srv.url, headers=srv.control_headers(sid), timeout=5.0, follow_redirects=False, trust_env=False)


def test_control_endpoints_need_the_token(twin):
    """Reward-hacking guard: the agent's browser has no control token, so it can't read state or reset."""
    with httpx.Client(base_url=twin.url, timeout=5.0, trust_env=False) as anon:
        assert anon.get("/__twin/state").status_code == 403
        assert anon.post("/__twin/reset", json={}).status_code == 403
        assert anon.post("/__twin/reset", json={}, headers={"X-Twin-Control": "guess"}).status_code == 403
        assert anon.get("/__twin/health").status_code == 200


def test_register_login_create_shows_in_state_and_page(twin):
    with _client(twin, "smoke1") as c:
        assert c.post("/__twin/reset", json={}).json()["ok"]
        r = c.post("/auth/register", data={"username": "ada", "password": "pw-123456"})
        assert r.status_code == 302 and r.headers["location"].endswith("/auth/login")
        r = c.post("/auth/login", data={"username": "ada", "password": "pw-123456"})
        assert r.status_code == 302 and "twin_user" in r.cookies
        r = c.post("/create", data={"title": "Hello twin", "body": "first body"})
        assert r.status_code == 302
        st = c.get("/__twin/state").json()
        assert [u["username"] for u in st["users"]] == ["ada"]
        assert st["records"][0]["title"] == "Hello twin" and st["records"][0]["author"] == "ada"
        assert [e["action"] for e in st["log"]] == ["register", "create"]
        assert "Hello twin" in c.get("/").text


def test_wrong_password_and_anon_create_are_refused(twin):
    with _client(twin, "smoke2") as c:
        c.post("/__twin/reset", json={"seed": {"users": [{"username": "bo", "password": "right-pass"}]}})
        assert c.post("/auth/login", data={"username": "bo", "password": "wrong"}).status_code == 400
        r = c.post("/create", data={"title": "x", "body": "y"})
        assert r.status_code == 302 and r.headers["location"].endswith("/auth/login")
        assert c.get("/__twin/state").json()["records"] == []


def test_sessions_are_isolated_and_reset_clears(twin):
    with _client(twin, "isoA") as a, _client(twin, "isoB") as b:
        a.post("/__twin/reset", json={"seed": {"records": [{"title": "A only", "body": "", "author": "x", "created": "2026-01-01"}]}})
        b.post("/__twin/reset", json={})
        assert len(a.get("/__twin/state").json()["records"]) == 1
        assert b.get("/__twin/state").json()["records"] == []
        a.post("/__twin/reset", json={})
        assert a.get("/__twin/state").json()["records"] == []


def test_bad_seed_rejected(twin):
    with _client(twin, "bad") as c:
        assert c.post("/__twin/reset", json={"seed": {"records": "nope"}}).status_code == 400


def test_flaskr_starts_and_stops_by_pid(tmp_path):
    srv = start_flaskr(tmp_path / "f.sqlite", log_dir=tmp_path)
    try:
        assert httpx.get(srv.url + "/auth/register", timeout=5, trust_env=False).status_code == 200
    finally:
        srv.stop()
    assert srv.proc.poll() is not None


def test_detail_page_is_bound_to_its_own_record(twin):
    """Regression: /2/update showed record 1's title and its Delete form posted to /1/delete."""
    with _client(twin, "detail") as c:
        c.post("/__twin/reset", json={"seed": {"users": [{"username": "ada", "password": "pw-123456"}], "records": [
            {"id": 1, "title": "First post", "body": "b1", "author": "ada", "created": "2026-01-01"},
            {"id": 2, "title": "Second post", "body": "b2", "author": "ada", "created": "2026-01-02"}]}})
        c.post("/auth/login", data={"username": "ada", "password": "pw-123456"})
        html = c.get("/2/update").text
        assert 'Edit "Second post"' in html and "First post" not in html
        assert 'action="/2/delete"' in html and "/1/delete" not in html
        assert c.post("/2/delete").status_code == 302
        assert [r["id"] for r in c.get("/__twin/state").json()["records"]] == [1]


def test_clock_freezes_created_date_and_is_validated(twin):
    with _client(twin, "clock") as c:
        assert c.post("/__twin/reset", json={"clock": "30-12-2026"}).status_code == 400
        c.post("/__twin/reset", json={"clock": "2026-12-30", "seed": {"users": [{"username": "ada", "password": "pw-123456"}]}})
        c.post("/auth/login", data={"username": "ada", "password": "pw-123456"})
        c.post("/create", data={"title": "dated", "body": "x"})
        assert c.get("/__twin/state").json()["records"][0]["created"] == "2026-12-30"


def test_unsafe_field_names_in_a_spec_are_refused(tmp_path):
    import json

    from sandtwin.twin import TwinStore, create_twin_app

    with pytest.raises(ValueError):
        TwinStore(tmp_path / "d", ["title", 'x" TEXT); DROP TABLE users; --'])
    d = tmp_path / "t"
    compile_twin(REC, infer(REC), d)
    spec = json.loads((d / "twinspec.json").read_text())
    spec["fields"].append("bad name")
    (d / "twinspec.json").write_text(json.dumps(spec))
    with pytest.raises(ValueError):
        create_twin_app(d)

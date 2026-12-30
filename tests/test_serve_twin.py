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
    return httpx.Client(base_url=srv.url, headers={"X-Twin-Sid": sid}, timeout=5.0, follow_redirects=False, trust_env=False)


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

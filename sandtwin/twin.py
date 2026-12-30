"""Compile a TwinSpec into a runnable twin: page templates + a stand-in FastAPI/SQLite backend.

The twin is resettable (``POST /__twin/reset``), observable (``GET /__twin/state`` returns every row
and a mutation log), and isolated per session id (``X-Twin-Sid`` header, ``__sid`` query, or cookie),
so parallel agent episodes never see each other's data.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup, NavigableString, Tag
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from jinja2 import Environment

from .infer import TwinSpec, norm_route, route_id, select_path, sig, text_nodes
from .workflow import Recording

LB, RB = "\x00LB\x00", "\x00RB\x00"
SLOT = re.compile(r"⟦(\w+)⟧")
SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")  # column names come from a recording: allow-list them


def check_identifiers(names) -> None:  # noqa: ANN001
    bad = [n for n in names if not IDENT_RE.match(str(n))]
    if bad:
        raise ValueError(f"unsafe field names in twin spec: {bad!r}")


def _escape_braces(soup: BeautifulSoup) -> None:
    for t in soup.find_all(string=True):
        if "{" in t or "}" in t:
            t.replace_with(NavigableString(str(t).replace("{", LB).replace("}", RB)))
    for el in soup.find_all(True):
        for k, v in list(el.attrs.items()):
            if isinstance(v, str) and ("{" in v or "}" in v):
                el[k] = v.replace("{", LB).replace("}", RB)


def _finish(html: str, slot_var: str = "r") -> str:
    html = SLOT.sub(lambda m: "{{ " + slot_var + "." + m.group(1) + " }}", html)
    return html.replace(LB, "{{ '{' }}").replace(RB, "{{ '}' }}")


def _prefix_links(soup: BeautifulSoup) -> None:
    for el in soup.find_all(True):
        for attr in ("href", "action", "src", "formaction"):
            v = el.get(attr)
            if isinstance(v, str) and v.startswith("/") and not v.startswith("//"):
                el[attr] = "⟪P⟫" + v


def page_key(route: str, authed: bool) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", route).strip("_") or "root"
    return f"{slug}.{'auth' if authed else 'anon'}"


def _slot_detail(soup: BeautifulSoup, rid: int, prefill: dict[str, str]) -> None:
    """On a per-record page (route with {id}), the snapshot hard-codes ONE record: its id in links and
    form actions, and its field values in headings. Turn both into slots so /2/update shows record 2
    and its Delete form posts to /2/delete (found by the replay: the twin deleted the wrong record)."""
    id_re = re.compile(rf"(?<=/){rid}(?=/|$|\?|#)")
    for el in soup.find_all(True):
        for attr in ("href", "action", "formaction"):
            v = el.get(attr)
            if isinstance(v, str) and id_re.search(v):
                el[attr] = id_re.sub("⟦id⟧", v)
    values: dict[str, str] = {}
    for path, fld in prefill.items():
        el = select_path(soup, path)
        if el is None:
            continue
        v = el.get_text() if el.name == "textarea" else (el.get("value") or "")
        if len(v.strip()) >= 3:
            values[fld] = v
    for t in text_nodes(soup):
        if t.parent is not None and t.parent.name in ("textarea", "option", "title"):
            continue
        new = str(t)
        for fld, v in sorted(values.items(), key=lambda kv: -len(kv[1])):
            if v in new:
                new = new.replace(v, f"⟦{fld}⟧")
        if new != str(t):
            t.replace_with(NavigableString(new))


def _replay_dialogs(soup: BeautifulSoup, rec, route: str) -> None:  # noqa: ANN001 - workflow.Recording
    """A confirm() the recording saw (recorder logs every dialog) is re-emitted on the same control in the twin.

    Snapshots are script-free, so without this the twin's Delete button acts at once where the real one asks first —
    a difference found by the twin-vs-real agent study (an agent that dismisses the dialog deletes on the twin only)."""
    import ast

    for st in rec.steps:
        if norm_route(st.url_before) != route:
            continue
        evs = st.events if isinstance(st.events, list) else (ast.literal_eval(st.events) if st.events else [])
        texts = [e.get("text", "") for e in evs if isinstance(e, dict) and e.get("type") == "dialog"]
        if not texts or not st.selector:
            continue
        try:
            el = soup.select_one(st.selector)
        except Exception:  # noqa: BLE001 - recorder selectors may use Playwright-only syntax
            el = None
        if el is not None:
            el["onclick"] = "return confirm(" + json.dumps(texts[0][:120]) + ");"


def compile_twin(rec_dir: str | Path, spec: TwinSpec, out_dir: str | Path) -> Path:
    rec_dir, out = Path(rec_dir), Path(out_dir)
    (out / "templates").mkdir(parents=True, exist_ok=True)
    tpl = spec.items
    rec = Recording.load(rec_dir / "recording.json")
    for pv in spec.pages:
        soup = BeautifulSoup((rec_dir / pv.dom_file).read_text(), "html.parser")
        _escape_braces(soup)
        if "{id}" in pv.route:
            rid = route_id(rec.steps[pv.step].url_after)
            if rid is not None:
                _slot_detail(soup, rid, spec.edit_prefill.get(pv.route, {}))
        loop_html = ""
        if tpl and pv.route == tpl.route:
            par = select_path(soup, tpl.container_path)
            if par is not None:
                kids = [c for c in par.children if isinstance(c, Tag)]
                items = [c for c in kids if sig(c) == tpl.item_sig]
                marker = soup.new_string("⟪LOOP⟫")
                if items:
                    items[0].insert_before(marker)
                else:
                    par.append(marker)
                pos = [k for k, c in enumerate(kids) if sig(c) == tpl.item_sig]
                for a, b in zip(pos, pos[1:]):
                    for c in kids[a + 1:b]:
                        if c.name == tpl.separator:
                            c.decompose()
                for it in items:
                    it.decompose()
                item_soup = BeautifulSoup(tpl.html, "html.parser")
                _escape_braces(item_soup)
                _prefix_links(item_soup)
                sep = f"<{tpl.separator}>" if tpl.separator else ""
                loop_html = ("{% for r in records %}" + _finish(str(item_soup)) +
                             ("{% if not loop.last %}" + sep + "{% endif %}" if sep else "") + "{% endfor %}")
        if spec.login_username:
            for t in text_nodes(soup):
                if t.strip() == spec.login_username:
                    t.replace_with(NavigableString(str(t).replace(spec.login_username, "⟪USER⟫")))
        for path, fld in spec.edit_prefill.get(pv.route, {}).items():
            el = select_path(soup, path)
            if el is None:
                continue
            if el.name == "textarea":
                el.string = f"⟦{fld}⟧"
            else:
                el["value"] = f"⟦{fld}⟧"
        _replay_dialogs(soup, rec, pv.route)
        for fl in soup.select(".flash"):
            fl.decompose()
        hdr = soup.find("header")
        flash_marker = soup.new_string("⟪FLASH⟫")
        if hdr is not None:
            hdr.insert_after(flash_marker)
        elif soup.body is not None:
            soup.body.insert(0, flash_marker)
        _prefix_links(soup)
        html = _finish(str(soup), slot_var="rec")
        html = html.replace("⟪LOOP⟫", loop_html).replace("⟪USER⟫", "{{ user }}").replace("⟪P⟫", "{{ P }}")
        html = html.replace("⟪FLASH⟫", '{% for m in flashes %}<div class="flash">{{ m }}</div>{% endfor %}')
        (out / "templates" / f"{page_key(pv.route, pv.authed)}.html.j2").write_text(html)
    (out / "twinspec.json").write_text(spec.to_json())
    return out


# --------------------------------------------------------------------------- runtime


class TwinStore:
    """One SQLite database per session id; thread-safe for the small twin workloads."""

    def __init__(self, data_dir: Path, fields: list[str]) -> None:
        self.dir = data_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        check_identifiers(fields)
        self.fields = [f for f in fields if f != "id"]
        self.lock = threading.Lock()

    def _path(self, sid: str) -> Path:
        if not SID_RE.match(sid):
            raise ValueError("bad sid")
        return self.dir / f"{sid}.db"

    def conn(self, sid: str) -> sqlite3.Connection:
        p = self._path(sid)
        self.dir.mkdir(parents=True, exist_ok=True)
        fresh = not p.exists()
        c = sqlite3.connect(p, check_same_thread=False)
        c.row_factory = sqlite3.Row
        if fresh:
            self._schema(c)
        return c

    def _schema(self, c: sqlite3.Connection) -> None:
        cols = ", ".join(f'"{f}" TEXT' for f in self.fields)
        c.executescript(
            f"""
            CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS records (id INTEGER PRIMARY KEY AUTOINCREMENT{', ' + cols if cols else ''});
            CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE IF NOT EXISTS log (seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, action TEXT, record_id INTEGER, before TEXT, after TEXT);
            """
        )
        c.commit()

    def reset(self, sid: str, seed: dict[str, Any] | None = None, clock: str | None = None) -> None:
        with self.lock:
            p = self._path(sid)
            if p.exists():
                p.unlink()
            c = self.conn(sid)
            seed = seed or {}
            if clock:
                c.execute("INSERT INTO meta (k, v) VALUES ('clock', ?)", (clock,))
            for u in seed.get("users", []):
                c.execute("INSERT INTO users (username, password_hash) VALUES (?, ?)", (u["username"], _hash(u["password"])))
            for r in seed.get("records", []):
                cols = [f for f in self.fields if f in r]
                if "id" in r:
                    c.execute(f'INSERT INTO records (id{"".join(", " + chr(34) + f + chr(34) for f in cols)}) VALUES (?{", ?" * len(cols)})',  # nosec B608 - cols allow-listed by IDENT_RE, values bound
                              [r["id"], *[str(r[f]) for f in cols]])
                else:
                    c.execute(f'INSERT INTO records ({", ".join(chr(34) + f + chr(34) for f in cols)}) VALUES ({", ".join("?" * len(cols))})',  # nosec B608
                              [str(r[f]) for f in cols])
            c.commit()
            c.close()

    def state(self, sid: str) -> dict[str, Any]:
        c = self.conn(sid)
        try:
            return {
                "users": [{"id": r["id"], "username": r["username"]} for r in c.execute("SELECT id, username FROM users ORDER BY id")],
                "records": [dict(r) for r in c.execute("SELECT * FROM records ORDER BY id")],
                "log": [dict(r) for r in c.execute("SELECT * FROM log ORDER BY seq")],
            }
        finally:
            c.close()


def _hash(pw: str) -> str:
    return hashlib.sha256(("sandtwin:" + pw).encode()).hexdigest()


def route_regex(route: str) -> re.Pattern[str]:
    return re.compile("^" + re.escape(route).replace(re.escape("{id}"), r"(?P<id>\d+)") + "$")


def create_twin_app(twin_dir: str | Path, data_dir: str | Path | None = None, prefix: str = "", secret: str | None = None,
                    control_token: str | None = None):
    """FastAPI app serving one twin. ``prefix`` is the mount path when several twins share a host.

    ``control_token``: when set, ``/__twin/state`` and ``/__twin/reset`` require header ``X-Twin-Control``.
    The agent's browser never has it, so an agent cannot peek at the verifier's state or reset its way
    to a pass (reward-hacking guard)."""
    twin_dir = Path(twin_dir)
    spec = TwinSpec.from_json((twin_dir / "twinspec.json").read_text())
    check_identifiers([*spec.fields, *(k for s in spec.submissions for k in s.field_map), spec.username_field, spec.secret_field])
    store = TwinStore(Path(data_dir or (twin_dir / "data")), spec.fields)
    env = Environment(autoescape=True)
    templates: dict[str, Any] = {}
    for p in (twin_dir / "templates").glob("*.html.j2"):
        templates[p.name[: -len(".html.j2")]] = env.from_string(p.read_text())
    secret_key = (secret or secrets.token_hex(16)).encode()
    routes = sorted({pv.route for pv in spec.pages}, key=lambda r: (r.count("{"), r))
    variants = {(pv.route, pv.authed) for pv in spec.pages}
    login_route = next((s.page_route for s in spec.submissions if s.kind == "login"), None)
    order_desc = bool(spec.items and spec.items.order == "prepend")

    app = FastAPI(title=f"Sandtwin twin: {spec.app}", docs_url=None, redoc_url=None, openapi_url=None)

    def sign(v: str) -> str:
        return v + "." + hmac.new(secret_key, v.encode(), hashlib.sha256).hexdigest()[:32]

    def unsign(v: str | None) -> str | None:
        if not v or "." not in v:
            return None
        val, mac = v.rsplit(".", 1)
        good = hmac.new(secret_key, val.encode(), hashlib.sha256).hexdigest()[:32]
        return val if hmac.compare_digest(mac, good) else None

    def sid_of(req: Request) -> str:
        sid = req.headers.get("x-twin-sid") or req.query_params.get("__sid") or req.cookies.get("twin_sid") or "default"
        return sid if SID_RE.match(sid) else "default"

    def user_of(req: Request, sid: str) -> str | None:
        v = unsign(req.cookies.get("twin_user"))
        if not v or "|" not in v:
            return None
        s, u = v.split("|", 1)
        return u if s == sid else None

    def match(path: str) -> tuple[str, dict[str, str]] | None:
        for r in routes:
            m = route_regex(r).match(path)
            if m:
                return r, m.groupdict()
        return None

    def render(route: str, authed: bool, ctx: dict[str, Any], status: int = 200) -> Response:
        key = page_key(route, authed if (route, authed) in variants else not authed)
        html = templates[key].render(P=prefix, **ctx)
        return HTMLResponse(html, status_code=status)

    def with_sid(resp: Response, sid: str) -> Response:
        resp.set_cookie("twin_sid", sid, httponly=True, samesite="lax", path="/")
        return resp

    @app.get("/__twin/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "app": spec.app, "entity": spec.entity, "fields": spec.fields}

    def control_ok(req: Request) -> bool:
        if not control_token:
            return True
        return hmac.compare_digest(req.headers.get("x-twin-control", ""), control_token)

    @app.get("/__twin/state")
    def state(request: Request) -> JSONResponse:
        if not control_ok(request):
            return JSONResponse({"error": "control token required"}, status_code=403)
        return JSONResponse(store.state(sid_of(request)))

    @app.post("/__twin/reset")
    async def reset(request: Request) -> JSONResponse:
        if not control_ok(request):
            return JSONResponse({"error": "control token required"}, status_code=403)
        sid = sid_of(request)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001 - empty body means "empty seed"
            body = {}
        if not isinstance(body, dict):
            return JSONResponse({"error": "seed must be an object"}, status_code=400)
        seed = body.get("seed") or {}
        if not isinstance(seed, dict) or not all(isinstance(seed.get(k, []), list) for k in ("users", "records")):
            return JSONResponse({"error": "seed.users and seed.records must be lists"}, status_code=400)
        if len(seed.get("records", [])) > 500 or len(seed.get("users", [])) > 100:
            return JSONResponse({"error": "seed too large"}, status_code=413)
        clock = body.get("clock")
        if clock is not None and not (isinstance(clock, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", clock)):
            return JSONResponse({"error": "clock must be YYYY-MM-DD"}, status_code=400)
        store.reset(sid, seed, clock)
        return with_sid(JSONResponse({"ok": True, "sid": sid}), sid)

    @app.api_route("/{path:path}", methods=["GET", "POST"])
    async def page(path: str, request: Request) -> Response:
        path = "/" + path
        sid = sid_of(request)
        user = user_of(request, sid)
        m = match(path)
        if request.method == "GET" and path.endswith("/logout"):
            resp = RedirectResponse(prefix + "/", status_code=302)
            resp.delete_cookie("twin_user", path="/")
            return with_sid(resp, sid)
        if m is None and request.method == "GET":
            return with_sid(HTMLResponse("<!doctype html><title>404</title><h1>Not Found</h1>", status_code=404), sid)
        conn = store.conn(sid)
        try:
            if request.method == "POST":
                return with_sid(await handle_post(path, request, sid, user, conn), sid)
            route, params = m
            authed_only = (route, True) in variants and (route, False) not in variants
            if authed_only and not user and login_route:
                return with_sid(RedirectResponse(prefix + login_route, status_code=302), sid)
            ctx: dict[str, Any] = {"user": user or "", "flashes": []}
            ctx["records"] = [dict(r) for r in conn.execute(f"SELECT * FROM records ORDER BY id {'DESC' if order_desc else 'ASC'}")]  # nosec B608 - constant
            if "id" in params:
                row = conn.execute("SELECT * FROM records WHERE id = ?", (int(params["id"]),)).fetchone()
                if row is None:
                    return with_sid(HTMLResponse("<!doctype html><title>404</title><h1>Not Found</h1>", status_code=404), sid)
                ctx["rec"] = dict(row)
            return with_sid(render(route, bool(user), ctx), sid)
        finally:
            conn.close()

    async def handle_post(path: str, request: Request, sid: str, user: str | None, conn: sqlite3.Connection) -> Response:
        form = dict(await request.form())
        for k, v in form.items():
            if not isinstance(v, str) or len(v) > 20_000:
                return HTMLResponse("bad field", status_code=400)
        sub = None
        params: dict[str, str] = {}
        for s in spec.submissions:
            mm = route_regex(s.route).match(path)
            if mm and s.method == "POST":
                sub, params = s, mm.groupdict()
                break
        if sub is None:
            return HTMLResponse("<!doctype html><title>405</title><h1>Method Not Allowed</h1>", status_code=405)
        redirect = prefix + (sub.redirect_route if "{" not in sub.redirect_route else "/")
        now = time.time()
        if sub.kind == "register":
            uname, pw = form.get(spec.username_field, ""), form.get(spec.secret_field, "")
            if not uname or not pw:
                return render(sub.page_route, False, {"user": "", "flashes": ["Username and password are required."], "records": []}, 400)
            try:
                conn.execute("INSERT INTO users (username, password_hash) VALUES (?, ?)", (uname, _hash(pw)))
            except sqlite3.IntegrityError:
                return render(sub.page_route, False, {"user": "", "flashes": [f"User {uname} is already registered."], "records": []}, 400)
            conn.execute("INSERT INTO log (ts, action, record_id, before, after) VALUES (?, 'register', NULL, NULL, ?)", (now, json.dumps({"username": uname})))
            conn.commit()
            return RedirectResponse(redirect, status_code=302)
        if sub.kind == "login":
            uname, pw = form.get(spec.username_field, ""), form.get(spec.secret_field, "")
            row = conn.execute("SELECT password_hash FROM users WHERE username = ?", (uname,)).fetchone()
            if row is None or not hmac.compare_digest(row["password_hash"], _hash(pw)):
                return render(sub.page_route, False, {"user": "", "flashes": ["Incorrect username or password."], "records": []}, 400)
            resp = RedirectResponse(redirect, status_code=302)
            resp.set_cookie("twin_user", sign(f"{sid}|{uname}"), httponly=True, samesite="lax", path="/")
            return resp
        if user is None:
            return RedirectResponse(prefix + (login_route or "/"), status_code=302)
        if sub.kind == "create":
            vals = {f: form.get(f, "") for f in sub.field_map}
            frozen = conn.execute("SELECT v FROM meta WHERE k = 'clock'").fetchone()
            vals.update({"author": user, "created": frozen["v"] if frozen else date.today().isoformat()})
            cols = [f for f in store.fields if f in vals]
            cur = conn.execute(f'INSERT INTO records ({", ".join(chr(34) + c + chr(34) for c in cols)}) VALUES ({", ".join("?" * len(cols))})',  # nosec B608
                               [vals[c] for c in cols])
            conn.execute("INSERT INTO log (ts, action, record_id, before, after) VALUES (?, 'create', ?, NULL, ?)", (now, cur.lastrowid, json.dumps(vals)))
            conn.commit()
            return RedirectResponse(redirect, status_code=302)
        rid = int(params.get("id", "0") or 0)
        row = conn.execute("SELECT * FROM records WHERE id = ?", (rid,)).fetchone()
        if row is None:
            return HTMLResponse("<!doctype html><title>404</title><h1>Not Found</h1>", status_code=404)
        if row["author"] is not None and "author" in store.fields and row["author"] != user:
            return HTMLResponse("<!doctype html><title>403</title><h1>Forbidden</h1>", status_code=403)
        before = dict(row)
        if sub.kind == "update":
            vals = {f: form.get(f, "") for f in sub.field_map if f in store.fields}
            if not vals:
                return HTMLResponse("<!doctype html><title>400</title><h1>Nothing to update</h1>", status_code=400)
            sets = ", ".join(f'"{c}" = ?' for c in vals)
            conn.execute(f"UPDATE records SET {sets} WHERE id = ?", [*vals.values(), rid])  # nosec B608 - cols ⊆ allow-listed store.fields
            after = dict(conn.execute("SELECT * FROM records WHERE id = ?", (rid,)).fetchone())
            conn.execute("INSERT INTO log (ts, action, record_id, before, after) VALUES (?, 'update', ?, ?, ?)", (now, rid, json.dumps(before), json.dumps(after)))
        elif sub.kind == "delete":
            conn.execute("DELETE FROM records WHERE id = ?", (rid,))
            conn.execute("INSERT INTO log (ts, action, record_id, before, after) VALUES (?, 'delete', ?, ?, NULL)", (now, rid, json.dumps(before)))
        else:
            return HTMLResponse("<!doctype html><title>501</title><h1>Unknown action</h1>", status_code=501)
        conn.commit()
        return RedirectResponse(redirect, status_code=302)

    app.state.store = store
    app.state.spec = spec
    return app

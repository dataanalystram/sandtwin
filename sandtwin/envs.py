"""Where an agent episode runs: the twin, or the REAL app it was built from.

Both expose the same out-of-band interface, so one agent and one verifier score both sides of a transfer study:
- ``reset(task)``  → load the task's seed, return the state before the episode
- ``state()``      → read the state after the episode ({"records", "users", "log"})
- ``browser_headers()`` / ``url``

The twin keeps a real mutation log. Real Flaskr has none, so ``RealFlaskrEnv`` DERIVES the log from a row diff
against the reset snapshot (create / update / delete per id) and marks it ``log_source: derived-from-row-diff``.
The verifier itself is unchanged (``verifier_core.verify_state``).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import httpx


class TwinEnv:
    def __init__(self, srv, sid: str) -> None:  # noqa: ANN001 - serve.Server
        self.srv, self.sid, self.url = srv, sid, srv.url

    def browser_headers(self) -> dict[str, str]:
        return {"X-Twin-Sid": self.sid}

    def reset(self, task) -> dict[str, Any]:  # noqa: ANN001 - tasks.Task
        with httpx.Client(base_url=self.url, headers=self.srv.control_headers(self.sid), timeout=10, trust_env=False) as c:
            c.post("/__twin/reset", json={"seed": task.seed, "clock": task.clock}).raise_for_status()
            return c.get("/__twin/state").json()

    def state(self) -> dict[str, Any]:
        with httpx.Client(base_url=self.url, headers=self.srv.control_headers(self.sid), timeout=10, trust_env=False) as c:
            return c.get("/__twin/state").json()


class RealFlaskrEnv:
    """The real Flaskr app (vendored, unmodified) with its SQLite file read and seeded out of band."""

    def __init__(self, srv, db: str | Path) -> None:  # noqa: ANN001 - serve.Server
        self.srv, self.db, self.url = srv, Path(db), srv.url
        self._snap: dict[int, dict[str, Any]] = {}

    def browser_headers(self) -> dict[str, str]:
        return {}

    def _rows(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        con = sqlite3.connect(self.db)
        try:
            recs = [{"id": r[0], "title": r[1], "body": r[2], "author": r[3], "created": str(r[4])[:10]}
                    for r in con.execute("SELECT p.id, p.title, p.body, u.username, p.created FROM post p JOIN user u ON u.id = p.author_id ORDER BY p.id")]
            users = [{"username": r[0]} for r in con.execute("SELECT username FROM user ORDER BY id")]
        finally:
            con.close()
        return recs, users

    def reset(self, task) -> dict[str, Any]:  # noqa: ANN001 - tasks.Task
        from werkzeug.security import generate_password_hash

        con = sqlite3.connect(self.db)
        try:
            con.execute("DELETE FROM post")
            con.execute("DELETE FROM user")
            con.execute("DELETE FROM sqlite_sequence")
            ids = {}
            for u in task.seed["users"]:
                cur = con.execute("INSERT INTO user (username, password) VALUES (?, ?)", (u["username"], generate_password_hash(u["password"])))
                ids[u["username"]] = cur.lastrowid
            for r in task.seed["records"]:
                con.execute("INSERT INTO post (id, author_id, created, title, body) VALUES (?, ?, ?, ?, ?)",
                            (r["id"], ids[r["author"]], r.get("created", "2026-12-01") + " 09:00:00", r["title"], r["body"]))
            con.commit()
        finally:
            con.close()
        recs, users = self._rows()
        self._snap = {r["id"]: r for r in recs}
        return {"records": recs, "users": users, "log": [], "log_source": "derived-from-row-diff"}

    def state(self) -> dict[str, Any]:
        recs, users = self._rows()
        now = {r["id"]: r for r in recs}
        log, seq = [], 0
        for i in sorted(set(now) | set(self._snap)):
            action = "create" if i not in self._snap else "delete" if i not in now else "update" if now[i] != self._snap[i] else ""
            if action:
                seq += 1
                log.append({"seq": seq, "action": action, "record_id": i})
        return {"records": recs, "users": users, "log": log, "log_source": "derived-from-row-diff"}

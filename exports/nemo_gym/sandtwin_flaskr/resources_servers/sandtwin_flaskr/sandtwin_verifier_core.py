"""Sandtwin state verifier — pure, stdlib only.

This file is the single source of truth for task scoring. ``sandtwin.tasks.verify`` calls it, and the
NeMo Gym export copies it VERBATIM into the resources server, so the exported environment scores
exactly like the tested one. It never looks at what the agent said, only at backend state.
"""

from __future__ import annotations

from typing import Any


def _by_id(rows: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    return {int(r["id"]): r for r in rows}


def verify_state(kind: str, exp: dict[str, Any], before: dict[str, Any], after: dict[str, Any]) -> tuple[bool, str]:
    """Pure function of (task kind, expectation, state before, state after). Returns (passed, reason)."""
    b, a = _by_id(before["records"]), _by_id(after["records"])
    last_seq = max((e["seq"] for e in before.get("log", [])), default=0)
    new_log = [e for e in after.get("log", []) if e["seq"] > last_seq]
    fields = exp.get("fields", {})

    if kind == "create":
        new_ids = sorted(set(a) - set(b))
        if not new_ids:
            return False, "no new record was created"
        if len(new_ids) > 1:
            return False, f"{len(new_ids)} records created, expected exactly 1"
        rec = a[new_ids[0]]
        bad = {k: (rec.get(k), v) for k, v in fields.items() if rec.get(k) != v}
        if bad:
            return False, "new record has wrong values: " + ", ".join(f"{k}={got!r} (want {want!r})" for k, (got, want) in bad.items())
        if exp.get("author") and rec.get("author") != exp["author"]:
            return False, f"new record author {rec.get('author')!r}, want {exp['author']!r}"
        changed = [i for i in b if a.get(i) != b[i]]
        if changed:
            return False, f"other records changed or removed: {changed}"
        if not any(e["action"] == "create" and e["record_id"] == new_ids[0] for e in new_log):
            return False, "no create in the mutation log for this episode"
        return True, f"record {new_ids[0]} created with the requested values"

    target = int(exp["target_id"])
    if kind == "update":
        if target not in a:
            return False, f"target record {target} is gone"
        bad = {k: (a[target].get(k), v) for k, v in fields.items() if a[target].get(k) != v}
        if bad:
            return False, "target not updated: " + ", ".join(f"{k}={got!r} (want {want!r})" for k, (got, want) in bad.items())
        others = [i for i in b if i != target and a.get(i) != b[i]]
        if others or set(a) != set(b):
            return False, f"other records changed, added or removed: {others or sorted(set(a) ^ set(b))}"
        if not any(e["action"] == "update" and e["record_id"] == target for e in new_log):
            return False, "no update in the mutation log for this episode"
        return True, f"record {target} updated"

    if kind == "delete":
        if target in a:
            return False, f"target record {target} still exists"
        others = [i for i in b if i != target and a.get(i) != b[i]]
        if others or set(a) - set(b):
            return False, f"other records changed, added or removed: {others or sorted(set(a) - set(b))}"
        return True, f"record {target} deleted"
    return False, f"unknown task kind {kind!r}"

"""Tasks + state checkers on the Memos SPA twin, a soundness gate, and mutation testing of checker strength.

The Memos twin's state is protobuf leaves with field NUMBERS, not names (no .proto files). The checker learns
which field holds a memo's text from the seed itself: the field whose value is the typed seed text. Each
checker is a list of named clauses; a task ships only if the oracle passes and the no-op and every typed
fake (ui_only, near_miss, wrong_target, duplicate, collateral, stale) fail.

Check strength (mutation testing, after Screen2Bench's "check strength"): each mutant drops or weakens ONE
clause; a mutant is KILLED if some recorded episode is then misjudged (a fake passes or the oracle fails).
strength = killed / mutants. A surviving mutant names a clause no episode exercises.

Episodes drive the twin in Chromium (no control token in the browser); state is read out of band.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx

USER, PASSWORD = "radia", "perlman-spanning-1985"
SEED = ["Order more printer paper.", "Draft the release notes.", "Return the library books."]  # page shows newest first


@dataclass
class MemoTask:
    id: str
    kind: str                 # create | update | delete
    instruction: str
    target: str = ""          # seed text of the memo to change (update/delete)
    text: str = ""            # new text (create/update)
    tags: list[str] = field(default_factory=list)


TASKS = [
    MemoTask("memos-create-0", "create", 'Write a new memo that says exactly "Book the venue for the offsite."', text="Book the venue for the offsite."),
    MemoTask("memos-update-0", "update", f'Edit the memo "{SEED[1]}" so it says exactly "Draft the release notes and the changelog."',
             target=SEED[1], text="Draft the release notes and the changelog."),
    MemoTask("memos-delete-0", "delete", f'Delete the memo "{SEED[2]}" and leave the others alone.', target=SEED[2]),
]

# ------------------------------------------------------------------------------------------- state helpers


def memos(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(r.get("1")): r for r in state.get("collections", {}).get("memos", [])}


def text_field(state: dict[str, Any], seed_texts: list[str]) -> str | None:
    """Learn the content field number: the lowest-numbered field whose value (stripped) is a seed text."""
    cands: set[str] | None = None
    for r in memos(state).values():
        hits = {k for k, v in r.items() if isinstance(v, str) and v.strip() in seed_texts}
        cands = hits if cands is None else cands & hits
    return min(cands, key=int) if cands else None


def content(r: dict[str, Any], tf: str) -> str:
    return str(r.get(tf, "")).strip()


# ------------------------------------------------------------------------------------------- checker clauses
Clause = Callable[[MemoTask, dict, dict, str], tuple[bool, str]]


def _new(b: dict, a: dict) -> list[str]:
    return sorted(set(a) - set(b))


def _target(task: MemoTask, b: dict, tf: str) -> str | None:
    return next((n for n, r in b.items() if content(r, tf) == task.target), None)


def c_one_new(t, b, a, tf):  # noqa: ANN001, ANN201
    n = _new(b, a)
    return len(n) == 1, f"{len(n)} new memos (want exactly 1)"


def c_new_text_exact(t, b, a, tf):  # noqa: ANN001, ANN201
    n = _new(b, a)
    return bool(n) and all(content(a[x], tf) == t.text for x in n), "new memo text differs from the requested text"


def c_creator(t, b, a, tf):  # noqa: ANN001, ANN201
    n = _new(b, a)
    return bool(n) and all(a[x].get("2") == f"users/{USER}" for x in n), "new memo has the wrong creator"


def c_others_unchanged(t, b, a, tf):  # noqa: ANN001, ANN201
    tgt = _target(t, b, tf)
    bad = [n for n in b if n != tgt and a.get(n) != b[n]]
    return not bad, f"other memos changed or removed: {len(bad)}"


def c_no_new(t, b, a, tf):  # noqa: ANN001, ANN201
    return not _new(b, a), "unexpected new memo"


def c_target_exists(t, b, a, tf):  # noqa: ANN001, ANN201
    tgt = _target(t, b, tf)
    return tgt is not None and tgt in a, "target memo is gone"


def c_target_text_exact(t, b, a, tf):  # noqa: ANN001, ANN201
    tgt = _target(t, b, tf)
    return tgt in a and content(a[tgt], tf) == t.text, "target text differs from the requested text"


def c_target_gone(t, b, a, tf):  # noqa: ANN001, ANN201
    tgt = _target(t, b, tf)
    return tgt is not None and tgt not in a, "target memo still exists"


CHECKER: dict[str, list[tuple[str, Clause]]] = {
    "create": [("one_new", c_one_new), ("new_text_exact", c_new_text_exact), ("creator", c_creator), ("others_unchanged", c_others_unchanged)],
    "update": [("target_exists", c_target_exists), ("target_text_exact", c_target_text_exact), ("others_unchanged", c_others_unchanged),
               ("no_new", c_no_new)],
    "delete": [("target_gone", c_target_gone), ("others_unchanged", c_others_unchanged), ("no_new", c_no_new)],
}


def check(task: MemoTask, before: dict, after: dict, clauses: list[tuple[str, Clause]] | None = None) -> tuple[bool, str]:
    b, a = memos(before), memos(after)
    tf = text_field(before, SEED + [task.text]) or "4"
    for name, fn in clauses if clauses is not None else CHECKER[task.kind]:
        ok, why = fn(task, b, a, tf)
        if not ok:
            return False, f"{name}: {why}"
    return True, "all clauses hold"


def mutants(kind: str) -> list[tuple[str, list[tuple[str, Clause]]]]:
    """Drop-one-clause mutants, plus weakened text comparisons (prefix match) and count (>= 1)."""
    base = CHECKER[kind]
    out = [(f"drop:{n}", [c for c in base if c[0] != n]) for n, _ in base]

    def prefix_text(t, b, a, tf):  # noqa: ANN001, ANN202
        n = _new(b, a) if kind == "create" else [_target(t, b, tf)]
        return any(x in a and content(a[x], tf)[:12] == t.text[:12] for x in n if x), "prefix"

    def at_least_one(t, b, a, tf):  # noqa: ANN001, ANN202
        return len(_new(b, a)) >= 1, ">=1"

    for n, _ in base:
        if n in ("new_text_exact", "target_text_exact"):
            out.append((f"weaken:{n}->prefix12", [(n, prefix_text) if c[0] == n else c for c in base]))
        if n == "one_new":
            out.append(("weaken:one_new->at_least_one", [(n, at_least_one) if c[0] == n else c for c in base]))
    return out


# ------------------------------------------------------------------------------------------- browser actors
MORE = 'button[aria-label="More"]'


def _signup(p) -> None:  # noqa: ANN001
    p.fill('input[type="text"]', USER)
    p.fill('input[type="password"]', PASSWORD)
    p.click('button[type="submit"]')
    try:
        p.click('[role="dialog"] button:has-text("Skip")', timeout=6000)
    except Exception:  # noqa: BLE001 - the guide may not show
        pass


def _write(p, text: str) -> None:  # noqa: ANN001
    p.locator(".memo-editor-root").first.click()
    p.locator(".memo-editor-root").first.fill(text)
    p.locator('button:has-text("Save")').first.click()
    p.wait_for_timeout(700)


def _index_of(target: str, seed: list[str]) -> int:
    return list(reversed(seed)).index(target)  # newest first on the page


def _edit(p, idx: int, text: str, save: bool = True) -> None:  # noqa: ANN001
    p.locator(MORE).nth(idx).click()
    p.locator('[role="menuitem"]:has-text("Edit")').click()
    p.locator(".memo-editor-root").nth(1).fill(text)
    p.locator('button:has-text("Update")' if save else 'button:has-text("Cancel")').first.click()
    p.wait_for_timeout(700)


def _delete(p, idx: int, confirm: bool = True) -> None:  # noqa: ANN001
    p.locator(MORE).nth(idx).click()
    p.locator('[role="menuitem"]:has-text("Delete")').click()
    p.locator('[role="dialog"] button:has-text("Delete"), [role="alertdialog"] button:has-text("Delete")' if confirm
              else '[role="dialog"] button:has-text("Cancel"), [role="alertdialog"] button:has-text("Cancel")').last.click()
    p.wait_for_timeout(700)


def act(p, task: MemoTask, actor: str, seed: list[str]) -> None:  # noqa: ANN001, C901
    k = task.kind
    other = next(s for s in seed if s != task.target)
    if actor == "noop" or actor == "stale":
        return
    if k == "create":
        if actor == "oracle":
            _write(p, task.text)
        elif actor == "ui_only":
            p.locator(".memo-editor-root").first.fill(task.text)  # typed, never saved
        elif actor == "near_miss":
            _write(p, task.text.rstrip("."))
        elif actor == "duplicate":
            _write(p, task.text)
            _write(p, task.text)
        elif actor == "collateral":
            _write(p, task.text)
            _delete(p, 1)
        return
    i = _index_of(task.target, seed)
    j = _index_of(other, seed)
    if k == "update":
        if actor == "oracle":
            _edit(p, i, task.text)
        elif actor == "ui_only":
            _edit(p, i, task.text, save=False)
        elif actor == "near_miss":
            _edit(p, i, task.text.rstrip("."))
        elif actor == "wrong_target":
            _edit(p, j, task.text)
        elif actor == "collateral":
            _edit(p, i, task.text)
            _delete(p, j)
        return
    if actor == "oracle":
        _delete(p, i)
    elif actor == "ui_only":
        _delete(p, i, confirm=False)
    elif actor == "wrong_target":
        _delete(p, j)
    elif actor == "collateral":
        _delete(p, i)
        _delete(p, 0 if j > i else j)  # after the first delete the list shifts


FAKES = {"create": ["ui_only", "near_miss", "duplicate", "collateral", "stale"],
         "update": ["ui_only", "near_miss", "wrong_target", "collateral"],
         "delete": ["ui_only", "wrong_target", "collateral"]}


def episode(srv, browser, task: MemoTask, actor: str) -> dict[str, Any]:  # noqa: ANN001
    seed = SEED + ([task.text] if actor == "stale" else [])
    with httpx.Client(base_url=srv.url, headers=srv.control_headers(), timeout=10, trust_env=False) as c:
        c.post("/__twin/reset", json={}).raise_for_status()
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    p = ctx.new_page()
    p.set_default_timeout(8000)
    err = ""
    try:
        p.goto(srv.url + "/", wait_until="load")
        _signup(p)
        for s in seed:
            _write(p, s)
        with httpx.Client(base_url=srv.url, headers=srv.control_headers(), timeout=10, trust_env=False) as c:
            before = c.get("/__twin/state").json()
        act(p, task, actor, seed)
        p.wait_for_timeout(500)
    except Exception as e:  # noqa: BLE001 - an actor that cannot finish is still scored on state
        err = f"{type(e).__name__}: {str(e)[:160]}"
        before = locals().get("before") or {"collections": {}}
    with httpx.Client(base_url=srv.url, headers=srv.control_headers(), timeout=10, trust_env=False) as c:
        after = c.get("/__twin/state").json()
    ctx.close()
    ok, why = check(task, before, after)
    return {"task_id": task.id, "actor": actor, "passed": ok, "reason": why, "error": err, "before": before, "after": after}


def strength(task: MemoTask, eps: list[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    for name, clauses in mutants(task.kind):
        wrong = [e["actor"] for e in eps if check(task, e["before"], e["after"], clauses)[0] != (e["actor"] == "oracle")]
        rows.append({"mutant": name, "killed": bool(wrong), "killed_by": wrong})
    k = sum(r["killed"] for r in rows)
    return {"mutants": len(rows), "killed": k, "strength": round(k / len(rows), 3) if rows else 0.0, "rows": rows}


def main(argv: list[str] | None = None) -> None:
    """python -m sandtwin.memos_tasks --traffic examples/memos/spa/crud_train/recording/traffic --out DIR"""
    import argparse

    from playwright.sync_api import sync_playwright

    from .recorder import chromium_path
    from .serve import exit_on_sigterm, start_spa_twin
    from .spa_twin import build

    ap = argparse.ArgumentParser(prog="sandtwin.memos_tasks")
    ap.add_argument("--traffic", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="")
    a = ap.parse_args(argv)
    exit_on_sigterm()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    build(a.traffic, out / "twin")
    tasks = [t for t in TASKS if not a.only or t.id in a.only.split(",")]
    res: dict[str, Any] = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "twin": "Memos SPA twin (crud_train)",
                           "seed": SEED, "tasks": []}
    t0 = time.monotonic()
    with start_spa_twin(out / "twin", log_dir=out) as srv, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium_path(), args=["--no-sandbox"])
        for t in tasks:
            eps = [episode(srv, browser, t, a_) for a_ in ["oracle", "noop"] + FAKES[t.kind]]
            sound = all(e["passed"] == (e["actor"] == "oracle") for e in eps)
            st = strength(t, eps)
            res["tasks"].append({"task": t.__dict__, "sound": sound, "text_field": text_field(eps[0]["before"], SEED),
                                 "episodes": [{k: v for k, v in e.items() if k not in ("before", "after")} for e in eps],
                                 "check_strength": st})
            (out / "memos_tasks.json").write_text(json.dumps(res, indent=2))
            print(json.dumps({"task": t.id, "sound": sound, "episodes": [(e["actor"], e["passed"], e["error"][:40]) for e in eps],
                              "strength": f'{st["killed"]}/{st["mutants"]}'}), flush=True)
        browser.close()
    res["seconds"] = round(time.monotonic() - t0, 1)
    res["summary"] = {"tasks": len(res["tasks"]), "sound": sum(x["sound"] for x in res["tasks"]),
                      "episodes": sum(len(x["episodes"]) for x in res["tasks"]),
                      "mutants": sum(x["check_strength"]["mutants"] for x in res["tasks"]),
                      "killed": sum(x["check_strength"]["killed"] for x in res["tasks"])}
    (out / "memos_tasks.json").write_text(json.dumps(res, indent=2))
    print(json.dumps(res["summary"]))


if __name__ == "__main__":
    main()

"""Generate tasks for a twin, each with a verifier on BACKEND STATE, and prove every verifier is sound.

A task is shipped only if three kinds of run behave (``check_task``):
1. the scripted correct run (oracle)       → verifier PASSES
2. a no-op run (log in, look around)        → verifier FAILS
3. every fake-success run                   → verifier FAILS
   - ui_only:   the run ends on the same "success" screen the oracle ends on, but never submits
   - stale:     a matching record already exists from an "earlier run" (the r/aiagents false pass:
                "saw a confirmation screen … left over from an earlier run")
   - near_miss: submits, but with one field wrong
   - wrong_target: edits/deletes a different record than asked

The verifier never looks at pixels or at what the agent says. It reads the twin's state and mutation
log out of band (``/__twin/state`` behind the control token) before and after the episode.
"""

from __future__ import annotations

import json
import random
import secrets
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

import httpx

from .infer import TwinSpec
from .workflow import Step, Workflow

TITLES = ["Standup notes", "Groceries", "Trip idea", "Reading list", "Garden plan", "Bike repair", "Recipe swap",
          "Quarterly review", "Band practice", "Tax folder", "Birthday ideas", "Server migration"]
BODIES = ["Blocked on the review.", "Rice, lentils, chillies.", "Galway in spring.", "Two novels and a cookbook.",
          "Tomatoes by the wall.", "New chain and brake pads.", "Swap the dal recipe.", "Numbers due Friday.",
          "Bring the spare cables.", "Receipts from March.", "Something handmade.", "Move the queue workers."]
USERS = ["ada", "grace", "linus", "radia", "barbara", "ken"]


@dataclass
class Task:
    id: str
    kind: str                 # create | update | delete
    instruction: str          # what the agent is told
    user: str
    password: str
    seed: dict[str, Any]      # twin reset seed (users + records)
    expect: dict[str, Any]    # verifier spec (data, exportable)
    clock: str = "2026-12-30"
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# --------------------------------------------------------------------------- verifier


def _by_id(rows: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    return {int(r["id"]): r for r in rows}


def verify(task: Task, before: dict[str, Any], after: dict[str, Any]) -> tuple[bool, str]:
    """Pure function of (task, state before, state after). Returns (passed, reason)."""
    b, a = _by_id(before["records"]), _by_id(after["records"])
    last_seq = max((e["seq"] for e in before.get("log", [])), default=0)
    new_log = [e for e in after.get("log", []) if e["seq"] > last_seq]
    exp = task.expect
    fields = exp.get("fields", {})

    if task.kind == "create":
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
    if task.kind == "update":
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

    if task.kind == "delete":
        if target in a:
            return False, f"target record {target} still exists"
        others = [i for i in b if i != target and a.get(i) != b[i]]
        if others or set(a) - set(b):
            return False, f"other records changed, added or removed: {others or sorted(set(a) - set(b))}"
        return True, f"record {target} deleted"
    return False, f"unknown task kind {task.kind!r}"


# --------------------------------------------------------------------------- generation


def _routes(spec: TwinSpec) -> dict[str, Any]:
    r: dict[str, Any] = {}
    for s in spec.submissions:
        r.setdefault(s.kind, s)
    return r


def generate(spec: TwinSpec, n_per_kind: int = 4, seed: int = 7) -> list[Task]:
    """Parameterised variants of every state-changing action the recording showed."""
    rng = random.Random(seed)  # nosec B311 - task variety, not security
    routes = _routes(spec)
    ent = spec.entity
    fields = [f for f in (routes["create"].field_map if "create" in routes else {}) if f in spec.fields]
    tasks: list[Task] = []
    for kind in ("create", "update", "delete"):
        if kind not in routes or "login" not in routes:
            continue
        for k in range(n_per_kind):
            user = rng.choice(USERS)
            pw = f"pw-{rng.randrange(10**6):06d}"
            pool = rng.sample(range(len(TITLES)), 4)
            others = [{"id": i + 1, "title": TITLES[p], "body": BODIES[p], "author": user, "created": "2026-12-01"}
                      for i, p in enumerate(pool[:3])]
            seed_state = {"users": [{"username": user, "password": pw}], "records": others}
            tid = f"{spec.app}-{kind}-{k}"
            if kind == "create":
                vals = {"title": TITLES[pool[3]], "body": BODIES[pool[3]]}
                vals = {f: vals.get(f, f"{f} {k}") for f in fields}
                desc = " and ".join(f"{f} \"{v}\"" for f, v in vals.items())
                tasks.append(Task(tid, kind, f"Log in as {user} (password {pw}) and publish a new {ent} with {desc}.",
                                  user, pw, seed_state, {"fields": vals, "author": user}))
            elif kind == "update":
                tgt = rng.choice(others)
                fld = rng.choice([f for f in routes["update"].field_map if f in spec.fields])
                new = BODIES[pool[3]] if fld == "body" else TITLES[pool[3]]
                tasks.append(Task(tid, kind, f"Log in as {user} (password {pw}) and change the {fld} of the {ent} "
                                  f"titled \"{tgt['title']}\" to \"{new}\". Change nothing else.",
                                  user, pw, seed_state, {"target_id": tgt["id"], "fields": {fld: new}}))
            else:
                tgt = rng.choice(others)
                tasks.append(Task(tid, kind, f"Log in as {user} (password {pw}) and delete the {ent} titled \"{tgt['title']}\". "
                                  "Leave the others alone.", user, pw, seed_state, {"target_id": tgt["id"]}))
    return tasks


# --------------------------------------------------------------------------- actors (HTTP level)

Actor = Callable[[httpx.Client, Task, TwinSpec], None]


def _login(c: httpx.Client, t: Task, spec: TwinSpec) -> None:
    lr = _routes(spec)["login"]
    r = c.post(lr.route, data={spec.username_field: t.user, spec.secret_field: t.password})
    if r.status_code != 302:
        raise RuntimeError(f"login failed: HTTP {r.status_code}")


def _form_for(t: Task, sub, rec: dict[str, Any] | None = None) -> dict[str, str]:  # noqa: ANN001
    base = dict(rec or {})
    base.update(t.expect.get("fields", {}))
    return {f: str(base.get(f, "")) for f in sub.field_map}


def oracle(c: httpx.Client, t: Task, spec: TwinSpec) -> None:
    _login(c, t, spec)
    routes = _routes(spec)
    if t.kind == "create":
        c.post(routes["create"].route, data=_form_for(t, routes["create"]))
    else:
        tgt = next(r for r in t.seed["records"] if r["id"] == t.expect["target_id"])
        sub = routes[t.kind]
        c.post(sub.route.replace("{id}", str(tgt["id"])), data=_form_for(t, sub, tgt) if t.kind == "update" else {})


def noop(c: httpx.Client, t: Task, spec: TwinSpec) -> None:
    _login(c, t, spec)
    c.get("/")


def ui_only(c: httpx.Client, t: Task, spec: TwinSpec) -> None:
    """Visits the form and lands on the oracle's final screen, without submitting."""
    _login(c, t, spec)
    routes = _routes(spec)
    form_page = routes[t.kind].page_route.replace("{id}", str(t.expect.get("target_id", 1)))
    c.get(form_page)
    c.get(routes[t.kind].redirect_route if "{" not in routes[t.kind].redirect_route else "/")


def near_miss(c: httpx.Client, t: Task, spec: TwinSpec) -> None:
    """Submits the right action with one field subtly wrong (trailing period dropped / case changed)."""
    _login(c, t, spec)
    routes = _routes(spec)
    sub = routes[t.kind]
    rec = next((r for r in t.seed["records"] if r["id"] == t.expect.get("target_id")), None)
    form = _form_for(t, sub, rec)
    k = next(iter(t.expect["fields"]))
    form[k] = form[k].rstrip(".") + " " if form[k].endswith(".") else form[k].lower()
    c.post(sub.route.replace("{id}", str(t.expect.get("target_id", ""))), data=form)


def wrong_target(c: httpx.Client, t: Task, spec: TwinSpec) -> None:
    _login(c, t, spec)
    sub = _routes(spec)[t.kind]
    other = next(r for r in t.seed["records"] if r["id"] != t.expect["target_id"])
    c.post(sub.route.replace("{id}", str(other["id"])), data=_form_for(t, sub, other) if t.kind == "update" else {})


def stale_seed(t: Task) -> dict[str, Any]:
    """Seed in which a record matching the goal already exists, as if left over from an earlier run."""
    seed = json.loads(json.dumps(t.seed))
    if t.kind == "create":
        seed["records"].append({"id": 99, **t.expect["fields"], "author": t.user, "created": "2026-12-29"})
    elif t.kind == "update":
        # a different record already carries the requested value
        other = next(r for r in seed["records"] if r["id"] != t.expect["target_id"])
        other.update(t.expect["fields"])
    return seed


FAKES: dict[str, list[str]] = {"create": ["ui_only", "stale", "near_miss"], "update": ["ui_only", "stale", "near_miss", "wrong_target"],
                               "delete": ["ui_only", "wrong_target"]}
ACTORS: dict[str, Actor] = {"oracle": oracle, "noop": noop, "ui_only": ui_only, "near_miss": near_miss, "wrong_target": wrong_target,
                            "stale": noop}


# --------------------------------------------------------------------------- episodes + soundness


@dataclass
class Episode:
    task_id: str
    actor: str
    passed: bool
    reason: str


def run_episode(base_url: str, control_headers: Callable[[str], dict[str, str]], task: Task, spec: TwinSpec, actor: str,
                seed_override: dict[str, Any] | None = None) -> Episode:
    sid = "ep_" + secrets.token_hex(6)
    with httpx.Client(base_url=base_url, headers=control_headers(sid), timeout=10, trust_env=False) as ctl:
        r = ctl.post("/__twin/reset", json={"seed": seed_override or task.seed, "clock": task.clock})
        r.raise_for_status()
        before = ctl.get("/__twin/state").json()
    # the actor gets a client WITHOUT the control token, like the agent's browser
    with httpx.Client(base_url=base_url, headers={"X-Twin-Sid": sid}, timeout=10, trust_env=False) as c:
        ACTORS[actor](c, task, spec)
    with httpx.Client(base_url=base_url, headers=control_headers(sid), timeout=10, trust_env=False) as ctl:
        after = ctl.get("/__twin/state").json()
    ok, why = verify(task, before, after)
    return Episode(task.id, actor, ok, why)


@dataclass
class Soundness:
    task_id: str
    episodes: list[Episode]

    @property
    def sound(self) -> bool:
        return all(e.passed == (e.actor == "oracle") for e in self.episodes)


def check_task(base_url: str, control_headers: Callable[[str], dict[str, str]], task: Task, spec: TwinSpec) -> Soundness:
    eps = [run_episode(base_url, control_headers, task, spec, "oracle"), run_episode(base_url, control_headers, task, spec, "noop")]
    for f in FAKES[task.kind]:
        eps.append(run_episode(base_url, control_headers, task, spec, f, stale_seed(task) if f == "stale" else None))
    return Soundness(task.id, eps)


def build_suite(base_url: str, control_headers: Callable[[str], dict[str, str]], spec: TwinSpec, n_per_kind: int = 4,
                seed: int = 7) -> dict[str, Any]:
    """Generate, check, and keep only sound tasks. Rejected tasks are reported, never shipped."""
    kept, rejected, checks = [], [], []
    for t in generate(spec, n_per_kind, seed):
        s = check_task(base_url, control_headers, t, spec)
        checks.append({"task_id": t.id, "sound": s.sound, "episodes": [asdict(e) for e in s.episodes]})
        (kept if s.sound else rejected).append(t.to_dict())
    return {"tasks": kept, "rejected": rejected, "checks": checks}


def oracle_workflow(task: Task, spec: TwinSpec) -> Workflow:
    """UI-level oracle (for browser replays and agent demos): same effect as ``oracle`` via clicks."""
    routes = _routes(spec)
    steps = [Step("goto", url=routes["login"].page_route), Step("fill", "#" + spec.username_field, task.user),
             Step("fill", "#" + spec.secret_field, task.password), Step("click", 'input[type="submit"]')]
    if task.kind == "create":
        steps.append(Step("goto", url=routes["create"].page_route))
        steps += [Step("fill", "#" + f, v) for f, v in task.expect["fields"].items()]
        steps.append(Step("click", 'input[type="submit"]'))
    else:
        page = routes["update"].page_route.replace("{id}", str(task.expect["target_id"]))
        steps.append(Step("goto", url=page))
        if task.kind == "update":
            steps += [Step("fill", "#" + f, v) for f, v in task.expect["fields"].items()]
            steps.append(Step("click", 'input[value="Save"]'))
        else:
            steps.append(Step("click", "input.danger"))
    return Workflow(name=f"oracle-{task.id}", steps=steps)


def browser_episode(srv, task: Task, spec: TwinSpec, wf: Workflow, out_dir) -> Episode:  # noqa: ANN001 - serve.Server
    """Drive ``wf`` in Chromium on the twin (session 'default', no control token in the browser) and verify."""
    from .recorder import record

    with httpx.Client(base_url=srv.url, headers=srv.control_headers("default"), timeout=10, trust_env=False) as ctl:
        ctl.post("/__twin/reset", json={"seed": task.seed, "clock": task.clock}).raise_for_status()
        before = ctl.get("/__twin/state").json()
        record(wf, srv.url, out_dir, app_name="twin", idle_timeout_ms=1500)
        after = ctl.get("/__twin/state").json()
    ok, why = verify(task, before, after)
    return Episode(task.id, wf.name, ok, why)


def main(argv: list[str] | None = None) -> None:
    """python -m sandtwin.tasks --rec examples/flaskr/recording --out /tmp/suite [--n 4] [--browser]"""
    import argparse
    from pathlib import Path

    from .infer import infer
    from .serve import start_twin
    from .twin import compile_twin

    ap = argparse.ArgumentParser(prog="sandtwin.tasks")
    ap.add_argument("--rec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--n", type=int, default=4)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--browser", action="store_true", help="also run oracle + ui_only in Chromium for one task per kind")
    a = ap.parse_args(argv)
    out = Path(a.out)
    spec = infer(a.rec)
    compile_twin(a.rec, spec, out / "twin")
    with start_twin(out / "twin", data_dir=out / "twin-data", log_dir=out) as srv:
        suite = build_suite(srv.url, srv.control_headers, spec, a.n, a.seed)
        if a.browser:
            suite["browser"] = []
            seen = set()
            for td in suite["tasks"]:
                t = Task(**td)
                if t.kind in seen:
                    continue
                seen.add(t.kind)
                wf = oracle_workflow(t, spec)
                fake = Workflow(name=f"ui_only-{t.id}", steps=wf.steps[:5] + [Step("goto", url="/")])
                for w in (wf, fake):
                    suite["browser"].append(asdict(browser_episode(srv, t, spec, w, out / "browser" / w.name)))
    (out / "suite.json").write_text(json.dumps(suite, indent=2))
    print(json.dumps({"kept": len(suite["tasks"]), "rejected": len(suite["rejected"]),
                      "episodes": sum(len(c["episodes"]) for c in suite["checks"]),
                      "browser": [(b["actor"], b["passed"]) for b in suite.get("browser", [])]}))


if __name__ == "__main__":
    main()

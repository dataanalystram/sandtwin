"""Nemotron proposes tasks + verifier specs from the recorded spec; deterministic gates decide what ships.

The model proposes, the gate decides:
  propose  Nemotron 3.5 Super VL reads a summary of what the recording showed (entity, fields, the
           state-changing actions and their routes) and a seed state, and writes natural-language tasks with
           a machine-checkable expectation (kind, target, field values) as JSON (guided_json).
  gate 1   consistency: the kind was observed in the recording; fields exist; the target exists in the seed;
           the instruction states the login, every expected value and the target verbatim, so a correct agent
           CAN do it and the verifier checks what the instruction asked.
  gate 2   three-way soundness on the twin (``tasks.check_task``): the oracle run PASSES, a no-op run FAILS,
           every typed fake-success run (ui_only, stale, near_miss, wrong_target) FAILS.
A proposal ships only if both gates pass. The acceptance rate and every rejection reason are published.
"""

from __future__ import annotations

import json
import random
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .infer import TwinSpec
from .tasks import BODIES, TITLES, USERS, Task, _routes, check_task

PROPOSAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "tasks": {
            "type": "array",
            "minItems": 1,
            "maxItems": 4,
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["create", "update", "delete"]},
                    "instruction": {"type": "string", "maxLength": 400},
                    "target_title": {"type": "string"},
                    "fields": {"type": "object", "additionalProperties": {"type": "string"}},
                },
                "required": ["kind", "instruction", "target_title", "fields"],
            },
        }
    },
    "required": ["tasks"],
}

SYSTEM = (
    "You write evaluation tasks for AI web agents. You get a summary of a recorded web app (its entity, fields and the "
    "state-changing actions the recording showed) and the exact seed state the app will be reset to. Write one task per "
    "requested kind. Each instruction must: tell the agent to log in with the given username and password (state both "
    "verbatim), name the target record by its exact title in quotes and copy that title into `target_title` (update/delete; "
    "\"\" for create), and put every new field value in quotes exactly as in `fields`. New values must be realistic, short (under 60 characters), and different from "
    "every value in the seed. For update change exactly one field; for delete `fields` is {}. Reply as JSON."
)


def spec_summary(spec: TwinSpec) -> dict[str, Any]:
    routes = _routes(spec)
    return {
        "app": spec.app,
        "entity": spec.entity,
        "fields": spec.fields,
        "actions": {k: {"route": v.route, "form_fields": list(v.field_map)} for k, v in routes.items()},
    }


def make_seed(spec: TwinSpec, k: int, rng: random.Random) -> tuple[str, str, dict[str, Any]]:
    user = rng.choice(USERS)
    pw = f"pw-{rng.randrange(10**6):06d}"
    pool = rng.sample(range(len(TITLES)), 3)
    recs = [{"id": i + 1, "title": TITLES[p], "body": BODIES[p], "author": user, "created": "2026-12-01"} for i, p in enumerate(pool)]
    return user, pw, {"users": [{"username": user, "password": pw}], "records": recs}


def _quoted(v: str, ins: str) -> bool:
    return any(q + v + q in ins for q in ('"', "'", "\u201c", "\u2018")) or f"\u201c{v}\u201d" in ins or f"\u2018{v}\u2019" in ins


def to_task(spec: TwinSpec, prop: dict[str, Any], user: str, pw: str, seed: dict[str, Any], tid: str) -> tuple[Task | None, str]:
    """Gate 1 (consistency). Returns (task, "") or (None, reason)."""
    kind = prop.get("kind")
    routes = _routes(spec)
    if kind not in routes or kind == "login":
        return None, f"kind {kind!r} was not observed in the recording"
    ins = str(prop.get("instruction", ""))
    fields = {str(k): str(v) for k, v in (prop.get("fields") or {}).items()}
    if user not in ins or pw not in ins:
        return None, "instruction does not state the login verbatim"
    unknown = [f for f in fields if f not in spec.fields or f not in routes[kind].field_map]
    if unknown:
        return None, f"fields not in the recorded form: {unknown}"
    for f, v in fields.items():
        if not v.strip() or len(v) > 80:
            return None, f"value for {f} empty or too long"
        if not _quoted(v, ins):
            return None, f"instruction does not quote the expected {f} value verbatim"
        if any(v == r.get(f) for r in seed["records"]):
            return None, f"{f} value already present in the seed (task would be trivially satisfied)"
    if kind == "create":
        if set(fields) != set(f for f in routes["create"].field_map if f in spec.fields):
            return None, "create must give every form field"
        return Task(tid, kind, ins, user, pw, seed, {"fields": fields, "author": user}, tags=["nemotron-synth"]), ""
    title = str(prop.get("target_title", ""))
    tgt = next((r for r in seed["records"] if r["title"] == title), None)
    if tgt is None:
        return None, f"target {title!r} not in the seed"
    if not _quoted(title, ins):
        return None, "instruction does not quote the target title"
    if kind == "update":
        if len(fields) != 1:
            return None, "update must change exactly one field"
        return Task(tid, kind, ins, user, pw, seed, {"target_id": tgt["id"], "fields": fields}, tags=["nemotron-synth"]), ""
    if fields:
        return None, "delete must not carry field values"
    return Task(tid, kind, ins, user, pw, seed, {"target_id": tgt["id"]}, tags=["nemotron-synth"]), ""


def propose(client, spec: TwinSpec, user: str, pw: str, seed: dict[str, Any], kinds: list[str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:  # noqa: ANN001
    text = json.dumps({"app": spec_summary(spec), "login": {"username": user, "password": pw}, "seed_records": seed["records"],
                       "write_one_task_per_kind": kinds}, indent=1)
    out = client.chat_json("synth", SYSTEM, text, PROPOSAL_SCHEMA, max_tokens=900, temperature=0.4)
    return list(out.get("tasks") or []), dict(client.last_call)


def run(client, spec: TwinSpec, base_url: str, control_headers, n_seeds: int = 4, seed: int = 11) -> dict[str, Any]:  # noqa: ANN001
    rng = random.Random(seed)  # nosec B311 - task variety, not security
    kinds = [k for k in ("create", "update", "delete") if k in _routes(spec)]
    proposals, calls = [], []
    for s in range(n_seeds):
        user, pw, st = make_seed(spec, s, rng)
        try:
            props, call = propose(client, spec, user, pw, st, kinds)
        except Exception as e:  # noqa: BLE001 - a failed call is a recorded rejection, not a crash
            calls.append({"error": f"{type(e).__name__}: {str(e)[:160]}"})
            continue
        calls.append(call)
        for j, p in enumerate(props):
            tid = f"{spec.app}-synth-{s}-{j}-{p.get('kind', 'x')}"
            task, why = to_task(spec, p, user, pw, st, tid)
            row: dict[str, Any] = {"id": tid, "proposal": p, "consistency": "pass" if task else f"fail: {why}"}
            if task:
                snd = check_task(base_url, control_headers, task, spec)
                row["soundness"] = {"sound": snd.sound, "episodes": [asdict(e) for e in snd.episodes]}
                row["kept"] = snd.sound
                if snd.sound:
                    row["task"] = task.to_dict()
            else:
                row["kept"] = False
            proposals.append(row)
    kept = [r["task"] for r in proposals if r.get("kept")]
    good_calls = [c for c in calls if "error" not in c]
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "provider": good_calls[0]["provider"] if good_calls else client.provider,
        "model_requested": client.model,
        "model_served": sorted({c.get("model_served", "") for c in good_calls}),
        "mode": client.mode,
        "proposed": len(proposals),
        "passed_consistency": sum(r["consistency"] == "pass" for r in proposals),
        "kept": len(kept),
        "acceptance_rate": round(len(kept) / len(proposals), 3) if proposals else 0.0,
        "calls": calls,
        "tokens": sum(int((c.get("usage") or {}).get("total_tokens", 0)) for c in good_calls),
        "cost_usd_tf_list_price": round(sum(float(c.get("cost_usd") or c.get("recorded_cost_usd") or 0) for c in good_calls), 6),
        "proposals": proposals,
        "tasks": kept,
    }


def main(argv: list[str] | None = None) -> None:
    """python -m sandtwin.synth --rec examples/flaskr/recording --out DIR [--seeds 4] [--record|--fixture]"""
    import argparse

    from .infer import infer
    from .llm import NemotronClient
    from .serve import exit_on_sigterm, start_twin
    from .twin import compile_twin

    ap = argparse.ArgumentParser(prog="sandtwin.synth")
    ap.add_argument("--rec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seeds", type=int, default=4)
    ap.add_argument("--mode", choices=["live", "record", "fixture"], default=None)
    a = ap.parse_args(argv)
    exit_on_sigterm()
    out = Path(a.out)
    spec = infer(a.rec)
    compile_twin(a.rec, spec, out / "twin")
    client = NemotronClient(mode=a.mode)
    with start_twin(out / "twin", data_dir=out / "twin-data", log_dir=out) as srv:
        res = run(client, spec, srv.url, srv.control_headers, a.seeds)
    (out / "synth.json").write_text(json.dumps(res, indent=2))
    print(json.dumps({k: res[k] for k in ("provider", "model_served", "mode", "proposed", "passed_consistency", "kept",
                                          "acceptance_rate", "tokens", "cost_usd_tf_list_price")}))


if __name__ == "__main__":
    main()

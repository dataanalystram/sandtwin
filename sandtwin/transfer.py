"""Twin-vs-real agreement: the same Nemotron agent runs the same tasks on the twin AND on the real app.

For every task the episode is scored by the same verifier on each side (the twin's state API; the real app's
SQLite read out of band, see ``envs.RealFlaskrEnv``). The published numbers:
- outcome agreement: verified on the twin == verified on the real app, with a 2x2 table and Cohen's kappa
- false-pass agreement: the agent claimed done but the verifier failed, on each side
A twin is useful for rehearsal only if these agree; any disagreement is listed with both step strips.

Results are written after every task (crash-safe; progress is visible while it runs).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


def kappa(pairs: list[tuple[bool, bool]]) -> float | None:
    n = len(pairs)
    if not n:
        return None
    po = sum(a == b for a, b in pairs) / n
    pa, pb = sum(a for a, _ in pairs) / n, sum(b for _, b in pairs) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return None if pe == 1 else round((po - pe) / (1 - pe), 3)


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    done = [r for r in rows if "twin" in r and "real" in r]
    pairs = [(r["twin"]["verified"], r["real"]["verified"]) for r in done]
    fp = [(r["twin"]["false_pass"], r["real"]["false_pass"]) for r in done]
    table = {"both_pass": sum(a and b for a, b in pairs), "twin_only": sum(a and not b for a, b in pairs),
             "real_only": sum(b and not a for a, b in pairs), "both_fail": sum(not a and not b for a, b in pairs)}
    eps = [r[s] for r in done for s in ("twin", "real")]
    return {
        "tasks": len(done),
        "outcome_agreement": f"{sum(a == b for a, b in pairs)}/{len(pairs)}",
        "table": table,
        "cohens_kappa": kappa(pairs),
        "kappa_note": "undefined when one outcome never occurs on either side (no variance)" if kappa(pairs) is None else "",
        "false_pass": {"twin": sum(a for a, _ in fp), "real": sum(b for _, b in fp), "agree": f"{sum(a == b for a, b in fp)}/{len(fp)}"},
        "agent_success": {"twin": f"{sum(a for a, _ in pairs)}/{len(pairs)}", "real": f"{sum(b for _, b in pairs)}/{len(pairs)}"},
        "calls": sum(len(e["steps"]) for e in eps),
        "tokens": sum(s.get("tokens", 0) for e in eps for s in e["steps"]),
        "cost_usd_tf_list_price": round(sum(s.get("cost_usd", 0.0) for e in eps for s in e["steps"]), 6),
        "modalities": sorted({s.get("modality", "") for e in eps for s in e["steps"]}),
        "providers": sorted({s.get("provider", "") for e in eps for s in e["steps"]}),
        "models_served": sorted({s.get("model", "") for e in eps for s in e["steps"]}),
    }


def main(argv: list[str] | None = None) -> None:
    """python -m sandtwin.transfer --rec examples/flaskr/recording --tasks examples/flaskr/nemotron/synth.json --out DIR"""
    import argparse

    from .agent import NemotronPolicy, run_agent_episode
    from .envs import RealFlaskrEnv, TwinEnv
    from .infer import infer
    from .llm import NemotronClient
    from .serve import exit_on_sigterm, start_flaskr, start_twin
    from .tasks import Task
    from .twin import compile_twin

    ap = argparse.ArgumentParser(prog="sandtwin.transfer")
    ap.add_argument("--rec", required=True)
    ap.add_argument("--tasks", required=True, help="synth.json (its kept tasks) or suite.json")
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="", help="comma-separated task ids")
    ap.add_argument("--max-steps", type=int, default=14)
    ap.add_argument("--mode", choices=["live", "record", "fixture"], default=None)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--dialogs", choices=["accept", "dismiss"], default="accept")
    a = ap.parse_args(argv)
    exit_on_sigterm()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    spec = infer(a.rec)
    compile_twin(a.rec, spec, out / "twin")
    tasks = [Task(**t) for t in json.loads(Path(a.tasks).read_text())["tasks"]]
    only = {x for x in a.only.split(",") if x}
    tasks = [t for t in tasks if not only or t.id in only]
    res_path = out / "transfer.json"
    rows: list[dict[str, Any]] = json.loads(res_path.read_text())["rows"] if a.resume and res_path.exists() else []
    seen = {r["task_id"] for r in rows if "twin" in r and "real" in r}
    client = NemotronClient(mode=a.mode)
    policy = NemotronPolicy(client)
    db = out / "real-flaskr.sqlite"
    with start_twin(out / "twin", data_dir=out / "twin-data", log_dir=out) as twin, start_flaskr(db=db, log_dir=out) as real:
        for t in tasks:
            if t.id in seen:
                continue
            row: dict[str, Any] = {"task_id": t.id, "kind": t.kind, "instruction": t.instruction}
            for side, env in (("twin", TwinEnv(twin, "agent_" + t.id.replace("-", "_")[:50])), ("real", RealFlaskrEnv(real, db))):
                try:
                    ep = run_agent_episode(twin if side == "twin" else real, t, spec, policy, a.max_steps,
                                           shots_dir=out / "shots" / side / t.id, env=env, dialogs=a.dialogs)
                    row[side] = ep.to_dict()
                except Exception as e:  # noqa: BLE001 - recorded, run continues
                    row[side + "_error"] = f"{type(e).__name__}: {str(e)[:200]}"
            rows = [r for r in rows if r["task_id"] != t.id] + [row]
            res_path.write_text(json.dumps({"updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "mode": client.mode,
                                            "provider": client.provider, "model_requested": client.model, "dialogs": a.dialogs,
                                            "summary": summarise(rows), "rows": rows}, indent=2))
            print(json.dumps({"task": t.id, "twin": row.get("twin", {}).get("verified"), "real": row.get("real", {}).get("verified"),
                              "fp": [row.get(s, {}).get("false_pass") for s in ("twin", "real")]}), flush=True)
    print(json.dumps(summarise(rows)))


if __name__ == "__main__":
    main()

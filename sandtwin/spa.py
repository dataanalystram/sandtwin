"""SPA twin pipeline for Memos-style apps: record (with full traffic) → build → replay → fidelity.

    python -m sandtwin.spa record --workflow demo_apps/memos_workflow.json --out examples/memos/spa/train
    python -m sandtwin.spa replay --build examples/memos/spa/train/recording/traffic \\
        --workflow demo_apps/memos_workflow_heldout.json --out /tmp/rp --live-reference

Fidelity is scored exactly like the form twin (sandtwin.fidelity: replay ok + route + SSIM ≥ 0.95 + text ≥ 0.95 per
step). With ``--live-reference`` the real app is re-recorded in the same browser first, so screenshots differ only by
app (real vs twin), not by machine. Held-out = the twin is built from a different workflow than it is scored on.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import httpx

from .fidelity import compare, write_report
from .recorder import record
from .serve import exit_on_sigterm, start_memos, start_spa_twin
from .spa_twin import build
from .workflow import Workflow

IDLE_MS = 2500


def record_real(workflow: Workflow, out: Path, traffic: bool = True) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    with start_memos(data_dir=out / "memos-data", log_dir=out) as srv:
        rec = record(workflow, srv.url, out / "recording", app_name="memos", idle_timeout_ms=IDLE_MS,
                     traffic_dir=(out / "recording" / "traffic") if traffic else None)
    return {"steps": len(rec.steps), "ok": sum(s.ok for s in rec.steps), "redactions": rec.redaction_counts}


def replay(build_traffic: str | Path, workflow: Workflow, out_dir: str | Path, reference: str | Path | None = None,
           live_reference: bool = False, held_out: bool | None = None, mode: str = "full", twin_url: str | None = None) -> dict:
    """``twin_url``: score an already-deployed twin instead of starting one (its state/gaps need the control token,
    so they are not read)."""
    out = Path(out_dir)
    t0 = time.monotonic()
    if live_reference:
        record_real(workflow, out / "real", traffic=False)
        reference = out / "real" / "recording"
    if reference is None:
        raise ValueError("need --reference or --live-reference")
    if twin_url:
        record(workflow, twin_url, out / "replay", app_name="spa-twin", idle_timeout_ms=IDLE_MS, action_timeout_ms=15000)
        gaps, state = "not read (deployed twin)", "not read (deployed twin)"
    else:
        build(build_traffic, out / "twin")
        with start_spa_twin(out / "twin", log_dir=out, mode=mode) as srv:
            record(workflow, srv.url, out / "replay", app_name="spa-twin", idle_timeout_ms=IDLE_MS, action_timeout_ms=5000)
            gaps = httpx.get(srv.url + "/__twin/gaps", headers=srv.control_headers(), timeout=5, trust_env=False).json()
            state = httpx.get(srv.url + "/__twin/state", headers=srv.control_headers(), timeout=5, trust_env=False).json()
    steps = compare(reference, out / "replay")
    rep = write_report(steps, out / "fidelity.json")
    rep["summary"].update({"seconds": round(time.monotonic() - t0, 1), "twin": f"spa (recorded frontend + faked RPC backend), mode={mode}",
                           "reference": "live re-recording in this environment" if live_reference else str(reference),
                           "twin_url": twin_url or "local process",
                           "coverage_gaps": gaps, "twin_state": state})
    if held_out is not None:
        rep["summary"]["held_out"] = held_out
    (out / "fidelity.json").write_text(json.dumps(rep, indent=2))
    return rep


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="sandtwin.spa")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record")
    r.add_argument("--workflow", required=True)
    r.add_argument("--out", required=True)
    p = sub.add_parser("replay")
    p.add_argument("--build", required=True, help="traffic dir the twin is built from")
    p.add_argument("--workflow", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--reference")
    p.add_argument("--live-reference", action="store_true")
    p.add_argument("--held-out", action="store_true")
    p.add_argument("--twin-url", help="score a deployed twin (e.g. https://sandtwin-memos-twin.onrender.com)")
    p.add_argument("--mode", default="full", choices=["full", "replay_only"], help="replay_only = ablation baseline")
    a = ap.parse_args(argv)
    exit_on_sigterm()
    if a.cmd == "record":
        print(json.dumps(record_real(Workflow.load(a.workflow), Path(a.out))))
        return
    rep = replay(a.build, Workflow.load(a.workflow), a.out, a.reference, a.live_reference, a.held_out, a.mode, a.twin_url)
    s = {k: v for k, v in rep["summary"].items() if k != "twin_state"}
    print(json.dumps(s))
    for st in rep["steps"]:
        print(f'{st["index"]:>3} {st["action"]:<6} pass={st["passed"]!s:<5} replay={st["replay_ok"]!s:<5} route={st["route_match"]!s:<5} '
              f'ssim={st["ssim"]:.3f} text={st["text_sim"]:.3f} {st["orig_route"]} -> {st["twin_route"]} {st["error"][:80]}')


if __name__ == "__main__":
    main()

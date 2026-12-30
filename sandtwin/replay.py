"""Replay a recorded workflow on its twin and score fidelity per step.

    python -m sandtwin.replay --rec examples/flaskr/recording --workflow demo_apps/flaskr_workflow.json \
        --out /tmp/sdtw_replay [--max-steps 4]

The twin runs as a separate process (sandtwin.serve), Playwright runs here; the twin is killed by PID
when the replay ends, whatever happens.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import httpx

from .fidelity import compare, write_report
from .infer import infer
from .recorder import record
from .serve import start_twin
from .twin import compile_twin
from .workflow import Recording, Workflow


def replay(rec_dir: str | Path, workflow: Workflow, out_dir: str | Path, max_steps: int | None = None,
           idle_timeout_ms: int = 1500, build_rec: str | Path | None = None) -> dict:
    """Replay ``workflow`` on a twin and compare with the reference recording ``rec_dir``.

    ``build_rec`` (default: ``rec_dir``) is the recording the twin is built from. Passing a different
    one measures HELD-OUT fidelity: the twin never saw the workflow it is scored on.
    """
    rec_dir, out = Path(rec_dir), Path(out_dir)
    build = Path(build_rec or rec_dir)
    twin_dir = out / "twin"
    compile_twin(build, infer(build), twin_dir)
    t0 = time.monotonic()
    with start_twin(twin_dir, data_dir=out / "twin-data", log_dir=out) as srv:
        # freeze the twin's clock at the recording date so dates shown on pages match the original
        clock = Recording.load(rec_dir / "recording.json").created_at[:10] or None
        r = httpx.post(srv.url + "/__twin/reset", json={"clock": clock} if clock else {}, timeout=5, trust_env=False,
                       headers=srv.control_headers())
        r.raise_for_status()
        record(workflow, srv.url, out / "replay", app_name="twin", idle_timeout_ms=idle_timeout_ms, max_steps=max_steps,
               action_timeout_ms=3000)
    steps = compare(rec_dir, out / "replay")
    rep = write_report(steps, out / "fidelity.json")
    rep["summary"]["seconds"] = round(time.monotonic() - t0, 1)
    rep["summary"]["held_out"] = build.resolve() != rec_dir.resolve()
    (out / "fidelity.json").write_text(json.dumps(rep, indent=2))
    return rep


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="sandtwin.replay")
    ap.add_argument("--rec", required=True)
    ap.add_argument("--workflow", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-steps", type=int)
    ap.add_argument("--build-rec", help="recording to build the twin from (default --rec); different = held-out")
    a = ap.parse_args(argv)
    from .serve import exit_on_sigterm

    exit_on_sigterm()
    rep = replay(a.rec, Workflow.load(a.workflow), a.out, a.max_steps, build_rec=a.build_rec)
    print(json.dumps(rep["summary"]))
    for s in rep["steps"]:
        print(f'{s["index"]:>3} {s["action"]:<6} pass={s["passed"]!s:<5} replay={s["replay_ok"]!s:<5} route={s["route_match"]!s:<5} '
              f'ssim={s["ssim"]:.3f} text={s["text_sim"]:.3f} {s["orig_route"]} -> {s["twin_route"]} {s["error"][:80]}')


if __name__ == "__main__":
    main()

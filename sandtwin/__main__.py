"""Sandtwin CLI:  python -m sandtwin <command> [args]

  record   record a workflow on an app you own        (sandtwin.recorder)
  build    infer + compile a twin from a recording    (writes TWIN_DIR)
  serve    run a twin / demo app as its own process   (sandtwin.serve)
  replay   replay a workflow on the twin, per-step fidelity
  tasks    generate tasks + soundness-check them
  run      agent episodes (recorded responses or live Nemotron on Token Factory)
  export   NeMo Gym environment export
  api      HTTP API over the results (sandtwin.api)
"""

from __future__ import annotations

import json
import sys


def _build(argv: list[str]) -> None:
    import argparse

    from .infer import infer
    from .twin import compile_twin

    ap = argparse.ArgumentParser(prog="sandtwin build")
    ap.add_argument("--rec", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    spec = infer(a.rec)
    compile_twin(a.rec, spec, a.out)
    print(json.dumps({"twin": a.out, "entity": spec.entity, "fields": spec.fields, "pages": len(spec.pages),
                      "actions": sorted({s.kind for s in spec.submissions}), "unknowns": spec.unknowns}))


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in {"-h", "--help", "help"}:
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "build":
        _build(rest)
        return 0
    mods = {"record": "recorder", "serve": "serve", "replay": "replay", "tasks": "tasks", "run": "agent", "export": "export_gym",
            "api": "api"}
    if cmd not in mods:
        print(f"unknown command {cmd!r}\n{__doc__}", file=sys.stderr)
        return 2
    import importlib

    importlib.import_module(f"sandtwin.{mods[cmd]}").main(rest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

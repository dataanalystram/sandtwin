"""Nemotron VL as a 5th fidelity signal: it looks at one Original | Twin | Diff composite per request.

The deterministic signals (replay ok, route, SSIM, visible text) still decide each step. The model's job is
the one pixels and strings cannot do: say WHAT differs and whether a user would notice it functionally
(e.g. "the twin shows the login form where the real app lists posts"). Its verdict is compared with the
deterministic verdict step by step and the agreement is published; a disagreement is flagged for a human,
never silently trusted.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["match", "mismatch"]},
        "functional_difference": {"type": "string", "maxLength": 240},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
    "required": ["verdict", "functional_difference", "confidence"],
}

SYSTEM = (
    "You check whether a replica (twin) of a web app behaves like the real app. The image has three panels: left REAL APP, "
    "middle SANDTWIN TWIN, right PIXELS THAT DIFFER (orange = different). Ignore tiny anti-aliasing noise. Say 'mismatch' "
    "if a user would see a different page, different records, a missing or extra element, or different text that matters; "
    "otherwise 'match'. Describe the functional difference in one sentence (or 'none'). Reply as JSON."
)


def judge_dir(client, composites: Path, fidelity: dict[str, Any], label: str) -> dict[str, Any]:  # noqa: ANN001
    from .llm import Image_, VisionUnavailable

    steps = {s["index"]: s for s in fidelity["steps"]}
    rows, unavailable = [], ""
    for img_path in sorted(composites.glob("step-*.*")):
        idx = int(img_path.stem.split("-")[1])
        det = steps.get(idx)
        if det is None:
            continue
        row: dict[str, Any] = {"step": idx, "deterministic": "match" if det["passed"] else "mismatch", "image": img_path.name}
        if unavailable:
            row["error"] = unavailable
            rows.append(row)
            continue
        try:
            png = img_path.read_bytes()
            from PIL import Image

            with Image.open(img_path) as im:
                w, h = im.size
            img = Image_(png=png, width=w, height=h)
            out = client.chat_json("judge", SYSTEM, f"Step {idx}: action {det['action']} {det.get('selector', '')}.", JUDGE_SCHEMA,
                                   image=img, max_tokens=200, temperature=0.0)
            lc = client.last_call
            row.update({"model": out, "agree": out.get("verdict") == row["deterministic"], "provider": lc.get("provider"),
                        "model_served": lc.get("model_served"), "tokens": (lc.get("usage") or {}).get("total_tokens"),
                        "cost_usd": lc.get("cost_usd") or lc.get("recorded_cost_usd"), "mode": lc.get("mode")})
        except VisionUnavailable as e:
            unavailable = str(e)
            row["error"] = unavailable
        rows.append(row)
    judged = [r for r in rows if "model" in r]
    return {
        "label": label,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "provider": client.provider,
        "model_requested": client.model,
        "steps": len(rows),
        "judged": len(judged),
        "agreement": f"{sum(r['agree'] for r in judged)}/{len(judged)}" if judged else "n/a",
        "vision_unavailable": unavailable,
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> None:
    """python -m sandtwin.vjudge --composites DIR --fidelity FILE --out FILE [--label L] [--mode record]"""
    import argparse

    from .llm import NemotronClient

    ap = argparse.ArgumentParser(prog="sandtwin.vjudge")
    ap.add_argument("--composites", required=True)
    ap.add_argument("--fidelity", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--label", default="")
    ap.add_argument("--mode", choices=["live", "record", "fixture"], default=None)
    a = ap.parse_args(argv)
    res = judge_dir(NemotronClient(mode=a.mode), Path(a.composites), json.loads(Path(a.fidelity).read_text()), a.label)
    Path(a.out).write_text(json.dumps(res, indent=2))
    print(json.dumps({k: res[k] for k in ("provider", "steps", "judged", "agreement", "vision_unavailable")}))


if __name__ == "__main__":
    main()

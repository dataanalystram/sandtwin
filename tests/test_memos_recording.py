"""The committed Memos recording leaks nothing and documents the SPA limitation honestly."""

import json
from pathlib import Path

from sandtwin.infer import infer

REC = Path("examples/memos/recording")


def test_no_password_anywhere_and_binary_bodies_are_stubs():
    blob = "".join(p.read_text(errors="ignore") for p in REC.rglob("*") if p.suffix in (".json", ".html"))
    assert "correct-horse-42" not in blob
    rec = json.loads((REC / "recording.json").read_text())
    assert rec["redaction_counts"] == {"SECRET": 1}  # no SVG false positives
    bodies = [n["request_body"] for s in rec["steps"] for n in s["network"] if n["request_body"]]
    assert bodies and all(b.get("_binary") and b["content_type"] == "application/proto" for b in bodies)


def test_inference_marks_memos_effects_unknown_rather_than_guessing():
    spec = infer(REC)
    assert spec.items is None and spec.unknowns
    assert all(s.kind == "unknown" for s in spec.submissions)
    rep = json.loads(Path("examples/memos/fidelity-replay.json").read_text())["summary"]
    assert rep["steps"] == 10 and rep["all_pass"] == 0

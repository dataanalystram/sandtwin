"""Per-step fidelity: replay the recorded workflow on the twin and compare step by step.

Three independent signals are reported separately (never blended into one vanity number):
- replay: the step's element was found and the page landed on the same route as the original
- visual: SSIM between original and twin screenshots (grayscale), plus % of pixels that differ
- text: similarity of the visible text of both DOM snapshots
A fourth, the Nemotron judgement on a side-by-side composite, is added by ``judge.py`` when a key is set.
"""

from __future__ import annotations

import difflib
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from bs4 import BeautifulSoup
from PIL import Image, ImageChops, ImageDraw
from skimage.metrics import structural_similarity

from .infer import norm_route
from .workflow import Recording


@dataclass
class StepFidelity:
    index: int
    action: str
    selector: str
    replay_ok: bool
    route_match: bool
    ssim: float
    diff_pct: float
    text_sim: float
    orig_route: str
    twin_route: str
    error: str = ""

    @property
    def passed(self) -> bool:
        return self.replay_ok and self.route_match and self.ssim >= 0.95 and self.text_sim >= 0.95


def _gray(path: Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("L"), dtype=np.float32)


def ssim_and_diff(a: Path, b: Path, threshold: int = 25) -> tuple[float, float]:
    ia, ib = Image.open(a).convert("RGB"), Image.open(b).convert("RGB")
    if ia.size != ib.size:
        ib = ib.resize(ia.size)
    ga = np.asarray(ia.convert("L"), dtype=np.float32)
    gb = np.asarray(ib.convert("L"), dtype=np.float32)
    s = float(structural_similarity(ga, gb, data_range=255.0))
    diff = np.asarray(ImageChops.difference(ia, ib).convert("L"))
    return s, float((diff > threshold).mean() * 100.0)


def visible_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["style", "script", "head"]):
        t.decompose()
    return " ".join(soup.get_text(" ").split())


def composite(orig: Path, twin: Path, out: Path, label_a: str = "ORIGINAL", label_b: str = "TWIN") -> Path:
    """One image per model request: original | twin | diff mask (Token Factory: 1 image per request, see facts F5)."""
    a, b = Image.open(orig).convert("RGB"), Image.open(twin).convert("RGB")
    if a.size != b.size:
        b = b.resize(a.size)
    diff = ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v > 25 else 0)
    mask = Image.new("RGB", a.size, (239, 237, 230))
    mask.paste((232, 67, 26), mask=diff)
    w, h = a.size
    canvas = Image.new("RGB", (w * 3 + 40, h + 28), (18, 18, 17))
    draw = ImageDraw.Draw(canvas)
    for i, (img, lab) in enumerate(((a, label_a), (b, label_b), (mask, "PIXELS THAT DIFFER"))):
        x = i * (w + 20)
        canvas.paste(img, (x, 28))
        draw.text((x + 6, 8), lab, fill=(239, 237, 230))
    canvas.thumbnail((2400, 2400))
    canvas.save(out)
    return out


def compare(orig_dir: str | Path, twin_dir: str | Path) -> list[StepFidelity]:
    orig_dir, twin_dir = Path(orig_dir), Path(twin_dir)
    ro, rt = Recording.load(orig_dir / "recording.json"), Recording.load(twin_dir / "recording.json")
    out = []
    for so, st in zip(ro.steps, rt.steps):
        s, d = ssim_and_diff(orig_dir / so.screenshot_file, twin_dir / st.screenshot_file)
        to, tt = visible_text((orig_dir / so.dom_file).read_text()), visible_text((twin_dir / st.dom_file).read_text())
        out.append(
            StepFidelity(
                index=so.index,
                action=so.action,
                selector=so.selector,
                replay_ok=st.ok,
                route_match=norm_route(so.url_after) == norm_route(st.url_after),
                ssim=round(s, 4),
                diff_pct=round(d, 3),
                text_sim=round(difflib.SequenceMatcher(None, to, tt).ratio(), 4),
                orig_route=norm_route(so.url_after),
                twin_route=norm_route(st.url_after),
                error=st.error,
            )
        )
    return out


def summarize(steps: list[StepFidelity]) -> dict:
    n = len(steps) or 1
    return {
        "steps": len(steps),
        "replayed": sum(s.replay_ok and s.route_match for s in steps),
        "visual_pass": sum(s.ssim >= 0.95 for s in steps),
        "text_pass": sum(s.text_sim >= 0.95 for s in steps),
        "text_exact": sum(s.text_sim >= 0.9995 for s in steps),  # stricter than the 0.95 pass bar (a 1-word slip passes 0.95)
        "all_pass": sum(s.passed for s in steps),
        "ssim_mean": round(sum(s.ssim for s in steps) / n, 4),
        "ssim_min": round(min((s.ssim for s in steps), default=0.0), 4),
        "text_sim_mean": round(sum(s.text_sim for s in steps) / n, 4),
    }


def write_report(steps: list[StepFidelity], path: str | Path) -> dict:
    rep = {"summary": summarize(steps), "steps": [asdict(s) | {"passed": s.passed} for s in steps]}
    Path(path).write_text(json.dumps(rep, indent=2))
    return rep

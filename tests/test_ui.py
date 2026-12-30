"""UI checks from DESIGN.md §8 that need no browser (D2 contrast) plus static serving."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sandtwin.api import create_api

CSS = Path("ui/src/styles.css").read_text()


def _hex(name):
    return re.search(rf"--{name}:\s*(#[0-9A-Fa-f]{{6}})", CSS).group(1)


def _lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _ratio(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_d2_text_tokens_meet_wcag_aa_on_bench_and_panel():
    miss_row = "#2C1812"  # --signal at 12% over --bench (table row of a missed step), as measured by axe
    for fg in ("paper", "muted", "signal-ink", "pass"):
        for bg in (_hex("bench"), _hex("panel"), miss_row):
            assert _ratio(_hex(fg), bg) >= 4.5, (fg, bg, round(_ratio(_hex(fg), bg), 2))


def test_d2_signal_is_only_used_for_non_text_and_meets_3_to_1():
    # WCAG 1.4.11: borders/fills need 3:1; text in the accent colour uses --signal-ink instead
    for bg in ("bench", "panel"):
        assert _ratio(_hex("signal"), _hex(bg)) >= 3.0
    assert not re.search(r"[^-]color:\s*var\(--signal\)", CSS)


@pytest.mark.skipif(not Path("ui/dist/index.html").exists(), reason="UI not built (cd ui && npm ci && npm run build)")
def test_built_ui_is_served_and_has_no_external_urls():
    c = TestClient(create_api("."))
    html = c.get("/").text
    assert "<div id=\"root\">" in html
    for asset in re.findall(r'(?:src|href)="(/assets/[^"]+)"', html):
        body = c.get(asset).text
        assert "fonts.googleapis" not in body and "cdn." not in body
    assert c.get("/api/health").json()["ok"]

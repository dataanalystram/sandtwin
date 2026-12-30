"""Browser checks for the UI (DESIGN.md §8 D1, D3, D4, D5) plus content truth against the API.

Runs against a local API child process by default, or against a deployed site:
    SANDTWIN_URL=https://… pytest -m e2e tests/test_ui_e2e.py
    SANDTWIN_URL=https://dataanalystram.github.io/sandtwin SANDTWIN_STATIC=1 pytest -m e2e tests/test_ui_e2e.py  (static build)
"""

import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pytest

from sandtwin.recorder import chromium_path
from sandtwin.serve import _spawn, free_port

ROOT = Path(__file__).resolve().parents[1]
AXE = ROOT / "ui" / "node_modules" / "axe-core" / "axe.min.js"
pytestmark = [pytest.mark.e2e, pytest.mark.skipif(chromium_path() is None, reason="needs chromium")]


@pytest.fixture(scope="module")
def base():
    url = os.environ.get("SANDTWIN_URL")
    if url:
        yield url.rstrip("/")
        return
    assert (ROOT / "ui" / "dist" / "index.html").exists(), "build the UI first: cd ui && npm ci && npm run build"
    port = free_port()
    srv = _spawn([sys.executable, "-m", "sandtwin", "api", "--port", str(port)], f"http://127.0.0.1:{port}", "/api/health", None, None, 20)
    try:
        yield srv.url
    finally:
        srv.stop()


def _proxy():
    """Deployed-URL runs from a sandbox behind an authenticating egress proxy (HTTPS_PROXY=http://user:pass@host:port)."""
    raw = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if not raw or not os.environ.get("SANDTWIN_URL"):
        return None
    u = urlparse(raw)
    px = {"server": f"{u.scheme}://{u.hostname}:{u.port}"}
    if u.username:
        px.update(username=u.username, password=u.password or "")
    return px


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=chromium_path(), args=["--no-sandbox"], proxy=_proxy())
        yield b
        b.close()


def api_base(base):
    return os.environ.get("SANDTWIN_API", base).rstrip("/")


def open_page(browser, base, **ctx):
    c = browser.new_context(**ctx)
    p = c.new_page()
    reqs = []
    p.on("request", lambda r: reqs.append(r.url))
    p.goto(base + "/", wait_until="networkidle")
    p.wait_for_selector(".reading", timeout=15000)
    return c, p, reqs


@pytest.mark.parametrize("viewport", [{"width": 1280, "height": 900}, {"width": 390, "height": 844}], ids=["desktop", "mobile"])
def test_d1_axe_no_serious_or_critical(browser, base, viewport):
    if not AXE.exists():
        pytest.skip("axe-core not installed (cd ui && npm ci)")
    c, p, _ = open_page(browser, base, viewport=viewport)
    p.add_script_tag(content=AXE.read_text())
    res = p.evaluate("async () => (await axe.run(document, {resultTypes: ['violations']})).violations"
                     ".map(v => ({id: v.id, impact: v.impact, n: v.nodes.length, help: v.help, nodes: v.nodes.map(x => x.target.join(' ') + ' :: ' + (x.any[0] || {}).message)}))")
    c.close()
    bad = [v for v in res if v["impact"] in ("serious", "critical")]
    assert bad == [], json.dumps(bad, indent=1)


COUNT_WIDTH_WRITES = """
window.__widthWrites = 0;
new MutationObserver(ms => { for (const m of ms) if (m.target.classList && m.target.classList.contains('fill')) window.__widthWrites++; })
  .observe(document, {subtree: true, attributes: true, attributeFilter: ['style']});
"""


def _writes_per_bar(browser, base, mode):
    c = browser.new_context(reduced_motion=mode)
    c.add_init_script(COUNT_WIDTH_WRITES)
    p = c.new_page()
    p.goto(base + "/")
    p.wait_for_selector(".scale .fill", timeout=15000)
    time.sleep(0.8)  # longer than the 400 ms max transition
    bars = p.locator(".scale .fill").count()
    writes = p.evaluate("window.__widthWrites")
    c.close()
    return writes / bars


def test_d3_reduced_motion_jumps_to_end_state(browser, base):
    assert _writes_per_bar(browser, base, "reduce") == 0  # rendered at the measured value; no tween writes


def test_d3_motion_runs_when_allowed(browser, base):
    """Control for D3: without the preference the bars animate (many frames), so the reduced-motion test can fail."""
    assert _writes_per_bar(browser, base, "no-preference") > 5


def test_d4_no_third_party_requests(browser, base):
    c, p, reqs = open_page(browser, base)
    c.close()
    allowed = {urlparse(base).netloc, urlparse(api_base(base)).netloc}
    foreign = [u for u in reqs if urlparse(u).scheme in ("http", "https") and urlparse(u).netloc not in allowed]
    assert foreign == []


def test_d5_every_reading_has_a_denominator(browser, base):
    c, p, _ = open_page(browser, base)
    texts = p.eval_on_selector_all(".reading", "els => els.map(e => e.textContent)")
    c.close()
    assert texts and all("/" in t for t in texts), texts


def test_numbers_on_screen_match_the_api(browser, base):
    path = "/api/subjects.json" if os.environ.get("SANDTWIN_STATIC") == "1" else "/api/subjects"
    subj = {s["subject"]: s for s in httpx.get(api_base(base) + path, timeout=20, trust_env="127.0.0.1" not in base).json()}
    held, memos = subj["flaskr"]["held_out"], subj["memos"]
    c, p, _ = open_page(browser, base)
    body = p.inner_text("main")
    rows = [p.locator(f"#{sec} ~ table.steps tbody tr").count() for sec in ("h-bench", "h-spa")]
    c.close()
    assert f"{held['passed']} / {held['steps']}" in body
    assert subj["flaskr"]["sources"]["held_out"] in body
    for split in ("held_out", "ablation_replay_only", "form_twin"):
        assert f"{memos[split]['passed']} / {memos[split]['steps']}" in body and memos["sources"][split] in body
    assert rows == [held["steps"], memos["held_out"]["steps"]]
    assert "placeholder" in body.lower()  # honesty label: episodes are not model output


def test_api_down_shows_an_error_not_a_blank_page(browser, base):
    c = browser.new_context()
    p = c.new_page()
    p.route("**/api/**", lambda r: r.fulfill(status=503, body="down"))
    p.goto(base + "/")
    p.wait_for_selector("[role=alert]", timeout=15000)
    c.close()

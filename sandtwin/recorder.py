"""Record a workflow on an app you own: per-step DOM snapshot, screenshot, events and network.

Everything is redacted before it is written: DOM text, typed values, request/response bodies and
headers. Screenshots are taken with Playwright's ``mask`` over password fields and any element whose
text matches a PII pattern, so pixels never carry what the text redaction removed.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from .capture import RECORDER_JS, SNAPSHOT_JS
from .redact import Redactor
from .workflow import NetCall, RecordedStep, Recording, Workflow

PII_LOCATE_JS = r"""
() => {
  const email = /[\w.+-]+@[\w-]+(\.[\w-]+)+/;
  const phone = /\+?\d[\d ().-]{8,}\d/g;
  const isPhone = (t) => (t.match(phone) || []).some(m => m.replace(/\D/g, '').length >= 9 && !/^\d{4}-\d{2}-\d{2}/.test(m.trim()));
  const out = new Set();
  const w = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
  let n;
  while ((n = w.nextNode())) { const t = n.textContent; if ((email.test(t) || isPhone(t)) && n.parentElement) out.add(window.__sandtwinSelector(n.parentElement)); }
  document.querySelectorAll('input[type="password"]').forEach(el => out.add(window.__sandtwinSelector(el)));
  return [...out].filter(Boolean).slice(0, 50);
}
"""

# Settle rule before each snapshot, the same on the real app and the twin: no fetch() in flight and the DOM unchanged
# for 300 ms (max 8 s). Playwright's "networkidle" never fires on apps that hold an event stream open (Memos /api/sse),
# and SPAs keep rendering after the last response (e.g. a list re-rendered from a cache update).
DOM_QUIET_JS = """
window.__sdtwLastMut = performance.now();
window.__sdtwInflight = 0;
new MutationObserver(() => { window.__sdtwLastMut = performance.now(); })
  .observe(document, {subtree: true, childList: true, attributes: true, characterData: true});
const __sdtwFetch = window.fetch;
window.fetch = function (...args) {
  window.__sdtwInflight++;
  return __sdtwFetch.apply(this, args).finally(() => { window.__sdtwInflight--; window.__sdtwLastMut = performance.now(); });
};
"""
SETTLED_JS = "() => window.__sdtwInflight === 0 && performance.now() - (window.__sdtwLastMut || 0) > 300"

MAX_BODY = 200_000  # bytes kept per request/response body


def chromium_path() -> str | None:
    p = os.environ.get("CHROMIUM_PATH", "/usr/bin/chromium")
    return p if Path(p).exists() else None


def egress_proxy(url: str) -> dict[str, str] | None:
    """Playwright proxy settings for a non-local URL when the machine sits behind HTTPS_PROXY (user:pass@host:port)."""
    host = urlparse(url).hostname or ""
    raw = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if not raw or host in ("127.0.0.1", "localhost"):
        return None
    u = urlparse(raw)
    px = {"server": f"{u.scheme}://{u.hostname}:{u.port}"}
    if u.username:
        px.update(username=u.username, password=u.password or "")
    return px


def relativize(url: str, base_url: str) -> str:
    """Same-origin URLs become path+query so the app's own host never reaches redaction or the twin."""
    u, b = urlparse(url), urlparse(base_url)
    if u.netloc == b.netloc:
        return (u.path or "/") + (("?" + u.query) if u.query else "")
    return url


def _json_or_none(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def _form_body(text: str) -> Any:
    from urllib.parse import parse_qs

    if not text:
        return None
    j = _json_or_none(text)
    if j is not None:
        return j
    try:
        return {k: v[0] if len(v) == 1 else v for k, v in parse_qs(text, keep_blank_values=True).items()}
    except ValueError:
        return None


def _evaluate_settled(page, script: str, tries: int = 6):  # noqa: ANN001
    """Evaluate after any in-flight navigation settles (a click may navigate a moment later)."""
    last: Exception | None = None
    for _ in range(tries):
        try:
            page.wait_for_load_state("load", timeout=5000)
            return page.evaluate(script)
        except Exception as e:  # noqa: BLE001 - "Execution context was destroyed" during navigation
            last = e
            time.sleep(0.25)
    raise RuntimeError(f"page never settled: {last}")


TEXT_TYPES = ("json", "x-www-form-urlencoded", "text/")


def request_body(req) -> Any:  # noqa: ANN001 - playwright Request (or a test double)
    """Parsed text body, or a size-only stub for binary bodies.

    Binary bodies (e.g. Connect/gRPC ``application/proto`` in Memos) are NEVER stored: text redaction cannot see
    inside them, and Memos' sign-up request carries the password in clear inside the protobuf. Playwright's
    ``post_data`` also raises UnicodeDecodeError on them, which used to abort the step.
    """
    try:
        raw = req.post_data_buffer
    except Exception:  # noqa: BLE001
        return None
    if not raw:
        return None
    ctype = (req.headers.get("content-type") or "").lower()
    if len(raw) > MAX_BODY:
        return {"_omitted": "too large", "bytes": len(raw), "content_type": ctype}
    if any(t in ctype for t in TEXT_TYPES) or not ctype:
        try:
            return _form_body(raw.decode("utf-8"))
        except UnicodeDecodeError:
            pass
    return {"_binary": True, "bytes": len(raw), "content_type": ctype}


class StepNetwork:
    """Collects same-origin document/xhr/fetch traffic for the current step."""

    def __init__(self, origin: str) -> None:
        self.origin = origin
        self.calls: list[dict[str, Any]] = []

    def on_response(self, resp) -> None:  # noqa: ANN001 - playwright object
        req = resp.request
        if req.resource_type not in {"document", "xhr", "fetch"}:
            return
        if urlparse(req.url).netloc != urlparse(self.origin).netloc:
            return
        body = None
        try:
            if "json" in (resp.headers.get("content-type") or ""):
                txt = resp.text()
                if len(txt) <= MAX_BODY:
                    body = _json_or_none(txt)
        except Exception:  # noqa: BLE001 - response bodies can vanish on navigation
            body = None
        self.calls.append(
            {
                "method": req.method,
                "url": req.url,
                "status": resp.status,
                "resource_type": req.resource_type,
                "request_body": request_body(req),
                "response_json": body,
            }
        )

    def take(self) -> list[dict[str, Any]]:
        out, self.calls = self.calls, []
        return out


def record(
    workflow: Workflow,
    base_url: str,
    out_dir: str | Path,
    app_name: str = "app",
    viewport: tuple[int, int] = (1280, 800),
    trace: bool = False,
    idle_timeout_ms: int = 5000,
    max_steps: int | None = None,
    action_timeout_ms: int = 30000,
    traffic_dir: str | Path | None = None,
    clock: str | None = None,
) -> Recording:
    """Run ``workflow`` against ``base_url`` and write a redacted recording to ``out_dir``.

    ``idle_timeout_ms`` caps the network-idle wait after each action (use ~1500 on twins, which
    have no background traffic). ``max_steps`` replays only a prefix, for debugging in pieces.
    ``traffic_dir``: also capture full request/response bytes (scrubbed) for an SPA twin (sandtwin.traffic).
    ``clock``: ISO time to pin the browser clock to (SPAs render relative times like "2 minutes ago").
    """
    from playwright.sync_api import sync_playwright

    out = Path(out_dir)
    (out / "steps").mkdir(parents=True, exist_ok=True)
    red = Redactor()
    steps: list[RecordedStep] = []
    events: list[dict[str, Any]] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium_path(), args=["--no-sandbox"], proxy=egress_proxy(base_url))
        ctx = browser.new_context(viewport={"width": viewport[0], "height": viewport[1]}, device_scale_factor=1)
        if trace:  # raw trace is unredacted: local debugging only, never uploaded
            ctx.tracing.start(screenshots=True, snapshots=True)
        ctx.expose_binding("__sandtwin_push", lambda source, ev: events.append(ev))
        ctx.add_init_script(RECORDER_JS)
        ctx.add_init_script(DOM_QUIET_JS)
        cap = None
        if traffic_dir is not None:
            from .traffic import TrafficCapture

            cap = TrafficCapture(base_url)
            ctx.route("**/*", cap.handle)
        page = ctx.new_page()
        if clock:
            page.clock.set_fixed_time(clock)
        page.set_default_timeout(action_timeout_ms)  # twins: a missing element should fail fast, not hang 30 s
        net = StepNetwork(base_url)
        page.on("response", net.on_response)
        page.on("dialog", lambda d: (events.append({"type": "dialog", "text": d.message[:200]}), d.accept()))

        for i, st in enumerate(workflow.steps[:max_steps]):
            url_before = page.url
            if cap is not None:
                cap.step = i
            events.clear()
            ok, err = True, ""
            input_type, field_name = "", ""
            try:
                if st.action == "goto":
                    page.goto(urljoin(base_url, st.url), wait_until="load")
                else:
                    loc = page.locator(st.selector).first
                    if st.action in {"fill", "select"}:
                        input_type = (loc.get_attribute("type") or "").lower()
                        field_name = loc.get_attribute("name") or ""
                        if input_type == "password":
                            red.add_secret(st.value)
                    if st.action == "fill":
                        loc.fill(st.value)
                        loc.dispatch_event("change")
                    elif st.action == "select":
                        loc.select_option(st.value)
                    elif st.action == "check":
                        loc.check()
                    elif st.action == "click":
                        loc.click()
                    elif st.action == "press":
                        loc.press(st.value or "Enter")
                try:
                    page.wait_for_load_state("networkidle", timeout=idle_timeout_ms)
                except Exception:  # noqa: BLE001 - long-polling apps never go idle
                    time.sleep(0.3)
                try:
                    page.wait_for_function(SETTLED_JS, timeout=8000, polling=100)
                except Exception:  # noqa: BLE001 - an animated page never goes quiet; snapshot anyway
                    pass
            except Exception as e:  # noqa: BLE001 - recorded as a failed step, not a crash
                ok, err = False, f"{type(e).__name__}: {str(e)[:200]}"

            snap = _evaluate_settled(page, SNAPSHOT_JS)
            dom_file = f"steps/{i:03d}.html"
            (out / dom_file).write_text(red.html(snap["html"]))
            shot_file = f"steps/{i:03d}.png"
            try:
                sels = _evaluate_settled(page, PII_LOCATE_JS)
            except Exception:  # noqa: BLE001
                sels = []
            masks = [page.locator(s) for s in sels]
            page.screenshot(path=str(out / shot_file), mask=masks, mask_color="#121211", animations="disabled")

            calls = [
                NetCall(
                    method=c["method"],
                    url=red.text(relativize(c["url"], base_url)),
                    status=c["status"],
                    resource_type=c["resource_type"],
                    request_body=red.obj(c["request_body"]),
                    response_json=red.obj(c["response_json"]),
                )
                for c in net.take()
            ]
            safe_events = []
            for ev in events:
                ev = dict(ev)
                if "value" in ev:
                    ev["value"] = red.field_value(ev.get("name", ""), ev.get("value", ""), ev.get("input_type", ""))
                ev["text"] = red.text(ev.get("text", ""))
                ev["url"] = red.text(relativize(ev.get("url", ""), base_url))
                safe_events.append(ev)
            value = red.field_value(field_name, st.value, input_type) if st.action in {"fill", "select"} else st.value
            steps.append(
                RecordedStep(
                    index=i,
                    action=st.action,
                    selector=st.selector or st.url,
                    value=value,
                    url_before=red.text(relativize(url_before, base_url)),
                    url_after=red.text(relativize(page.url, base_url)),
                    title=red.text(snap["title"]),
                    dom_file=dom_file,
                    screenshot_file=shot_file,
                    events=safe_events,
                    network=calls,
                    input_type=input_type,
                    field_name=field_name,
                    ok=ok,
                    error=red.text(err),
                )
            )
        if trace:
            ctx.tracing.stop(path=str(out / "trace.local.zip"))
        ctx.close()
        browser.close()
    if cap is not None:
        scrub = cap.write(traffic_dir, red.extra_values)
        for k, v in scrub.items():
            red.counts[f"traffic_{k}"] = red.counts.get(f"traffic_{k}", 0) + v

    rec = Recording(
        app=app_name,
        workflow=workflow.name,
        base_url=base_url,
        viewport=viewport,
        steps=steps,
        redaction_counts=dict(red.counts),
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    (out / "recording.json").write_text(rec.to_json())
    return rec


def main(argv: list[str] | None = None) -> None:
    """python -m sandtwin.recorder --app flaskr --workflow W.json --out DIR  (starts Flaskr in its own process)
    python -m sandtwin.recorder --url http://127.0.0.1:PORT --workflow W.json --out DIR"""
    import argparse

    from .serve import start_flaskr, start_memos

    ap = argparse.ArgumentParser(prog="sandtwin.recorder")
    ap.add_argument("--workflow", required=True)
    ap.add_argument("--out", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--app", choices=["flaskr", "memos"])
    g.add_argument("--url")
    ap.add_argument("--name", default="app")
    a = ap.parse_args(argv)
    from .serve import exit_on_sigterm

    exit_on_sigterm()
    wf = Workflow.load(a.workflow)
    if a.url:
        rec = record(wf, a.url, a.out, app_name=a.name)
    elif a.app == "memos":
        with start_memos(data_dir=Path(a.out).resolve().parent / "memos-data", log_dir=Path(a.out).resolve().parent) as srv:
            rec = record(wf, srv.url, a.out, app_name="memos", idle_timeout_ms=2500)
    else:
        with start_flaskr(Path(a.out).resolve().parent / "flaskr.sqlite", log_dir=Path(a.out).resolve().parent) as srv:
            rec = record(wf, srv.url, a.out, app_name="flaskr")
    print(json.dumps({"steps": len(rec.steps), "ok": sum(s.ok for s in rec.steps), "redactions": rec.redaction_counts}))


if __name__ == "__main__":
    main()

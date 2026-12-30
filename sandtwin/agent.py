"""Computer-use agent runner: an agent works a task on the twin; the verifier decides, not the agent.

Each step:
  observe  → screenshot + set-of-marks (every visible interactive element gets a number; boxes are drawn on a
             copy of the screenshot, the page itself is only tagged with a data attribute)
  decide   → a policy returns one JSON action  {"action": click|fill|select|goto|done, "mark", "value", "reason"}
  act      → Playwright executes it; a bad action is fed back as an error and the agent retries (bounded)
End: the twin's state is read out of band and ``tasks.verify`` decides. If the agent said "done" but the
verifier failed, the episode is a FALSE PASS — the failure Sandtwin exists to catch.

Policies:
- ``NemotronPolicy``: NVIDIA Nemotron 3.5 Super VL (``llm.NemotronClient``; provider chosen by base URL and
  recorded on every step), one marked screenshot per request plus the numbered mark list. If the provider
  refuses images (``VisionUnavailable``) the policy continues on the numbered mark list alone and labels every
  such step ``modality: text-marks``. ``record`` mode saves responses as fixtures.
- ``RecordedPolicy``: replays a JSONL of responses. Every line carries ``source``: ``nemotron-recorded`` for
  responses saved from Token Factory, or ``scripted-placeholder`` for hand-written stand-ins used before a
  key exists. Placeholders are never reported as model performance.
"""

from __future__ import annotations

import io
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx
from PIL import Image, ImageDraw

from .infer import TwinSpec
from .tasks import Task, verify

MARKS_JS = r"""
() => {
  const sel = 'a[href], button, input:not([type=hidden]), textarea, select, [role=button], [onclick]';
  const out = [];
  document.querySelectorAll('[data-sandtwin-mark]').forEach(e => e.removeAttribute('data-sandtwin-mark'));
  let i = 0;
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    if (r.width < 2 || r.height < 2 || st.visibility === 'hidden' || st.display === 'none') continue;
    el.setAttribute('data-sandtwin-mark', String(i));
    out.push({mark: i, tag: el.tagName.toLowerCase(), type: (el.getAttribute('type') || '').toLowerCase(),
              name: el.getAttribute('name') || el.id || '', text: (el.innerText || el.value || '').trim().slice(0, 60),
              label: (el.labels && el.labels[0] ? el.labels[0].innerText.trim() : (el.getAttribute('aria-label') || '')).slice(0, 40),
              context: (() => { const c = el.closest('article, li, tr, section'); const h = c && c.querySelector('h1, h2, h3, .title');
                                return h && h !== el ? h.innerText.trim().slice(0, 50) : ''; })(),
              box: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]});
    i++;
    if (i >= 80) break;
  }
  return out;
}
"""

ACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["click", "fill", "select", "goto", "done"]},
        "mark": {"type": "integer"},
        "value": {"type": "string"},
        "reason": {"type": "string", "maxLength": 200},
    },
    "required": ["action", "reason"],
}

SYSTEM = (
    "You operate a web app through numbered marks. Each turn you get the task, the page URL, the list of marks, "
    "the last error if any, and a screenshot with the marks drawn. Reply with ONE JSON action: click a mark, fill a "
    "mark with value, select an option, goto a same-site path, or done when the task is complete. Never claim done "
    "unless the page shows the change was saved."
)
SYSTEM_TEXT = (
    "You operate a web app through numbered marks. Each turn you get the task, the page URL, the numbered list of "
    "interactive elements on the page (no screenshot), your previous actions, and the last error if any. Reply with ONE "
    "JSON action: click a mark, fill a mark with value, select an option, goto a same-site path, or done when the task "
    "is complete. Never claim done unless the page shows the change was saved."
)


@dataclass
class Observation:
    url: str
    marks: list[dict[str, Any]]
    screenshot: bytes  # PNG with marks drawn
    error: str = ""


@dataclass
class AgentStep:
    index: int
    url: str
    action: dict[str, Any]
    ok: bool
    error: str = ""
    source: str = ""
    model: str = ""
    provider: str = ""
    cost_usd: float = 0.0
    modality: str = ""
    tokens: int = 0
    latency_s: float = 0.0


@dataclass
class AgentEpisode:
    task_id: str
    policy: str
    steps: list[AgentStep] = field(default_factory=list)
    claimed_done: bool = False
    verified: bool = False
    reason: str = ""
    seconds: float = 0.0

    @property
    def false_pass(self) -> bool:
        return self.claimed_done and not self.verified

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"false_pass": self.false_pass}


class Policy(Protocol):
    name: str

    def decide(self, task: Task, obs: Observation, step: int) -> tuple[dict[str, Any], dict[str, Any]]:
        """Return (action, meta) where meta has source/model/provider/cost_usd."""


def draw_marks(png: bytes, marks: list[dict[str, Any]]) -> bytes:
    im = Image.open(io.BytesIO(png)).convert("RGB")
    d = ImageDraw.Draw(im)
    for m in marks:
        x, y, w, h = m["box"]
        d.rectangle([x, y, x + w, y + h], outline=(232, 67, 26), width=2)
        d.rectangle([x, max(0, y - 12), x + 8 + 7 * len(str(m["mark"])), y], fill=(232, 67, 26))
        d.text((x + 3, max(0, y - 12)), str(m["mark"]), fill=(255, 255, 255))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def prompt_text(task: Task, obs: Observation) -> str:
    lines = [f"TASK: {task.instruction}", f"URL: {obs.url}", "MARKS:"]
    for m in obs.marks:
        desc = " ".join(x for x in (m["tag"], m["type"], f'name={m["name"]}' if m["name"] else "", f'label="{m["label"]}"' if m["label"] else "",
                                    f'text="{m["text"]}"' if m["text"] else "", f'in="{m["context"]}"' if m.get("context") else "") if x)
        lines.append(f'[{m["mark"]}] {desc}')
    if obs.error:
        lines.append(f"LAST ERROR: {obs.error}")
    return "\n".join(lines)


class NemotronPolicy:
    name = "nemotron"

    def __init__(self, client, vision: bool = True) -> None:  # noqa: ANN001 - llm.NemotronClient
        self.client = client
        self.vision = vision
        self.history: dict[str, list[str]] = {}

    def decide(self, task: Task, obs: Observation, step: int) -> tuple[dict[str, Any], dict[str, Any]]:
        from .llm import Image_, VisionUnavailable

        hist = self.history.setdefault(task.id, [])
        if step == 0:
            hist.clear()
        text = prompt_text(task, obs) + ("\nPREVIOUS ACTIONS:\n" + "\n".join(hist[-8:]) if hist else "")
        act = None
        modality = "text-marks"
        if self.vision:
            im = Image.open(io.BytesIO(obs.screenshot))
            img = Image_(png=obs.screenshot, width=im.width, height=im.height)
            try:
                act = self.client.chat_json("agent", SYSTEM, text, ACTION_SCHEMA, image=img, max_tokens=200)
                modality = "image+marks"
            except VisionUnavailable:
                self.vision = False
        if act is None:
            act = self.client.chat_json("agent", SYSTEM_TEXT, text, ACTION_SCHEMA, max_tokens=200)
        hist.append(f"{step}: {json.dumps({k: act.get(k) for k in ('action', 'mark', 'value') if k in act})} at {obs.url}")
        lc = self.client.last_call
        src = "nemotron-recorded" if self.client.mode == "fixture" else "nemotron-live"
        u = lc.get("usage") or {}
        return act, {"source": src, "model": lc.get("model_served") or self.client.model, "provider": lc.get("provider", self.client.provider),
                     "cost_usd": float(lc.get("cost_usd") or lc.get("recorded_cost_usd") or 0.0), "modality": modality,
                     "tokens": int(u.get("total_tokens") or (u.get("prompt_tokens", 0) + u.get("completion_tokens", 0))),
                     "latency_s": float(lc.get("latency_s") or 0.0)}


class RecordedPolicy:
    """Replays responses from a JSONL file: one object per line {task_id, step, action, source, model?}."""

    name = "recorded"

    def __init__(self, path: str | Path) -> None:
        self.by_key: dict[tuple[str, int], dict[str, Any]] = {}
        for line in Path(path).read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                if r.get("source") not in {"nemotron-recorded", "scripted-placeholder"}:
                    raise ValueError("every recorded response needs source nemotron-recorded or scripted-placeholder")
                self.by_key[(r["task_id"], int(r["step"]))] = r

    def decide(self, task: Task, obs: Observation, step: int) -> tuple[dict[str, Any], dict[str, Any]]:
        r = self.by_key.get((task.id, step))
        if r is None:  # ran out of recorded turns → the recorded agent gives up (not a claim of success)
            return {"action": "done", "reason": "no recorded response", "giveup": True}, {"source": "recorded-exhausted"}
        return r["action"], {"source": r["source"], "model": r.get("model", ""), "provider": r.get("provider", ""), "cost_usd": 0.0}


def _act(page, act: dict[str, Any], base_url: str) -> None:  # noqa: ANN001 - playwright Page
    kind = act.get("action")
    if kind == "goto":
        path = str(act.get("value", "/"))
        if not path.startswith("/") or path.startswith("//") or path.startswith("/__twin"):
            raise ValueError("goto must be a same-site path (control endpoints are off limits)")
        page.goto(base_url + path, wait_until="load")
        return
    if "mark" not in act:
        raise ValueError(f"{kind} needs a mark")
    loc = page.locator(f'[data-sandtwin-mark="{int(act["mark"])}"]')
    if loc.count() == 0:
        raise ValueError(f'mark {act["mark"]} does not exist on this page')
    if kind == "click":
        loc.first.click(timeout=3000)
    elif kind == "fill":
        loc.first.fill(str(act.get("value", "")), timeout=3000)
    elif kind == "select":
        loc.first.select_option(str(act.get("value", "")), timeout=3000)
    else:
        raise ValueError(f"unknown action {kind!r}")


def run_agent_episode(srv, task: Task, spec: TwinSpec, policy: Policy, max_steps: int = 20, max_errors: int = 4,  # noqa: ANN001
                      shots_dir: str | Path | None = None, env=None, dialogs: str = "accept") -> AgentEpisode:  # noqa: ANN001
    """One episode. ``env`` (``envs.TwinEnv`` by default, or ``envs.RealFlaskrEnv``) resets and reads state out of
    band; the browser never gets a control token. ``dialogs``: "accept" (default) accepts a confirm()/alert() and tells
    the agent on its next turn; "dismiss" is Playwright's default (what the first transfer run used)."""
    from playwright.sync_api import sync_playwright

    from .envs import TwinEnv
    from .recorder import chromium_path

    env = env or TwinEnv(srv, "agent_" + task.id.replace("-", "_")[:50])
    t0 = time.monotonic()
    ep = AgentEpisode(task.id, policy.name)
    before = env.reset(task)
    shots = Path(shots_dir) if shots_dir else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium_path(), args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1280, "height": 800}, device_scale_factor=1,
                                  extra_http_headers=env.browser_headers())
        page = ctx.new_page()
        page.set_default_timeout(5000)
        seen_dialogs: list[str] = []

        def on_dialog(d) -> None:  # noqa: ANN001 - playwright Dialog
            seen_dialogs.append(d.message[:120])
            d.accept() if dialogs == "accept" else d.dismiss()

        page.on("dialog", on_dialog)
        page.goto(env.url + "/", wait_until="load")
        error, errors = "", 0
        for i in range(max_steps):
            try:
                page.wait_for_load_state("load", timeout=3000)
                marks = page.evaluate(MARKS_JS)
            except Exception as e:  # noqa: BLE001 - navigation race; observe again next turn
                error = f"page not ready: {type(e).__name__}"
                marks = []
            png = draw_marks(page.screenshot(), marks)
            if shots:
                (shots / f"{i:03d}.png").write_bytes(png)
            if seen_dialogs:
                note = f'browser dialog "{seen_dialogs[-1]}" was {"accepted" if dialogs == "accept" else "dismissed"}'
                error = f"{error}; {note}" if error else note
                seen_dialogs.clear()
            obs = Observation(page.url.replace(env.url, "") or "/", marks, png, error)
            act, meta = policy.decide(task, obs, i)
            step = AgentStep(i, obs.url, act, True, "", meta.get("source", ""), meta.get("model", ""), meta.get("provider", ""),
                             float(meta.get("cost_usd", 0.0)), meta.get("modality", ""), int(meta.get("tokens", 0)),
                             float(meta.get("latency_s", 0.0)))
            if act.get("action") == "done":
                ep.claimed_done = not act.get("giveup", False)
                ep.steps.append(step)
                break
            try:
                _act(page, act, env.url)
                try:
                    page.wait_for_load_state("networkidle", timeout=1500)
                except Exception:  # noqa: BLE001
                    pass
                error = ""
            except Exception as e:  # noqa: BLE001 - fed back to the agent, bounded by max_errors
                step.ok, step.error = False, f"{type(e).__name__}: {str(e)[:160]}"
                error, errors = step.error, errors + 1
            ep.steps.append(step)
            if errors > max_errors:
                break
        ctx.close()
        browser.close()
    after = env.state()
    ep.verified, ep.reason = verify(task, before, after)
    ep.seconds = round(time.monotonic() - t0, 1)
    return ep


def main(argv: list[str] | None = None) -> None:
    """python -m sandtwin.agent --rec REC --responses R.jsonl --out DIR [--tasks ID,ID]  (recorded mode)
    python -m sandtwin.agent --rec REC --live --out DIR   (provider from SANDTWIN_LLM_BASE_URL; spend cap applies)"""
    import argparse

    from .infer import infer
    from .serve import start_twin
    from .tasks import generate
    from .twin import compile_twin

    ap = argparse.ArgumentParser(prog="sandtwin.agent")
    ap.add_argument("--rec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--responses")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--record", action="store_true", help="with --live: save responses as fixtures for CI")
    ap.add_argument("--tasks", default="")
    ap.add_argument("--max-steps", type=int, default=20)
    a = ap.parse_args(argv)
    from .serve import exit_on_sigterm

    exit_on_sigterm()
    if bool(a.responses) == bool(a.live):
        ap.error("choose exactly one of --responses (recorded) or --live")
    if a.live:
        from .llm import NemotronClient

        policy: Policy = NemotronPolicy(NemotronClient(mode="record" if a.record else "live"))
    else:
        policy = RecordedPolicy(a.responses)
    out = Path(a.out)
    spec = infer(a.rec)
    compile_twin(a.rec, spec, out / "twin")
    wanted = {x for x in a.tasks.split(",") if x}
    tasks = [t for t in generate(spec) if not wanted or t.id in wanted]
    results = []
    with start_twin(out / "twin", data_dir=out / "twin-data", log_dir=out) as srv:
        for t in tasks:
            ep = run_agent_episode(srv, t, spec, policy, a.max_steps, shots_dir=out / "shots" / t.id)
            results.append(ep.to_dict())
            print(json.dumps({"task": t.id, "claimed_done": ep.claimed_done, "verified": ep.verified,
                              "false_pass": ep.false_pass, "steps": len(ep.steps), "reason": ep.reason}), flush=True)
    (out / "episodes.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()

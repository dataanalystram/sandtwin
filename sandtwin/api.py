"""Read-only HTTP API over Sandtwin results (what the UI and judges read). No model calls, no browser here.

    python -m sandtwin api [--port 8090] [--root .]

Endpoints (GET only; every name is checked against a fixed allow-list, never used as a raw path):
  /api/health                       → {"ok": true, "version"}
  /api/subjects                     → subjects with their headline numbers and source files
  /api/fidelity/{subject}/{split}   → per-step fidelity report (split: in_sample | held_out | form_twin | ablation_replay_only | deployed)
  /api/tasks/{subject}              → task suite with soundness checks
  /api/episodes/{subject}           → agent episodes (labelled by response source)
  /api/export/{subject}             → NeMo Gym export evidence (markdown)
Rate limit: token bucket per client IP (default 60 requests / minute) → 429 with Retry-After.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from . import __version__

FILES: dict[str, dict[str, str]] = {
    "flaskr": {
        "in_sample": "examples/flaskr/fidelity-replay.json",
        "held_out": "examples/flaskr/heldout/fidelity-replay.json",
        "tasks": "examples/flaskr/tasks/suite.json",
        "episodes": "examples/flaskr/agent/episodes.json",
        "export": "exports/nemo_gym/sandtwin_flaskr/EVIDENCE.md",
    },
    "memos": {
        "form_twin": "examples/memos/fidelity-replay.json",  # the honest "before": form-app twin on an SPA
        "in_sample": "examples/memos/spa/in_sample/fidelity-replay.json",
        "held_out": "examples/memos/spa/heldout/fidelity-replay.json",
        "ablation_replay_only": "examples/memos/spa/ablation_replay_only/fidelity-replay.json",
        "deployed": "examples/memos/spa/deployed/fidelity-replay.json",  # the public Render twin, scored over the internet
    },
}
SPLITS = ("in_sample", "held_out", "form_twin", "ablation_replay_only", "deployed")


class RateLimiter:
    def __init__(self, per_minute: int = 60) -> None:
        self.rate, self.cap = per_minute / 60.0, float(per_minute)
        self.buckets: dict[str, tuple[float, float]] = {}
        self.lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, float]:
        now = time.monotonic()
        with self.lock:
            tokens, last = self.buckets.get(key, (self.cap, now))
            tokens = min(self.cap, tokens + (now - last) * self.rate)
            if tokens >= 1:
                self.buckets[key] = (tokens - 1, now)
                return True, 0.0
            self.buckets[key] = (tokens, now)
            return False, (1 - tokens) / self.rate


def create_api(root: str | Path = ".", per_minute: int = 60) -> FastAPI:
    root = Path(root).resolve()
    app = FastAPI(title="Sandtwin API", version=__version__, docs_url=None, redoc_url=None)
    limiter = RateLimiter(per_minute)
    from fastapi.middleware.gzip import GZipMiddleware

    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.middleware("http")
    async def limit(request: Request, call_next):  # noqa: ANN001, ANN202
        ok, wait = limiter.allow(request.client.host if request.client else "?")
        if not ok:
            return JSONResponse({"error": "rate limited"}, status_code=429, headers={"Retry-After": str(int(wait) + 1)})
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        immutable = request.url.path.startswith("/assets/")  # Vite content-hashed file names
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable" if immutable else "public, max-age=60"
        return resp

    def path_for(subject: str, kind: str) -> Path:
        rel = FILES.get(subject, {}).get(kind)
        if rel is None:
            raise HTTPException(404, f"no {kind} for {subject!r}")
        p = (root / rel).resolve()
        if root not in p.parents or not p.exists():
            raise HTTPException(404, f"{kind} for {subject!r} not generated yet")
        return p

    def load(subject: str, kind: str) -> Any:
        return json.loads(path_for(subject, kind).read_text())

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__}

    @app.get("/api/subjects")
    def subjects() -> list[dict[str, Any]]:
        out = []
        for name, files in FILES.items():
            row: dict[str, Any] = {"subject": name, "sources": {}}
            for split in SPLITS:
                if split in files and (root / files[split]).exists():
                    rep = load(name, split)
                    s = rep["summary"]
                    exact = sum(st["text_sim"] >= 0.9995 for st in rep["steps"])
                    row[split] = {"passed": s["all_pass"], "steps": s["steps"], "text_exact": exact,
                                  "twin": s.get("twin", "form")}
                    row["sources"][split] = files[split]
            if "tasks" in files and (root / files["tasks"]).exists():
                t = load(name, "tasks")
                row["tasks"] = {"sound": len(t["tasks"]), "rejected": len(t["rejected"])}
                row["sources"]["tasks"] = files["tasks"]
            out.append(row)
        return out

    @app.get("/api/fidelity/{subject}/{split}")
    def fidelity(subject: str, split: str) -> Any:
        if split not in SPLITS:
            raise HTTPException(400, f"split must be one of {', '.join(SPLITS)}")
        return load(subject, split)

    @app.get("/api/tasks/{subject}")
    def tasks(subject: str) -> Any:
        return load(subject, "tasks")

    @app.get("/api/episodes/{subject}")
    def episodes(subject: str) -> Any:
        return load(subject, "episodes")

    @app.get("/api/export/{subject}", response_class=PlainTextResponse)
    def export(subject: str) -> str:
        return path_for(subject, "export").read_text()

    ui = root / "ui" / "dist"
    if ui.is_dir():  # built React UI (ui/), served from the same origin so it needs no CORS
        from fastapi.staticfiles import StaticFiles

        app.mount("/", StaticFiles(directory=ui, html=True), name="ui")
    return app


def main(argv: list[str] | None = None) -> None:
    import argparse

    import uvicorn

    ap = argparse.ArgumentParser(prog="sandtwin api")
    ap.add_argument("--root", default=".")
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args(argv)
    port = int(os.environ.get("PORT", a.port))  # hosting platforms (Render) pass the port in $PORT
    uvicorn.run(create_api(a.root), host=a.host, port=port, log_level="warning", proxy_headers=True)

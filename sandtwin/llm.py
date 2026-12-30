"""Nebius Token Factory client for NVIDIA Nemotron 3.5 Super VL — the only model path in Sandtwin.

Guarantees (each covered by tests/test_llm.py):
- Direct call to Token Factory (OpenAI-compatible ``/chat/completions``); the base URL must be a
  ``*.nebius.com`` host, so no third-party router can be configured by accident.
- PII guard: every text part is scanned before sending; a request that still contains an e-mail,
  key, token or card number is refused (recordings are redacted upstream; this is the backstop).
- Hard spend cap: the projected cost of a call (text ≈ chars/4, images via ``vision_tokens``, plus
  ``max_tokens`` of output) must fit under ``SANDTWIN_SPEND_CAP_USD``; actual ``usage`` is recorded.
- Retries 429/529/5xx with exponential backoff + jitter (Token Factory rate-limit docs).
- Fixture mode (``SANDTWIN_LLM_MODE=fixture``) replays responses saved by ``record`` mode, keyed by a
  hash of the request, so tests and the hosted demo never spend credits and are labelled "recorded".
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import random
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from .redact import contains_pii
from .vision_tokens import image_tokens

DEFAULT_BASE_URL = "https://api.tokenfactory.nebius.com/v1/"
DEFAULT_MODEL = "nvidia/Nemotron-3.5-Super-VL"
PRICE_IN = 0.30 / 1_000_000   # USD per input token (nebius.com/models/nvidia/Nemotron-3.5-Super-VL, 30 Dec 2026)
PRICE_CACHED = 0.06 / 1_000_000
PRICE_OUT = 0.90 / 1_000_000
ALLOWED_HOST_SUFFIX = ".nebius.com"


class BudgetExceeded(RuntimeError):
    pass


class PIIRefused(RuntimeError):
    pass


class FixtureMissing(RuntimeError):
    pass


class Ledger:
    """Append-only JSONL ledger of every model call with tokens and cost; enforces the cap."""

    def __init__(self, path: str | Path, cap_usd: float) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.cap = cap_usd
        self.lock = threading.Lock()

    def spent(self) -> float:
        if not self.path.exists():
            return 0.0
        total = 0.0
        for line in self.path.read_text().splitlines():
            try:
                total += float(json.loads(line).get("cost_usd", 0.0))
            except (ValueError, TypeError):
                continue
        return total

    def check(self, projected: float) -> None:
        if self.spent() + projected > self.cap:
            raise BudgetExceeded(f"projected ${projected:.4f} would exceed cap ${self.cap:.2f} (spent ${self.spent():.4f})")

    def add(self, entry: dict[str, Any]) -> None:
        with self.lock, self.path.open("a") as f:
            f.write(json.dumps(entry) + "\n")


@dataclass
class Image_:
    png: bytes
    width: int
    height: int

    @classmethod
    def from_path(cls, path: str | Path) -> Image_:
        from PIL import Image

        data = Path(path).read_bytes()
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size
        return cls(png=data, width=w, height=h)

    def data_url(self) -> str:
        return "data:image/png;base64," + base64.b64encode(self.png).decode()


def _canonical(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:24]


class NemotronClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        mode: str | None = None,
        fixtures_dir: str | Path | None = None,
        ledger: Ledger | None = None,
        transport: httpx.BaseTransport | None = None,
        max_retries: int = 4,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get("NEBIUS_API_KEY", "")
        self.base_url = (base_url or os.environ.get("NEBIUS_BASE_URL") or DEFAULT_BASE_URL).rstrip("/") + "/"
        host = urlparse(self.base_url).hostname or ""
        if urlparse(self.base_url).scheme != "https" or not (host == "nebius.com" or host.endswith(ALLOWED_HOST_SUFFIX)):
            raise ValueError("NEBIUS_BASE_URL must be an https Nebius Token Factory host (no third-party routers)")
        self.model = model or os.environ.get("SANDTWIN_MODEL", DEFAULT_MODEL)
        self.mode = mode or os.environ.get("SANDTWIN_LLM_MODE") or ("live" if self.api_key else "fixture")
        if self.mode not in {"live", "record", "fixture"}:
            raise ValueError("mode must be live, record or fixture")
        self.fixtures = Path(fixtures_dir or os.environ.get("SANDTWIN_FIXTURES", "fixtures/llm"))
        self.ledger = ledger or Ledger(os.environ.get("SANDTWIN_LEDGER", "runs/ledger.jsonl"),
                                       float(os.environ.get("SANDTWIN_SPEND_CAP_USD", "2.00")))
        self.transport = transport
        self.max_retries = max_retries

    # ------------------------------------------------------------------ helpers
    def build_messages(self, system: str, text: str, image: Image_ | None = None) -> list[dict[str, Any]]:
        content: list[dict[str, Any]] = [{"type": "text", "text": text}]
        if image is not None:
            content.append({"type": "image_url", "image_url": {"url": image.data_url()}})
        return [{"role": "system", "content": system}, {"role": "user", "content": content}]

    @staticmethod
    def projected_cost(messages: list[dict[str, Any]], max_tokens: int, images: list[Image_]) -> float:
        chars = 0
        for m in messages:
            c = m["content"]
            if isinstance(c, str):
                chars += len(c)
            else:
                chars += sum(len(p.get("text", "")) for p in c if p.get("type") == "text")
        tin = chars / 4 + sum(image_tokens(i.width, i.height) for i in images)
        return tin * PRICE_IN + max_tokens * PRICE_OUT

    @staticmethod
    def pii_check(messages: list[dict[str, Any]]) -> None:
        for m in messages:
            c = m["content"]
            parts = [c] if isinstance(c, str) else [p.get("text", "") for p in c if p.get("type") == "text"]
            for t in parts:
                kinds = contains_pii(t)
                if kinds:
                    raise PIIRefused(f"refusing to send PII to the model: {kinds}")

    # ------------------------------------------------------------------ call
    def chat_json(
        self,
        role: str,
        system: str,
        text: str,
        schema: dict[str, Any],
        image: Image_ | None = None,
        max_tokens: int = 800,
        temperature: float = 0.2,
        reasoning: bool = False,
    ) -> dict[str, Any]:
        """Structured-output call. ``role`` labels the ledger line (analyse, judge, patch, agent)."""
        messages = self.build_messages(system, text, image)
        self.pii_check(messages)
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "guided_json": schema,
        }
        if not reasoning:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        key = _canonical({k: v for k, v in payload.items()})
        fixture = self.fixtures / f"{role}-{key}.json"
        if self.mode == "fixture":
            if not fixture.exists():
                raise FixtureMissing(f"no recorded response for {role} ({key}); run with NEBIUS_API_KEY in record mode")
            rec = json.loads(fixture.read_text())
            self.ledger.add({"ts": time.time(), "role": role, "mode": "fixture", "model": rec.get("model"), "cost_usd": 0.0,
                             "usage": rec.get("usage"), "key": key})
            return json.loads(rec["content"])

        projected = self.projected_cost(messages, max_tokens, [image] if image else [])
        self.ledger.check(projected)
        data = self._post(payload)
        usage = data.get("usage") or {}
        pin, pout = int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
        cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0)
        cost = (pin - cached) * PRICE_IN + cached * PRICE_CACHED + pout * PRICE_OUT
        content = data["choices"][0]["message"].get("content") or "{}"
        self.ledger.add({"ts": time.time(), "role": role, "mode": self.mode, "model": data.get("model", self.model),
                         "provider": "nebius-token-factory", "usage": usage, "cost_usd": round(cost, 6),
                         "projected_usd": round(projected, 6), "key": key})
        if self.mode == "record":
            self.fixtures.mkdir(parents=True, exist_ok=True)
            fixture.write_text(json.dumps({"model": data.get("model"), "usage": usage, "content": content}, indent=1))
        return json.loads(content)

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.api_key:
            raise RuntimeError("NEBIUS_API_KEY is not set")
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        last = ""
        with httpx.Client(base_url=self.base_url, timeout=120.0, transport=self.transport, trust_env=False) as c:
            for attempt in range(self.max_retries + 1):
                r = c.post("chat/completions", headers=headers, json=payload)
                if r.status_code == 200:
                    return r.json()
                last = f"{r.status_code}"
                if r.status_code in (429, 529) or r.status_code >= 500:
                    retry_after = r.headers.get("retry-after")
                    wait = float(retry_after) if retry_after and retry_after.replace(".", "", 1).isdigit() else (2**attempt)
                    time.sleep(min(30.0, wait) * (0.5 + random.random() / 2))  # noqa: S311 - jitter, not crypto
                    continue
                break
        raise RuntimeError(f"Token Factory call failed: HTTP {last}")

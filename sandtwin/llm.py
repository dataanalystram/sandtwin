"""Nemotron 3.5 Super VL client — the only model path in Sandtwin. Provider-switchable by base URL.

Two OpenAI-compatible providers are allowed, chosen ONLY by ``SANDTWIN_LLM_BASE_URL`` (legacy ``NEBIUS_BASE_URL``):
- ``https://api.tokenfactory.nebius.com/v1/`` → provider ``nebius-token-factory`` (key ``NEBIUS_API_KEY``,
  model ``nvidia/Nemotron-3.5-Super-VL``). This is the hackathon's required runtime path.
- ``https://integrate.api.nvidia.com/v1/``    → provider ``nvidia-api-catalog`` (key ``NVIDIA_API_KEY``,
  model ``nvidia/nemotron-3.5-super-vl-120b-a12b``), used while no Token Factory key exists.
Every ledger line and every result is labelled with the provider, host, requested model and served model,
so a result produced on one provider is never presented as coming from the other.

Guarantees (each covered by tests/test_llm.py):
- Direct call to one of the two hosts above; anything else (routers, http, look-alike hosts) is refused.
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
NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1/"
# host → (provider label, key env var, default model id, min seconds between calls)
PROVIDERS: dict[str, tuple[str, str, str, float]] = {
    "nebius": ("nebius-token-factory", "NEBIUS_API_KEY", DEFAULT_MODEL, 0.0),
    "integrate.api.nvidia.com": ("nvidia-api-catalog", "NVIDIA_API_KEY", "nvidia/nemotron-3.5-super-vl-120b-a12b", 1.6),
}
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


class VisionUnavailable(RuntimeError):
    """The provider refused an image request for a provider-side reason (e.g. its content-safety screen is down)."""


def provider_for(base_url: str) -> tuple[str, str, str, float]:
    u = urlparse(base_url)
    host = u.hostname or ""
    if u.scheme != "https":
        raise ValueError("LLM base URL must be https")
    if host == "nebius.com" or host.endswith(ALLOWED_HOST_SUFFIX):
        return PROVIDERS["nebius"]
    if host in PROVIDERS:
        return PROVIDERS[host]
    raise ValueError("LLM base URL must be Nebius Token Factory or integrate.api.nvidia.com (no third-party routers)")


def parse_json_content(content: str) -> dict[str, Any]:
    t = (content or "").strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("{"):] if "{" in t else t
    if "{" in t and not t.startswith("{"):
        t = t[t.find("{"):]
    if "}" in t:
        t = t[: t.rfind("}") + 1]
    return json.loads(t or "{}")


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
        mime = "image/jpeg" if self.png[:3] == b"\xff\xd8\xff" else "image/png"
        return f"data:{mime};base64," + base64.b64encode(self.png).decode()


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
        self.base_url = (base_url or os.environ.get("SANDTWIN_LLM_BASE_URL") or os.environ.get("NEBIUS_BASE_URL")
                         or DEFAULT_BASE_URL).rstrip("/") + "/"
        self.provider, key_env, default_model, self.min_interval = provider_for(self.base_url)
        self.host = urlparse(self.base_url).hostname or ""
        self.api_key = api_key if api_key is not None else os.environ.get(key_env, "")
        self.model = model or os.environ.get("SANDTWIN_MODEL", default_model)
        self.last_call: dict[str, Any] = {}
        self._last_t = 0.0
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
        """Structured-output call. ``role`` labels the ledger line (synth, judge, agent).

        After the call ``self.last_call`` holds the honest label for the result: provider, host, requested and
        served model, mode (live / record / fixture), tokens, latency and cost at Token Factory list price."""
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
            self.last_call = {"role": role, "mode": "fixture", "provider": rec.get("provider", self.provider),
                              "host": rec.get("host", self.host), "model_requested": self.model, "model_served": rec.get("model"),
                              "usage": rec.get("usage"), "cost_usd": 0.0, "recorded_cost_usd": rec.get("cost_usd"),
                              "latency_s": rec.get("latency_s"), "image": image is not None, "req_sha": key}
            self.ledger.add({"ts": time.time(), **self.last_call})
            return parse_json_content(rec["content"])

        projected = self.projected_cost(messages, max_tokens, [image] if image else [])
        self.ledger.check(projected)
        wait = self.min_interval - (time.monotonic() - self._last_t)
        if wait > 0:
            time.sleep(wait)  # free-tier rate limit: stay under ~40 requests/minute
        t0 = time.monotonic()
        try:
            data = self._post(payload, has_image=image is not None)
        finally:
            self._last_t = time.monotonic()
        latency = round(time.monotonic() - t0, 2)
        usage = data.get("usage") or {}
        pin, pout = int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
        cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0)
        cost = (pin - cached) * PRICE_IN + cached * PRICE_CACHED + pout * PRICE_OUT
        content = data["choices"][0]["message"].get("content") or "{}"
        self.last_call = {"role": role, "mode": self.mode, "provider": self.provider, "host": self.host,
                          "model_requested": self.model, "model_served": data.get("model", self.model), "model": data.get("model", self.model),
                          "usage": usage, "cost_usd": round(cost, 6),
                          "cost_basis": "Token Factory list price ($0.30/$0.06/$0.90 per 1M in/cached/out)",
                          "billed_usd": None if self.provider == "nebius-token-factory" else 0.0,
                          "projected_usd": round(projected, 6), "latency_s": latency, "image": image is not None, "req_sha": key}
        self.ledger.add({"ts": time.time(), **self.last_call})
        if self.mode == "record":
            self.fixtures.mkdir(parents=True, exist_ok=True)
            fixture.write_text(json.dumps({"provider": self.provider, "host": self.host, "model": data.get("model"), "usage": usage,
                                           "cost_usd": round(cost, 6), "latency_s": latency, "content": content}, indent=1))
        return parse_json_content(content)

    def _post(self, payload: dict[str, Any], has_image: bool = False) -> dict[str, Any]:
        if not self.api_key:
            raise RuntimeError(f"no API key for {self.provider}")
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        last = ""
        # trust_env stays off by default (no proxy can see the prompt); SANDTWIN_LLM_TRUST_ENV=1 opts in for sandboxes
        # whose egress is an authenticating proxy.
        trust = os.environ.get("SANDTWIN_LLM_TRUST_ENV") == "1"
        with httpx.Client(base_url=self.base_url, timeout=120.0, transport=self.transport, trust_env=trust) as c:
            for attempt in range(self.max_retries + 1):
                r = c.post("chat/completions", headers=headers, json=payload)
                if r.status_code == 200:
                    return r.json()
                last = f"{r.status_code}"
                if has_image and r.status_code == 503 and "content safety" in r.text.lower():
                    raise VisionUnavailable(f"{self.provider}: image requests refused (content safety screening unavailable)")
                if r.status_code in (429, 529) or r.status_code >= 500:
                    retry_after = r.headers.get("retry-after")
                    wait = float(retry_after) if retry_after and retry_after.replace(".", "", 1).isdigit() else (2**attempt)
                    time.sleep(min(30.0, wait) * (0.5 + random.random() / 2))  # noqa: S311 - jitter, not crypto
                    continue
                break
        raise RuntimeError(f"{self.provider} call failed: HTTP {last}")

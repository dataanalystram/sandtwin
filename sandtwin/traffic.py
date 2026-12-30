"""Full same-origin traffic capture for SPA twins (request + response bytes, including binary protobuf RPC).

Used by ``recorder.record(..., traffic_dir=...)``. Every request goes through ``route.fetch()`` so the response body
is always available (``response.body()`` loses bodies on navigation). Before anything is written:
  - typed secrets (password fields) are replaced by same-length filler in request AND response bytes, so
    length-prefixed binary formats stay valid without being understood;
  - bearer tokens / JWTs / session cookies are replaced by same-shape filler.
Server-sent event streams are passed through untouched and not recorded (they never end).
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .protowire import same_length_scrub

JWT = re.compile(rb"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
COOKIE_VALUE = re.compile(r"^([^=;\s]+)=([^;]*)")
KEEP_REQ = ("content-type", "connect-protocol-version", "accept")
KEEP_RESP = ("content-type", "location", "cache-control", "grpc-status", "grpc-message")
MAX_BYTES = 8_000_000


def _shape_filler(m: re.Match[bytes]) -> bytes:
    return re.sub(rb"[A-Za-z0-9_-]", b"A", m.group(0))


def scrub_tokens(raw: bytes) -> tuple[bytes, int]:
    out, n = JWT.subn(_shape_filler, raw)
    return out, n


class TrafficCapture:
    def __init__(self, origin: str) -> None:
        self.origin = urlparse(origin).netloc
        self.step = -1
        self.entries: list[dict[str, Any]] = []
        self.blobs: dict[str, bytes] = {}
        self.started = time.time()

    def _blob(self, data: bytes) -> str:
        key = hashlib.sha256(data).hexdigest()[:16]
        self.blobs[key] = data
        return key

    def handle(self, route) -> None:  # noqa: ANN001 - playwright Route
        req = route.request
        u = urlparse(req.url)
        if u.netloc != self.origin or "text/event-stream" in (req.headers.get("accept") or ""):
            route.continue_()
            return
        t0 = time.monotonic()
        try:
            resp = route.fetch(max_redirects=0)
            body = resp.body()
            ms = round((time.monotonic() - t0) * 1000)
        except Exception:  # noqa: BLE001 - page closed / navigation aborted: let the browser do it
            try:
                route.continue_()
            except Exception:  # noqa: BLE001
                pass
            return
        try:
            req_body = req.post_data_buffer or b""
        except Exception:  # noqa: BLE001
            req_body = b""
        if len(body) <= MAX_BYTES:
            rh = {k: v for k, v in resp.headers.items() if k.lower() in KEEP_RESP}
            cookies = [c for c in resp.headers_array if c["name"].lower() == "set-cookie"]
            self.entries.append({
                "seq": len(self.entries), "step": self.step, "method": req.method, "path": u.path or "/", "query": u.query,
                "resource_type": req.resource_type, "status": resp.status, "ms": ms,
                "req_headers": {k: v for k, v in req.headers.items() if k.lower() in KEEP_REQ},
                "resp_headers": rh, "set_cookie": [c["value"] for c in cookies],
                "req": self._blob(req_body) if req_body else "", "resp": self._blob(body) if body else "",
            })
        route.fulfill(response=resp, body=body)

    def write(self, out_dir: str | Path, secrets: set[str] | list[str]) -> dict[str, int]:
        """Scrub and write ``traffic.json`` + ``blobs/``. Returns scrub counts."""
        out = Path(out_dir)
        (out / "blobs").mkdir(parents=True, exist_ok=True)
        counts = {"secret": 0, "token": 0, "cookie": 0}
        remap: dict[str, str] = {}
        for key, data in self.blobs.items():
            data, n1 = same_length_scrub(data, list(secrets))
            data, n2 = scrub_tokens(data)
            counts["secret"] += n1
            counts["token"] += n2
            new = hashlib.sha256(data).hexdigest()[:16]
            remap[key] = new
            (out / "blobs" / new).write_bytes(data)
        for e in self.entries:
            e["req"] = remap.get(e["req"], "")
            e["resp"] = remap.get(e["resp"], "")
            safe = []
            for c in e.pop("set_cookie"):
                m = COOKIE_VALUE.match(c)
                if m:
                    counts["cookie"] += 1
                    attrs = c[m.end():]
                    safe.append(f"{m.group(1)}={'A' * len(m.group(2))}{attrs}")
            e["set_cookie"] = safe
        (out / "traffic.json").write_text(json.dumps({"origin_scrubbed": True, "started_epoch": round(self.started, 3), "entries": self.entries, "scrub_counts": counts},
                                                     indent=1))
        return counts

"""SPA twin: serve an app's own frontend and fake its backend from recorded traffic (incl. binary protobuf RPC).

    python -m sandtwin.spa_twin build --traffic REC/traffic --out TWIN
    python -m sandtwin.spa_twin serve --dir TWIN --port N

Why: a modern app is a JS bundle talking RPC to a backend. Sandtwin's form-app twin (twin.py) regenerates HTML and
cannot run that bundle. Here the twin serves the bundle exactly as recorded (it is the app's own, permissively
licensed frontend) and answers the RPC calls itself.

How the backend is faked (no .proto files, no per-app code):
- Calls are grouped by RPC path. Resource-style verbs (Google AIP naming, which Connect/gRPC APIs such as Memos follow)
  are modelled as a store: ``Create*`` adds a resource (built from the recorded response with the new request's
  strings substituted and a fresh resource id), ``List*`` returns the store's items, ``Get*`` / ``Update*`` / ``Delete*``
  act on the resource named in the request.
- Every other call is answered by replaying a recorded response, chosen by STATE: the set of state-changing calls
  made so far (e.g. before vs after sign-up), then by exact request match.
- Strings that flow from a request into other responses (a username) are substituted everywhere ("global" values).
- Aggregates are LEARNED from the recording: an integer leaf that always equalled a collection's size (seen at
  ≥2 different sizes), or a repeated timestamp field with one entry per item, is recomputed from the store.
- Timestamps (google.protobuf.Timestamp shape) in replayed responses are shifted by (now − recording start) so
  relative times ("just now") match; created/updated resources get the current time.
Anything the recording never showed is answered with a Connect ``unimplemented`` error and logged as a coverage gap
(``GET /__twin/gaps``); it is never invented.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import re
import shutil
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from . import protowire as pw

VERB = re.compile(r"/([A-Za-z0-9_.]+)/(Create|List|Get|Update|Delete|BatchGet)([A-Z]\w*)$")
NAME = re.compile(r"^([a-z][a-zA-Z0-9]*s)/[A-Za-z0-9_.-]+$")
B62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
READ_PREFIXES = ("Get", "List", "BatchGet", "Search", "Refresh")


def rpc_name(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def is_rpc(e: dict[str, Any]) -> bool:
    return e["method"] == "POST" and "proto" in (e["req_headers"].get("content-type") or e["resp_headers"].get("content-type") or "")


def verb_of(path: str) -> str:
    m = VERB.search(path)
    return m.group(2).lower() if m else "other"


def changes_state(path: str, status: int) -> bool:
    return 200 <= status < 300 and not rpc_name(path).startswith(READ_PREFIXES)


def noun_matches(path: str, collection: str) -> bool:
    """GetMemo / UpdateMemo / DeleteMemo act on "memos/…"; GetUserStats is NOT a Get of "users/…"."""
    m = VERB.search(path)
    return bool(m) and (m.group(3).lower() + "s" == collection.lower() or m.group(3).lower() == collection.lower())


def resource_name(fields: list[pw.Field]) -> str | None:
    for f in fields:
        if f.kind == "str" and NAME.match(str(f.value)):
            return str(f.value)
    return None


def collection_of(name: str) -> str:
    return name.split("/", 1)[0]


def _decode(b: bytes) -> pw.Message | None:
    try:
        return pw.decode(b)
    except ValueError:
        return None


class Recorded:
    def __init__(self, tdir: Path) -> None:
        t = json.loads((tdir / "traffic.json").read_text())
        self.started = float(t.get("started_epoch") or 0)
        self.entries = t["entries"]
        self.dir = tdir

    def blob(self, key: str) -> bytes:
        if not key or not re.fullmatch(r"[0-9a-f]{16}", key):
            return b""
        return (self.dir / "blobs" / key).read_bytes()


# ----------------------------------------------------------------------------------------------------- learning
def learn(rec: Recorded) -> dict[str, Any]:
    """Derive the twin model from one recording (pure function of traffic.json + blobs; written as model.json)."""
    phase: set[str] = set()
    counts: dict[str, int] = defaultdict(int)
    items: dict[str, list[pw.Message]] = defaultdict(list)
    calls, list_fields, list_order, created = [], {}, {}, {}
    obs: list[tuple[str, pw.Message, dict[str, int], dict[str, list[pw.Message]]]] = []
    for e in rec.entries:
        if not is_rpc(e):
            continue
        path, verb = e["path"], verb_of(e["path"])
        req, resp = _decode(rec.blob(e["req"])), _decode(rec.blob(e["resp"]))
        calls.append({"seq": e["seq"], "path": path, "verb": verb, "phase": sorted(phase), "counts": dict(counts)})
        ok = 200 <= e["status"] < 300
        if ok and verb == "create" and resp is not None:
            name = resource_name(resp.fields)
            if name:
                c = collection_of(name)
                counts[c] += 1
                items[c].append(resp)
                created.setdefault(path, {"collection": c, "seq": e["seq"]})
        elif ok and verb == "delete" and req is not None:
            name = next((v for _, v in pw.strings(req.fields) if NAME.match(v)), None)
            if name and counts[collection_of(name)] > 0:
                counts[collection_of(name)] -= 1
                items[collection_of(name)] = [m for m in items[collection_of(name)] if resource_name(m.fields) != name]
        elif ok and verb == "list" and resp is not None:
            for f in resp.fields:
                if f.kind == "msg":
                    n = resource_name(f.value)  # type: ignore[arg-type]
                    if n:
                        list_fields[path] = {"field": f.num, "collection": collection_of(n)}
                        names = [resource_name(g.value) for g in resp.fields if g.num == f.num and g.kind == "msg"]
                        made = [resource_name(m.fields) for m in items[collection_of(n)]]
                        if len(names) >= 2 and set(names) == set(made):
                            list_order[path] = "newest_first" if names == made[::-1] else "oldest_first"
                        break
        if ok and verb not in ("create", "update", "delete") and resp is not None:
            obs.append((path, resp, dict(counts), {k: list(v) for k, v in items.items()}))
        if changes_state(path, e["status"]):
            phase.add(path)
    return {"calls": calls, "list_fields": list_fields, "list_order": list_order, "creates": created,
            "aggregates": _learn_aggregates([o for o in obs if o[0] not in list_fields]), "global_values": _global_values(rec, created, list_fields),
            "list_filters": _learn_filters(rec, list_fields)}


def _learn_filters(rec: Recorded, list_fields: dict[str, Any]) -> dict[str, list[dict[str, str]]]:
    """Learn a search filter from one recorded example, with no knowledge of the filter language.

    For a list RPC, the most common request string is the baseline. A request that differs from it by an inserted
    fragment X holding a quoted token T, whose response items ALL contain T (and are fewer than the baseline's),
    teaches the template X-with-T-as-a-slot. At serve time a request carrying that template filters the store to
    items containing the new token. Anything else is unchanged."""
    out: dict[str, list[dict[str, str]]] = {}
    for path, lf in list_fields.items():
        calls = [e for e in rec.entries if is_rpc(e) and e["path"] == path and 200 <= e["status"] < 300]
        reqs = []
        for e in calls:
            r, resp = _decode(rec.blob(e["req"])), _decode(rec.blob(e["resp"]))
            if r is None or resp is None:
                continue
            reqs.append(([v for _, v in pw.strings(r.fields)], resp))
        if len(reqs) < 2:
            continue
        common: dict[tuple[str, ...], int] = defaultdict(int)
        for strs, _ in reqs:
            common[tuple(strs)] += 1
        base = max(common, key=lambda k: common[k])
        base_n = max((sum(1 for g in resp.fields if g.num == lf["field"]) for strs, resp in reqs if tuple(strs) == base), default=0)
        for strs, resp in reqs:
            if tuple(strs) == base or len(strs) != len(base):
                continue
            got = [g.value for g in resp.fields if g.num == lf["field"] and g.kind == "msg"]
            for b, v in zip(base, strs):
                if b == v:
                    continue
                i = 0
                while i < min(len(b), len(v)) and b[i] == v[i]:
                    i += 1
                j = 0
                while j < min(len(b), len(v)) - i and b[-1 - j] == v[-1 - j]:
                    j += 1
                frag = v[i:len(v) - j]
                for tok in re.findall(r'"([^"]+)"', frag):
                    if got and len(got) < base_n and all(any(tok in sv for _, sv in pw.strings(m)) for m in got):  # type: ignore[arg-type]
                        a, z = frag.split(f'"{tok}"', 1)
                        rx = re.escape(a) + r'"((?:[^"\\]|\\.)+)"' + re.escape(z)
                        if not any(f["regex"] == rx for f in out.get(path, [])):
                            out.setdefault(path, []).append({"regex": rx, "learned_from": tok})
    return out


def _learn_aggregates(obs) -> list[dict[str, Any]]:  # noqa: ANN001
    """Integer leaves that equal a collection's size, and repeated timestamp fields with one entry per item."""
    by_path: dict[str, list] = defaultdict(list)
    for o in obs:
        by_path[o[0]].append(o)
    out = []
    for path, group in by_path.items():
        colls = {c for _, _, counts, _ in group for c in counts}
        for c in colls:
            sizes = [counts.get(c, 0) for _, _, counts, _ in group]
            if len({z for z in sizes if z}) < 2:
                continue  # need two different NON-ZERO sizes: 0→1 alone cannot tell a count from an enum/flag
            ints: dict[tuple[int, ...], list[int]] = defaultdict(list)
            reps: dict[tuple[int, ...], list[int]] = defaultdict(list)
            for i, (_, resp, _counts, _items) in enumerate(group):
                seen_int: dict[tuple[int, ...], int] = {}
                seen_rep: dict[tuple[int, ...], int] = defaultdict(int)
                for p, f in pw.walk(resp.fields):
                    if f.wt == pw.VARINT and f.kind == "":
                        seen_int[p] = int(f.value)  # type: ignore[arg-type]
                    if pw.is_timestamp(f):
                        seen_rep[p] += 1
                for p, v in seen_int.items():
                    ints[p].append((i, v))  # type: ignore[arg-type]
                for p, v in seen_rep.items():
                    reps[p].append((i, v))  # type: ignore[arg-type]
            for kind, table in (("count", ints), ("per_item_timestamp", reps)):
                for p, pairs in table.items():
                    vals = dict(pairs)
                    if all(vals.get(i, 0) == sizes[i] for i in range(len(group))) and max(sizes) > 0:
                        rule = {"path": path, "field_path": list(p), "collection": c, "kind": kind}
                        if kind == "per_item_timestamp":
                            rule["item_field"] = _matching_item_ts(group, p, c)
                            if rule["item_field"] is None:
                                continue
                        out.append(rule)
    # a parent that itself is a per-item timestamp would make its children match too; keep the shortest paths
    return out


def _ts_values(fields: list[pw.Field], p: tuple[int, ...]) -> list[int]:
    return [int(f.value[0].value) for q, f in pw.walk(fields) if q == p and pw.is_timestamp(f)]  # type: ignore[index]


def _matching_item_ts(group, p, c) -> int | None:  # noqa: ANN001
    for cand in range(1, 64):
        good = True
        for _, resp, _counts, items in group:
            want = sorted(_ts_values(resp.fields, p))
            have = sorted(int(f.value[0].value) for m in items.get(c, []) for f in m.fields if f.num == cand and pw.is_timestamp(f))  # type: ignore[index]
            if want != have:
                good = False
                break
        if good:
            return cand
    return None


def _global_values(rec: Recorded, created: dict, list_fields: dict) -> list[str]:  # noqa: ANN001
    """Request strings that also show up in responses of OTHER calls (e.g. a username): substituted everywhere."""
    own = set(created) | set(list_fields)
    req_strings: set[str] = set()
    for e in rec.entries:
        if is_rpc(e) and e["req"]:
            m = _decode(rec.blob(e["req"]))
            if m:
                req_strings |= {v for _, v in pw.strings(m.fields) if 3 <= len(v) <= 200 and not NAME.match(v)}
    leaked = set()
    for e in rec.entries:
        if is_rpc(e) and e["resp"] and e["path"] not in own:
            m = _decode(rec.blob(e["resp"]))
            if m:
                for _, v in pw.strings(m.fields):
                    for s in req_strings:
                        if v == s or v.endswith("/" + s):
                            leaked.add(s)
    return sorted(leaked)


def build(traffic_dir: str | Path, out_dir: str | Path) -> dict[str, Any]:
    src, out = Path(traffic_dir), Path(out_dir)
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(src, out / "traffic")
    model = learn(Recorded(out / "traffic"))
    (out / "model.json").write_text(json.dumps(model, indent=1))
    return model


# ------------------------------------------------------------------------------------------------------ serving
def subst_str(v: str, mapping: dict[str, str]) -> str:
    """Exact value; a path segment ("users/ada/stats", '"users/ada"' inside a filter); or, for values of 8+ chars,
    any occurrence (derived copies such as a snippet of the content)."""
    if v in mapping:
        return mapping[v]
    for old, new in mapping.items():
        if len(old) >= 8:
            v = v.replace(old, new)
        elif old in v:
            v = re.sub(r'(?<=[/"])' + re.escape(old) + r'(?=$|[/"]|[^\w-])', lambda _m, n=new: n, v)
    return v


def apply_subst(fields: list[pw.Field], mapping: dict[str, str]) -> None:
    if not mapping:
        return
    for _, f in pw.walk(fields):
        if f.kind == "str":
            f.value = subst_str(str(f.value), mapping)


def shift_times(fields: list[pw.Field], delta: int) -> None:
    for _, f in pw.walk(fields):
        if pw.is_timestamp(f):
            f.value[0].value = int(f.value[0].value) + delta  # type: ignore[index, union-attr]


def set_times(fields: list[pw.Field], now: int) -> None:
    for f in fields:
        if pw.is_timestamp(f):
            f.value = [pw.Field(1, pw.VARINT, now)]


def _align(old: list[pw.Field], new: list[pw.Field]) -> dict[str, str]:
    """Same field path, different string → mapping old→new (paths that repeat are aligned in order)."""
    a, b = defaultdict(list), defaultdict(list)
    for p, v in pw.strings(old):
        a[p].append(v)
    for p, v in pw.strings(new):
        b[p].append(v)
    out = {}
    for p in a:
        for x, y in zip(a[p], b.get(p, [])):
            if x != y and x and len(x) >= 3:
                out[x] = y
    for p in a:  # trailing newline variants of the same text (editors append "\n")
        for x, y in zip(a[p], b.get(p, [])):
            if x.strip() != x and x.strip() not in out and len(x.strip()) >= 3:
                out[x.strip()] = y.strip()
    return out


class SpaTwin:
    def __init__(self, twin_dir: str | Path, mode: str = "full") -> None:
        """``mode="replay_only"`` is the ablation baseline: every call replays a recorded response chosen by state and
        exact request, with no resource store, no substitution, no aggregates and no time shift."""
        if mode not in ("full", "replay_only"):
            raise ValueError(f"unknown mode {mode!r}")
        self.mode = mode
        self.dir = Path(twin_dir)
        self.rec = Recorded(self.dir / "traffic")
        self.model = json.loads((self.dir / "model.json").read_text())
        self.lock = threading.Lock()
        self.by_path: dict[str, list[dict[str, Any]]] = defaultdict(list)
        call_meta = {c["seq"]: c for c in self.model["calls"]}
        for e in self.rec.entries:
            if is_rpc(e):
                self.by_path[e["path"]].append({**e, "phase": set(call_meta.get(e["seq"], {}).get("phase", []))})
        self.static = {}
        for e in self.rec.entries:
            if e["method"] == "GET" and 200 <= e["status"] < 400:
                self.static.setdefault((e["path"], e["query"]), e)
        self.reset()

    def reset(self) -> None:
        with self.lock:
            self.phase: set[str] = set()
            self.store: dict[str, list[pw.Message]] = defaultdict(list)
            self.globals: dict[str, str] = {}
            self.counter = 0
            self.delta = int(time.time() - self.rec.started) if self.rec.started else 0
            self.gaps: list[dict[str, Any]] = []

    # ---- helpers
    def _fresh_name(self, template: str) -> str:
        coll, rid = template.split("/", 1)
        self.counter += 1
        h = hashlib.sha256(f"{coll}:{self.counter}".encode()).digest()
        n = int.from_bytes(h, "big")
        s = ""
        while len(s) < len(rid):
            n, r = divmod(n, 62)
            s += B62[r]
        return f"{coll}/{s}"

    def _find(self, name: str) -> tuple[str, int] | None:
        c = collection_of(name)
        for i, m in enumerate(self.store.get(c, [])):
            if resource_name(m.fields) == name:
                return c, i
        return None

    def _inverse(self, fields: list[pw.Field]) -> None:
        apply_subst(fields, {v: k for k, v in self.globals.items()})

    def _aggregate(self, path: str, msg: pw.Message) -> None:
        for rule in self.model["aggregates"]:
            if rule["path"] != path:
                continue
            fp = tuple(rule["field_path"])
            parent = msg.fields
            for num in fp[:-1]:
                nxt = next((f for f in parent if f.num == num and f.kind == "msg"), None)
                if nxt is None:
                    break
                parent = nxt.value  # type: ignore[assignment]
            else:
                items = self.store.get(rule["collection"], [])
                keep = [f for f in parent if f.num != fp[-1]]
                if rule["kind"] == "count":
                    add = [pw.Field(fp[-1], pw.VARINT, len(items))] if items else []
                else:
                    ts = [f.copy() for m in self._ordered(items, "newest_first") for f in m.fields
                          if f.num == rule["item_field"] and pw.is_timestamp(f)]
                    add = [pw.Field(fp[-1], pw.LEN, t.value, "msg") for t in ts]
                merged = keep + add
                merged.sort(key=lambda f: f.num)  # stable: repeated entries keep their order
                parent[:] = merged

    @staticmethod
    def _ordered(items: list[pw.Message], order: str) -> list[pw.Message]:
        return list(reversed(items)) if order == "newest_first" else list(items)

    # ---- the RPC handler
    def rpc(self, path: str, body: bytes) -> tuple[int, dict[str, str], bytes]:
        with self.lock:
            return self._rpc(path, body)

    def latency_s(self, path: str) -> float:
        """Median recorded latency of this call (capped at 3 s): the twin answers as slowly as the real app did,
        so a UI's loading states and the order of what renders match."""
        ms = sorted(c.get("ms", 0) for c in self.by_path.get(path, []))
        return min(3.0, ms[len(ms) // 2] / 1000) if ms else 0.0

    def _proto(self, msg: pw.Message | list[pw.Field]) -> tuple[int, dict[str, str], bytes]:
        return 200, {"content-type": "application/proto"}, pw.encode(msg)

    def _rpc(self, path: str, body: bytes) -> tuple[int, dict[str, str], bytes]:
        cands = self.by_path.get(path, [])
        req = _decode(body) if body else pw.Message()
        if not cands or req is None:
            return self._gap(path, "never recorded" if not cands else "undecodable request")
        verb = verb_of(path)
        now = int(time.time())
        if self.mode == "replay_only":
            tpl = self._pick(cands, req)
            if tpl is None:
                return self._gap(path, "no recorded response for this state")
            if changes_state(path, tpl["status"]):
                self.phase.add(path)
            headers = {**tpl["resp_headers"], "__set_cookie": json.dumps(tpl.get("set_cookie") or [])}
            return tpl["status"], headers, self.rec.blob(tpl["resp"])
        if verb == "create" and path in self.model["creates"]:
            tpl = min((c for c in cands if 200 <= c["status"] < 300), key=lambda c: c["seq"], default=None)
            if tpl is not None:
                old_req, resp = _decode(self.rec.blob(tpl["req"])), _decode(self.rec.blob(tpl["resp"]))
                if old_req is not None and resp is not None:
                    local = _align(old_req.fields, req.fields)
                    for k, v in local.items():
                        if k in self.model["global_values"]:
                            self.globals[k] = v
                    item = resp.copy()
                    apply_subst(item.fields, {**self.globals, **local})
                    name = resource_name(item.fields) or ""
                    tname = resource_name(resp.fields) or ""
                    derived = tname.split("/", 1)[-1] in {v for _, v in pw.strings(old_req.fields)}
                    if not derived:  # server-generated id (not taken from the request) → mint a fresh one
                        new = self._fresh_name(tname)
                        for f in item.fields:
                            if f.kind == "str" and f.value == name:
                                f.value = new
                    set_times(item.fields, now)
                    self.store[collection_of(resource_name(item.fields) or tname)].append(item)
                    self.phase.add(path)
                    return self._proto(item)
        if verb == "list" and path in self.model["list_fields"]:
            lf = self.model["list_fields"][path]
            tpl = self._pick(cands, req)
            if tpl is not None:
                resp = self._replayed(tpl, path)
                keep = [f for f in resp.fields if f.num != lf["field"]]
                order = self.model["list_order"].get(path, "newest_first")
                if not self._empty_view(path, req):
                    rows = self._ordered(self.store.get(lf["collection"], []), order)
                    for flt in self.model.get("list_filters", {}).get(path, []):
                        for _, sv in pw.strings(req.fields):
                            m = re.search(flt["regex"], sv)
                            if m:
                                tok = m.group(1).replace('\\"', '"')
                                rows = [r for r in rows if any(tok in x for _, x in pw.strings(r.fields))]
                    keep = [pw.Field(lf["field"], pw.LEN, m.copy().fields, "msg") for m in rows] + keep
                return self._proto(keep)
        name = next((v for _, v in pw.strings(req.fields) if NAME.match(v) and self._find(v)), None)
        if name and verb in ("get", "update", "delete") and noun_matches(path, collection_of(name)):
            c, i = self._find(name)  # type: ignore[misc]
            if verb == "get":
                return self._proto(self.store[c][i])
            if verb == "delete":
                del self.store[c][i]
                self.phase.add(path)
                tpl = self._pick(cands, req)
                return self._proto(self._replayed(tpl, path) if tpl else pw.Message())
            item = self.store[c][i]
            patch = next((f.value for f in req.fields if f.kind == "msg" and resource_name(f.value) == name), None)  # type: ignore[arg-type]
            if patch is not None:
                old_strings = {f.num: f.value for f in item.fields if f.kind == "str"}
                nums = {f.num for f in patch}
                item.fields = sorted([f for f in item.fields if f.num not in nums] + [f.copy() for f in patch], key=lambda f: f.num)
                change = {old_strings[f.num]: f.value for f in patch if f.kind == "str" and f.num in old_strings
                          and old_strings[f.num] != f.value}
                change.update({k.strip(): v.strip() for k, v in list(change.items()) if k.strip() != k})  # type: ignore[union-attr]
                apply_subst([f for f in item.fields if f.num not in nums], change)  # derived copies (e.g. a snippet)
                ts = [f for f in item.fields if pw.is_timestamp(f)]
                if len(ts) >= 2:
                    ts[1].value = [pw.Field(1, pw.VARINT, now)]  # update_time (2nd timestamp, AIP field order)
                self.phase.add(path)
                return self._proto(item)
        tpl = self._pick(cands, req)
        if tpl is None:
            return self._gap(path, "no recorded response for this state")
        status, headers = tpl["status"], dict(tpl["resp_headers"])
        raw = self.rec.blob(tpl["resp"])
        if 200 <= status < 300 and "proto" in headers.get("content-type", ""):
            raw = pw.encode(self._replayed(tpl, path))
        if changes_state(path, status):
            self.phase.add(path)
        headers["__set_cookie"] = json.dumps(tpl.get("set_cookie") or [])
        return status, headers, raw

    def _replayed(self, tpl: dict[str, Any], path: str) -> pw.Message:
        m = _decode(self.rec.blob(tpl["resp"])) or pw.Message()
        apply_subst(m.fields, self.globals)
        shift_times(m.fields, self.delta)
        self._aggregate(path, m)
        return m

    def _pick(self, cands: list[dict[str, Any]], req: pw.Message) -> dict[str, Any] | None:
        norm = req.copy()
        self._inverse(norm.fields)
        nb = pw.encode(norm)
        best, key = None, None
        for c in cands:
            if not c["phase"] <= self.phase:
                continue
            k = (self.rec.blob(c["req"]) == nb, len(c["phase"]), 200 <= c["status"] < 300, c["seq"])
            if key is None or k > key:
                best, key = c, k
        return best

    def _empty_view(self, path: str, req: pw.Message) -> bool:
        """A list request that, in the recording, only ever came back empty while the collection had items."""
        norm = req.copy()
        self._inverse(norm.fields)
        nb = pw.encode(norm)
        lf = self.model["list_fields"][path]
        meta = {c["seq"]: c for c in self.model["calls"]}
        seen = [c for c in self.by_path[path] if self.rec.blob(c["req"]) == nb]
        if not seen:
            return False
        nonempty_store = [c for c in seen if meta[c["seq"]]["counts"].get(lf["collection"], 0) > 0]
        if not nonempty_store:
            return False
        for c in nonempty_store:
            r = _decode(self.rec.blob(c["resp"]))
            if r and any(f.num == lf["field"] for f in r.fields):
                return False
        return True

    def _gap(self, path: str, why: str) -> tuple[int, dict[str, str], bytes]:
        self.gaps.append({"path": path, "why": why, "phase": sorted(self.phase)})
        body = json.dumps({"code": "unimplemented", "message": f"sandtwin: {why}"}).encode()
        return 501, {"content-type": "application/json"}, body

    def state(self) -> dict[str, Any]:
        """What a verifier reads: every stored resource as decoded string/int leaves (no bytes)."""
        out: dict[str, Any] = {}
        for c, items in self.store.items():
            rows = []
            for m in items:
                row: dict[str, Any] = {}
                for f in m.fields:
                    if f.kind == "str" or (f.wt == pw.VARINT and not f.kind):
                        row.setdefault(str(f.num), f.value)
                rows.append(row)
            out[c] = rows
        return {"collections": out, "phase": sorted(self.phase)}


SID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

# Opt-in (SANDTWIN_JUDGE_BAR=1, set on the public deploy only; fidelity runs never set it, so screenshots are unchanged):
# a small fixed bar that says what this is and resets only the visitor's own session.
JUDGE_BAR = (
    b'<div id="sandtwin-bar" role="region" aria-label="Sandtwin" style="position:fixed;right:12px;bottom:12px;z-index:2147483647;'
    b'background:#121211;color:#EFEDE6;font:13px/1.4 ui-monospace,Menlo,monospace;padding:8px 10px;border:1px solid #E8431A;'
    b'border-radius:2px;max-width:360px">Sandtwin replica of Memos (MIT) &middot; your private session, nothing reaches a real server '
    b'&middot; <button type="button" id="sandtwin-reset" style="font:inherit;color:#121211;background:#EFEDE6;border:0;padding:2px 8px;'
    b'cursor:pointer">Reset my data</button> <a href="https://dataanalystram.github.io/sandtwin/" style="color:#EFEDE6">what is this?</a></div>'
    b"<script>document.getElementById('sandtwin-reset').onclick=function(){fetch('/__twin/reset',{method:'POST',"
    b"headers:{'content-type':'application/json'},body:'{}'}).then(function(){try{localStorage.clear();sessionStorage.clear()}catch(e){}"
    b"location.href='/'})}</script>"
)


def with_judge_bar(html: bytes) -> bytes:
    i = html.rfind(b"</body>")
    return html[:i] + JUDGE_BAR + html[i:] if i >= 0 else html + JUDGE_BAR


def create_app(twin_dir: str | Path, control_token: str | None = None, single_session: bool | None = None,
               max_sessions: int = 64):  # noqa: ANN201
    """ASGI app. Public deployments give every visitor their own twin state (cookie ``sdtw_sid``, LRU of
    ``max_sessions``), so one judge's memos never show up for another. ``single_session`` (local replays) keeps one."""
    from collections import OrderedDict

    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import JSONResponse, Response, StreamingResponse
    from starlette.routing import Route

    if single_session is None:
        single_session = os.environ.get("SANDTWIN_SINGLE_SESSION", "0") == "1"
    mode = os.environ.get("SANDTWIN_SPA_MODE", "full")
    judge_bar = os.environ.get("SANDTWIN_JUDGE_BAR") == "1"
    proto = SpaTwin(twin_dir, mode)
    sessions: OrderedDict[str, SpaTwin] = OrderedDict()
    slock = threading.Lock()
    index = proto.static.get(("/", "")) or next((e for e in proto.rec.entries if e["resource_type"] == "document"), None)

    def session(req: Request) -> tuple[SpaTwin, str | None]:
        """(twin, new_sid_to_set_or_None)."""
        if single_session:
            return proto, None
        sid = req.cookies.get("sdtw_sid") or req.headers.get("x-twin-sid") or ""
        new = None
        if not SID.match(sid):
            sid = new = secrets_token()
        with slock:
            t = sessions.get(sid)
            if t is None:
                t = SpaTwin(twin_dir, mode)
                sessions[sid] = t
                while len(sessions) > max_sessions:
                    sessions.popitem(last=False)
            sessions.move_to_end(sid)
        return t, new

    def finish(resp: Response, new_sid: str | None) -> Response:
        if new_sid:
            resp.set_cookie("sdtw_sid", new_sid, httponly=True, samesite="lax", path="/", max_age=6 * 3600)
        return resp

    def control_ok(req: Request) -> bool:
        return not control_token or hmac.compare_digest(req.headers.get("x-twin-control", ""), control_token)

    async def health(_: Request) -> Response:
        return JSONResponse({"ok": True, "kind": "spa", "mode": mode, "calls": len(proto.model["calls"]),
                             "sessions": "single" if single_session else len(sessions)})

    async def state(req: Request) -> Response:
        if not control_ok(req):
            return JSONResponse({"error": "control token required"}, status_code=403)
        t, new = session(req)
        return finish(JSONResponse(t.state()), new)

    async def gaps(req: Request) -> Response:
        if not control_ok(req):
            return JSONResponse({"error": "control token required"}, status_code=403)
        t, new = session(req)
        return finish(JSONResponse(t.gaps), new)

    async def reset(req: Request) -> Response:
        t, new = session(req)
        if not single_session or control_ok(req):  # a visitor may reset THEIR OWN session; the shared one needs the token
            t.reset()
            return finish(JSONResponse({"ok": True}), new)
        return JSONResponse({"error": "control token required"}, status_code=403)

    async def sse(_: Request) -> Response:
        async def gen():  # noqa: ANN202 - keep the stream open like the real server; send nothing
            for _ in range(600):
                yield b": keep-alive\n\n"
                await asyncio.sleep(15)
        return StreamingResponse(gen(), media_type="text/event-stream")

    async def anything(req: Request) -> Response:
        path = req.url.path
        t, new = session(req)
        if req.method == "POST" and path in t.by_path:
            body = await req.body()
            if len(body) > 1_000_000:
                return Response(b"too large", status_code=413)
            status, headers, out = t.rpc(path, body)
            await asyncio.sleep(t.latency_s(path))
            cookies = json.loads(headers.pop("__set_cookie", "[]"))
            resp = Response(out, status_code=status, headers=headers)
            for c in cookies:
                resp.headers.append("set-cookie", c)
            return finish(resp, new)
        if req.method == "POST" and "proto" in (req.headers.get("content-type") or ""):
            status, headers, out = t._gap(path, "never recorded")
            return finish(Response(out, status_code=status, headers=headers), new)
        if req.method == "GET":
            e = t.static.get((path, req.url.query)) or t.static.get((path, ""))
            if e is None and "text/html" in (req.headers.get("accept") or "") and index is not None:
                e = index  # SPA fallback: client-side routes all load the app shell
            if e is not None:
                h = {k: v for k, v in e["resp_headers"].items() if k.lower() in ("content-type", "cache-control")}
                h["x-sandtwin"] = "recorded frontend (Memos, MIT) served by a twin"
                body = t.rec.blob(e["resp"])
                if judge_bar and "text/html" in h.get("content-type", h.get("Content-Type", "")):
                    body = with_judge_bar(body)
                return finish(Response(body, status_code=200 if e["status"] >= 300 else e["status"], headers=h), new)
        return Response(b"not recorded", status_code=404)

    routes = [Route("/__twin/health", health), Route("/__twin/state", state), Route("/__twin/gaps", gaps),
              Route("/__twin/reset", reset, methods=["POST"]), Route("/api/sse", sse),
              Route("/{p:path}", anything, methods=["GET", "POST", "PUT", "PATCH", "DELETE"])]
    return Starlette(routes=routes)


def secrets_token() -> str:
    import secrets

    return secrets.token_urlsafe(18)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="sandtwin.spa_twin")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--traffic", required=True)
    b.add_argument("--out", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--dir", required=True)
    s.add_argument("--port", type=int, default=8095)
    s.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        m = build(a.traffic, a.out)
        print(json.dumps({k: (len(v) if isinstance(v, (list, dict)) else v) for k, v in m.items()}))
        return
    import uvicorn

    from .serve import _die_with_parent

    if os.environ.get("SANDTWIN_DIE_WITH_PARENT", "1") == "1" and not os.environ.get("PORT"):
        _die_with_parent()
    port = int(os.environ.get("PORT", a.port))  # Render & co. pass the port in $PORT
    uvicorn.run(create_app(a.dir, os.environ.get("SANDTWIN_CONTROL_TOKEN") or None), host=a.host, port=port, log_level="warning",
                proxy_headers=True)


if __name__ == "__main__":
    main()

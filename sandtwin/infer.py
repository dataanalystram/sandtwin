"""Infer a twin specification from a recording — deterministically, no model call.

Why this exists: Cloning Bench (Vibrant Labs, 2026) found that compiling the DOM gives high visual
fidelity but zero interactivity, while hand-written interactive clones look worse. Sandtwin keeps the
compiled DOM and *binds* it to an inferred database:

1. submissions  — every non-GET request the workflow made, with its (redacted) form/JSON body
2. list items   — repeated DOM structures that contain submitted values (value anchoring)
3. item template— which text node / attribute of an item carries which field
4. records      — the abstract state each snapshot shows, extracted with the template
5. effects      — create / update / delete / login / register, from the record diff around a submission

Nemotron is used afterwards to name things and to resolve what this pass marks ``unknown``.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from bs4 import BeautifulSoup, NavigableString, Tag

from .workflow import Recording

DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
ID_SEG = re.compile(r"^\d+$")
SECRET_RE = re.compile(r"^\[SECRET_\d+\]$")
ITEM_TAGS = {"article", "li", "tr", "section"}
ITEM_CLASS_HINT = re.compile(r"(item|card|post|row|entry|note|memo|task|todo)", re.I)


def norm_route(url: str) -> str:
    path = urlparse(url).path or "/"
    segs = ["{id}" if ID_SEG.match(s) else s for s in path.split("/")]
    return "/".join(segs) or "/"


def route_id(url: str) -> int | None:
    for s in (urlparse(url).path or "/").split("/"):
        if ID_SEG.match(s):
            return int(s)
    return None


def sig(el: Tag) -> str:
    return el.name + "." + ".".join(sorted(el.get("class", [])))


def css_path(el: Tag) -> str:
    """Path from <body> using tag:nth-of-type, stable across snapshots of the same template."""
    parts = []
    cur = el
    while cur is not None and isinstance(cur, Tag) and cur.name not in ("body", "html", "[document]"):
        parent = cur.parent
        same = [c for c in parent.children if isinstance(c, Tag) and c.name == cur.name] if parent else [cur]
        parts.append(f"{cur.name}:nth-of-type({same.index(cur) + 1})" if len(same) > 1 else cur.name)
        cur = parent
    return " > ".join(reversed(parts))


def select_path(soup: BeautifulSoup, path: str) -> Tag | None:
    body = soup.body or soup
    if not path:
        return body
    try:
        return body.select_one(":scope > " + path)
    except Exception:  # noqa: BLE001 - malformed path → not found
        return None


def text_nodes(el: Tag) -> list[NavigableString]:
    return [t for t in el.find_all(string=True) if t.parent.name not in ("style", "script") and t.strip()]


@dataclass
class Submission:
    step: int
    method: str
    path: str
    route: str
    body: dict[str, Any]
    page_route: str
    kind: str = "unknown"
    target_id: int | None = None
    field_map: dict[str, str] = field(default_factory=dict)
    redirect_route: str = ""


@dataclass
class ItemTemplate:
    entity: str
    route: str
    container_path: str
    item_sig: str
    separator: str  # tag name of separator siblings between items (e.g. "hr"), or ""
    html: str       # item HTML with slots written as ⟦field⟧
    fields: list[str]
    order: str = "prepend"


@dataclass
class PageVariant:
    route: str
    authed: bool
    dom_file: str
    step: int


@dataclass
class TwinSpec:
    app: str
    workflow: str
    entity: str
    fields: list[str]
    items: ItemTemplate | None
    submissions: list[Submission]
    pages: list[PageVariant]
    username_field: str = "username"
    secret_field: str = "password"
    login_username: str = ""
    edit_prefill: dict[str, dict[str, str]] = field(default_factory=dict)  # route -> {css_path: field}
    unknowns: list[str] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    @classmethod
    def from_json(cls, s: str) -> TwinSpec:
        d = json.loads(s)
        d["items"] = ItemTemplate(**d["items"]) if d.get("items") else None
        d["submissions"] = [Submission(**x) for x in d["submissions"]]
        d["pages"] = [PageVariant(**x) for x in d["pages"]]
        return cls(**d)


class Inferrer:
    def __init__(self, rec_dir: str | Path) -> None:
        self.dir = Path(rec_dir)
        self.rec = Recording.load(self.dir / "recording.json")
        self.soups = [BeautifulSoup((self.dir / s.dom_file).read_text(), "html.parser") for s in self.rec.steps]

    # 1. submissions -------------------------------------------------------------------------
    def submissions(self) -> list[Submission]:
        subs = []
        for st in self.rec.steps:
            for n in st.network:
                if n.method != "GET" and n.resource_type in {"document", "xhr", "fetch"}:
                    body = n.request_body if isinstance(n.request_body, dict) else {}
                    subs.append(
                        Submission(
                            step=st.index,
                            method=n.method,
                            path=n.url,
                            route=norm_route(n.url),
                            body=body,
                            page_route=norm_route(st.url_before),
                            target_id=route_id(n.url),
                            redirect_route=norm_route(st.url_after),
                        )
                    )
                    break
        return subs

    def login_username(self, subs: list[Submission]) -> str:
        for s in subs:
            secrets = [k for k, v in s.body.items() if isinstance(v, str) and SECRET_RE.match(v)]
            if secrets:
                for k, v in s.body.items():
                    if k not in secrets and isinstance(v, str) and v and self._visible_text(s.step, v):
                        return v
        return ""

    def _visible_text(self, step: int, value: str) -> bool:
        return any(t.strip() == value for t in text_nodes(self.soups[step]))

    def authed(self, step: int, username: str) -> bool:
        if not username:
            return False
        nav = self.soups[step].find("nav") or self.soups[step]
        return any(t.strip() == username for t in text_nodes(nav))

    # 2. list item discovery -----------------------------------------------------------------
    def find_item_root(self, value: str, route: str) -> Tag | None:
        idxs = [i for i, s in enumerate(self.rec.steps) if norm_route(s.url_after) == route]
        for i in idxs:
            for t in text_nodes(self.soups[i]):
                if t.strip() != value:
                    continue
                anc = t.parent
                chain = []
                while isinstance(anc, Tag) and anc.name not in ("body", "html"):
                    chain.append(anc)
                    anc = anc.parent
                # first ancestor whose signature repeats under its parent in some snapshot of this route
                for a in chain:
                    ppath = css_path(a.parent) if a.parent and a.parent.name not in ("body", "html") else ""
                    for j in idxs:
                        par = select_path(self.soups[j], ppath)
                        if par is not None and sum(1 for c in par.children if isinstance(c, Tag) and sig(c) == sig(a)) >= 2:
                            return a
                for a in chain:
                    if a.name in ITEM_TAGS or ITEM_CLASS_HINT.search(" ".join(a.get("class", []))):
                        return a
        return None

    def build_template(self, root: Tag, values: dict[str, str], username: str, route: str) -> ItemTemplate:
        item = copy.copy(root)
        fields: list[str] = []
        for t in text_nodes(item):
            s = t.strip()
            fld = next((k for k, v in values.items() if v and s == v), None)
            if fld:
                t.replace_with(t.replace(s, f"⟦{fld}⟧"))
                if fld not in fields:
                    fields.append(fld)
                continue
            new = s
            if username and username in new:
                new = new.replace(username, "⟦author⟧")
            if DATE_RE.search(new):
                new = DATE_RE.sub("⟦created⟧", new)
            if new != s:
                t.replace_with(t.replace(s, new))
        for el in item.find_all(True):
            for attr in ("href", "action", "data-id"):
                v = el.get(attr)
                if v and route_id(v) is not None:
                    el[attr] = re.sub(r"/\d+(?=/|$)", "/⟦id⟧", v)
        for extra in ("author", "created", "id"):
            if f"⟦{extra}⟧" in str(item) and extra not in fields:
                fields.append(extra)
        parent = root.parent
        container_path = css_path(parent) if parent and parent.name not in ("body", "html") else ""
        sep = ""
        if parent:
            sibs = [c for c in parent.children if isinstance(c, Tag)]
            others = {c.name for c in sibs if sig(c) != sig(root) and c.name in ("hr",)}
            sep = next(iter(others), "")
        cls = [c for c in root.get("class", []) if ITEM_CLASS_HINT.search(c)] or root.get("class", [])
        entity = (cls[0] if cls else root.name).lower()
        return ItemTemplate(entity=entity, route=route, container_path=container_path, item_sig=sig(root),
                            separator=sep, html=str(item), fields=fields)

    def separator(self, tpl: ItemTemplate) -> str:
        """Tag of non-item siblings that sit *between* items (e.g. <hr>), seen in any snapshot."""
        for i, st in enumerate(self.rec.steps):
            if norm_route(st.url_after) != tpl.route:
                continue
            par = select_path(self.soups[i], tpl.container_path)
            if par is None:
                continue
            kids = [c for c in par.children if isinstance(c, Tag)]
            pos = [k for k, c in enumerate(kids) if sig(c) == tpl.item_sig]
            for a, b in zip(pos, pos[1:]):
                between = kids[a + 1:b]
                if len(between) == 1:
                    return between[0].name
        return ""

    # 3. record extraction ---------------------------------------------------------------------
    def extract(self, step: int, tpl: ItemTemplate) -> list[dict[str, Any]] | None:
        soup = self.soups[step]
        if norm_route(self.rec.steps[step].url_after) != tpl.route:
            return None
        par = select_path(soup, tpl.container_path)
        if par is None:
            return None
        tsoup = BeautifulSoup(tpl.html, "html.parser")
        ttexts = [t.strip() for t in text_nodes(tsoup)]
        threfs = [el.get("href") for el in tsoup.find_all(href=True)]
        out = []
        for it in [c for c in par.children if isinstance(c, Tag) and sig(c) == tpl.item_sig]:
            rec: dict[str, Any] = {}
            itexts = [t.strip() for t in text_nodes(it)]
            for tt, iv in zip(ttexts, itexts):
                for m in re.finditer(r"⟦(\w+)⟧", tt):
                    pat = "^" + re.escape(tt).replace(re.escape(m.group(0)), "(.*?)") + "$"
                    pat = re.sub(r"⟦\w+⟧", ".*?", pat.replace("\\⟦", "⟦").replace("\\⟧", "⟧"))
                    mm = re.match(pat, iv)
                    if mm:
                        rec[m.group(1)] = mm.group(1)
            for th, el in zip(threfs, it.find_all(href=True)):
                if th and "⟦id⟧" in th:
                    rid = route_id(el.get("href", ""))
                    if rid is not None:
                        rec["id"] = rid
            out.append(rec)
        return out

    # 4. effects ---------------------------------------------------------------------------------
    def classify(self, subs: list[Submission], tpl: ItemTemplate | None, username: str) -> None:
        last_records: list[dict[str, Any]] | None = None
        sub_by_step = {s.step: s for s in subs}
        for st in self.rec.steps:
            s = sub_by_step.get(st.index)
            after = self.extract(st.index, tpl) if tpl else None
            if s is not None:
                secrets = [k for k, v in s.body.items() if isinstance(v, str) and SECRET_RE.match(v)]
                if secrets:
                    s.kind = "login" if self.authed(st.index, username) else "register"
                    s.field_map = {k: k for k in s.body}
                elif tpl and after is not None and last_records is not None:
                    before_ids = {r.get("id") for r in last_records}
                    after_ids = {r.get("id") for r in after}
                    vals = {k: v for k, v in s.body.items() if isinstance(v, str)}
                    if s.target_id is not None and s.target_id in before_ids and s.target_id not in after_ids:
                        s.kind = "delete"
                    elif s.target_id is not None and s.target_id in after_ids:
                        s.kind = "update"
                    elif after_ids - before_ids:
                        new = [r for r in after if r.get("id") in after_ids - before_ids]
                        if any(all(r.get(k) == v for k, v in vals.items() if k in tpl.fields) for r in new):
                            s.kind = "create"
                            if after and after[0].get("id") in after_ids - before_ids:
                                tpl.order = "prepend"
                            else:
                                tpl.order = "append"
                    s.field_map = {k: k for k in vals if k in tpl.fields}
            if after is not None:
                last_records = after

    # 5. pages -------------------------------------------------------------------------------------
    def pages(self, username: str) -> list[PageVariant]:
        best: dict[tuple[str, bool], PageVariant] = {}
        for st in self.rec.steps:
            if not st.ok:
                continue
            key = (norm_route(st.url_after), self.authed(st.index, username))
            # prefer the snapshot taken right after arriving (before typing), i.e. the first one
            if key not in best:
                best[key] = PageVariant(route=key[0], authed=key[1], dom_file=st.dom_file, step=st.index)
        return list(best.values())

    def edit_prefill(self, subs: list[Submission], tpl: ItemTemplate | None) -> dict[str, dict[str, str]]:
        out: dict[str, dict[str, str]] = {}
        if not tpl:
            return out
        for s in subs:
            if s.kind != "update":
                continue
            page_step = max((st.index for st in self.rec.steps if st.index < s.step and norm_route(st.url_after) == s.page_route
                             and norm_route(st.url_before) != s.page_route), default=None)
            if page_step is None:
                continue
            soup = self.soups[page_step]
            m: dict[str, str] = {}
            # the edit form shows the record's current values; match against the record before the edit
            for el in soup.find_all(["input", "textarea"]):
                name = el.get("name")
                if name in tpl.fields:
                    m[css_path(el)] = name
            out[s.page_route] = m
        return out

    def run(self) -> TwinSpec:
        subs = self.submissions()
        username = self.login_username(subs)
        tpl = None
        unknowns: list[str] = []
        for s in subs:
            vals = {k: v for k, v in s.body.items() if isinstance(v, str) and len(v) >= 3 and not SECRET_RE.match(v)}
            has_secret = any(isinstance(v, str) and SECRET_RE.match(v) for v in s.body.values())
            if not vals or has_secret:
                continue
            for v in vals.values():
                root = self.find_item_root(v, s.redirect_route)
                if root is not None:
                    tpl = self.build_template(root, vals, username, s.redirect_route)
                    break
            if tpl:
                break
        if tpl is not None and not tpl.separator:
            tpl.separator = self.separator(tpl)
        if tpl is None:
            unknowns.append("no list structure found: needs Nemotron analysis")
        self.classify(subs, tpl, username)
        for s in subs:
            if s.kind == "unknown":
                unknowns.append(f"step {s.step}: {s.method} {s.route} effect unknown")
        return TwinSpec(
            app=self.rec.app,
            workflow=self.rec.workflow,
            entity=tpl.entity if tpl else "item",
            fields=tpl.fields if tpl else [],
            items=tpl,
            submissions=subs,
            pages=self.pages(username),
            login_username=username,
            edit_prefill=self.edit_prefill(subs, tpl),
            unknowns=unknowns,
        )


def infer(rec_dir: str | Path) -> TwinSpec:
    return Inferrer(rec_dir).run()

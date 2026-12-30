"""PII redaction. Runs on everything recorded before it is stored or sent to any model.

Design: deterministic detectors (no model call) so redaction can be tested exhaustively.
Each match is replaced by a typed placeholder such as ``[EMAIL_1]``; the same value always maps
to the same placeholder inside one Redactor, so the twin keeps relationships between records
without keeping the real value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})+")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_KEYS = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{30,})\b"
)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b")
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_PHONE = re.compile(r"(?<![\w])(?:\+\d{1,3}[ .-]?)?(?:\(\d{2,4}\)[ .-]?)?\d{2,4}[ .-]\d{3,4}[ .-]\d{3,4}(?![\w])")
# Unspaced numbers such as 0899472197 (IE mobile) or +353899472197; 9-11 digits after a trunk 0,
# or 10-14 after "+". Dates, short order numbers and Luhn card numbers are handled elsewhere.
_PHONE_UNSPACED = re.compile(r"(?<![\w+])(?:\+\d{10,14}|0\d{8,10})(?![\w])")
_IPV4 = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")

# SVG/geometry attributes are pure numbers; text redaction turned Memos' SVG path data into [PHONE_n]/[CARD_n]
# (34 + 5 false positives on one recording) and broke the drawing. They cannot carry user data, so they are skipped.
GEOMETRY_ATTRS = {"d", "points", "viewbox", "transform", "x", "y", "x1", "x2", "y1", "y2", "cx", "cy", "r", "rx", "ry",
                  "fx", "fy", "width", "height", "offset", "stroke-dasharray", "stroke-dashoffset", "stroke-width",
                  "gradienttransform", "patterntransform"}
SENSITIVE_HEADERS = {"authorization", "cookie", "set-cookie", "x-api-key", "proxy-authorization", "x-csrf-token"}
SENSITIVE_FIELD_HINTS = ("password", "passwd", "secret", "token", "otp", "cvv", "cvc", "ssn", "pin")


def luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = ord(ch) - 48
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


@dataclass
class Redactor:
    """Stateful redactor: stable placeholders per value within one recording."""

    mapping: dict[str, str] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    extra_values: set[str] = field(default_factory=set)

    def _token(self, kind: str, value: str) -> str:
        if value not in self.mapping:
            self.counts[kind] = self.counts.get(kind, 0) + 1
            self.mapping[value] = f"[{kind}_{self.counts[kind]}]"
        return self.mapping[value]

    def add_secret(self, value: str) -> None:
        """Register a value that must never leave (e.g. a typed password)."""
        if value and len(value) >= 3:
            self.extra_values.add(value)

    def text(self, s: str) -> str:
        if not s:
            return s
        for v in sorted(self.extra_values, key=len, reverse=True):
            if v in s:
                s = s.replace(v, self._token("SECRET", v))
        s = _JWT.sub(lambda m: self._token("TOKEN", m.group(0)), s)
        s = _KEYS.sub(lambda m: self._token("KEY", m.group(0)), s)
        s = _EMAIL.sub(lambda m: self._token("EMAIL", m.group(0)), s)
        s = _IBAN.sub(lambda m: self._token("IBAN", m.group(0)), s)

        def card(m: re.Match[str]) -> str:
            digits = re.sub(r"\D", "", m.group(0))
            if 13 <= len(digits) <= 19 and luhn_ok(digits):
                return self._token("CARD", m.group(0))
            return m.group(0)

        s = _CARD.sub(card, s)
        s = _PHONE.sub(lambda m: self._token("PHONE", m.group(0)) if sum(c.isdigit() for c in m.group(0)) >= 9 else m.group(0), s)
        s = _PHONE_UNSPACED.sub(lambda m: self._token("PHONE", m.group(0)), s)
        s = _IPV4.sub(lambda m: self._token("IP", m.group(0)), s)
        return s

    def html(self, markup: str) -> str:
        """Redact an HTML snapshot structurally: text nodes and attribute values, but not <style>/<script>
        bodies or numeric geometry attributes (see GEOMETRY_ATTRS)."""
        from bs4 import BeautifulSoup, NavigableString

        soup = BeautifulSoup(markup, "html.parser")
        for t in soup.find_all(string=True):
            if t.parent is not None and t.parent.name in ("style", "script"):
                continue
            new = self.text(str(t))
            if new != str(t):
                t.replace_with(NavigableString(new))
        for el in soup.find_all(True):
            for k, v in list(el.attrs.items()):
                if k.lower() in GEOMETRY_ATTRS:
                    continue
                if isinstance(v, str):
                    el[k] = self.text(v)
                elif isinstance(v, list):
                    el[k] = [self.text(x) for x in v]
        return str(soup)

    def headers(self, headers: dict[str, str]) -> dict[str, str]:
        return {k: ("[REDACTED]" if k.lower() in SENSITIVE_HEADERS else self.text(v)) for k, v in headers.items()}

    def field_value(self, name: str, value: str, input_type: str = "") -> str:
        lname = (name or "").lower()
        if input_type.lower() == "password" or any(h in lname for h in SENSITIVE_FIELD_HINTS):
            self.add_secret(value)
            return self._token("SECRET", value) if value else value
        return self.text(value)

    def obj(self, o):  # noqa: ANN001 - JSON-like
        if isinstance(o, str):
            return self.text(o)
        if isinstance(o, list):
            return [self.obj(x) for x in o]
        if isinstance(o, dict):
            out = {}
            for k, v in o.items():
                if isinstance(v, str) and any(h in str(k).lower() for h in SENSITIVE_FIELD_HINTS):
                    out[k] = self.field_value(str(k), v)
                else:
                    out[k] = self.obj(v)
            return out
        return o


def contains_pii(s: str) -> list[str]:
    """Return the kinds of PII still present in ``s`` (used by the pre-model-call guard)."""
    found = []
    if _EMAIL.search(s):
        found.append("EMAIL")
    if _JWT.search(s):
        found.append("TOKEN")
    if _KEYS.search(s):
        found.append("KEY")
    if _PHONE_UNSPACED.search(s) or any(sum(c.isdigit() for c in m.group(0)) >= 9 for m in _PHONE.finditer(s)):
        found.append("PHONE")
    for m in _CARD.finditer(s):
        d = re.sub(r"\D", "", m.group(0))
        if 13 <= len(d) <= 19 and luhn_ok(d):
            found.append("CARD")
            break
    return found

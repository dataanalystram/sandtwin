"""Schema-less protobuf wire format: decode, edit, re-encode.

Sandtwin's SPA twin has to answer an app's binary RPC (Connect / gRPC-web ``application/proto``) without the app's
``.proto`` files. The wire format is self-describing enough for that: every field carries its number and wire type.
The one ambiguity is a length-delimited field, which may be a string, raw bytes or a nested message. We decide with a
fixed rule (``_classify``): printable UTF-8 → string; else if it parses completely as a message → message; else bytes.
A tree re-encodes to the exact input bytes when nothing was edited (tested), so the rule only has to be good enough
for the fields we edit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator

VARINT, I64, LEN, I32 = 0, 1, 2, 5


@dataclass
class Field:
    num: int
    wt: int
    value: int | bytes | str | list[Field]
    kind: str = ""  # for LEN: "str" | "msg" | "bytes"

    def copy(self) -> Field:
        v = [f.copy() for f in self.value] if isinstance(self.value, list) else self.value
        return Field(self.num, self.wt, v, self.kind)


@dataclass
class Message:
    fields: list[Field] = field(default_factory=list)

    def copy(self) -> Message:
        return Message([f.copy() for f in self.fields])

    def get(self, num: int) -> list[Field]:
        return [f for f in self.fields if f.num == num]


def _varint(b: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        if i >= len(b) or shift > 63:
            raise ValueError("truncated varint")
        c = b[i]
        result |= (c & 0x7F) << shift
        i += 1
        if not c & 0x80:
            return result, i
        shift += 7


def _enc_varint(n: int) -> bytes:
    if n < 0:
        n &= (1 << 64) - 1
    out = bytearray()
    while True:
        c = n & 0x7F
        n >>= 7
        if n:
            out.append(c | 0x80)
        else:
            out.append(c)
            return bytes(out)


def _raw_fields(b: bytes) -> list[tuple[int, int, int | bytes]]:
    i, out = 0, []
    while i < len(b):
        key, i = _varint(b, i)
        num, wt = key >> 3, key & 7
        if num == 0:
            raise ValueError("field 0")
        if wt == VARINT:
            v, i = _varint(b, i)
        elif wt == I64:
            if i + 8 > len(b):
                raise ValueError("truncated i64")
            v, i = b[i:i + 8], i + 8
        elif wt == I32:
            if i + 4 > len(b):
                raise ValueError("truncated i32")
            v, i = b[i:i + 4], i + 4
        elif wt == LEN:
            n, i = _varint(b, i)
            if i + n > len(b):
                raise ValueError("truncated len")
            v, i = b[i:i + n], i + n
        else:
            raise ValueError(f"wire type {wt}")
        out.append((num, wt, v))
    return out


def _printable(s: str) -> bool:
    return all(ch.isprintable() or ch in "\n\r\t" for ch in s)


def _looks_like_message(fields: list[Field]) -> bool:
    """Printable text that ALSO parses completely as protobuf: call it a message only if it has the shape of one
    (small field numbers, and a nested string or message), e.g. '" a much longer…' = field 4 holding a string."""
    return bool(fields) and all(f.num < 1000 for f in fields) and any(f.wt == LEN and f.value for f in fields)


def _classify(v: bytes, depth: int) -> tuple[str, str | bytes | list[Field]]:
    if not v:
        return "str", ""
    as_msg: list[Field] | None = None
    if depth < 32:
        try:
            as_msg = decode(v, depth + 1).fields
        except ValueError:
            as_msg = None
    try:
        s = v.decode("utf-8")
        if _printable(s) and not (as_msg is not None and _looks_like_message(as_msg)):
            return "str", s
    except UnicodeDecodeError:
        pass
    if as_msg is not None:
        return "msg", as_msg
    return "bytes", v


def decode(b: bytes, depth: int = 0) -> Message:
    fields = []
    for num, wt, v in _raw_fields(b):
        if wt == LEN:
            kind, val = _classify(v, depth)  # type: ignore[arg-type]
            fields.append(Field(num, wt, val, kind))
        else:
            fields.append(Field(num, wt, v))
    return Message(fields)


def encode(m: Message | list[Field]) -> bytes:
    out = bytearray()
    for f in (m.fields if isinstance(m, Message) else m):
        out += _enc_varint((f.num << 3) | f.wt)
        if f.wt == VARINT:
            out += _enc_varint(int(f.value))  # type: ignore[arg-type]
        elif f.wt in (I64, I32):
            out += f.value  # type: ignore[operator]
        else:
            if f.kind == "msg":
                payload = encode(f.value)  # type: ignore[arg-type]
            elif f.kind == "str":
                payload = str(f.value).encode("utf-8")
            else:
                payload = bytes(f.value)  # type: ignore[arg-type]
            out += _enc_varint(len(payload)) + payload
    return bytes(out)


def walk(fields: list[Field], path: tuple[int, ...] = ()) -> Iterator[tuple[tuple[int, ...], Field]]:
    """Every field with its path of field numbers (repeated fields share a path)."""
    for f in fields:
        p = path + (f.num,)
        yield p, f
        if f.kind == "msg":
            yield from walk(f.value, p)  # type: ignore[arg-type]


def strings(fields: list[Field]) -> list[tuple[tuple[int, ...], str]]:
    return [(p, f.value) for p, f in walk(fields) if f.kind == "str"]  # type: ignore[misc]


def is_timestamp(f: Field) -> bool:
    """google.protobuf.Timestamp shape: a message of field 1 = plausible epoch seconds, optional field 2 = nanos."""
    if f.kind != "msg" or not f.value:
        return False
    nums = {g.num: g for g in f.value}  # type: ignore[union-attr]
    if set(nums) - {1, 2} or 1 not in nums or nums[1].wt != VARINT:
        return False
    if 2 in nums and (nums[2].wt != VARINT or int(nums[2].value) >= 1_000_000_000):  # type: ignore[arg-type]
        return False
    return 1_500_000_000 <= int(nums[1].value) <= 2_300_000_000  # type: ignore[arg-type]


def same_length_scrub(raw: bytes, secrets: list[str], fill: str = "x") -> tuple[bytes, int]:
    """Replace each secret's bytes with a same-length filler. Lengths are unchanged, so protobuf (and any other
    length-prefixed format) stays valid without needing to understand it. Returns (bytes, replacements)."""
    n = 0
    for s in sorted({s for s in secrets if s and len(s) >= 4}, key=len, reverse=True):
        sb = s.encode("utf-8")
        c = raw.count(sb)
        if c:
            raw = raw.replace(sb, (fill * len(sb)).encode()[: len(sb)])
            n += c
    return raw, n

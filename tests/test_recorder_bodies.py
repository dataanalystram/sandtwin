"""Request bodies: text is parsed (then redacted upstream); binary bodies are never stored."""

from sandtwin.recorder import request_body


class Req:
    def __init__(self, raw, ctype):
        self.post_data_buffer, self.headers = raw, {"content-type": ctype} if ctype else {}


def test_form_and_json_bodies_are_parsed():
    assert request_body(Req(b"username=ada&password=x", "application/x-www-form-urlencoded")) == {"username": "ada", "password": "x"}
    assert request_body(Req(b'{"a": 1}', "application/json")) == {"a": 1}
    assert request_body(Req(b"", "application/json")) is None


def test_binary_proto_body_with_password_is_not_stored():
    """Exact shape seen from Memos 26.11.3 sign-up (Connect RPC, application/proto)."""
    raw = b"\n\x19\x12\x03ada:\x10correct-horse-42@\x02"
    out = request_body(Req(raw, "application/proto"))
    assert out == {"_binary": True, "bytes": len(raw), "content_type": "application/proto"}
    assert "correct-horse" not in repr(out)


def test_undecodable_bytes_without_content_type_are_stubbed():
    out = request_body(Req(b"\xe8\x00\xff", ""))
    assert out["_binary"] is True and out["bytes"] == 3

from sandtwin.redact import Redactor, contains_pii, luhn_ok


def test_email_phone_card_key_jwt_are_redacted():
    r = Redactor()
    s = ("mail ada@example.com call +353 89 947 2197 card 4111 1111 1111 1111 key sk-abcdefghijklmnopqrstuv "
         "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U")
    out = r.text(s)
    for secret in ("ada@example.com", "947 2197", "4111 1111", "sk-abc", "eyJhbGci"):
        assert secret not in out
    assert "[EMAIL_1]" in out and "[CARD_1]" in out and "[KEY_1]" in out and "[TOKEN_1]" in out
    assert contains_pii(out) == []


def test_same_value_same_placeholder_and_dates_survive():
    r = Redactor()
    assert r.text("a@b.io and a@b.io") == "[EMAIL_1] and [EMAIL_1]"
    assert r.text("by ada on 2026-12-30") == "by ada on 2026-12-30"


def test_non_luhn_digit_runs_are_not_cards():
    assert not luhn_ok("4111111111111112")
    assert Redactor().text("order 4111111111111112") == "order 4111111111111112"


def test_password_fields_and_registered_secrets():
    r = Redactor()
    assert r.field_value("password", "correct-horse-42", "password") == "[SECRET_1]"
    assert r.text("echo correct-horse-42 back") == "echo [SECRET_1] back"
    assert r.field_value("api_token", "zzz-123") == "[SECRET_2]"


def test_headers_and_nested_objects():
    r = Redactor()
    h = r.headers({"Authorization": "Bearer x", "Cookie": "s=1", "Accept": "text/html"})
    assert h["Authorization"] == "[REDACTED]" and h["Cookie"] == "[REDACTED]" and h["Accept"] == "text/html"
    o = r.obj({"user": {"email": "z@z.co", "password": "hunter22"}, "tags": ["call 0899472197 now"]})
    assert o["user"]["email"] == "[EMAIL_1]" and o["user"]["password"].startswith("[SECRET_")
    assert "0899472197" not in o["tags"][0]


def test_unspaced_phone_numbers_are_redacted():
    r = Redactor()
    for raw in ("0899472197", "+353899472197", "014567890"):
        out = r.text(f"call {raw} now")
        assert raw not in out and "[PHONE_" in out
        assert "PHONE" in contains_pii(f"call {raw} now")
    # things that must survive: dates, short ids, years, a 16-digit non-Luhn order number
    for keep in ("2026-12-30", "order 12345", "in 2027", "order 4111111111111112", "v1.2.3"):
        assert Redactor().text(keep) == keep


def test_html_redaction_keeps_svg_geometry_but_redacts_text_and_attributes():
    """Regression from Memos: SVG path numbers were turned into [PHONE_n]/[CARD_n]."""
    d = "M126 35 C142 26 162 27 178 35 C195 44 204 63 204 84 C205 104 197 130 4111 1111 1111 1111"
    html = (f'<svg viewBox="0 0 320 240"><path d="{d}"/></svg><p>call 0899472197</p>'
            '<a href="mailto:ada@example.com" title="+353 89 947 2197">mail</a><input value="z@z.co">')
    r = Redactor()
    out = r.html(html)
    assert d in out and 'viewbox="0 0 320 240"' in out.lower()
    for leak in ("0899472197", "ada@example.com", "947 2197", "z@z.co"):
        assert leak not in out
    assert "[PHONE_" in out and "[EMAIL_" in out

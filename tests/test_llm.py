import json

import httpx
import pytest

from sandtwin import llm as L

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}


def make(tmp_path, handler, cap=1.0, mode="live", **kw):
    ledger = L.Ledger(tmp_path / "ledger.jsonl", cap)
    return L.NemotronClient(api_key="test-key", mode=mode, fixtures_dir=tmp_path / "fx", ledger=ledger,
                            transport=httpx.MockTransport(handler), **kw)


def ok_response(content='{"ok": true}', usage=None):
    return httpx.Response(200, json={"model": "nvidia/Nemotron-3.5-Super-VL", "choices": [{"message": {"content": content}}],
                                     "usage": usage or {"prompt_tokens": 1000, "completion_tokens": 100}})


def test_request_shape_goes_direct_to_token_factory(tmp_path):
    seen = {}

    def h(req):
        seen["url"] = str(req.url)
        seen["auth"] = req.headers["authorization"]
        seen["body"] = json.loads(req.content)
        return ok_response()

    c = make(tmp_path, h)
    out = c.chat_json("judge", "sys", "hello", SCHEMA)
    assert out == {"ok": True}
    assert seen["url"] == "https://api.tokenfactory.nebius.com/v1/chat/completions"
    assert seen["auth"] == "Bearer test-key"
    assert seen["body"]["model"] == "nvidia/Nemotron-3.5-Super-VL"
    assert seen["body"]["guided_json"] == SCHEMA
    line = json.loads((tmp_path / "ledger.jsonl").read_text().splitlines()[0])
    assert line["provider"] == "nebius-token-factory"
    assert line["cost_usd"] == pytest.approx(1000 * 0.30e-6 + 100 * 0.90e-6)


@pytest.mark.parametrize("url", ["https://openrouter.ai/api/v1/", "http://api.tokenfactory.nebius.com/v1/",
                                 "https://evil.com/nebius.com/", "https://nebius.com.evil.io/v1/"])
def test_no_third_party_routers(tmp_path, url):
    with pytest.raises(ValueError):
        L.NemotronClient(api_key="k", base_url=url, ledger=L.Ledger(tmp_path / "l", 1))


def test_pii_is_refused_before_any_network_call(tmp_path):
    calls = []
    c = make(tmp_path, lambda r: calls.append(r) or ok_response())
    with pytest.raises(L.PIIRefused):
        c.chat_json("analyse", "sys", "contact ada@example.com", SCHEMA)
    assert calls == []


def test_spend_cap_blocks_call(tmp_path):
    calls = []
    c = make(tmp_path, lambda r: calls.append(r) or ok_response(), cap=0.0001)
    with pytest.raises(L.BudgetExceeded):
        c.chat_json("agent", "sys", "x" * 4000, SCHEMA, max_tokens=800)
    assert calls == []


def test_cap_accumulates_across_calls(tmp_path):
    c = make(tmp_path, lambda r: ok_response(usage={"prompt_tokens": 100000, "completion_tokens": 10000}), cap=0.05)
    c.chat_json("a", "s", "t", SCHEMA, max_tokens=10)  # costs 0.039
    with pytest.raises(L.BudgetExceeded):
        c.chat_json("a", "s", "t", SCHEMA, max_tokens=20000)


def test_retries_on_429_and_529(tmp_path, monkeypatch):
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    codes = iter([429, 529, 503])

    def h(req):
        code = next(codes, 200)
        return ok_response() if code == 200 else httpx.Response(code, headers={"retry-after": "1"})

    assert make(tmp_path, h).chat_json("a", "s", "t", SCHEMA) == {"ok": True}


def test_gives_up_on_400(tmp_path):
    with pytest.raises(RuntimeError):
        make(tmp_path, lambda r: httpx.Response(400)).chat_json("a", "s", "t", SCHEMA)


def test_record_then_fixture_replay_spends_nothing(tmp_path):
    rec = make(tmp_path, lambda r: ok_response('{"ok": false}'), mode="record")
    assert rec.chat_json("judge", "s", "t", SCHEMA) == {"ok": False}
    fx = make(tmp_path, lambda r: pytest.fail("network used in fixture mode"), mode="fixture")
    assert fx.chat_json("judge", "s", "t", SCHEMA) == {"ok": False}
    last = json.loads((tmp_path / "ledger.jsonl").read_text().splitlines()[-1])
    assert last["mode"] == "fixture" and last["cost_usd"] == 0.0
    with pytest.raises(L.FixtureMissing):
        fx.chat_json("judge", "s", "different", SCHEMA)


def test_image_is_sent_as_data_url_and_budgeted(tmp_path):
    from PIL import Image

    p = tmp_path / "x.png"
    Image.new("RGB", (1280, 800), "white").save(p)
    img = L.Image_.from_path(p)
    body = {}

    def h(req):
        body.update(json.loads(req.content))
        return ok_response()

    make(tmp_path, h).chat_json("judge", "s", "t", SCHEMA, image=img)
    part = body["messages"][1]["content"][1]
    assert part["type"] == "image_url" and part["image_url"]["url"].startswith("data:image/png;base64,")
    assert L.NemotronClient.projected_cost(body["messages"], 0, [img]) == pytest.approx((len("s") + len("t")) / 4 * 0.30e-6 + 1000 * 0.30e-6)


def test_provider_is_chosen_by_base_url_and_labelled(tmp_path, monkeypatch):
    seen = {}

    def h(req):
        seen["url"] = str(req.url)
        return ok_response()

    monkeypatch.setenv("SANDTWIN_LLM_BASE_URL", "https://integrate.api.nvidia.com/v1")
    c = L.NemotronClient(api_key="k", mode="live", fixtures_dir=tmp_path / "fx", ledger=L.Ledger(tmp_path / "l.jsonl", 1.0),
                         transport=httpx.MockTransport(h))
    c.min_interval = 0
    assert c.provider == "nvidia-api-catalog" and c.model == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    c.chat_json("synth", "sys", "hello", SCHEMA)
    assert seen["url"] == "https://integrate.api.nvidia.com/v1/chat/completions"
    line = json.loads((tmp_path / "l.jsonl").read_text().splitlines()[0])
    assert line["provider"] == "nvidia-api-catalog" and line["billed_usd"] == 0.0 and line["host"] == "integrate.api.nvidia.com"
    assert c.last_call["model_requested"] == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    monkeypatch.setenv("SANDTWIN_LLM_BASE_URL", "https://api.tokenfactory.nebius.com/v1/")
    c2 = L.NemotronClient(api_key="k", ledger=L.Ledger(tmp_path / "l2", 1))
    assert c2.provider == "nebius-token-factory" and c2.model == "nvidia/Nemotron-3.5-Super-VL"


def test_image_refused_by_content_safety_raises_vision_unavailable(tmp_path):
    c = make(tmp_path, lambda r: httpx.Response(503, json={"error": {"message": "content safety screening is temporarily unavailable"}}))
    img = L.Image_(png=b"x", width=10, height=10)
    with pytest.raises(L.VisionUnavailable):
        c.chat_json("judge", "sys", "t", SCHEMA, image=img)


def test_json_in_code_fence_is_parsed():
    assert L.parse_json_content('```json\n{"a": 1}\n```') == {"a": 1}

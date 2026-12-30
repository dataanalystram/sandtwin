"""Agent runner pieces that need no browser: policies, prompt, marks overlay, action guard."""

import io
import json

import httpx
import pytest
from PIL import Image

from sandtwin import agent as A
from sandtwin import llm as L
from sandtwin.tasks import Task

TASK = Task("t-1", "create", "Publish a post titled X.", "ada", "pw", {}, {"fields": {"title": "X"}})
MARKS = [{"mark": 0, "tag": "input", "type": "", "name": "title", "text": "", "label": "Title", "box": [10, 20, 200, 30]},
         {"mark": 1, "tag": "input", "type": "submit", "name": "", "text": "Save", "label": "", "box": [10, 60, 60, 30]}]


def _png(w=320, h=200):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (255, 255, 255)).save(buf, "PNG")
    return buf.getvalue()


def test_marks_are_drawn_on_a_copy_and_listed_in_the_prompt():
    out = A.draw_marks(_png(), MARKS)
    im = Image.open(io.BytesIO(out)).convert("RGB")
    assert im.size == (320, 200) and im.getpixel((10, 35)) == (232, 67, 26)
    p = A.prompt_text(TASK, A.Observation("/create", MARKS, out, "mark 9 does not exist"))
    assert '[0] input name=title label="Title"' in p and "[1] input submit" in p and "LAST ERROR: mark 9" in p


def test_recorded_policy_requires_honest_source_labels(tmp_path):
    f = tmp_path / "r.jsonl"
    f.write_text(json.dumps({"task_id": "t-1", "step": 0, "action": {"action": "done", "reason": "x"}}) + "\n")
    with pytest.raises(ValueError):
        A.RecordedPolicy(f)
    f.write_text(json.dumps({"task_id": "t-1", "step": 0, "action": {"action": "click", "mark": 1, "reason": "x"},
                             "source": "scripted-placeholder"}) + "\n")
    pol = A.RecordedPolicy(f)
    act, meta = pol.decide(TASK, A.Observation("/", [], _png()), 0)
    assert act["mark"] == 1 and meta["source"] == "scripted-placeholder" and meta["cost_usd"] == 0.0
    act, meta = pol.decide(TASK, A.Observation("/", [], _png()), 1)
    assert act["action"] == "done" and act["giveup"] and meta["source"] == "recorded-exhausted"


def test_nemotron_policy_sends_one_image_and_the_action_schema_to_token_factory(tmp_path):
    seen = {}

    def h(req):
        seen["url"], seen["body"] = str(req.url), json.loads(req.content)
        return httpx.Response(200, json={"model": "nvidia/Nemotron-3.5-Super-VL", "usage": {"prompt_tokens": 1200, "completion_tokens": 30},
                                         "choices": [{"message": {"content": '{"action": "click", "mark": 1, "reason": "save"}'}}]})

    client = L.NemotronClient(api_key="k", mode="live", fixtures_dir=tmp_path / "fx", ledger=L.Ledger(tmp_path / "l.jsonl", 1.0),
                              transport=httpx.MockTransport(h))
    act, meta = A.NemotronPolicy(client).decide(TASK, A.Observation("/create", MARKS, A.draw_marks(_png(), MARKS)), 0)
    assert act == {"action": "click", "mark": 1, "reason": "save"}
    assert seen["url"] == "https://api.tokenfactory.nebius.com/v1/chat/completions"
    parts = seen["body"]["messages"][1]["content"]
    assert sum(p["type"] == "image_url" for p in parts) == 1
    assert seen["body"]["guided_json"] == A.ACTION_SCHEMA
    assert meta["provider"] == "nebius-token-factory" and meta["source"] == "nemotron-live" and meta["cost_usd"] > 0


class _FakePage:
    def goto(self, *a, **k):
        raise AssertionError("must not navigate")


@pytest.mark.parametrize("path", ["/__twin/state", "//evil.example/x", "https://evil.example/", "__twin/reset"])
def test_goto_cannot_reach_control_endpoints_or_other_sites(path):
    with pytest.raises(ValueError):
        A._act(_FakePage(), {"action": "goto", "value": path}, "http://127.0.0.1:1")

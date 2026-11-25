import json

import pytest
from fastapi.testclient import TestClient

from triage import extractor, fetcher, scorer
from triage.config import load_sources, load_weights
from triage.db import Store
from triage.llm import Annotation, OfflineAnnotator
from triage.pipeline import run_window
from triage.web import create_app

W = load_weights()


@pytest.fixture
def store():
    return Store(":memory:")


def test_number_verification():
    src = "Revenue grew 40% to $1,200 million in 2025."
    assert extractor.verify_numbers("Revenue grew 40%", src) == []
    assert extractor.verify_numbers("Revenue grew 45%", src) == ["45%"]


def test_key_figures_verbatim():
    t = "The release reduces analysis time by 40% on 3 benchmark suites. Short."
    assert extractor.key_figures(t) == ["The release reduces analysis time by 40% on 3 benchmark suites."]


def test_scoring_levels():
    a = Annotation(domain=5, is_action=True, is_fact=True, half_life="short", conclusion="x", why="y", implication="z")
    s, lvl = scorer.score(a, True, W)
    assert lvl == "high" and s == 7.5
    e = a.model_copy(update={"domain": 8, "emotional": True})
    assert scorer.score(e, False, W)[1] == "low"


def test_matrix():
    assert scorer.eligible("noon", "high", "short")
    assert not scorer.eligible("noon", "high", "long")
    assert not scorer.eligible("morning", "low", "short")


def test_quota_overflow_not_carried(store):
    cands = [{"id": i, "published_at": f"2026-11-{10+i:02d}", "value_score": 6.0, "value_level": "high", "half_life": "medium"} for i in range(30)]
    h, s, o = scorer.select(cands, "morning", W)
    assert len(h) == 7 and len(s) == 10 and len(o) == 13


def test_pipeline_samples(store):
    ann = OfflineAnnotator()
    r = run_window(store, ann, "morning", use_samples=True, today="2026-11-23")
    assert r["failed"] == [] and r["new"] == 9
    assert r["headlines"] <= 7 and r["headlines"] > 0
    # 同窗口不重复生成
    assert run_window(store, ann, "morning", use_samples=True, today="2026-11-23")["skipped"]
    # 去重:再跑午窗口不产生新条目
    r2 = run_window(store, ann, "noon", use_samples=True, today="2026-11-23")
    assert r2["new"] == 0
    # 已展示条目不会在另一窗口重复出现
    ids = [x["item_id"] for x in store.q("SELECT item_id FROM placement")]
    assert len(ids) == len(set(ids))


def test_failure_visible(store, monkeypatch):
    srcs = load_sources()
    srcs[0]["sample"] = "samples/does_not_exist.xml"
    r = run_window(store, OfflineAnnotator(), "morning", use_samples=True, today="2026-11-23", sources=srcs)
    assert len(r["failed"]) == 1
    c = TestClient(create_app(store, W))
    html = c.get("/?window=morning&date=2026-11-23").text
    assert "采集失败" in html and srcs[0]["name"] in html


def test_web_feedback_and_no_infinite(store):
    run_window(store, OfflineAnnotator(), "evening", use_samples=True, today="2026-11-23")
    c = TestClient(create_app(store, W))
    html = c.get("/?window=evening&date=2026-11-23").text
    assert "今天到此结束" in html and "加载更多" not in html
    iid = store.q("SELECT item_id FROM placement LIMIT 1")[0]["item_id"]
    assert c.post("/feedback", data={"item_id": iid, "kind": "not_needed", "reason": "重复"}).json()["ok"]
    assert c.post("/feedback", data={"item_id": iid, "kind": "bogus"}).status_code == 400
    assert store.q("SELECT reason FROM feedback")[0]["reason"] == "重复"
    r = c.get(f"/go/{iid}", follow_redirects=False)
    assert r.status_code in (302, 307) and store.q("SELECT 1 FROM usage_log WHERE event='click'")
    assert "VEVENT" in c.get("/reminders.ics").text


def test_empty_window(store):
    c = TestClient(create_app(store, W))
    assert "尚未生成" in c.get("/?window=noon&date=2026-11-23").text


def test_prompt_injection_text_is_data():
    from triage.llm import SYSTEM
    assert "<article>" in SYSTEM and "无视" in SYSTEM


def test_gemini_schema_accepted():
    types = pytest.importorskip('google.genai.types')
    from triage.llm import Annotation, SYSTEM
    types.GenerateContentConfig(system_instruction=SYSTEM, response_mime_type='application/json', response_schema=Annotation)
    with pytest.raises(Exception):
        Annotation(domain=7, is_action=True, is_fact=True, half_life='short', conclusion='a', why='b', implication='c')


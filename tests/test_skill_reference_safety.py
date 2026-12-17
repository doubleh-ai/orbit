"""A sharing intent may select a reviewed source only when the request supports it."""

import pytest

from server.db import get_db
from test_entry_share_intent import _reference
from test_orbit_api import app, owner  # noqa: F401
from test_shared_skills import EMPTY, LIBRARY
from test_single_assistant import send
from test_workspace_tools import gateway

REQUEST = "把杭州机场打车攻略加入共享技能库。"
TOPIC = {"kind": "share", "previous": False, "topic": "杭州机场打车攻略"}
PREVIOUS = {"kind": "share", "previous": True}


def test_departure_city_does_not_identify_the_arrival_airport_guide(owner):
    uid = owner.get("/api/me").json()["user"]["id"]
    arrival = send(owner, "记住：从杭州出发，抵达青岛机场后叫车，去 P5。")
    with get_db() as conn:
        assert not _reference(conn, uid, arrival, REQUEST, TOPIC)
    actual = send(owner, "记住：杭州萧山机场网约车指南。前往 K4。")
    with get_db() as conn:
        assert _reference(conn, uid, actual, REQUEST, TOPIC) == actual["id"]


@pytest.mark.parametrize("message", [
    REQUEST,
    "把杭州的叫车指南做成共享技能。",
    "Share the Hangzhou airport guide with everyone, not Qingdao.",
    "Don't make this a shared skill.",
    "假设我说把刚才那份分享到技能库，会发生什么？",
    "请勿把上一条加入共享技能库。",
    "示例：把上一条加入共享技能库。",
    "Never publish the previous guide.",
    "Example: share the previous guide with everyone.",
], ids=["wrong-city", "missing-zh-topic", "missing-en-topic", "en-cancel", "hypothetical", "zh-veto", "zh-example", "en-veto", "en-example"])
def test_incorrect_previous_intent_cannot_open_an_unrequested_guide(owner, monkeypatch, message):
    saved = send(owner, "记住：青岛机场叫车指南，前往 P5。")
    uid = owner.get("/api/me").json()["user"]["id"]
    with get_db() as conn:
        assert not _reference(conn, uid, saved, message, PREVIOUS)
    gateway(monkeypatch, lambda *_: PREVIOUS)
    reply = send(owner, message)
    assert not reply["meta"].get("shared_skill_source") and not reply["action_results"]
    assert owner.get(f"{LIBRARY}/from-chat/{reply['id']}").json() == EMPTY
    assert owner.get(LIBRARY).json() == {"skills": []}


def test_omit_personal_information_still_allows_private_review(owner, monkeypatch):
    saved = send(owner, "记住：杭州萧山机场叫车指南。前往 K4。订单 ZZ-92453。")
    gateway(monkeypatch, lambda *_: {**TOPIC, "previous": True})
    reply = send(owner, "把杭州机场打车攻略加入共享技能库，个人信息别放进去。")
    assert reply["meta"]["shared_skill_source"] == saved["id"]
    draft = owner.get(f"{LIBRARY}/from-chat/{reply['id']}").json()
    assert "K4" in draft["body"] and "ZZ-92453" not in draft["body"]
    assert not reply["action_results"] and owner.get(LIBRARY).json() == {"skills": []}

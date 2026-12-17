"""Local chat and explicit booking review must use the supplied itinerary."""
from server import app, db, travel
from test_v0171_coop_fixes import _setup

OUTBOUND = "2031-04-11 QA303 CTS → NRT 12:25–14:20"
INBOUND = "2031-04-14 QA304 NRT → PVG 16:00–18:00"


def _case(tmp_path, monkeypatch):
    user, _, trip = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(app.llm, "try_live_plan", lambda *a, **kw: None)

    def chat(message):
        res = user.post("/api/chat/send", dict(message=message, cabin="trips", project_id=trip,
                                               mode="direct", target="roam"))
        assert res.status_code == 200, res.text
        return res.json()["messages"][-1]

    def decide(card, action="approve"):
        return user.post(f"/api/chat/messages/{card['id']}/action", {"action": action})

    def saved():
        with db.get_db() as conn:
            return [tuple(row) for row in conn.execute(
                "SELECT code_badge, day_index, start_time, end_time, end_day FROM trip_items "
                "WHERE project_id=? ORDER BY day_index", (trip,)
            )]

    return chat, decide, saved


def test_no_sample_or_partial_booking(tmp_path, monkeypatch):
    chat, _, saved = _case(tmp_path, monkeypatch)
    for text in ("确认号 QA-890，预订确认", "NH959 14:10", "帮我看看确认号是什么？",
                 "预订确认 酒店", "NH959 KIX → KIX 14:00–16:00", "QA303 CTS → NRT 12:25–14:20",
                 OUTBOUND + "\nQA304 NRT → PVG 16:00", OUTBOUND + " " + INBOUND,
                 OUTBOUND.replace("14:20", "09:25"), OUTBOUND.replace("04-11", "02-30")):
        reply = chat(text)
        assert not reply["action"], (text, reply)
        assert "大阪关西" not in reply["content"]["zh"]
    assert travel.parse_booking("", "NH959 KIX-PVG 14:10-16:00.png", use_gateway=False) == {}
    assert not saved()


def test_complete_itinerary_approve_and_undo_all_legs(tmp_path, monkeypatch):
    chat, decide, saved = _case(tmp_path, monkeypatch)
    card = chat("请录入确认单 " + OUTBOUND + "\n" + INBOUND)
    assert card["action"]["kind"] == "manifest"
    steps = card["action"]["steps"]
    assert [(s["badge"], s["date"]) for s in steps] == [("QA303", "2031-04-11"), ("QA304", "2031-04-14")]
    assert all(s["badge"] in card["content"]["zh"] and "经济舱" not in s["meta_zh"] for s in steps)
    assert not saved()
    assert decide(card).is_success
    expected = [("QA303", 2, "12:25", "14:20", 0), ("QA304", 5, "16:00", "18:00", 0)]
    assert saved() == expected
    assert decide(card).status_code == 409
    assert decide(chat("帮我录入这张确认单 " + OUTBOUND)).status_code == 409
    assert saved() == expected
    assert decide(card, "dismiss").is_success
    assert not saved()


def test_stay_review_preserves_evidence_without_guessing_checkout():
    draft = travel.parse_booking("湖畔酒店 确认号 #SR-702 入住 15:00 退房 11:00 Day 3 1晚",
                                 trip_start="2031-04-10", trip_days=6, use_gateway=False)
    assert draft["title_zh"] == "湖畔酒店"
    assert (draft["day_index"], draft["end_day"]) == (3, 4)
    for day in (1, 3):
        proposal = {"kind": "stay", "title": "Lake Hotel", "day_index": day, "end_time": "11:00"}
        assert travel.normalize_booking_draft(proposal, trip_days=6)["end_day"] == 0
        proposal["meta_zh"] = "2晚"
        assert travel.normalize_booking_draft(proposal, trip_days=6)["end_day"] == day + 2


def test_stay_and_read_only_request(tmp_path, monkeypatch):
    chat, decide, saved = _case(tmp_path, monkeypatch)
    assert not chat("只核对，不要添加 " + OUTBOUND)["action"]
    card = chat("预订确认 湖畔酒店 #ABC 2031-04-11 入住 15:00 退房 11:00 2晚")
    assert card["action"]["kind"] == "create_booking"
    assert decide(card).is_success
    assert saved() == [("#ABC", 2, "15:00", "11:00", 4)]
    assert decide(card, "dismiss").is_success
    assert not saved()

"""Check the real business objects selected by a model's typed intent."""

from types import SimpleNamespace

import pytest

from server import db, entry_helper, llm, seed, shared_skills
from test_orbit_api import app, owner  # noqa: F401
from test_single_assistant import make_trip, send
from test_workspace_tools import gateway


def _reference(conn, uid, answer, request, intent, **scope):
    meta = {"cabin": "triage", "scope_project": answer["meta"]["scope_project"],
            "single_agent": True, "reply_to_id": answer["id"], **scope}
    return shared_skills.draft_source(conn, uid, "router", meta, request, intent=intent)


@pytest.mark.parametrize("message,spec", [
    ("把杭州机场打车攻略做成全站能用的技能，个人信息别放。", {"kind": "share", "previous": True, "topic": "杭州机场打车攻略"}),
    ("刚才那份也让其他人用上吧。", {"kind": "share", "previous": True}),
    ("Make the last one a skill for everyone to use.", {"kind": "share", "previous": True}),
])
def test_share_intent_gives_a_real_private_redacted_editor(owner, monkeypatch, message, spec):
    calls = gateway(monkeypatch, lambda *_: spec)
    saved = send(owner, "记住：杭州萧山机场叫车指南。K4 走 4 号电梯。订单 ZZ-92453，住海松路8号，电话16600006666。")
    reply = send(owner, message, web_search=True, reply_to_id=saved["id"])
    assert len(calls) == 1 and not set(calls[0]).intersection({"workspace", "history", "page_context"})
    assert reply["meta"]["shared_skill_source"] == saved["id"]
    assert not reply["action"] and not reply["action_results"]
    draft = owner.get(f"/api/shared-skills/from-chat/{reply['id']}").json()
    assert "K4" in draft["body"]
    assert all(word not in str((draft, calls)) for word in ("ZZ-92453", "海松路", "16600006666"))
    review = owner.post("/api/shared-skills/preview", draft).json()
    assert review["body"] == draft["body"]
    assert not owner.get("/api/shared-skills?mine=true").json()["skills"]


def test_booking_list_intent_takes_precedence_over_flight_lookup(owner, monkeypatch):
    pid = make_trip(owner)
    calls = gateway(monkeypatch, lambda *_: {"kind": "entry", "official": False})
    monkeypatch.setattr(llm, "_request_responses_web_search", lambda *a, **kw: pytest.fail("Unexpected lookup"))
    reply = send(owner, "请列个中英文对照清单，东京落地时需要抄的航班号、第一晚旅馆和住址分别是什么？只用我的行程。",
                 web_search=True, cabin="trips", project_id=pid)
    assert len(calls) == 1 and not any(s in str(calls) for s in ("HX718", "Ueno", "Maple Inn"))
    assert "Arrival flight　HX718" in reply["content"]["zh"]
    assert "First hotel　Maple Inn" in reply["content"]["zh"]
    assert reply["meta"]["private_query"] and not reply["action_results"]


def test_topic_resolution_uses_receipts_not_model_content(owner):
    uid = owner.get("/api/me").json()["user"]["id"]
    saved = send(owner, "记住：杭州萧山机场叫车指南。K4 走 4 号电梯。订单 ZZ-92453。")
    other = send(owner, "记住：青岛机场叫车指南。去 P5。")
    request = "之前的杭州机场打车攻略做成全站可复用的教案。"
    spec = {"kind": "share", "previous": False, "topic": "杭州机场打车攻略"}
    with db.get_db() as conn:
        assert _reference(conn, uid, other, request, spec) == saved["id"]
        assert not _reference(conn, uid, other, request, {**spec, "topic": "机场"})
        assert not _reference(conn, uid, other, request, {**spec, "topic": "青岛机场"})
        assert not _reference(conn, uid, other, request, {**spec, "previous": True})
        assert not _reference(conn, uid, other, request, spec, cabin="work")
        assert not _reference(conn, uid, other, request, spec, ledger_id=999)
        assert not _reference(conn, uid, other, request, spec, single_agent=False)
        assert not _reference(conn, uid, other, request, spec, private_query=True)
        assert not conn.execute("SELECT 1 FROM shared_skills").fetchone()
    assert owner.delete(f"/api/memories/{saved['action_results'][0]['id']}").is_success
    with db.get_db() as conn:
        assert not _reference(conn, uid, other, request, spec)


def test_previous_intent_cannot_reach_older_or_fabricated_memory(owner):
    uid = owner.get("/api/me").json()["user"]["id"]
    saved = send(owner, "记住：机场转乘步骤，先看站台再确认班次。")
    spec = {"kind": "share", "previous": True}
    request = "这个让大家也用起来，放进技能库吧。"
    other = send(owner, "你好")
    with db.get_db() as conn:
        assert _reference(conn, uid, saved, request, spec) == saved["id"]
        assert not _reference(conn, uid, other, request, spec)
        assert not _reference(conn, uid, other, request, {**spec, "source": saved["id"]})
        assert not _reference(conn, uid, saved, request, {"kind": "share", "previous": "false"})
        assert not _reference(conn, uid, saved, request, {"kind": "share", "previous": False})
        assert not _reference(conn, uid, saved, "先别分享这个。", spec)
    hidden = send(owner, "记住：订单号 ZZ-31762")
    with db.get_db() as conn:
        assert not _reference(conn, uid, hidden, request, spec)


def _entry(owner, trip, *, text="落地后那张纸要填的帮我列一份，我的订单号是 ZZ-41928。",
           enabled=True, official=True):
    user = owner.get("/api/me").json()["user"]
    body = SimpleNamespace(project_id=trip, web_search=enabled)
    turn = SimpleNamespace(domain="trip", page={"project_id": trip}, text=text)
    with db.get_db() as conn:
        agent = conn.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug='navi'", (user["id"],)).fetchone()
        return entry_helper.prepare(conn, user, body, turn, agent, intent={"kind": "entry", "official": official})


@pytest.mark.parametrize("route,badge", [
    ("高铁", "AB123"), ("Airport shuttle", "AB123"), ("PVG → NRT", "DIRECT-AM"),
    ("PVG → NRT", "HX718 / JL1"), ("CTS → NRT", "JL123"), ("PVG → KUL", "HX718"),
])
def test_unverified_transit_cannot_supply_flight_or_arrival_night(owner, route, badge):
    pid = make_trip(owner)
    with db.get_db() as conn:
        conn.execute("UPDATE trip_items SET title_zh=?,code_badge=? WHERE project_id=? AND code_badge='HX718'",
                     (route, badge, pid))
    _, zh, en, *_ = _entry(owner, pid, official=False)
    for text in (zh, en):
        assert "Maple Inn" not in text and "Ueno" not in text
        assert "Arrival flight　—" in text
    transit = next(i for i in owner.get("/api/state").json()["trip_items"]
                   if i["project_id"] == pid and i["badge"] == badge)
    assert not transit["entry_flight_eligible"]
    assert not transit["mail_flight_code"]


@pytest.mark.parametrize("route,badge,code", [
    ("机场巴士", "NH960", ""), ("接机", "NH-960", ""), ("高铁", "NH‐960", ""),
    ("机场班车", "NH960", ""), ("机场接送", "NH960", ""), ("空港バス", "NH960", ""),
    ("HKG → NRT", "NH-960", "NH960"), ("HKG → NRT", "nh‐960", "NH960"),
    ("HKG → NRT", "N-H960", ""), ("HKG → NRT", "NH--960", ""), ("HKG → NRT", "NH96-0", ""),
])
def test_mail_match_checks_whole_flight_without_changing_entry_card(owner, route, badge, code):
    pid = make_trip(owner)
    with db.get_db() as conn:
        conn.execute("UPDATE trip_items SET title_zh=?,code_badge=? WHERE project_id=? AND code_badge='HX718'",
                     (route, badge, pid))
    item = next(i for i in owner.get("/api/state").json()["trip_items"]
                if i["project_id"] == pid and i["badge"] == badge)
    assert item["mail_flight_code"] == code
    assert not item["entry_flight_eligible"]


@pytest.mark.parametrize("offset,expected", [(0, False), (1, True), (2, True), (3, False)])
def test_arrival_uses_destination_day_and_excludes_checkout(owner, offset, expected):
    pid = make_trip(owner)
    with db.get_db() as conn:
        conn.execute("UPDATE trip_items SET day_offset=?,title_zh='HKG → NRT',code_badge='hx 718' "
                     "WHERE project_id=? AND code_badge='HX718'", (offset, pid))
        seed.add_trip_item(conn, pid, "transit", "跨境列车", "Train", badge="AB123", day=2,
                           origin_tz="Asia/Shanghai", dest_tz="Asia/Tokyo")
    _, zh, en, *_ = _entry(owner, pid, official=False)
    for text in (zh, en):
        assert "Arrival flight　HX718" in text
        assert ("Maple Inn" in text) == expected and ("Ueno" in text) == expected


def test_domestic_connection_across_zones_cannot_choose_arrival_night(owner):
    pid = make_trip(owner)
    with db.get_db() as conn:
        conn.execute("UPDATE projects SET timezone='America/New_York', destination_zh='纽约' WHERE id=?", (pid,))
        seed.add_trip_item(conn, pid, "transit", "LAX → JFK", "Connection", day=2, badge="AA103",
                           origin_tz="America/Los_Angeles", dest_tz="America/New_York")
    _, zh, en, *_ = _entry(owner, pid, official=False)
    assert "AA103" not in zh + en and "Maple Inn" not in zh + en


def test_entry_official_lookup_is_public_only_and_rechecks_the_stay(owner, monkeypatch):
    pid = make_trip(owner)
    monkeypatch.setenv("ORBIT_LLM_API_KEY", "test")
    calls = []

    def web(cfg, model, system, data, limit, **kw):
        calls.append((system, data))
        assert kw["require_search"] and not kw.get("attachments")
        with db.get_db() as conn:
            conn.execute("UPDATE trip_items SET address='Updated locally' WHERE project_id=? AND kind='stay'", (pid,))
        return ("航班号、住宿地址。([官方](https://www.vjw.digital.go.jp/?utm_source=example))",
                {"model": model, "prompt_tokens": 10, "completion_tokens": 10},
                ["Official | https://www.vjw.digital.go.jp/"])

    monkeypatch.setattr(llm, "_request_responses_web_search", web)
    for options in ({"official": False}, {"enabled": False}, {"text": "离线帮我整理一份"}):
        assert "2-3-4 Ueno" in _entry(owner, pid, **options)[1]
    assert not calls
    selected, zh, en, refs, meter = _entry(owner, pid)
    assert selected == pid and meter["completion_tokens"] == 10
    assert len(calls) == 1 and "Japan" in calls[0][1]
    assert not any(value in str(calls) for value in ("ZZ-41928", "Ueno", "Maple Inn", "HX718", "avery"))
    assert refs and "官方表格参考" in zh and "https://" not in zh
    for text in (zh, en):
        assert all(x in text for x in ("HX718", "Maple Inn", "Updated locally", "Declaration　—"))
        assert all(x not in text for x in ("Private", "HX101", "2-3-4 Ueno"))


@pytest.mark.parametrize("url", [
    "http://www.vjw.digital.go.jp/",
    "https://www.vjw.digital.go.jp.invalid/",
    "https://www.vjw.digital.go.jp@invalid.test/",
    "https://www.moj.go.jp/unrelated",
    "https://www.vjw.digital.go.jp/ | https://www.vjw.digital.go.jp/",
])
def test_mixed_or_invalid_citations_keep_fields_local(owner, monkeypatch, url):
    pid = make_trip(owner)
    monkeypatch.setenv("ORBIT_LLM_API_KEY", "test")
    monkeypatch.setattr(llm, "_request_responses_web_search", lambda *a, **kw: (
        "Not supported by trusted sources", {"prompt_tokens": 3},
        ["Manual | https://www.vjw.digital.go.jp/", "Claim | " + url],
    ))
    selected, zh, en, refs, meter = _entry(owner, pid)
    assert selected == pid and meter["prompt_tokens"] == 3
    assert "未能核实" in zh and "unverified" in en and "HX718" in zh
    assert "Not supported" not in zh and "Claim | " not in str(refs)
    assert any("Official guide" in ref for ref in refs)


def test_revoke_trip_while_looking_up_public_form(owner, monkeypatch):
    pid = make_trip(owner)
    monkeypatch.setenv("ORBIT_LLM_API_KEY", "test")

    def web(*args, **kwargs):
        with db.get_db() as conn:
            conn.execute("DELETE FROM project_members WHERE project_id=?", (pid,))
        return "Airline", {"prompt_tokens": 1}, ["Guide | https://www.vjw.digital.go.jp/"]

    monkeypatch.setattr(llm, "_request_responses_web_search", web)
    selected, zh, en, refs, meter = _entry(owner, pid)
    assert selected is None and meter["prompt_tokens"] == 1 and not refs
    assert "HX718" not in zh + en and "Maple Inn" not in zh + en

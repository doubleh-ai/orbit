"""Acceptance scenarios from the personal-assistant review. Synthetic isolated users only."""

import time
from datetime import date, timedelta
from uuid import uuid4

from server import db
from test_orbit_api import Session, register
from test_orbit_api import app, owner  # noqa: F401,F811


def send(person, message, **kwargs):
    response = person.post("/api/chat/send", {"message": message, **kwargs})
    assert response.status_code == 200, response.text
    return response.json()["messages"][-1]


def state(person):
    return person.get("/api/state").json()


def expense_ref(item):
    return {"id": item["id"], "version": item["version"]}


def test_arrival_request_can_recover_and_continue_without_replay(owner, app):
    key = uuid4().hex
    text = "我到京都了。机场快线 1,200 日元我自己付，一小时后提醒我联系 Lin，别发到群里。"
    initial = state(owner)
    answer = send(owner, text, request_id=key, web_search=True)
    assert all(t in answer["content"]["zh"] for t in ("京都", "费用尚未录入", "提醒", "未向他人"))
    receipt = f"/api/chat/requests/{key}"
    first = owner.get(receipt).json()
    assert first["status"] == "done" and first["messages"][-1]["id"] == answer["id"]
    assert send(owner, text, request_id=key, web_search=True)["id"] == answer["id"]
    current = state(owner)
    (pending,) = current["followups"]
    assert "1200" in pending["title"]["zh"] and pending["status"] == "waiting"
    assert len([s for s in current["snoozed"] if s["kind"] == "personal_reminder"]) == 1
    assert [b["entries"] for b in current["ledgers"]] == [b["entries"] for b in initial["ledgers"]]
    other = register(app, "unrelated")
    try:
        assert other.get(receipt).json()["status"] == "missing"
        assert (
            other.post(f"/api/followups/{pending['id']}", {"choice": "cancel", "version": 1}).status_code == 404
        )
    finally:
        other.close()
    assert "已记录" in send(owner, "记到个人账本", expense_ref=expense_ref(pending))["content"]["zh"]
    book = next(b for b in state(owner)["ledgers"] if b["kind"] == "personal")
    (entry,) = [e for e in book["entries"] if e["title"]["zh"] == "机场快线"]
    assert entry["amount"] == 1200 and entry["currency"] == "JPY"
    assert entry["beneficiaries"] == [entry["payer_key"]]
    assert owner.post(f"/api/followups/{pending['id']}", {"choice": "cancel", "version": 1}).status_code == 409


def test_versioned_followup_wakes_once_and_cancellation_survives_restart(owner):
    send(owner, "帮我跟进下周同事交接")
    (item,) = state(owner)["followups"]
    url = f"/api/followups/{item['id']}"
    edit = {
        "choice": "edit",
        "version": item["version"],
        "check_at": int(time.time()) + 600,
        "note": "只在应用内",
    }
    assert owner.post(url, edit).status_code == 200
    assert owner.post(url, edit).status_code == 409
    from server import followups

    with db.get_db() as conn:
        conn.execute("UPDATE assistant_followups SET check_at=1")
    with db.get_db() as conn:
        assert followups.due(conn)
        assert not followups.due(conn)
        assert conn.execute("SELECT COUNT(*) FROM triage_items WHERE kind='followup'").fetchone()[0] == 1
    (item,) = state(owner)["followups"]
    assert "只在应用内" in item["detail"]["zh"]
    assert owner.post(url, {"choice": "cancel", "version": item["version"]}).json()["status"] == "cancelled"
    with db.get_db() as conn:
        assert not conn.execute(
            "SELECT id FROM triage_items WHERE kind='followup' AND status='pending'"
        ).fetchone()


def test_cross_cabin_queries_are_read_only(owner):
    initial = state(owner)
    book = next(b for b in initial["ledgers"] if b["kind"] == "trip" and b["entries"])

    def ask(text, **kwargs):
        message = send(owner, text, **kwargs)
        assert not message["action"] and not message["action_results"]
        return message["content"]["zh"]

    assert "Tokyo" in ask("Lin 现在几点？", cabin="work")
    assert "权限" in ask("Lin 明天下午有空吗？")
    assert "未发邀请" in ask("Alex 明天下午有空吗？")
    balance = ask("这个账本还有谁没结清？", cabin="ledger", page_context={"ledger_id": book["id"]})
    assert all(t in balance for t in (book["name"]["zh"], "实付", "应摊", "→"))
    tomorrow = date.fromisoformat(initial["today"]) + timedelta(days=1)
    assert str(tomorrow + timedelta(days=1)) in ask("后天有什么会议？")
    assert "45 min" in ask("明天下午有 45 分钟的空档吗？")
    assert "分钟" in ask("我 20 分钟后出门，今天先做什么？") or "没有合适" in ask("我只有 20 分钟")
    brief = ask("下周出差对工作有什么影响？", cabin="life")
    assert all(name in brief for name in ("Forge", "Tempo", "Roam", "Scout", "Iggy"))
    for query in ("不要记账，机场快线 1200 日元我自己付", "车费 200 元我付，能记账吗？"):
        ask(query)
    assert not state(owner)["followups"]


def test_fatigue_does_not_move_team_meetings(owner):
    send(owner, "我今天太累了，就做到这里。明早还要赶飞机，别给我排满。")
    (item,) = state(owner)["followups"]
    with db.get_db() as conn:
        before = conn.execute("SELECT * FROM schedule_blocks ORDER BY id").fetchall()
    assert item["kind"] == "relief"
    url = f"/api/followups/{item['id']}"
    assert owner.post(url, {"choice": "pause", "version": item["version"]}).status_code == 200
    with db.get_db() as conn:
        assert conn.execute("SELECT * FROM schedule_blocks ORDER BY id").fetchall() == before
        assert conn.execute("SELECT day FROM assistant_pauses").fetchone()[0] == state(owner)["today"]


def test_partial_refund_mirrors_original_and_cannot_be_replayed(owner):
    book = next(b for b in state(owner)["ledgers"] if b["kind"] == "trip" and b["entries"])
    path = f"/api/ledgers/{book['id']}/entries"
    orig = owner.post(
        path,
        {
            "amount": 5.01,
            "currency": "JPY",
            "title": "Refund me",
            "payer_key": "avery",
            "beneficiaries": ["avery"],
            "fx_rate_to_base": 0.047,
        },
    )
    assert orig.status_code == 201, orig.text
    entry = path + "/" + str(orig.json()["id"])
    assert owner.post(entry + "/refund", {"amount": 2.5}).status_code == 201
    assert owner.post(entry + "/refund", {"amount": 2.5}).status_code == 409
    assert owner.delete(entry).status_code == 409
    assert owner.post(entry + "/refund", {"amount": 2.52, "refunded": 2.5}).status_code == 422
    assert owner.post(entry + "/refund", {"amount": 2.51, "refunded": 2.5}).status_code == 201
    data = next(b for b in state(owner)["ledgers"] if b["id"] == book["id"])
    entries = [e for e in data["entries"] if "Refund me" in e["title"]["zh"]]
    assert len(entries) == 3 and round(sum(e["amount_base"] for e in entries), 2) == 0
    assert all(not e["can_refund"] and e["beneficiaries"] == ["avery"] for e in entries)
    assert sum(e["refund_of"] == orig.json()["id"] for e in entries) == 2
    with db.get_db() as conn:
        trips = conn.execute("SELECT * FROM trip_expenses WHERE title_zh LIKE '%Refund me%'").fetchall()
    assert len(trips) == 3 and round(sum(t["amount"] for t in trips), 2) == 0
    parent = next(t for t in trips if t["amount"] > 0)
    assert owner.delete(f"/api/trips/{book['project_id']}/expenses/{parent['id']}").status_code == 409


def test_temporary_chat_has_no_receipt_or_history(owner):
    token = uuid4().hex
    result = send(owner, "整理清单：手表、笔记本", temporary=True, request_id=token)
    assert result["id"] < 0 and "2. 笔记本" in result["content"]["zh"]
    assert owner.get(f"/api/chat/requests/{token}").json()["status"] == "missing"
    with db.get_db() as conn:
        assert not conn.execute("SELECT id FROM agent_messages WHERE content_zh LIKE '%笔记本%'").fetchone()


def test_partial_refund_respects_non_default_fx_and_split_in_trip_preview(owner):
    initial = state(owner)
    book = next(
        b for b in initial["ledgers"] if b["kind"] == "trip" and b["entries"] and len(b["participants"]) >= 2
    )
    pid = str(book["project_id"])
    path = f"/api/ledgers/{book['id']}/entries"
    a, b = [person["member_key"] for person in book["participants"][:2]]
    entry = owner.post(
        path,
        {
            "payer_key": a,
            "amount": 100,
            "currency": "USD",
            "title": "Transfer",
            "split_mode": "shares",
            "splits": {a: 1, b: 3},
            "fx_rate_to_base": 7.5,
        },
    )
    assert entry.status_code == 201, entry.text
    assert owner.post(f"{path}/{entry.json()['id']}/refund", {"amount": 60}).status_code == 201
    current = state(owner)
    before, after = initial["trip_expenses"][pid], current["trip_expenses"][pid]
    assert round(after["total_cny"] - before["total_cny"], 2) == 300
    assert round(after["owed_cny"][b] - before["owed_cny"][b], 2) == 225
    assert round(after["owed_cny"][a] - before["owed_cny"][a], 2) == 75
    assert not any(i["can_delete"] for i in after["items"] if "Transfer" in i["title"]["zh"])


def test_correct_pending_expense_in_scope_and_cancel(owner):
    send(owner, "机场快线 1200 日元我先垫，只有两人分。", cabin="trips")
    (pending,) = state(owner)["followups"]
    send(owner, "刚才那笔改成 890 日元", cabin="life", expense_ref=expense_ref(pending))
    assert state(owner)["followups"][0]["title"] == pending["title"]
    send(owner, "刚才那笔改成 890 日元", cabin="trips", expense_ref=expense_ref(pending))
    (modified,) = state(owner)["followups"]
    assert "890" in modified["title"]["zh"]
    assert modified["version"] > pending["version"]
    send(owner, "取消刚才那笔", cabin="trips", expense_ref=expense_ref(modified))
    assert state(owner)["followups"][0]["status"] == "cancelled"


def test_short_amount_correction_stays_with_the_pending_expense(owner):
    send(owner, "机场快线 1200 日元我先垫，只有两人分。", cabin="trips")
    pending, = state(owner)["followups"]
    send(owner, "改成 1300 日元", cabin="life", expense_ref=expense_ref(pending))
    assert state(owner)["followups"][0]["title"] == pending["title"]
    answer = send(owner, "改成 1300 日元", cabin="trips", expense_ref=expense_ref(pending))
    modified, = state(owner)["followups"]
    assert "1300" in modified["title"]["zh"]
    assert not answer["action"] and modified["id"] == pending["id"]
    assert modified["status"] == "waiting"


def test_two_devices_never_retarget_expense_reply_after_revision_or_replacement(owner, app):
    other = Session(app)
    try:
        other.start(other.c.post("/api/auth/demo"))
        assert state(owner)["user"]["id"] == state(other)["user"]["id"]
        send(owner, "我到大阪了，帮我记一下机场大巴1300日元")
        original, = state(owner)["followups"]
        assert original["expense_scope"] == {
            "mode": "router", "cabin": "triage", "target": "", "project_id": None, "ledger_id": None,
        }
        stale = expense_ref(original)
        send(other, "改成 1200 日元", expense_ref=stale)
        revised, = state(other)["followups"]
        assert revised["version"] > stale["version"] and "1200" in revised["title"]["zh"]

        def reject_outdated():
            before = state(owner)
            for binding in ({}, {"expense_ref": stale}):
                for command in ("记到个人账本，我付", "改成 999 日元", "取消刚才那笔"):
                    reply = send(owner, command, **binding)
                    assert "今天" in reply["content"]["zh"] and not reply["action"]
                    after = state(other)
                    assert after["followups"] == before["followups"]
                    assert after["ledgers"] == before["ledgers"]

        reject_outdated()
        send(other, "记到个人账本，我付", expense_ref=expense_ref(revised))
        send(other, "帮我记一下晚餐5000日元，我自己付。")
        replacement, = [row for row in state(owner)["followups"] if row["status"] == "waiting"]
        assert replacement["id"] != stale["id"] and replacement["version"] == stale["version"]
        reject_outdated()
        ledger = next(book for book in state(owner)["ledgers"] if book["kind"] == "personal")
        assert [e["amount"] for e in ledger["entries"] if e["currency"] == "JPY"] == [1200]
        with db.get_db() as conn:
            assert not conn.execute("SELECT 1 FROM direct_notification_queue").fetchone()
    finally:
        other.close()


def test_schedule_subject_and_interval_are_not_silently_replaced(owner):
    def ask(text):
        result = send(owner, text)
        assert not result["action"] and not result["action_results"]
        return result["content"]["zh"]

    unknown = ask("小蓝明天下午有空吗？")
    assert "联系人" in unknown and "Asia/Shanghai" not in unknown
    assert "联系人" in ask("明天下午小蓝有空吗？")
    assert "联系人" in ask("小蓝明天下午有 45 分钟的空档吗？")
    assert "联系人" in ask("Is Zarah free tomorrow?")
    assert "Asia/Shanghai" in ask("我明天下午有空吗？")
    assert "120 min" in ask("我明天下午有两个小时的空档吗？")
    assert "90 min" in ask("后天上午有 1 小时 30 分钟的空档吗？")
    result = ask("明天下午 3 点到 5 点有 90 分钟的空档吗？")
    assert "90 min" in result and "12:00" not in result and "13:30" not in result
    from server.assistant_queries import window
    assert window("明天下午 3 点到 5 点有 90 分钟的空档吗？") == ("15:00", "17:00", 90)


def test_passport_query_uses_only_matching_documents(owner):
    passport = next(v for v in state(owner)["life_vault"] if "护照" in v["title"]["zh"])
    reply = send(owner, "我的护照什么时候过期？")["content"]["zh"]
    assert passport["expiry_date"] in reply and "体检" not in reply
    assert owner.delete(f"/api/life/vault/{passport['id']}").status_code == 200
    reply = send(owner, "护照有效期到哪天？")["content"]["zh"]
    assert "护照" in reply and "没有" in reply and "体检" not in reply


def test_arrival_followup_uses_the_report_without_claiming_live_location(owner):
    send(owner, "我到北海道了。", cabin="trips")
    reply = send(owner, "接下来我去哪？", cabin="trips")["content"]["zh"]
    assert "北海道" in reply and "没有核实" in reply


def test_booking_and_schedule_changes_invalidate_light_day_plan(owner):
    from server import followups, seed
    from datetime import datetime
    from zoneinfo import ZoneInfo

    uid = state(owner)["user"]["id"]
    with db.get_db() as conn:
        user = dict(conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
        now = datetime.now(ZoneInfo(user["home_timezone"])).replace(hour=6, minute=0)
        day = now.date().isoformat()
        seed.add_block(conn, uid, day, "06:30", "06:50", "私人照片", "Private photos", "human", "focus")
        offer = followups.relief(conn, user, day, now)
        assert offer["block"]["title_zh"] == "私人照片"
        t = offer["target"]
        seed.add_block(conn, uid, offer["date"], t["start"], t["end"], "插会", "Meeting", "human", "meeting")
        fresh = followups.relief(conn, user, day, now)
        assert (fresh.get("date"), fresh.get("target")) != (offer["date"], t)
        conn.execute("DELETE FROM trip_items WHERE kind='transit'")
        assert not followups.relief(conn, user, day, now, flight_needed=True).get("target")
    msg = send(owner, "我今天太累了。明早还要赶飞机，别给我排满。")
    assert "请补充出发和落地时间" in msg["content"]["zh"]
    assert "09:00" not in msg["content"]["zh"]


def test_ambiguous_name_and_calendar_permissions(owner):
    uid = state(owner)["user"]["id"]
    with db.get_db() as conn:
        conn.execute(
            """INSERT INTO network_contacts(owner_id,display_name,handle,timezone,created_at,updated_at)
                      VALUES(?,'Lin','lin-other','Europe/London',1,1)""",
            (uid,),
        )
    assert "多个" in send(owner, "Lin 现在几点？")["content"]["zh"]
    msg = send(owner, "Alex 明天下午有 45 分钟空档吗？")
    assert "45 分钟" in msg["content"]["zh"] and "尚未确认" in msg["content"]["zh"]
    assert "Europe/London" in msg["content"]["zh"]
    with db.get_db() as conn:
        conn.execute("DELETE FROM user_delegation_grants WHERE grantee_user_id=?", (uid,))
    assert "权限" in send(owner, "Alex 明天下午有空吗？")["content"]["zh"]


def test_receipt_and_history_do_not_bypass_revocation(owner):
    from server import agent_brain

    data = state(owner)
    uid = data["user"]["id"]
    book = next(b for b in data["ledgers"] if b["kind"] == "trip")
    token = uuid4().hex
    msg = send(
        owner,
        "这个账本还有谁没结清？",
        request_id=token,
        cabin="ledger",
        page_context={"ledger_id": book["id"]},
    )
    assert owner.get(f"/api/chat/messages/{msg['id']}").status_code == 200
    with db.get_db() as conn:
        conn.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (book["project_id"], uid))
        assert "谁没结清" not in str(agent_brain.build_chat_history_window(conn, uid, "router", "navi", "zh"))
    assert owner.get(f"/api/chat/requests/{token}").status_code == 403
    assert owner.get(f"/api/chat/messages/{msg['id']}").status_code == 403
    assert "谁没结清" not in str(state(owner))

"""Synthetic, session-bound availability. No Google or model requests."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from server import agent_brain, app as app_mod, assistant_queries, db, google_link, seed
from test_assistant_journeys import send
from test_google_workspace import as_request
from test_orbit_api import app, owner  # noqa: F401


DAY = "2035-01-09"
NOW = datetime(2035, 1, 9, 10, tzinfo=ZoneInfo("Asia/Shanghai"))


@pytest.fixture
def user(owner, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("A local scheduling request contacted Google")

    monkeypatch.setattr(google_link, "request", offline)
    owner.post("/api/google/begin", {"kind": "busy", "demo": True}).raise_for_status()
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        return conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()


def check(conn, user, start, end, *busy, day=DAY):
    midnight = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo(user["home_timezone"]))

    def stamp(clock):
        hour, minute = map(int, clock.split(":"))
        return int(midnight.replace(hour=hour, minute=minute).timestamp())

    grant = conn.execute("SELECT * FROM google_grants WHERE uid=? AND kind='busy'", (user["id"],)).fetchone()
    google_link.store_busy(conn, grant, (1, google_link.now() + 300), stamp(start), stamp(end),
                           [(stamp(a), stamp(b)) for a, b in busy])


def test_navi_answers_unknown_and_suggests_only_checked_times(owner, user):
    prompt = "2035-01-09 下午有 30 分钟的空档吗？"
    result = send(owner, prompt, single_agent=True)
    assert not result["action"] and "Google 忙闲尚未核实" in result["content"]["zh"]
    assert "没有连续空档" not in result["content"]["zh"] and "Suggested" not in result["content"]["en"]
    with db.get_db() as conn:
        check(conn, user, "14:00", "15:20", ("14:30", "14:50"))
    reply = send(owner, prompt, single_agent=True)["content"]
    assert "建议 14:00–14:30 · 备选 14:50–15:20" in reply["zh"]
    assert "Google availability is unknown" in reply["en"] and "15:20–" not in str(reply)
    with db.get_db() as conn:
        conn.execute("UPDATE google_cache SET expires=1")
    expired = send(owner, "Am I free on 2035-01-09 in the afternoon?", single_agent=True)["content"]["en"]
    assert "Suggested" not in expired and "Google availability is unknown" in expired


def test_split_and_following_day_use_checked_ranges_only(owner, user):
    prompt = "今天下午 3 点到 5 点有 75 分钟的空档吗？"
    with db.get_db() as conn, as_request(owner.c):
        check(conn, user, "15:00", "15:40")
        check(conn, user, "16:20", "16:54")
        reply = assistant_queries.time_answer(conn, user, prompt, NOW)
        assert "尚未核实" in reply["zh"] and "分两段" not in str(reply) and "2035-01-10" not in str(reply)
        check(conn, user, "16:54", "16:55")
        check(conn, user, "15:45", "17:00", day="2035-01-10")
        reply = assistant_queries.time_answer(conn, user, prompt, NOW)
        assert "15:00–15:40 + 16:20–16:55" in reply["zh"]
        assert "2035-01-10 15:45–17:00" in reply["en"]


def test_recommendation_and_briefing_do_not_claim_unchecked_time(owner, user):
    with db.get_db() as conn, as_request(owner.c):
        conn.execute("DELETE FROM triage_items WHERE user_id=?", (user["id"],))
        pid = seed.add_project(conn, user["id"], "navi-check", "交付", "Delivery", "", "", "")
        tid = seed.add_task(conn, pid, "核对清单", "Review", prio="P0")
        conn.execute("UPDATE tasks SET estimate_min=5 WHERE id=?", (tid,))
        assert assistant_queries.recommendation(conn, user, 30, NOW, ignore_preference=True) is None
        zh, en, *_ = agent_brain._briefing_schedule(conn, user, DAY, "上午")
        assert "尚未核实" in zh and "no 60-minute opening" not in en
        check(conn, user, "10:00", "10:05")
        assert assistant_queries.recommendation(conn, user, 30, NOW)["minutes"] == 5
        assert assistant_queries.recommendation(conn, user, 30, NOW.replace(second=1)) is None
        check(conn, user, "10:30", "11:30")
        zh, en, *_ = agent_brain._briefing_schedule(conn, user, DAY, "上午")
        assert "10:30–11:30" in zh and "earliest" not in en


def test_contact_uses_only_my_projected_day_and_never_drafts_for_unchecked_times(owner, user, monkeypatch):
    prompt = "Is @alex free at 18:30 on 2035-01-08 London time?"
    now = NOW - timedelta(days=2)
    lookup = google_link.private_minutes

    def mine(conn, uid, day, zone):
        assert uid == user["id"] and day == DAY and zone == user["home_timezone"]
        return lookup(conn, uid, day, zone)

    monkeypatch.setattr(google_link, "private_minutes", mine)
    with db.get_db() as conn, as_request(owner.c):
        reply = assistant_queries.contact_time(conn, user, prompt, now)
        assert "2035-01-09 Asia/Shanghai" in reply["en"] and "unknown" in reply["en"]
        assert all(term not in str(reply) for term in ("Draft reply", "is unavailable", "没有符合条件"))
        check(conn, user, "03:00", "03:30")
        reply = assistant_queries.contact_time(conn, user, prompt, now)
        assert "Suggested 2035-01-09 03:00–03:30" in reply["en"] and "19:00–19:30 Europe/London" in reply["en"]
        assert "Alternative" not in str(reply)


def test_navi_create_and_move_need_the_entire_window_checked(owner, user):
    uid = user["id"]
    with db.get_db() as conn, as_request(owner.c):
        bid = seed.add_block(conn, uid, DAY, "09:00", "09:30", "原计划", "Original", "human", "meeting")
        timing = {"date": DAY, "start_time": "10:00", "end_time": "10:30"}
        create = {**timing, "type": "create_block", "title": "Meeting", "kind": "meeting"}
        move = {**timing, "type": "move_block", "block_id": bid}
        check(conn, user, "10:00", "10:29")
        plan = agent_brain.run_chat_plan(conn, uid, "navi", "autopilot", "en", None, [create, move], None)
        assert [r["status"] for r in plan["results"]] == ["skipped", "skipped"]
        assert [r[0] for r in conn.execute("SELECT start_time FROM schedule_blocks WHERE date=?", (DAY,))] == ["09:00"]
        check(conn, user, "10:29", "10:30")
        preview = agent_brain.run_chat_plan(conn, uid, "navi", "copilot", "en", None, [move], None)
        action = preview["queued"][0]["action"]
        assert agent_brain.guard_action(conn, uid, action, None, approving=True)
        conn.execute("UPDATE google_cache SET expires=1")
        assert agent_brain.guard_action(conn, uid, action, None, approving=True) is None


def test_multistep_preview_rechecks_coverage_and_rolls_back_all_writes_on_expiry(owner, user, monkeypatch):
    monkeypatch.setattr(app_mod, "_today", lambda _: DAY)

    def manifest():
        return send(owner, "帮我拆解一下京都行前准备清单", cabin="work")

    assert [s["kind"] for s in manifest()["action"]["steps"]] == ["create_task", "create_task"]
    with db.get_db() as conn:
        check(conn, user, "14:00", "15:30", ("14:00", "14:30"))
        before = conn.execute("SELECT count(*) FROM tasks").fetchone()[0]
    proposal = manifest()
    block = proposal["action"]["steps"][-1]
    assert (block["kind"], block["start"], block["end"]) == ("create_block", "14:30", "15:30")
    with db.get_db() as conn:
        conn.execute("UPDATE google_cache SET expires=1")
    url = f"/api/chat/messages/{proposal['id']}/action"
    assert owner.post(url, {"action": "approve"}).status_code == 409
    with db.get_db() as conn:
        assert conn.execute("SELECT count(*) FROM tasks").fetchone()[0] == before
        assert not conn.execute("SELECT 1 FROM schedule_blocks WHERE date=?", (DAY,)).fetchone()
        check(conn, user, "14:30", "15:30")
    assert owner.post(url, {"action": "approve"}).json()["action_state"] == "applied"
    with db.get_db() as conn:
        assert conn.execute("SELECT count(*) FROM tasks").fetchone()[0] == before + 2
        assert [tuple(r) for r in conn.execute("SELECT start_time,end_time FROM schedule_blocks WHERE date=?", (DAY,))] == [
            ("14:30", "15:30")
        ]

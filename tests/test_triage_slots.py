"""Today may move its owner's pending focus only. A preview never reserves a slot."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from server import db, google_link, schedule, seed
from test_orbit_api import app, owner, register  # noqa: F401


DAY = "2035-01-01"  # Monday, outside the demo calendar.
ZONE = "Asia/Shanghai"
TITLE = {"zh": "准备演示", "en": "Prepare demo"}


@pytest.fixture
def uid(owner, monkeypatch):
    at = datetime(2035, 1, 1, 8, tzinfo=ZoneInfo(ZONE))
    monkeypatch.setattr(schedule, "_local_now", lambda conn, user: at.astimezone(ZoneInfo(schedule._user_home_tz(conn, user))))
    return owner.get("/api/me").json()["user"]["id"]


def proposal(uid, kind="schedule_proposal", pid=None, **change):
    payload = {"date": DAY, "start": "11:00", "end": "11:45", "title_zh": TITLE["zh"], "title_en": TITLE["en"], **change}
    with db.get_db() as conn:
        return seed.add_triage(conn, uid, "action", "tempo", kind, "安排专注", "Schedule focus", payload=payload, pid=pid)


def card(owner, item):
    return next(t for t in owner.get("/api/state").json()["triage"] if t["id"] == item)


def slots(owner, item, date=None):
    return owner.get(f"/api/triage/{item}/slots" + (f"?date={date}" if date is not None else ""))


def approve(owner, item, **slot):
    return owner.post(f"/api/triage/{item}/decide", {"action": "approve", **({"slot": slot} if slot else {})})


@pytest.mark.parametrize("change", ["none", "pause", "remove", "resume"])
def test_replacement_keeps_its_calendar_context(owner, uid, change):
    from test_private_calendar_placement import _busy
    _busy(owner, DAY)
    item = proposal(uid)
    preview = slots(owner, item, DAY).raise_for_status().json()
    assert preview["slot_version"]
    request = {"action": "approve", "slot": {**preview["slots"][0], "timezone": ZONE},
               "slot_version": preview["slot_version"]}
    if change != "none":
        for step in (("pause", "resume") if change == "resume" else (change,)):
            owner.post("/api/google/manage", {"kind": "busy", "action": step}).raise_for_status()
        if change == "resume":
            _busy(owner, DAY)
    path = f"/api/triage/{item}/decide"
    if change != "none":
        failed = owner.post(path, request)
        assert failed.status_code == 409 and failed.json()["detail"] == "calendar changed"
        with db.get_db() as conn:
            assert conn.execute("SELECT status FROM triage_items WHERE id=?", (item,)).fetchone()[0] == "pending"
            assert not conn.execute("SELECT 1 FROM schedule_blocks WHERE user_id=? AND date=?", (uid, DAY)).fetchone()
        request["slot_version"] = slots(owner, item, DAY).json()["slot_version"]
    assert owner.post(path, request).status_code == 200


def test_legacy_today_does_not_revive_after_midnight(owner, uid):
    item = proposal(uid)
    with db.get_db() as conn:
        created = int(datetime(2034, 12, 31, 0, 15, tzinfo=ZoneInfo(ZONE)).timestamp())
        conn.execute("UPDATE triage_items SET created_at=?, payload_json=json_remove(payload_json,'$.date','$.timezone') "
                     "WHERE id=?", (created, item))
    view = card(owner, item)
    assert view["stale"] and view["reschedulable"] and view["slot_reason"] == "past"
    assert approve(owner, item).status_code == 409
    preview = slots(owner, item).json()
    assert preview["original"] == {"date": "2034-12-31", "start": "11:00", "end": "11:45"}
    assert preview["timezone"] == ZONE and preview["duration_min"] == 45 and preview["title"] == TITLE
    assert {s["date"] for s in preview["slots"]} == {DAY, "2035-01-02", "2035-01-03"}
    assert len(preview["slots"]) <= 9
    assert slots(owner, item, "2034-12-31").json()["reason"] == "past"
    slot = preview["slots"][0]
    result = approve(owner, item, timezone=ZONE, **slot).json()
    assert result == {"status": "approved", "block_id": result["block_id"], **slot}
    blocks = owner.get(f"/api/state?schedule_date={DAY}").json()["schedule"]
    block, = [b for b in blocks if b["id"] == result["block_id"]]
    assert block["title"] == TITLE and block["kind"] == "focus" and block["source"] == "tempo"
    assert (block["start"], block["end"]) == (slot["start"], slot["end"])


def test_ordinary_approval_and_query_dates(owner, uid):
    item = proposal(uid, date="2035-01-08", start="09:00", end="09:45")
    view = card(owner, item)
    assert view["reschedulable"] and not view["stale"] and "slot_reason" not in view
    preview = slots(owner, item).json()
    assert {s["date"] for s in preview["slots"]} == {"2035-01-08", "2035-01-09", "2035-01-10"}
    assert preview["original"] not in preview["slots"]
    assert {s["date"] for s in slots(owner, item, DAY).json()["slots"]} == {DAY}
    for invalid in ("", "2035-02-29", "20350101", "9999-12-31"):
        assert slots(owner, item, invalid).status_code == 422
    receipt = approve(owner, item).json()
    assert receipt == {"status": "approved", "block_id": receipt["block_id"], **preview["original"]}
    assert approve(owner, item).status_code == slots(owner, item).status_code == 409


def test_slot_rechecks_rules_capacity_and_races(owner, uid, monkeypatch):
    item = proposal(uid)
    assert owner.post("/api/memories", {"content": "每天 12:00-13:00 午休", "agent_key": "tempo"}).status_code == 201
    monkeypatch.setattr(google_link, "private_minutes", lambda *args: ([(540, 600)], []))
    with db.get_db() as conn:
        seed.add_block(conn, uid, DAY, "10:45", "11:45", "开会", "Meeting", "human", "meeting")
    assert card(owner, item)["slot_reason"] == "occupied"
    preview = slots(owner, item, DAY).json()
    assert preview["slots"][0] == {"date": DAY, "start": "10:00", "end": "10:45"}
    for start, end in (("09:00", "09:45"), ("11:00", "11:45"), ("12:15", "13:00")):
        assert approve(owner, item, date=DAY, start=start, end=end, timezone=ZONE).status_code == 409
    choice = {**preview["slots"][0], "timezone": ZONE}
    for invalid in ({"end": "10:46"}, {"date": "2035-13-01"}, {"task_id": 1}, {"timezone": ""}):
        assert approve(owner, item, **{**choice, **invalid}).status_code == 422
    with db.get_db() as conn:
        conn.execute("UPDATE users SET daily_capacity_hours=1 WHERE id=?", (uid,))
        seed.add_block(conn, uid, DAY, "14:00", "14:30", "准备", "Prep", "human", "focus")
    result = slots(owner, item, DAY).json()
    assert result["slots"] == [] and result["reason"] == "capacity"
    assert approve(owner, item, **choice).json()["detail"] == "capacity"
    assert card(owner, item)["reschedulable"]
    with db.get_db() as conn:
        conn.execute("UPDATE users SET daily_capacity_hours=5 WHERE id=?", (uid,))
        seed.add_block(conn, uid, DAY, "10:30", "10:35", "插入", "New", "human", "meeting")
    assert approve(owner, item, **choice).json()["detail"] == "occupied"
    choices = slots(owner, item, DAY).json()["slots"]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda s: approve(owner, item, timezone=ZONE, **s), choices[:2]))
    assert sorted(r.status_code for r in results) == [200, 409]
    with db.get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM schedule_blocks WHERE user_id=? AND title_en=?", (uid, TITLE["en"])).fetchone()[0] == 1


def test_no_editing_other_accounts_special_proposals_or_snoozes(app, owner, uid):
    slot = {"date": DAY, "start": "10:00", "end": "10:45", "timezone": ZONE}
    item = proposal(uid)
    other = register(app, "slotspeer")
    try:
        assert slots(other, item).status_code == approve(other, item, **slot).status_code == 404
    finally:
        other.close()
    for special in (proposal(uid, "meeting_proposal"), proposal(uid, "delegated_schedule"),
                    proposal(uid, block_kind="meeting"), proposal(uid, duty_key="task:1:" + DAY),
                    proposal(uid, "milestone_approval")):
        assert not card(owner, special).get("reschedulable")
        assert slots(owner, special).status_code == approve(owner, special, **slot).status_code == 422
    url = f"/api/triage/{item}/decide"
    assert owner.post(url, {"action": "dismiss", "slot": slot}).status_code == 422
    assert owner.post(url, {"action": "snooze"}).status_code == 200
    assert slots(owner, item).status_code == approve(owner, item, **slot).status_code == 409


def test_task_scope_completion_and_already_scheduled(owner, uid):
    with db.get_db() as conn:
        pid = seed.add_project(conn, uid, "slot-test", "会议", "Demo", "", "", "")
        tid = seed.add_task(conn, pid, "准备", "Prep", who="avery")
        seed.add_block(conn, uid, "2034-12-31", "10:00", "11:00", "准备", "Prep", "human", "focus", task_id=tid)
    item = proposal(uid, pid=pid, task_id=tid)
    slot = {**slots(owner, item).json()["slots"][0], "timezone": ZONE}

    def blocked(reason):
        view = card(owner, item)
        assert view["stale"] and view["slot_reason"] == reason and not view.get("reschedulable")
        if reason != "scheduled":
            assert "scheduled_block" not in view
        assert slots(owner, item).status_code == approve(owner, item).status_code == approve(owner, item, **slot).status_code == 409

    with db.get_db() as conn:
        bid = seed.add_block(conn, uid, "2035-02-02", "10:00", "11:00", "准备", "Prep", "human", "focus", task_id=tid)
    blocked("scheduled")
    with db.get_db() as conn:
        conn.execute("DELETE FROM schedule_blocks WHERE id=?", (bid,))
        conn.execute("UPDATE tasks SET status='done' WHERE id=?", (tid,))
    blocked("unavailable")
    with db.get_db() as conn:
        conn.execute("UPDATE tasks SET status='backlog', assignee='alex' WHERE id=?", (tid,))
    blocked("unavailable")
    with db.get_db() as conn:
        conn.execute("UPDATE tasks SET assignee='avery' WHERE id=?", (tid,))
        conn.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?", (pid, uid))
    blocked("unavailable")
    with db.get_db() as conn:
        conn.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (pid, uid))
    assert slots(owner, item).status_code == approve(owner, item, **slot).status_code == 404


def test_concurrent_proposals_for_one_task_create_only_one_linked_block(owner, uid):
    with db.get_db() as conn:
        pid = seed.add_project(conn, uid, "handoff", "交付", "Handoff", "", "", "")
        tid = seed.add_task(conn, pid, TITLE["zh"], TITLE["en"], who="avery")
    first = proposal(uid, pid=pid, task_id=tid)
    second = proposal(uid, pid=pid, task_id=tid, date="2035-01-04")
    picked = {**slots(owner, first, "2035-01-02").json()["slots"][0], "timezone": ZONE}
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.submit(approve, owner, first, **picked), pool.submit(approve, owner, second)
    results = [a.result(), b.result()]
    assert sorted(r.status_code for r in results) == [200, 409]
    receipt, = [r.json() for r in results if r.status_code == 200]
    other = card(owner, second if receipt["date"] == picked["date"] else first)
    assert other["slot_reason"] == "scheduled"
    assert other["scheduled_block"] == {"id": receipt["block_id"], "date": receipt["date"]}
    with db.get_db() as conn:
        block, = conn.execute("SELECT * FROM schedule_blocks WHERE user_id=? AND task_id=?", (uid, tid))
        assert block["id"] == receipt["block_id"] and block["date"] == receipt["date"]


def test_scheduled_link_is_earliest_visible_own_block_and_preserves_duty_day(owner, uid):
    with db.get_db() as conn:
        pid = seed.add_project(conn, uid, "matching", "交付", "Handoff", "", "", "")
        tid = seed.add_task(conn, pid, TITLE["zh"], TITLE["en"], who="avery")
        peer = conn.execute("SELECT id FROM users WHERE username='alex'").fetchone()[0]
        seed.add_block(conn, peer, DAY, "08:10", "08:30", "私人", "Private", "human", "focus", task_id=tid)
        seed.add_block(conn, uid, DAY, "08:05", "08:30", "巡检", "Duty", "agent", "agent_duty", task_id=tid)
        elapsed = seed.add_block(conn, uid, DAY, "06:30", "07:00", "已过", "Earlier", "human", "focus", task_id=tid)
        seed.add_block(conn, uid, "2035-01-02", "09:00", "09:30", "明天", "Tomorrow", "human", "focus", task_id=tid)
        seed.add_block(conn, uid, DAY, "14:05", "14:30", "第二", "Later", "human", "focus", task_id=tid)
        earliest = seed.add_block(conn, uid, DAY, "10:05", "10:30", "第一", "First", "human", "focus", task_id=tid)
    item = proposal(uid, pid=pid, task_id=tid)
    duty = proposal(uid, pid=pid, task_id=tid, duty_key=f"task:{tid}:{DAY}")
    assert card(owner, item)["scheduled_block"] == {"id": earliest, "date": DAY}
    assert card(owner, duty)["scheduled_block"] == {"id": elapsed, "date": DAY}
    with db.get_db() as conn:
        conn.execute("UPDATE tasks SET status='done' WHERE id=?", (tid,))
    assert "scheduled_block" not in card(owner, item)


def test_old_zone_does_not_silently_reinterpret_slot_or_accept_dst_gap(owner, uid):
    item = proposal(uid)
    old = slots(owner, item).json()
    with db.get_db() as conn:
        conn.execute("UPDATE users SET home_timezone='America/New_York' WHERE id=?", (uid,))
    assert approve(owner, item).status_code == approve(owner, item, timezone=old["timezone"], **old["slots"][0]).status_code == 409
    preview = slots(owner, item, "2035-03-11").json()
    assert preview["timezone"] == "America/New_York" and preview["original_timezone"] == ZONE
    assert approve(owner, item, timezone=preview["timezone"], date="2035-03-11", start="02:10", end="02:55").status_code == 409
    assert approve(owner, item, timezone=preview["timezone"], **preview["slots"][0]).status_code == 200

"""Automatic placement needs a continuous, recent check in the current user's calendar."""

import pytest

from server import db, seed
from test_orbit_api import Session, app, owner  # noqa: F401
from test_ritual_review import CLOSE, START, TOMORROW, TODAY, block, desk, review  # noqa: F401
from test_schedule_receipt import act, read, scope, send  # noqa: F401
from test_task_chain import WINDOW, blocks, tasks
from test_triage_slots import approve, card, proposal, slots
from test_wave2_work_schedule import _task


YESTERDAY = "2035-01-08"
HOME = "Asia/Shanghai"


def connect(owner, lifetime="session"):
    owner.post("/api/google/begin", {"kind": "busy", "demo": True, "lifetime": lifetime}).raise_for_status()


def check(owner, day=TODAY, zone=HOME):
    owner.post("/api/google/day", {"day": day, "zone": zone}).raise_for_status()


def expire_cache():
    with db.get_db() as conn:
        conn.execute("UPDATE google_cache SET expires=1 WHERE name='window'")


def timebox(owner, tid, duration=30):
    return owner.post("/api/schedule/timebox", {"date": TODAY, "task_id": tid, "duration_min": duration})


def unchecked(response):
    assert response.status_code == 409, response.text
    assert "unchecked" in response.json()["detail"]


@pytest.mark.parametrize("state", ["never_checked", "other_day", "expired", "resumed"])
def test_unchecked_automatic_placement_keeps_task_unscheduled(owner, state):
    url, tid = _task(owner)
    connect(owner)
    if state == "other_day":
        check(owner, TOMORROW)
    elif state == "expired":
        # The demo event at 19:00 in Chicago is at 09:00 the next day in Shanghai.
        check(owner, YESTERDAY, "America/Chicago")
        expire_cache()
        view = owner.get(f"/api/state?schedule_date={TODAY}").json()
        assert view["free_slots_unchecked"] and view["free_slots"][0]["start"] == "09:00"
    elif state == "resumed":
        check(owner)
        for action in ("pause", "resume"):
            owner.post("/api/google/manage", {"kind": "busy", "action": action}).raise_for_status()
    unchecked(timebox(owner, tid))
    assert not blocks(tid) and owner.get(url + "/details").json()["task"]["status"] == "backlog"


def test_manual_calendar_still_works_and_a_later_checked_booking_is_idempotent(owner):
    _, tid = _task(owner)
    connect(owner)
    manual = owner.post("/api/schedule/blocks", {"date": TODAY, "title": "Local", "start": "09:00", "end": "09:30"})
    assert manual.status_code == 201
    check(owner)
    first = timebox(owner, tid).raise_for_status().json()
    assert first["reused"] is False
    expire_cache()  # Recovering a successful booking does not create a new placement.
    assert timebox(owner, tid).json() == {**first, "reused": True}
    assert blocks(tid) == [("09:30", "10:00")]


@pytest.mark.parametrize("change", ["pause", "remove", "expired_grant"])
def test_inactive_grant_preserves_local_placement(owner, change):
    _, tid = _task(owner)
    connect(owner)
    check(owner, YESTERDAY, "America/Chicago")
    if change == "expired_grant":
        with db.get_db() as conn:
            conn.execute("UPDATE google_grants SET until=1 WHERE kind='busy'")
    else:
        owner.post("/api/google/manage", {"kind": "busy", "action": change}).raise_for_status()
    assert timebox(owner, tid).raise_for_status().json()["start"] == "09:00"


@pytest.mark.parametrize("lifetime,expected", [("session", "09:00"), ("ongoing", "09:30")])
def test_private_placement_does_not_change_public_availability_or_cross_session_scope(owner, app, lifetime, expected):
    _, tid = _task(owner)
    token = owner.post("/api/schedule/booking-links", {"target_date": TODAY, "duration_min": 30}).json()["token"]
    public = f"/api/public/meet/{token}"
    before = owner.get(public).raise_for_status().json()["slots"]
    assert any(s["host_start"] == "09:00" for s in before)
    connect(owner, lifetime)
    check(owner, YESTERDAY, "America/Chicago")
    assert owner.get(public).json()["slots"] == before
    other = Session(app)
    try:
        other.start(other.c.post("/api/auth/demo"))
        assert other.get("/api/me").json()["user"]["id"] == owner.get("/api/me").json()["user"]["id"]
        assert timebox(other, tid).raise_for_status().json()["start"] == expected
    finally:
        other.close()


def test_partial_day_offers_only_checked_times_and_keeps_known_busy_distinct(owner):
    uid = owner.get("/api/me").json()["user"]["id"]
    connect(owner)
    check(owner, TODAY, "America/New_York")  # This check begins at 13:00 Shanghai time.
    item = proposal(uid, date=TODAY, start="12:45", end="13:15")
    assert card(owner, item)["slot_reason"] == "unchecked"
    unchecked(approve(owner, item))
    choices = slots(owner, item, TODAY).json()["slots"]
    assert choices[0]["start"] == "13:00" and all(s["start"] >= "13:00" for s in choices)
    _, tid = _task(owner)
    assert timebox(owner, tid).raise_for_status().json()["start"] == "13:00"
    check(owner)
    busy = proposal(uid, date=TODAY, start="19:00", end="19:30")
    assert card(owner, busy)["slot_reason"] == "occupied"
    assert approve(owner, busy).json()["detail"] == "occupied"
    assert approve(owner, item).json()["detail"] == "occupied"  # A local block now overlaps the proposal.


@pytest.mark.parametrize("zone,expected", [("America/St_Johns", "09:00"), ("America/Halifax", "12:00")])
def test_foreign_midnight_checks_compose_only_when_contiguous(owner, zone, expected):
    _, tid = _task(owner)
    connect(owner)
    # In Shanghai, the first check ends at 11:30. The next starts at 11:30 or 12:00.
    check(owner, YESTERDAY, "America/St_Johns")
    check(owner, TODAY, zone)
    assert timebox(owner, tid, 180).raise_for_status().json()["start"] == expected


def test_home_zone_change_cannot_extend_checked_utc_range(owner):
    _, tid = _task(owner)
    connect(owner)
    check(owner)
    owner.patch("/api/me/preferences", {"home_timezone": "Europe/London"}).raise_for_status()
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        seed.add_block(conn, uid, TODAY, "09:00", "17:00", "例会", "Meeting", "human", "meeting")
    unchecked(timebox(owner, tid))  # The Shanghai check ended at 16:00 London time.
    check(owner, TODAY, "Europe/London")
    assert timebox(owner, tid).raise_for_status().json()["start"] == "17:00"


@pytest.mark.parametrize("day", ["2035-03-11", "2035-11-04"])
def test_unchecked_clock_change_at_dawn_does_not_hide_a_checked_morning(owner, day):
    _, tid = _task(owner)
    owner.patch("/api/me/preferences", {"home_timezone": "America/New_York"}).raise_for_status()
    connect(owner)
    # Pacific midnight follows the clock change in New York and still covers 09:00.
    check(owner, day, "America/Los_Angeles")
    response = owner.post("/api/schedule/timebox", {"date": day, "task_id": tid, "duration_min": 30})
    assert response.status_code == 201, response.text
    assert blocks(tid) == [("09:00", "09:30")]


def test_kickoff_skips_unchecked_targets_and_alternatives(owner, desk):
    _, tid = desk
    connect(owner)
    items, commit = review(owner, START, {"task_ids": [tid], "capacity_hours": 2})
    assert items[tid]["reason"] == "unchecked" and not items[tid].get("alternatives")
    receipt = owner.post(START, commit).raise_for_status().json()
    assert receipt["slotted"] == 0 and receipt["skipped"][0]["reason"] == "unchecked"
    assert not blocks(tid)


def test_kickoff_rejects_an_earlier_review_when_coverage_expires(owner, desk):
    _, tid = desk
    connect(owner)
    check(owner)
    items, commit = review(owner, START, {"task_ids": [tid], "capacity_hours": 2})
    assert items[tid]["reason"] == "scheduled"
    expire_cache()
    assert owner.post(START, commit).status_code == 412
    assert not blocks(tid)


def test_shutdown_cannot_move_a_known_conflict_to_unchecked_tomorrow(owner, desk):
    uid, tid = desk
    connect(owner)
    check(owner)
    with db.get_db() as conn:
        bid = block(conn, uid, tid, "19:00", "19:30")
    items, commit = review(owner, CLOSE)
    assert items[bid]["reason"] == "unchecked"
    assert owner.post(CLOSE, commit).raise_for_status().json()["rolled"] == 0
    assert blocks(tid) == [("19:00", "19:30")]


def test_reflow_does_not_create_conflicts_from_unknown_time_or_move_into_it(owner, desk):
    uid, tid = desk
    connect(owner)
    check(owner, TOMORROW)
    with db.get_db() as conn:
        bid = block(conn, uid, tid)
        block(conn, uid, kind="meeting")
        untouched = block(conn, uid, start="14:00", end="14:30")
    state = owner.get(f"/api/state?schedule_date={TODAY}").json()
    assert not next(b for b in state["schedule"] if b["id"] == untouched)["conflict"]
    url = f"/api/schedule/reflow?date={TODAY}"
    for response in (owner.post(url + "&dry_run=true"), owner.post(url)):
        plan = response.raise_for_status().json()
        assert not plan["changes"] and plan["unresolved"] == [bid]
        assert plan["remaining"][0]["reason"] == "unchecked"
    assert blocks(tid) == [("10:00", "10:30")]


def test_navi_does_not_report_a_scheduled_block_when_the_check_expires_before_approval(owner, scope):
    args, day = scope
    connect(owner)
    check(owner, day)
    pending = send(owner, WINDOW, **args)
    assert pending["action"]["steps"][-1]["start"] == "09:00"
    expire_cache()
    assert act(owner, pending).status_code == 200
    created, = tasks(owner, "复核合同")
    receipt = read(owner, pending)
    assert not blocks(created)
    assert "未排入日程" in receipt["content"]["zh"]
    assert [s["kind"] for s in receipt["action"]["steps"]] == ["create_task"]

"""Regression checks for calendar review and stale edits across two device snapshots."""

from server import agent_brain, db, schedule, seed
from test_orbit_api import app, owner  # noqa: F401


DAY = "2035-01-09"
REFLOW = f"/api/schedule/reflow?date={DAY}"


def calendar(owner, day=DAY):
    return owner.get(f"/api/state?schedule_date={day}").json()["schedule"]


def preview(owner):
    return owner.post(REFLOW + "&dry_run=true").json()


def reserve(owner, title, start="09:00", end="10:00"):
    return owner.post("/api/schedule/blocks", dict(title=title, date=DAY, start=start, end=end)).json()["id"]


def test_navi_and_confirmation_follow_current_plan_and_reject_replay(owner):
    user = owner.get("/api/me").json()["user"]
    reserve(owner, "Work")
    uid = user["id"]
    with db.get_db() as conn:
        seed.add_block(conn, uid, DAY, "09:00", "10:00", "项目例会", "Meeting", "human", "meeting")
    original = preview(owner)
    assert original["changes"][0]["new_start"] == "10:00"
    reserve(owner, "Family", "10:00", "11:00")
    before = calendar(owner)
    assert owner.post(REFLOW + "&expected_version=" + original["version"]).status_code == 409
    with db.get_db() as conn:
        conn.execute("PRAGMA query_only=ON")
        summary = agent_brain.build_grounded_briefing(conn, dict(conn.execute(
            "SELECT * FROM users WHERE id=?", (uid,)).fetchone()), DAY, "schedule", "navi", scope="schedule")
        assert "09:00–10:00 → 11:00–12:00" in summary["zh"] and "11:00–12:00" in summary["en"]
    assert before == calendar(owner)
    current = preview(owner)
    assert current["changes"][0]["new_start"] == "11:00"
    confirm = REFLOW + "&expected_version=" + current["version"]
    assert owner.post(confirm).json()["changes"] == current["changes"]
    assert owner.post(confirm).status_code == 409
    assert [(b["title"]["en"], b["start"]) for b in calendar(owner)] == [
        ("Meeting", "09:00"), ("Family", "10:00"), ("Work", "11:00")]


def test_manual_conflicts_across_views_never_choose_a_winner(owner):
    first = reserve(owner, "Pick up")
    second = reserve(owner, "Discuss", "09:45", "10:30")
    reserve(owner, "Lunch", "10:30", "11:30")
    week = owner.get(f"/api/schedule/week?start_date={DAY}").json()["days"][0]
    month = next(d for d in owner.get("/api/schedule/month?month=2035-01").json()["days"] if d["date"] == DAY)
    assert month["conflict_count"] == 2
    for snapshot in [calendar(owner), week["blocks"], month["blocks"]]:
        assert [b["id"] for b in snapshot if b["conflict"]] == [first, second]
        assert all("_project_id" not in b for b in snapshot)
    review = preview(owner)
    assert review["unresolved"] == [first, second] and not review["changes"]
    assert {r["reason"] for r in review["remaining"]} == {"choose"}
    before = calendar(owner)
    assert not owner.post(REFLOW + "&expected_version=" + review["version"]).json()["moved"]
    assert calendar(owner) == before


def test_edit_snapshot_guards_drag_resize_delete_and_keeps_manual_history(owner):
    bid = reserve(owner, "Call")
    url = f"/api/schedule/blocks/{bid}"
    old = url + "?expected_version=" + calendar(owner)[0]["edit_version"]
    assert owner.patch(url, {"date": "2035-01-10", "start": "15:00", "end": "16:00"}).is_success
    assert owner.patch(old, {"start": "12:00", "end": "13:00"}).status_code == 409
    assert owner.patch(old, {"end": "16:30"}).status_code == 409
    assert owner.delete(old).status_code == 409
    block, = calendar(owner, "2035-01-10")
    assert (block["start"], block["end"]) == ("15:00", "16:00")
    assert owner.patch(url + "?expected_version=" + block["edit_version"], {"date": "2020-01-10"}).is_success
    past, = calendar(owner, "2020-01-10")
    assert owner.delete(url + "?expected_version=" + past["edit_version"]).is_success


def test_no_phantom_move_and_timezone_change_invalidates_both_reviews(owner):
    uid = owner.get("/api/me").json()["user"]["id"]
    bid = reserve(owner, "Pick up")
    with db.get_db() as conn:
        conn.execute("UPDATE schedule_blocks SET conflict=1 WHERE id=?", (bid,))
    assert not preview(owner)["changes"] and not calendar(owner)[0]["conflict"]
    with db.get_db() as conn:
        seed.add_block(conn, uid, DAY, "09:00", "10:00", "例会", "Team", "human", "meeting")
    block = calendar(owner)[0]
    version = preview(owner)["version"]
    with db.get_db() as conn:
        conn.execute("UPDATE users SET home_timezone='America/Toronto' WHERE id=?", (uid,))
    assert owner.post(REFLOW + "&expected_version=" + version).status_code == 409
    assert owner.delete(f"/api/schedule/blocks/{bid}?expected_version={block['edit_version']}").status_code == 409


def test_schedule_review_question_in_middle_is_not_a_task(owner):
    reserve(owner, "Family")
    reserve(owner, "Review", "09:30", "10:30")
    before = calendar(owner)
    for message in [
        f"Review my calendar for {DAY}. Which plans overlap? Leave the times alone.",
        f"Please review {DAY}. What can move later? Suggestions only.",
        f"帮我看看 {DAY} 日程，哪些时间挤在一起了？先给我建议。",
    ]:
        response = owner.post("/api/chat/send", {"message": message, "cabin": "schedule"})
        assert response.is_success
        reply = response.json()["messages"][-1]
        assert not reply.get("action") and "09:30" in str(reply) and "Family" in str(reply), reply
    assert before == calendar(owner)


def test_active_focus_intersections_exclude_already_finished_half(owner):
    uid = owner.get("/api/me").json()["user"]["id"]
    reserve(owner, "Review")
    reserve(owner, "School", "09:30", "09:40")
    with db.get_db() as conn:
        for minute, count in ((579, 2), (580, 0)):
            events = schedule.blocks_for_day(conn, uid, DAY, "Asia/Shanghai", conflict_after=minute)
            assert sum(b["conflict"] for b in events) == count


def test_choose_only_one_preserves_duration_and_rejects_changed_targets(owner):
    work = reserve(owner, "Review", "16:00", "17:00")
    pickup = reserve(owner, "Pickup", "16:30", "17:30")
    review = preview(owner)
    choices = {row["id"]: row["suggestion"] for row in review["remaining"]}
    assert choices == {work: {"start": "17:30", "end": "18:30"}, pickup: {"start": "17:00", "end": "18:00"}}
    url = f"/api/schedule/blocks/{work}"
    payload = {**choices[work], "reflow_version": review["version"]}
    assert owner.patch(url, {**payload, "start": "18:00"}).status_code == 409
    assert owner.patch(url, {**payload, "date": "2035-01-10"}).status_code == 409
    reserve(owner, "New booking", "18:00", "19:00")
    assert owner.patch(url, payload).status_code == 409
    assert calendar(owner)[0]["start"] == "16:00"
    updated = preview(owner)
    exact = {**updated["remaining"][0]["suggestion"], "reflow_version": updated["version"]}
    assert exact["start"] == "19:00" and exact["end"] == "20:00"
    assert owner.patch(url, exact).is_success
    assert owner.patch(url, exact).status_code == 409
    assert {r["id"]: r["start"] for r in calendar(owner) if r["id"] in choices} == {
        work: "19:00", pickup: "16:30"}
    assert not preview(owner)["remaining"]


def test_manual_choice_expires_on_calendar_access_activity_and_conflict_resolution(owner, monkeypatch):
    work = reserve(owner, "Review")
    pickup = reserve(owner, "Pickup", "09:30", "10:30")
    revision = ["first"]
    monkeypatch.setattr(schedule.google_link, "busy_revision", lambda *_: revision[0])
    review = preview(owner)
    url = f"/api/schedule/blocks/{work}"
    payload = {**review["remaining"][0]["suggestion"], "reflow_version": review["version"]}
    revision[0] = None
    assert owner.patch(url, payload).status_code == 409
    revision[0] = "first"
    with monkeypatch.context() as scoped:
        scoped.setattr(schedule, "protected_focus", lambda *_: {work: "worked"})
        assert owner.patch(url, payload).status_code == 409
        assert "suggestion" not in preview(owner)["remaining"][0]
    assert owner.delete(f"/api/schedule/blocks/{pickup}").is_success
    assert owner.patch(url, payload).status_code == 409
    assert calendar(owner)[0]["start"] == "09:00"


def test_manual_choices_skip_unknown_windows_and_never_overrun_the_day(owner, monkeypatch):
    work = reserve(owner, "Review", "18:00", "19:00")
    reserve(owner, "Pickup", "18:30", "19:30")
    gaps = [(19 * 60 + 30, 20 * 60)]
    monkeypatch.setattr(schedule.google_link, "private_minutes", lambda *_: ([], gaps))
    review = preview(owner)
    assert review["remaining"][0]["suggestion"] == {"start": "20:00", "end": "21:00"}
    gaps.append((20 * 60, 21 * 60))
    unavailable = preview(owner)
    assert all(r["reason"] == "unchecked" and "suggestion" not in r for r in unavailable["remaining"])
    assert owner.patch(f"/api/schedule/blocks/{work}", {
        "reflow_version": review["version"], "start": "20:00", "end": "21:00"}).status_code == 409
    gaps.clear()
    reserve(owner, "Dinner", "19:30", "21:00")
    assert all(r["reason"] == "no_slot" and "suggestion" not in r for r in preview(owner)["remaining"])

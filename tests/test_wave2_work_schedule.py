import json
import sqlite3
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from server import db, ops
from test_orbit_api import Session, app, owner, register
from test_wave1_brain import _mock_live_gateway


@pytest.fixture()
def member(app):
    session = register(app, "wave2-member")
    try:
        yield session
    finally:
        session.close()


def _created(response):
    assert response.status_code == 201, response.text
    return response.json()


def _ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def _task(session, title="Review the release checklist", project_id=None):
    if project_id is None:
        state = _ok(session.get("/api/state"))
        project_id = next(project["id"] for project in state["projects"] if project["domain"] == "work")
    task_id = _created(session.post("/api/tasks", {"title": title, "project_id": project_id}))["id"]
    return f"/api/tasks/{task_id}", task_id


def test_task_inspector_patch_and_delete_cascade(owner, member):
    url, task_id = _task(owner)
    subtask = _created(owner.post(f"{url}/subtasks", {"title": "Check existing rollout notes"}))
    comment = _created(owner.post(f"{url}/comments", {"body": "Ask QA to verify the checklist."}))

    changes = {"title": "Release readiness", "priority": "P0", "status": "review", "due_date": "2026-12-10",
               "notes_md": "# Outcome\n- **Verify** the `release` tag", "estimate_min": 75}
    task = _ok(owner.patch(url, changes))
    assert task["title"] == {"en": changes["title"], "zh": changes["title"]}
    for key in ("priority", "status", "due_date", "notes_md", "estimate_min"):
        assert task[key] == changes[key]
    assert (task["subtasks_total"], task["subtasks_done"], task["comments_count"]) == (1, 0, 1)
    assert owner.patch(url, {"estimate_min": 0}).status_code == 422
    assert owner.patch(url, {"status": "finished"}).status_code == 422

    assert member.patch(url, {"priority": "P1"}).status_code == 404
    assert member.delete(url).status_code == 404
    assert member.get(f"{url}/details").status_code == 404
    assert member.post(f"{url}/subtasks", {"title": "Outside scope"}).status_code == 404
    assert member.patch(f"{url}/subtasks/{subtask['id']}", {"done": True}).status_code == 404
    assert member.post(f"{url}/ai-subtasks").status_code == 404
    assert member.post(f"{url}/comments", {"body": "Outside scope"}).status_code == 404
    assert member.delete(f"{url}/comments/{comment['id']}").status_code == 404
    stranger_project = next(project["id"] for project in _ok(member.get("/api/state"))["projects"])
    assert owner.patch(url, {"project_id": stranger_project}).status_code == 404

    assert _ok(owner.delete(url))["ok"]
    assert owner.get(f"{url}/details").status_code == 404
    assert all(task["id"] != task_id for task in _ok(owner.get("/api/state"))["tasks"])
    with db.get_db() as conn:
        assert conn.execute("SELECT 1 FROM task_subtasks WHERE id=?", (subtask["id"],)).fetchone() is None
        assert conn.execute("SELECT 1 FROM task_comments WHERE id=?", (comment["id"],)).fetchone() is None


def test_subtask_and_comment_crud_update_details_and_state(member):
    url, task_id = _task(member)
    other_url, _ = _task(member, title="Independent task")
    first = _created(member.post(f"{url}/subtasks", {"title": "Draft plan"}))
    second = _created(member.post(f"{url}/subtasks", {"title": "Review plan"}))
    assert first["sort_order"] < second["sort_order"] and first["done"] is False
    assert member.patch(f"{other_url}/subtasks/{first['id']}", {"done": True}).status_code == 404
    patched = _ok(member.patch(f"{url}/subtasks/{first['id']}", {
        "title": "Draft release plan", "done": True, "sort_order": second["sort_order"] + 1,
    }))
    assert patched["title"] == "Draft release plan" and patched["done"] is True

    human = _created(member.post(f"{url}/comments", {"body": "First draft ready."}))
    agent = _created(member.post(f"{url}/comments", {
        "body": "Check the rollback instructions.", "author_type": "agent", "author_name": "Forge",
    }))
    assert human["author_type"] == "user"
    assert (agent["author_type"], agent["author_name"]) == ("agent", "Forge")
    assert member.delete(f"{other_url}/comments/{human['id']}").status_code == 404

    details = _ok(member.get(f"{url}/details"))
    assert [row["id"] for row in details["subtasks"]] == [second["id"], first["id"]]
    assert [row["id"] for row in details["comments"]] == [human["id"], agent["id"]]
    assert details["task"]["id"] == task_id
    assert (details["task"]["subtasks_total"], details["task"]["subtasks_done"], details["task"]["comments_count"]) == (2, 1, 2)

    assert _ok(member.delete(f"{url}/subtasks/{first['id']}"))["ok"]
    assert _ok(member.delete(f"{url}/comments/{human['id']}"))["ok"]
    assert member.patch(f"{url}/subtasks/{first['id']}", {"done": False}).status_code == 404
    assert member.delete(f"{url}/comments/{human['id']}").status_code == 404
    details = _ok(member.get(f"{url}/details"))
    assert details["subtasks"] == [second] and details["comments"] == [agent]
    state_task = next(task for task in _ok(member.get("/api/state"))["tasks"] if task["id"] == task_id)
    assert (state_task["subtasks_total"], state_task["subtasks_done"], state_task["comments_count"]) == (1, 0, 1)


def test_shared_task_details_isolate_each_members_subtasks_and_comments(owner, member):
    project_id = next(project["id"] for project in _ok(owner.get("/api/state"))["projects"] if project["slug"] == "orbit-launch")
    url, task_id = _task(owner, project_id=project_id)
    _created(owner.post(f"/api/projects/{project_id}/members", {"username": "wave2-member", "role": "editor"}))
    owner_subtask = _created(owner.post(f"{url}/subtasks", {"title": "Review owner checklist"}))
    owner_comment = _created(owner.post(f"{url}/comments", {"body": "Owner activity"}))
    member_subtask = _created(member.post(f"{url}/subtasks", {"title": "Review member checklist"}))
    member_comment = _created(member.post(f"{url}/comments", {"body": "Member activity"}))

    for session, subtask, comment in ((owner, owner_subtask, owner_comment), (member, member_subtask, member_comment)):
        details = _ok(session.get(f"{url}/details"))
        assert details["subtasks"] == [subtask] and details["comments"] == [comment]
        task = next(task for task in _ok(session.get("/api/state"))["tasks"] if task["id"] == task_id)
        assert task["subtasks_total"] == task["comments_count"] == 1
    assert member.delete(f"{url}/subtasks/{owner_subtask['id']}").status_code == 404
    assert owner.delete(f"{url}/comments/{member_comment['id']}").status_code == 404


def test_project_portal_only_counts_owners_comments(owner, member):
    project = next(p for p in _ok(owner.get("/api/state"))["projects"] if p["slug"] == "orbit-launch")
    pid = project["id"]
    path = f"/api/projects/{pid}/share"
    _created(owner.post(f"/api/projects/{pid}/members", {"username": "wave2-member", "role": "editor"}))
    url, task_id = _task(owner, project_id=pid)
    _ok(owner.patch(url, {"status": "in_progress", "notes_md": "private-inspector-text"}))
    for user in (owner, member):
        _created(user.post(f"{url}/subtasks", {"title": "private-checklist"}))
        _created(user.post(f"{url}/comments", {"body": "private-comment-text"}))
    assert member.c.put(path, json={"enabled": True}, headers=member.h()).status_code == 403

    for enabled in (True, False):
        share = _ok(owner.c.put(path, json={"enabled": True, "show_metrics": False, "show_comments": enabled},
                                headers=owner.h()))
        public = _ok(owner.get(f"/api/public/project/{share['token']}"))
        task = next(t for t in public["tasks"] if t["id"] == task_id)
        assert "comments" not in task and "notes_md" not in task
        assert "private-" not in json.dumps(public)
        assert ("comments_count" in task) == enabled
        if enabled:
            assert task["comments_count"] == 1
        assert task["subtasks_total"] == 1
        assert public["metrics"] is None
        assert "actual_focus_min" not in task and "estimate_min" not in task
        shared = next(p for p in _ok(member.get("/api/state"))["projects"] if p["id"] == pid)
        assert "share" not in shared


def test_project_share_closure_retires_url_and_rejects_stale_settings(owner):
    p = next(p for p in _ok(owner.get("/api/state"))["projects"] if p["slug"] == "orbit-launch")

    def save(old, **settings):
        return owner.c.put(f"/api/projects/{p['id']}/share", headers=owner.h(),
                           json={"expected_version": old["version"], **settings})

    active = _ok(save(p["share"], enabled=True))
    path = f"/api/public/project/{active['token']}"
    assert not _ok(owner.get(path))["locked"]
    protected = _ok(save(active, passcode="only-for-test"))
    assert save(active, clear_passcode=True).status_code == 412
    assert _ok(owner.get(path))["locked"]
    closed = _ok(save(protected, enabled=False))
    assert save(protected, enabled=True).status_code == 412
    assert owner.get(path).status_code == 404
    reopened = _ok(save(closed, enabled=True))
    assert reopened["token"] != active["token"]
    assert owner.get(path).status_code == 404
    assert _ok(owner.get(f"/api/public/project/{reopened['token']}"))["locked"]


def test_viewer_can_timebox_privately_without_changing_shared_task(owner, member):
    project_id = next(project["id"] for project in _ok(owner.get("/api/state"))["projects"] if project["slug"] == "orbit-launch")
    url, task_id = _task(owner, project_id=project_id)
    _created(owner.post(f"/api/projects/{project_id}/members", {"username": "wave2-member", "role": "viewer"}))
    day = "2030-01-16"
    payload = {"task_id": task_id, "date": day, "duration_min": 15}

    block = _created(member.post("/api/schedule/timebox", payload))
    assert (block["start"], block["end"]) == ("09:00", "09:15")
    assert _ok(owner.get(f"{url}/details"))["task"]["status"] == "backlog"
    assert _ok(owner.get(f"/api/schedule/week?start_date={day}"))["days"][0]["blocks"] == []
    assert _ok(member.get(f"/api/schedule/week?start_date={day}"))["days"][0]["blocks"][0]["task_id"] == task_id

    _created(member.post("/api/memories", {"content": "No meetings 00:00-24:00"}))
    assert member.post("/api/schedule/timebox", payload).status_code == 409
    assert member.post("/api/schedule/timebox", {**payload, "start": "11:30"}).status_code == 422
    assert member.post("/api/schedule/timebox", {**payload, "date": "2030-02-30"}).status_code == 422


@pytest.mark.parametrize("locale,title,note", [
    ("en", "Review the release checklist", "Verify the rollback steps."),
    ("zh", "检查发布清单", "核对回滚步骤。"),
])
def test_forge_local_breakdown_uses_task_context_and_locale(member, locale, title, note):
    _ok(member.patch("/api/me/preferences", {"locale": locale}))
    url, _ = _task(member, title)
    _ok(member.patch(url, {"notes_md": note}))
    response = _ok(member.post(f"{url}/ai-subtasks"))
    assert response["source"] == "local"
    titles = [row["title"] for row in response["subtasks"]]
    assert 3 <= len(set(titles)) == len(titles) <= 5
    assert any(title in step for step in titles)
    assert any(note.rstrip("。.") in step for step in titles)
    assert all(row["done"] is False for row in response["subtasks"])
    assert _ok(member.get(f"{url}/details"))["subtasks"] == response["subtasks"]


@pytest.mark.parametrize("gateway_mode", ["live", "malformed", "companion_cap", "global_cap"])
def test_forge_live_gateway_respects_finops_and_falls_back(member, monkeypatch, gateway_mode):
    url, _ = _task(member, "Prepare a release")
    _ok(member.patch(url, {"notes_md": "Use the signed manifest."}))
    steps = ["Verify manifest signatures", "Run smoke checks", "Hand off the release"]
    wire = _mock_live_gateway(monkeypatch, json.dumps(steps) if gateway_mode != "malformed" else "invalid JSON")
    uid = _ok(member.get("/api/me"))["user"]["id"]
    if gateway_mode in {"global_cap", "companion_cap"}:
        with db.get_db() as conn:
            ops.set_setting(conn, "global_monthly_budget_cny", "1" if gateway_mode == "global_cap" else "0")
            if gateway_mode == "companion_cap":
                conn.execute("UPDATE personal_agents SET monthly_budget_cny=1 WHERE user_id=? AND slug='forge'", (uid,))
            conn.execute(
                "INSERT INTO llm_ledger(user_id,agent_slug,model,cost_cny,created_at) VALUES(?,?,?,?,?)",
                (uid, "forge", "fixture-model", 1, int(datetime.now(UTC).timestamp())),
            )
    result = _ok(member.post(f"{url}/ai-subtasks"))
    assert result["source"] == ("live" if gateway_mode == "live" else "local")
    assert 3 <= len(result["subtasks"]) <= 5
    assert _ok(member.get(f"{url}/details"))["subtasks"] == result["subtasks"]
    if gateway_mode.endswith("_cap"):
        assert wire.requests == []
    else:
        request, = wire.requests
        assert "Forge" in request["messages"][0]["content"]
        assert "Prepare a release" in request["messages"][-1]["content"]
        assert "Use the signed manifest." in request["messages"][-1]["content"]
        assert any(entry["agent_slug"] == "forge" for entry in _ok(member.get("/api/state"))["llm_ledger"])
    if gateway_mode == "live":
        assert [row["title"] for row in result["subtasks"]] == steps


def test_project_crud_and_task_detachment(owner, member):
    project_id = _created(owner.post("/api/projects", {
        "name": "Launch planning", "summary": "Plan the customer preview", "status": "active",
        "target_date": "2026-12-14", "color": "#2d6b58",
    }))["id"]
    project_url = f"/api/projects/{project_id}"
    url, task_id = _task(owner, project_id=project_id)
    _created(owner.post(f"{url}/subtasks", {"title": "Draft the preview agenda"}))

    state = _ok(owner.get(f"/api/state?project_id={project_id}"))
    project = next(project for project in state["projects"] if project["id"] == project_id)
    assert project["description"]["en"] == "Plan the customer preview"
    assert (project["status"], project["target_date"], project["color"]) == ("active", "2026-12-14", "#2d6b58")
    assert member.patch(project_url, {"name": "Outside scope"}).status_code == 404
    assert member.delete(project_url).status_code == 404

    _ok(owner.patch(project_url, {"name": "Preview planning", "description": "Updated brief", "target_date": ""}))
    project = next(project for project in _ok(owner.get("/api/state"))["projects"] if project["id"] == project_id)
    assert (project["name"]["en"], project["description"]["en"], project["target_date"]) == ("Preview planning", "Updated brief", "")
    assert _ok(owner.delete(project_url))["ok"]
    assert owner.get(f"/api/state?project_id={project_id}").status_code == 404
    details = _ok(owner.get(f"{url}/details"))
    assert details["task"]["project_id"] is None and len(details["subtasks"]) == 1
    assert any(task["id"] == task_id and task["project_id"] is None for task in _ok(owner.get("/api/state"))["tasks"])
    assert member.get(f"{url}/details").status_code == 404
    with db.get_db() as conn:
        assert conn.execute("SELECT project_id FROM tasks WHERE id=?", (task_id,)).fetchone()[0] is None
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()

    replacement_id = _created(owner.post("/api/projects", {"name": "Replacement project"}))["id"]
    assert _ok(owner.patch(url, {"project_id": replacement_id}))["project_id"] == replacement_id
    assert _ok(owner.patch(url, {"project_id": None}))["project_id"] is None


def test_week_is_sorted_counts_unique_human_busy_time_and_is_private(owner, member, app):
    start = date(2027, 1, 4)
    day = start.isoformat()
    _created(member.post("/api/schedule/blocks", {"title": "Review", "date": day, "start": "09:30", "end": "10:30"}))
    _created(member.post("/api/schedule/blocks", {"title": "Draft", "date": day, "start": "09:00", "end": "10:00"}))
    _created(owner.post("/api/schedule/blocks", {"title": "Private", "date": day, "start": "11:00", "end": "12:00"}))
    member_id = _ok(member.get("/api/me"))["user"]["id"]
    with db.get_db() as conn:
        from server.seed import add_block

        add_block(conn, member_id, day, "10:15", "11:00", "会议", "Meeting", "human", "meeting")
        add_block(conn, member_id, day, "12:00", "12:30", "巡检", "Duty", "agent", "agent_duty")
        add_block(conn, member_id, f"{day}0", "09:00", "10:00", "旧数据", "Legacy row", "human", "focus")

    url = "/api/schedule/week"
    week = _ok(member.get(f"{url}?start_date={day}"))
    assert week["start_date"] == day
    assert [row["date"] for row in week["days"]] == [(start + timedelta(days=offset)).isoformat() for offset in range(7)]
    assert [row["weekday"] for row in week["days"]] == list(range(7))
    first, *rest = week["days"]
    assert [block["title"]["en"] for block in first["blocks"]] == ["Draft", "Review", "Meeting", "Duty"]
    assert (first["total_busy_min"], first["focus_min"]) == (120, 90)
    assert all(row["blocks"] == [] and row["total_busy_min"] == row["focus_min"] == 0 for row in rest)
    today = date.fromisoformat(_ok(member.get("/api/state"))["today"])
    assert _ok(member.get(url))["start_date"] == (today - timedelta(days=today.weekday())).isoformat()
    assert member.get(f"{url}?start_date=2027-02-30").status_code == 422
    assert member.get(f"{url}?start_date=9999-12-31").status_code == 422

    anonymous = Session(app)
    try:
        assert anonymous.get(url).status_code == 401
        assert anonymous.get("/api/schedule/focus-sessions").status_code == 401
    finally:
        anonymous.close()


@pytest.mark.parametrize("day", ["2027-02-30", "20270104", "0001-01-01", "9999-12-31"])
def test_state_rejects_invalid_schedule_dates(member, day):
    response = member.get(f"/api/state?schedule_date={day}")
    assert response.status_code == 422


def test_focus_sessions_are_scoped_and_update_today_week_and_state(owner, member):
    _ok(member.patch("/api/me/preferences", {"home_timezone": "Pacific/Auckland"}))
    state = _ok(member.get("/api/state"))
    assert state["focus_summary"] == {"today_focus_min": 0, "week_focus_min": 0, "recent_sessions": []}
    today = date.fromisoformat(state["today"])
    zone = ZoneInfo("Pacific/Auckland")
    monday = today - timedelta(days=today.weekday())
    url = "/api/schedule/focus-sessions"
    task_url, task_id = _task(member)
    assert _ok(member.get(f"{task_url}/details"))["task"]["id"] == task_id
    block_id = _created(member.post("/api/schedule/blocks", {
        "title": "Draft proposal", "start": "10:00", "end": "10:45", "date": today.isoformat(), "task_id": task_id,
    }))["id"]

    def entry(day, status="completed", minutes=45):
        end = datetime.combine(day, time(0, minutes), tzinfo=zone)
        start = end - timedelta(minutes=minutes)
        return {"title": "Draft proposal", "planned_min": 45, "actual_min": minutes, "status": status,
                "started_at": start.astimezone(UTC).isoformat(), "ended_at": end.astimezone(UTC).isoformat()}

    old = _created(member.post(url, entry(monday - timedelta(days=1))))
    assert (old["today_focus_min"], old["week_focus_min"]) == (0, 0)
    result = _created(member.post(url, {**entry(today), "block_id": block_id, "task_id": task_id}))
    assert (result["today_focus_min"], result["week_focus_min"]) == (45, 45)
    assert (int(result["session"]["block_id"]), int(result["session"]["task_id"])) == (block_id, task_id)
    cancelled = _created(member.post(url, entry(today, "cancelled", 15)))
    assert (cancelled["today_focus_min"], cancelled["week_focus_min"]) == (45, 45)
    assert owner.post(url, {**entry(today), "block_id": block_id}).status_code == 404
    assert owner.post(url, {**entry(today), "task_id": task_id}).status_code == 404
    assert member.post(url, {**entry(today), "block_id": 2**63}).status_code == 422
    _, other_task_id = _task(member, title="Review different work")
    assert member.post(url, {**entry(today), "block_id": block_id, "task_id": other_task_id}).status_code == 422

    sessions = _ok(member.get(url))
    assert (sessions["today_focus_min"], sessions["week_focus_min"]) == (45, 45)
    session_ids = {row["id"] for row in sessions["recent_sessions"]}
    assert session_ids == {old["session"]["id"], result["session"]["id"], cancelled["session"]["id"]}
    summary = _ok(member.get("/api/state"))["focus_summary"]
    assert summary["today_focus_min"] == summary["week_focus_min"] == 45
    assert {row["id"] for row in summary["recent_sessions"]} == session_ids
    assert session_ids.isdisjoint(row["id"] for row in _ok(owner.get(url))["recent_sessions"])


def test_focus_session_history_is_limited_without_truncating_totals(member):
    url = "/api/schedule/focus-sessions"
    for index in range(21):
        _created(member.post(url, {"title": f"Focus session {index}", "planned_min": 15, "actual_min": 5}))

    summary = _ok(member.get(url))
    assert [row["title"] for row in summary["recent_sessions"]] == [f"Focus session {index}" for index in range(20, 0, -1)]
    assert summary["today_focus_min"] == summary["week_focus_min"] == 105
    assert member.post(url, {"title": "Reversed focus", "started_at": "2026-12-09T11:00:00Z",
                             "ended_at": "2026-12-09T10:00:00Z"}).status_code == 422


def test_demo_work_and_focus_backfill_is_idempotent(owner):
    before = _ok(owner.get("/api/state"))
    tasks = [task for task in before["tasks"] if task["notes_md"] and task["subtasks_total"]]
    assert len(tasks) >= 2 and all(2 <= task["subtasks_total"] <= 3 for task in tasks[:2])
    assert 1 <= len(before["focus_summary"]["recent_sessions"]) <= 2
    assert before["focus_summary"]["today_focus_min"] > 0
    owner.start(owner.c.post("/api/auth/demo"))
    after = _ok(owner.get("/api/state"))
    assert after["tasks"] == before["tasks"]
    assert after["focus_summary"] == before["focus_summary"]


def test_migrate_existing_task_table_without_rebuilding(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    legacy = """
    CREATE TABLE users (id INTEGER PRIMARY KEY);
    CREATE TABLE projects (id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL);
    CREATE TABLE tasks (
      id INTEGER PRIMARY KEY,
      project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
      title_en TEXT NOT NULL
    );
    CREATE TABLE system_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at INTEGER NOT NULL);
    INSERT INTO users (id) VALUES (9);
    INSERT INTO projects (id,owner_id) VALUES (4,9);
    INSERT INTO tasks (id,project_id,title_en) VALUES (6,4,'Keep my task');
    INSERT INTO system_settings VALUES ('llm_model', 'migration-fixture-model', 42);
    """
    with sqlite3.connect(tmp_path / "orbit.db") as conn:
        conn.executescript(legacy)
        rootpage = conn.execute("SELECT rootpage FROM sqlite_schema WHERE name='tasks'").fetchone()[0]

    db.init_db()
    db.init_db()
    with db.get_db() as conn:
        row = conn.execute("SELECT title_en,project_id,notes_md,estimate_min FROM tasks WHERE id=6").fetchone()
        assert tuple(row) == ("Keep my task", 4, "", 30)
        assert tuple(conn.execute("SELECT id,is_owner,is_active FROM users").fetchone()) == (9, 0, 1)
        llm_setting = conn.execute("SELECT value,updated_at FROM system_settings WHERE key='llm_model'").fetchone()
        assert tuple(llm_setting) == ("migration-fixture-model", 42)
        assert conn.execute("SELECT rootpage FROM sqlite_schema WHERE name='tasks'").fetchone()[0] == rootpage
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        conn.execute("DELETE FROM projects WHERE id=4")
        assert conn.execute("SELECT project_id FROM tasks WHERE id=6").fetchone()[0] is None
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


def test_trip_flights_project_into_week_day_schedule_and_flight_corridor_map(member):
    trip = _created(member.post("/api/projects", {
        "name": "札幌往返",
        "domain": "trip",
        "destination": "日本札幌",
        "timezone": "Asia/Tokyo",
        "start_date": "2026-12-11",
        "end_date": "2026-12-14",
    }))
    trip_id = trip["id"]
    with db.get_db() as conn:
        from server.seed import add_trip_item

        add_trip_item(conn, trip_id, "transit", "杭州萧山 → 大阪关西", "Hangzhou HGH → Osaka KIX", 1, "08:00", "11:15", "Asia/Shanghai", "Asia/Tokyo", 0, "CA725")
        add_trip_item(conn, trip_id, "transit", "大阪关西 → 札幌新千岁", "Osaka KIX → Sapporo CTS", 1, "13:55", "15:50", "Asia/Tokyo", "Asia/Tokyo", 0, "MM111")
        add_trip_item(conn, trip_id, "transit", "札幌新千岁 → 东京成田", "Sapporo CTS → Tokyo NRT", 4, "15:35", "17:25", "Asia/Tokyo", "Asia/Tokyo", 0, "MM578")
        add_trip_item(conn, trip_id, "transit", "东京成田 → 杭州萧山", "Tokyo NRT → Hangzhou HGH", 4, "20:10", "23:20", "Asia/Tokyo", "Asia/Shanghai", 0, "CA146")

    week = _ok(member.get("/api/schedule/week?start_date=2026-12-07"))
    by_date = {d["date"]: d for d in week["days"]}
    fri = by_date["2026-12-11"]
    assert fri["trip"]["trip_id"] == trip_id and fri["trip"]["day_index"] == 1
    assert [(b["badge"], b["start"], b["end"], b["kind"]) for b in fri["blocks"]] == [
        ("CA725", "08:00", "10:15", "trip"),
        ("MM111", "12:55", "14:50", "trip"),
    ]
    assert fri["total_busy_min"] == 250
    assert by_date["2026-12-12"]["trip"]["day_index"] == 2
    assert by_date["2026-12-13"]["trip"]["day_index"] == 3

    day_state = _ok(member.get("/api/state?schedule_date=2026-12-11"))
    assert [b["badge"] for b in day_state["schedule"] if b["kind"] == "trip"] == ["CA725", "MM111"]
    assert all(not (s["start"] < "10:15" and s["end"] > "08:00") for s in day_state["free_slots"])
    assert all(not (s["start"] < "14:50" and s["end"] > "12:55") for s in day_state["free_slots"])

    next_week = _ok(member.get("/api/schedule/week?start_date=2026-12-14"))
    mon = next_week["days"][0]
    assert mon["trip"]["day_index"] == 4
    assert [(b["badge"], b["start"], b["end"]) for b in mon["blocks"]] == [
        ("MM578", "14:35", "16:25"),
        ("CA146", "19:10", "23:20"),
    ]

    route_map = _ok(member.get(f"/api/trips/{trip_id}/route-map"))
    assert route_map["mode"] == "transit"
    assert len(route_map["stops"]) >= 4
    assert [lg["badge"] for lg in route_map["legs"]] == ["CA725", "MM111", "MM578", "CA146"]
    assert route_map["total_km"] > 4000
    assert all(s["local_address"] for s in route_map["stops"])


def test_trip_item_patch_edit_and_delete_syncs_schedule_and_route_map(owner, member):
    departure = "2026-12-11"
    trip = _created(owner.post("/api/projects", {
        "name": "札幌往返测试",
        "domain": "trip",
        "destination": "日本札幌",
        "timezone": "Asia/Tokyo",
        "start_date": departure,
        "end_date": "2026-12-14",
    }))
    trip_id = trip["id"]
    with db.get_db() as conn:
        from server.seed import add_trip_item

        ca_id = add_trip_item(conn, trip_id, "transit", "杭州萧山 → 大阪关西", "Hangzhou HGH → Osaka KIX", 1, "08:00", "11:15", "Asia/Shanghai", "Asia/Tokyo", 0, "CA725")
        wrong_id = add_trip_item(conn, trip_id, "transit", "大阪关西 → 札幌新千岁", "Osaka KIX → Sapporo CTS", 1, "13:55", "15:50", "Asia/Tokyo", "Asia/Tokyo", 0, "WRONG999")

    # Non-member cannot edit or delete
    assert member.patch(f"/api/trips/items/{ca_id}", {"badge": "HACK"}).status_code == 404
    assert member.delete(f"/api/trips/items/{wrong_id}").status_code == 404

    # Viewer member gets 403 on edit/delete
    _created(owner.post(f"/api/projects/{trip_id}/members", {"username": "wave2-member", "role": "viewer"}))
    assert member.patch(f"/api/trips/items/{ca_id}", {"badge": "HACK"}).status_code == 403
    assert member.delete(f"/api/trips/items/{wrong_id}").status_code == 403

    def trip_week_blocks():
        week = _ok(owner.get("/api/schedule/week?start_date=2026-12-07"))
        return [
            (day["date"], block["trip_item_id"], block["badge"], block["start"], block["end"])
            for day in week["days"] for block in day["blocks"]
            if block.get("trip_id") == trip_id
        ]

    route_map_url = f"/api/trips/{trip_id}/route-map"
    assert trip_week_blocks() == [
        (departure, ca_id, "CA725", "08:00", "10:15"),
        (departure, wrong_id, "WRONG999", "12:55", "14:50"),
    ]
    original_leg, wrong_leg = _ok(owner.get(route_map_url))["legs"]
    assert (original_leg["badge"], wrong_leg["badge"]) == ("CA725", "WRONG999")

    # Owner edits flight time/badge/meta and deletes misrecognized flight
    _ok(owner.patch(f"/api/trips/items/{ca_id}", {
        "badge": "CA726", "start_time": "08:30", "end_time": "11:45", "meta": "T4 -> T1",
    }))
    _ok(owner.delete(f"/api/trips/items/{wrong_id}"))
    assert owner.delete(f"/api/trips/items/{wrong_id}").status_code == 404

    assert trip_week_blocks() == [(departure, ca_id, "CA726", "08:30", "10:45")]
    route_map = _ok(owner.get(route_map_url))
    edited_leg, = route_map["legs"]
    assert (edited_leg["from_id"], edited_leg["to_id"], edited_leg["badge"]) == (
        original_leg["from_id"], original_leg["to_id"], "CA726",
    )
    assert {stop["id"]: (stop["time"], stop["meta"]["en"]) for stop in route_map["stops"]} == {
        edited_leg["from_id"]: ("08:30", "T4 -> T1"),
        edited_leg["to_id"]: ("11:45", "T4 -> T1"),
    }

    # Owner can also update trip dates/destination
    _ok(owner.patch(f"/api/projects/{trip_id}", {"destination": "北海道札幌", "end_date": "2026-12-15"}))
    st = _ok(owner.get("/api/state"))
    updated_trip = next(p for p in st["projects"] if p["id"] == trip_id)
    assert updated_trip["destination"]["zh"] == "北海道札幌" and updated_trip["end_date"] == "2026-12-15"


def test_hokkaido_multi_airport_corridor_and_domestic_hubs(owner):
    import math

    trip = _created(owner.post("/api/projects", {
        "name": "Hokkaido 2026",
        "domain": "trip",
        "destination": "北海道",
        "timezone": "Asia/Tokyo",
        "start_date": "2026-12-10",
        "end_date": "2026-12-15",
    }))
    trip_id = trip["id"]
    with db.get_db() as conn:
        from server.seed import add_trip_item

        add_trip_item(conn, trip_id, "transit", "武汉天河 → 大连周水子", "武汉天河 → 大连周水子", 1, "21:00", "23:20", "Asia/Shanghai", "Asia/Shanghai", 0, "CZ6212")
        add_trip_item(conn, trip_id, "transit", "大连周水子 → 东京成田", "大连周水子 → 东京成田", 2, "07:50", "12:05", "Asia/Shanghai", "Asia/Tokyo", 0, "CZ629")
        add_trip_item(conn, trip_id, "transit", "东京成田 → 札幌新千岁", "东京成田 → 札幌新千岁", 2, "14:40", "16:30", "Asia/Tokyo", "Asia/Tokyo", 0, "GK115")
        add_trip_item(conn, trip_id, "transit", "札幌新千岁 → 东京羽田", "札幌新千岁 → 东京羽田", 5, "15:00", "16:40", "Asia/Tokyo", "Asia/Tokyo", 0, "HD26")
        add_trip_item(conn, trip_id, "transit", "东京羽田 → 北京大兴", "东京羽田 → 北京大兴", 6, "15:40", "18:50", "Asia/Tokyo", "Asia/Shanghai", 0, "CZ648")
        add_trip_item(conn, trip_id, "transit", "北京大兴 → 武汉天河", "北京大兴 → 武汉天河", 6, "21:20", "23:25", "Asia/Shanghai", "Asia/Shanghai", 0, "CZ8706")

    rm = _ok(owner.get(f"/api/trips/{trip_id}/route-map"))
    assert rm["city"]["zh"] == "北海道"
    assert rm["mode"] == "transit"
    assert [lg["badge"] for lg in rm["legs"]] == ["CZ6212", "CZ629", "GK115", "HD26", "CZ648", "CZ8706"]
    by_id = {s["id"]: s for s in rm["stops"]}
    pairs = [(by_id[lg["from_id"]]["badge"], by_id[lg["to_id"]]["badge"]) for lg in rm["legs"]]
    assert pairs == [
        ("WUH", "DLC"), ("DLC", "NRT"), ("NRT", "CTS"),
        ("CTS", "HND"), ("HND", "PKX"), ("PKX", "WUH"),
    ]
    assert "PEK" not in {s["badge"] for s in rm["stops"]}
    assert rm["total_km"] > 6500

    # Distinct airports (including HND & NRT) must maintain >= 55px visual separation on 1000x520 canvas
    unique_pins = {}
    for s in rm["stops"]:
        unique_pins[s["badge"]] = (s["x"], s["y"])
    codes = list(unique_pins)
    for i in range(len(codes)):
        for j in range(i + 1, len(codes)):
            ax, ay = unique_pins[codes[i]]
            bx, by = unique_pins[codes[j]]
            assert math.hypot(ax - bx, ay - by) >= 55.0, (codes[i], codes[j], (ax, ay), (bx, by))

    # Boarding pass API infers origin_code / dest_code even for Chinese-only flight titles
    st = _ok(owner.get("/api/state"))
    items = [it for it in st["trip_items"] if it["project_id"] == trip_id and it["kind"] == "transit"]
    assert [(it["badge"], it.get("origin_code"), it.get("dest_code")) for it in items] == [
        ("CZ6212", "WUH", "DLC"), ("CZ629", "DLC", "NRT"), ("GK115", "NRT", "CTS"),
        ("HD26", "CTS", "HND"), ("CZ648", "HND", "PKX"), ("CZ8706", "PKX", "WUH"),
    ]

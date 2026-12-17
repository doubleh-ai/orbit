import json
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from server import agent_brain, db, heartbeat, ops, schedule, seed
from test_orbit_api import app, morning_calendar, owner, register


@pytest.fixture()
def member(app):
    session = register(app, "wave-member")
    yield session
    session.close()


def test_memory_crud_and_user_isolation(owner, member):
    payload = {"agent_key": "atlas", "category": "schedule_rule", "content": "周五下午不排会", "importance": 5}
    response = member.post("/api/memories", payload)
    assert response.status_code == 201, response.text
    memory = response.json()
    path = f"/api/memories/{memory['id']}"
    assert memory["rule_json"] == {"blocked_weekdays": [4], "start_min": 720, "end_min": 1440}
    assert memory["active"] and memory["source"] == "user"
    assert member.get("/api/memories").json() == [memory]

    assert all(row["id"] != memory["id"] for row in owner.get("/api/memories").json())
    assert owner.patch(path, {"active": False}).status_code == 404
    assert owner.delete(path).status_code == 404
    assert member.post("/api/memories", {**payload, "importance": 6}).status_code == 422
    assert member.post("/api/memories", {**payload, "agent_key": "missing"}).status_code == 422

    patched = member.patch(path, {
        "content": "no meetings after 18:00", "importance": 2, "active": False, "agent_key": "forge",
    }).json()
    assert (patched["agent_key"], patched["importance"], patched["active"]) == ("forge", 2, False)
    assert patched["rule_json"] == {"blocked_weekdays": list(range(7)), "start_min": 1080, "end_min": 1440}
    assert patched["updated_at"] > memory["updated_at"]
    assert member.get("/api/state").json()["memories"] == [patched]
    assert member.delete(path).status_code == 200
    assert member.get("/api/memories").json() == []


def test_only_scheduling_memory_categories_block_time(member):
    response = member.post("/api/memories", {"category": "fact", "content": "Friday afternoon"})
    assert response.status_code == 201
    memory = response.json()
    assert memory["rule_json"] == {}
    member_id = member.get("/api/me").json()["user"]["id"]
    memory_url = f"/api/memories/{memory['id']}"
    # Former versions could save a parsed window even for a fact.
    with db.get_db() as conn:
        conn.execute("UPDATE companion_memories SET rule_json=? WHERE id=?", (
            json.dumps(agent_brain.parse_memory_rule(memory["content"])), memory["id"],
        ))
        assert schedule.memory_blocked_windows(conn, member_id, "2030-01-18") == []
    assert member.patch(memory_url, {"category": "schedule_rule"}).json()["rule_json"] == {
        "blocked_weekdays": [4], "start_min": 720, "end_min": 1440,
    }
    with db.get_db() as conn:
        assert schedule.memory_blocked_windows(conn, member_id, "2030-01-18") == [(720, 1440)]


@pytest.mark.parametrize(("content", "weekdays", "start", "end"), [
    ("周五下午不排会", [4], 720, 1440),
    ("Friday afternoon no meetings", [4], 720, 1440),
    ("周三上午不排会", [2], 0, 720),
    ("Wednesday morning", [2], 0, 720),
    ("晚上8点后不安排会议", list(range(7)), 1200, 1440),
    ("no meetings after 20:00", list(range(7)), 1200, 1440),
    ("no meetings after 18:00", list(range(7)), 1080, 1440),
    ("每天12:00-14:00午休", list(range(7)), 720, 840),
    ("lunch 12:00-13:30", list(range(7)), 720, 810),
    ("Thu 14:30–16:00", [3], 870, 960),
])
def test_schedule_memory_rules(content, weekdays, start, end):
    assert agent_brain.parse_memory_rule(content) == {
        "blocked_weekdays": weekdays, "start_min": start, "end_min": end,
    }


def test_memory_excludes_private_and_public_slots(member):
    state = member.get("/api/state").json()
    today = date.fromisoformat(state["today"])
    friday = (today + timedelta(days=(4 - today.weekday()) % 7 + 7)).isoformat()
    uid = state["user"]["id"]
    link = member.post("/api/schedule/booking-links", {"target_date": friday, "duration_min": 60})
    assert link.status_code == 201, link.text
    token = link.json()["token"]
    public = f"/api/public/meet/{token}"
    assert any(slot["host_start"] >= "12:00" for slot in member.get(public).json()["slots"])
    with db.get_db() as conn:
        assert any(slot["start"] >= "12:00" for slot in schedule.find_free_slots(conn, uid, friday))

    # A rule inferred from a preference also applies to scheduling.
    memory = member.post("/api/memories", {"content": "周五下午不排会"}).json()
    with db.get_db() as conn:
        slots = schedule.find_free_slots(conn, uid, friday)
    assert slots and all(slot["end"] <= "12:00" for slot in slots)
    public_slots = member.get(public).json()["slots"]
    assert public_slots and all(slot["host_end"] <= "12:00" for slot in public_slots)
    assert member.post(f"{public}/book", {"guest_name": "Guest", "slot_start": "13:00"}).status_code == 409
    morning = public_slots[0]["host_start"]
    assert member.post(f"{public}/book", {"guest_name": "Guest", "slot_start": morning}).status_code == 201
    member.patch(f"/api/memories/{memory['id']}", {"active": False})
    assert any(slot["host_start"] >= "12:00" for slot in member.get(public).json()["slots"])


@pytest.mark.parametrize(("content", "lang"), [
    ("记住 周五下午不排会", "zh"),
    ("请记住周五下午不排会", "zh"),
    ("Remember Fridays are for review", "en"),
    ("Remember that I prefer window seats", "en"),
])
def test_remember_via_local_chat(member, content, lang, monkeypatch):
    for env in ("ORBIT_LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    member.patch("/api/me/preferences", {"locale": lang})
    response = member.post("/api/chat/send", {"message": content})
    assert response.status_code == 200, response.text
    confirmation = next(msg for msg in response.json()["messages"] if msg["sender"] == "agent")
    assert any(result["type"] == "save_memory" and result["status"] == "applied"
               for result in confirmation["action_results"])
    memory, = member.get("/api/state").json()["memories"]
    assert memory["source"] == "chat"
    assert memory["content"] in content
    if lang == "zh":
        assert memory["rule_json"]["blocked_weekdays"] == [4]


class FakeGatewayResponse:
    def __init__(self, text):
        self.text = text

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, *_args):
        return json.dumps({"choices": [{"message": {"content": self.text}}]}).encode()


def _mock_live_gateway(monkeypatch, text):
    class Transport:
        requests = []

        def open(self, request, **_kwargs):
            self.requests.append(json.loads(request.data))
            return FakeGatewayResponse(text)

    opener = Transport()
    monkeypatch.setenv("ORBIT_LLM_API_KEY", "gateway-test-token")
    monkeypatch.setattr(ops, "build_llm_opener", lambda *_: opener)
    return opener


def test_live_planner_grounds_task_ids(owner, member, monkeypatch):
    state = member.get("/api/state").json()
    own = next(task for task in state["tasks"] if task["status"] != "done")
    foreign = next(task for task in owner.get("/api/state").json()["tasks"] if task["status"] != "done")
    gateway = _mock_live_gateway(monkeypatch, json.dumps({
        "reply": "I found tasks to review.",
        "actions": [
            {"type": "update_task", "task_id": str(foreign["id"]), "status": "done"},
            {"type": "update_task", "task_id": "999999", "status": "done"},
            {"type": "delete_task", "task_id": str(own["id"])},
            {"type": "update_task", "task_id": str(own["id"]), "status": "done"},
        ],
    }))
    response = member.post("/api/chat/send", {"message": "Review the pending tasks"})
    assert response.status_code == 200, response.text
    assert len(gateway.requests) == 1
    reply = next(msg for msg in response.json()["messages"] if msg["sender"] == "agent")
    assert reply["action_state"] != "applied"
    assert member.post(f"/api/chat/messages/{reply['id']}/action", {"action": "approve"}).status_code == 200
    after = {item["id"]: item for item in member.get("/api/state").json()["tasks"]}
    assert after[own["id"]]["status"] == "done"
    theirs = {item["id"]: item for item in owner.get("/api/state").json()["tasks"]}
    assert theirs[foreign["id"]]["status"] == foreign["status"]


def test_invalid_live_json_remembers_locally(member, monkeypatch):
    gateway = _mock_live_gateway(monkeypatch, "unstructured response")
    response = member.post("/api/chat/send", {"message": "Remember that I prefer quiet working spaces"})
    assert response.status_code == 200, response.text
    assert gateway.requests
    memory, = member.get("/api/memories").json()
    assert memory["content"] == "I prefer quiet working spaces"


def test_duty_gears_and_undo(owner, member, monkeypatch):
    class DutyClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 11, 1, 0, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(heartbeat, "datetime", DutyClock)
    day = "2026-12-11"
    state_url = f"/api/state?schedule_date={day}"
    before = member.get(state_url).json()
    navi = next(agent for agent in before["agents"] if agent["slug"] == "navi")
    agent_url = f"/api/agents/{navi['id']}"
    duty_url = "/api/agents/run-duty"
    member.post("/api/memories", {"content": "Fri 09:00-11:00"})

    assert member.patch(agent_url, {"autonomy_gear": "shadow"}).status_code == 200
    response = member.post(duty_url, {"agent_key": "orbit"})
    assert response.status_code == 200, response.text
    shadow, = response.json()["runs"]
    assert (shadow["gear"], shadow["action_type"], shadow["undo_payload"]) == ("shadow", "observe", {})
    assert member.post(duty_url, {"agent_key": "navi"}).json()["runs"] == []
    after = member.get(state_url).json()
    assert after["schedule"] == before["schedule"] and after["triage"] == before["triage"]
    assert after["tasks"] == before["tasks"]
    assert member.post(f"/api/agents/runs/{shadow['id']}/undo").status_code == 409

    assert member.patch(agent_url, {"autonomy_gear": "copilot"}).status_code == 200
    proposal, = member.post(duty_url, {"agent_key": "navi"}).json()["runs"]
    assert proposal["action_type"] == "propose_triage"
    assert proposal["undo_payload"]["kind"] == "delete_triage"
    item_id = proposal["undo_payload"]["item_id"]
    assert item_id in {item["id"] for item in member.get(state_url).json()["triage"]}
    assert member.post(duty_url, {"agent_key": "navi"}).json()["runs"] == []
    proposal_undo = f"/api/agents/runs/{proposal['id']}/undo"
    assert owner.post(proposal_undo).status_code == 404
    assert member.post(proposal_undo).json()["status"] == "undone"
    assert member.get(state_url).json()["triage"] == before["triage"]

    assert member.patch(agent_url, {"autonomy_gear": "autopilot"}).status_code == 200
    automatic, = member.post(duty_url, {"agent_key": "navi"}).json()["runs"]
    assert (automatic["gear"], automatic["action_type"]) == ("autopilot", "auto_schedule_block")
    assert automatic["undo_payload"]["kind"] == "delete_block"
    block_id = automatic["undo_payload"]["block_id"]
    block = next(block for block in member.get(state_url).json()["schedule"] if block["id"] == block_id)
    assert (block["date"], block["start"], block["end"], block["kind"]) == (day, "11:00", "12:00", "focus")
    assert block["task_id"] in {item["id"] for item in before["tasks"]}
    auto_undo = f"/api/agents/runs/{automatic['id']}/undo"
    undone = member.post(auto_undo).json()
    assert undone["status"] == "undone" and undone["undone_at"]
    assert member.post(auto_undo).status_code == 409
    assert member.post(duty_url, {"agent_key": "navi"}).json()["runs"] == []
    after_undo = member.get(state_url).json()
    assert after_undo["schedule"] == before["schedule"]
    assert {run["id"]: run["status"] for run in after_undo["autopilot_runs"]} == {
        shadow["id"]: "completed", proposal["id"]: "undone", automatic["id"]: "undone",
    }


def test_demo_backfill_keeps_saved_settings(owner):
    state = owner.get("/api/state").json()
    assert len(state["memories"]) == 2 and 1 <= len(state["autopilot_runs"]) <= 2
    expected = [memory["id"] for memory in state["memories"]]
    with db.get_db() as conn:
        ops.set_setting(conn, "llm_model", "existing-model")
    db.init_db()
    db.init_db()
    owner.start(owner.c.post("/api/auth/demo"))
    state = owner.get("/api/state").json()
    assert [memory["id"] for memory in state["memories"]] == expected
    with db.get_db() as conn:
        assert ops.get_setting(conn, "llm_model") == "existing-model"


@pytest.mark.parametrize("decision_time,expected", [("10:14", 200), ("10:15", 409)])
def test_duty_replaces_a_stale_proposal(member, monkeypatch, decision_time, expected):
    day = member.get("/api/state").json()["today"]
    instant = datetime.fromisoformat(f"{day}T09:00:00+08:00")

    class DutyClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    monkeypatch.setattr(heartbeat, "datetime", DutyClock)
    # Approval rechecks the schedule clock independently of the duty sweep.
    monkeypatch.setattr(schedule, "datetime", DutyClock)
    duty_url = "/api/agents/run-duty"
    first, = member.post(duty_url, {"agent_key": "navi"}).json()["runs"]
    old_id = first["undo_payload"]["item_id"]
    assert member.post("/api/schedule/blocks", {
        "date": day, "start": "09:15", "end": "10:15", "title": "A calendar commitment",
    }).status_code == 201
    assert member.post(f"/api/triage/{old_id}/decide", {"action": "approve"}).status_code == 409

    refreshed, = member.post(duty_url, {"agent_key": "navi"}).json()["runs"]
    new_id = refreshed["undo_payload"]["item_id"]
    assert new_id != old_id
    pending = [item["id"] for item in member.get("/api/state").json()["triage"]]
    assert new_id in pending and old_id not in pending
    assert member.post(duty_url, {"agent_key": "navi"}).json()["runs"] == []
    instant = datetime.fromisoformat(f"{day}T{decision_time}:00+08:00")
    result = member.post(f"/api/triage/{new_id}/decide", {"action": "approve"})
    assert result.status_code == expected, result.text
    blocks = member.get(f"/api/state?schedule_date={day}").json()["schedule"]
    if expected == 409:
        assert result.json()["detail"] == "unavailable"
        assert not any(block["source"] == "navi" for block in blocks)
        return
    focus, = [block for block in blocks if block["source"] == "navi"]
    assert (focus["start"], focus["end"]) == ("10:15", "11:15")


def test_expire_pending_duties_retires_old_days_and_edited_trip_dates(member):
    user_id = member.get("/api/me").json()["user"]["id"]
    trip_id = member.post("/api/projects", {
        "name": "Shared trip", "domain": "trip", "destination": "Tokyo",
        "start_date": "2026-12-10", "end_date": "2026-12-15",
    }).json()["id"]
    with db.get_db() as conn:
        def add_card(key, kind="duty_reminder"):
            return seed.add_triage(
                conn, user_id, "action", "navi", kind, "检查", "Check", (), (),
                payload={"duty_key": key},
            )

        old_focus = add_card("task:7:2026-12-09")
        current_focus = add_card("task:7:2026-12-10", "schedule_proposal")
        old_stay = add_card(f"trip_stay:{trip_id}:2026-12-11")
        current_stay = add_card(f"trip_stay:{trip_id}:2026-12-10")
        user_dismissed = add_card("task:8:2026-12-09")
        conn.execute("UPDATE triage_items SET status='dismissed' WHERE id=?", (user_dismissed,))
        unrelated = add_card("trip_alert:20:missing_return")

        heartbeat.expire_pending_duties(conn, user_id, "2026-12-10")
        heartbeat.expire_pending_duties(conn, user_id, "2026-12-10")
        rows = {row["id"]: row for row in conn.execute("SELECT id,status,payload_json FROM triage_items")}

    for retired in (old_focus, old_stay):
        assert rows[retired]["status"] == "dismissed"
        assert "duty_key" not in json.loads(rows[retired]["payload_json"])
    for still_open in (current_focus, current_stay, unrelated):
        assert rows[still_open]["status"] == "pending"
    assert json.loads(rows[user_dismissed]["payload_json"])["duty_key"] == "task:8:2026-12-09"


def test_duty_prioritizes_expiring_documents_and_overdue_low_priority_tasks(member, monkeypatch):
    state = member.get("/api/state").json()
    day = date.fromisoformat(state["today"])
    instant = datetime.fromisoformat(f"{day}T09:00:00+08:00")

    class DutyClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    monkeypatch.setattr(heartbeat, "datetime", DutyClock)
    high = next(task for task in state["tasks"] if task["priority"] == "P0")
    low = member.post("/api/tasks", {
        "project_id": high["project_id"], "title": "File meeting notes", "priority": "P2",
    }).json()["id"]
    assert member.post("/api/life/vault", {
        "title": "Membership card", "expiry_date": (day + timedelta(days=7)).isoformat(),
    }).status_code == 201

    duty_url = "/api/agents/run-duty"
    renewal, = member.post(duty_url, {"agent_key": "voyager"}).json()["runs"]
    assert renewal["action_type"] == "propose_triage"
    assert "Membership card" in renewal["title_en"]
    assert member.patch(f"/api/tasks/{high['id']}", {"status": "done"}).status_code == 200
    assert member.post(duty_url, {"agent_key": "navi"}).json()["runs"] == []

    due = (day - timedelta(days=1)).isoformat()
    with db.get_db() as conn:
        conn.execute("UPDATE tasks SET due_date=? WHERE id=?", (due, low))
    overdue, = member.post(duty_url, {"agent_key": "navi"}).json()["runs"]
    assert "File meeting notes" in overdue["title_en"] and due in overdue["summary_en"]


@pytest.mark.parametrize("cap", ["global", "companion"])
def test_monthly_budget_uses_local_remember_fallback(member, monkeypatch, cap):
    gateway = _mock_live_gateway(monkeypatch, json.dumps({"reply": "Gateway reached", "actions": []}))
    uid = member.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        ops.set_setting(conn, "global_monthly_budget_cny", "1" if cap == "global" else "0")
        if cap == "companion":
            conn.execute("UPDATE personal_agents SET monthly_budget_cny=1 WHERE user_id=? AND slug='navi'", (uid,))
        conn.execute(
            "INSERT INTO llm_ledger(user_id,agent_slug,model,cost_cny,created_at) VALUES(?,?,?,?,?)",
            (uid, "forge" if cap == "global" else "navi", "mock-model", 1, int(datetime.now(UTC).timestamp())),
        )

    response = member.post("/api/chat/send", {"message": "Remember I prefer written follow-ups"})
    assert response.status_code == 200, response.text
    assert not gateway.requests
    memory, = member.get("/api/memories").json()
    assert memory["content"] == "I prefer written follow-ups" and memory["source"] == "chat"
    entry = member.get("/api/state").json()["llm_ledger"][0]
    assert (entry["model"], entry["cost_cny"], entry["prompt_tokens"], entry["completion_tokens"]) == ("orbit-local", 0, 0, 0)
    with db.get_db() as conn:
        assert ops.month_total_cost_cny(conn) == 1


def test_daily_agent_spend_uses_users_local_day(member):
    tz = "Pacific/Auckland"
    preferences = member.patch("/api/me/preferences", {"home_timezone": tz})
    assert preferences.status_code == 200
    uid = member.get("/api/me").json()["user"]["id"]
    now = datetime.now(ZoneInfo(tz))
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    with db.get_db() as conn:
        conn.executemany(
            "INSERT INTO llm_ledger(user_id,agent_slug,model,cost_cny,created_at) VALUES(?,'navi','fixture-model',?,?)",
            [(uid, 2, int(midnight.timestamp()) - 1), (uid, 3, int(midnight.timestamp()))],
        )
    state = member.get("/api/state").json()
    assert {row["slug"]: row["today_cost_cny"] for row in state["agents"]}["navi"] == 3
    assert [row["cost_cny"] for row in state["llm_ledger"]] == [3, 2]


def test_periodic_duty_pass_only_processes_active_users(app, member):
    from server.app import _heartbeat_pass

    inactive = register(app, "wave-paused")
    try:
        active_id = member.get("/api/me").json()["user"]["id"]
        inactive_id = inactive.get("/api/me").json()["user"]["id"]
        with db.get_db() as conn:
            conn.execute("UPDATE users SET is_active=0 WHERE id=?", (inactive_id,))

        assert _heartbeat_pass()

        with db.get_db() as conn:
            assert heartbeat.list_autopilot_runs(conn, active_id)
            assert heartbeat.list_autopilot_runs(conn, inactive_id) == []
            assert conn.execute(
                "SELECT COUNT(*) FROM triage_items WHERE user_id=? AND kind IN ('schedule_proposal','duty_reminder')",
                (inactive_id,),
            ).fetchone()[0] == 0
    finally:
        inactive.close()


@pytest.mark.parametrize("live", [False, True])
def test_explicit_task_creates_only_the_user_named_task(member, monkeypatch, live):
    for env in ("ORBIT_LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    if live:
        gateway = _mock_live_gateway(monkeypatch, json.dumps({
            "reply": "I drafted a new task.",
            "actions": [
                {"type": "create_task", "title": "Unrelated model suggestion", "priority": "p1"},
                {"type": "save_memory", "agent_key": "orbit", "category": "fact", "content": "Another suggestion"},
            ],
        }))
        uid = member.get("/api/me").json()["user"]["id"]
        with db.get_db() as conn:
            conn.execute("UPDATE personal_agents SET today_cost_cny=99,autonomy_gear='autopilot' WHERE user_id=? AND slug='navi'", (uid,))
    response = member.post("/api/chat/send", {"message": "帮我建一个任务：整理发布文档"})
    assert response.status_code == 200, response.text
    result, = response.json()["action_results"]
    assert (result["status"], result["type"]) == ("applied", "create_task")
    task = next(row for row in member.get("/api/state").json()["tasks"] if row["id"] == result["id"])
    assert task["title"]["zh"] == "整理发布文档"
    assert task["priority"] == "P2"
    if live:
        assert len(gateway.requests) == 1
        assert member.get("/api/memories").json() == []


def test_live_task_update_supports_owned_unassigned_tasks(member, owner, monkeypatch):
    task = next(row for row in member.get("/api/state").json()["tasks"] if row["priority"] == "P0")
    task_id, original_status = task["id"], task["status"]
    task_url = f"/api/tasks/{task_id}"
    assert member.patch(task_url, {"project_id": None}).json()["project_id"] is None
    gateway = _mock_live_gateway(monkeypatch, json.dumps({
        "reply": "I suggest starting review.",
        "actions": [{"type": "update_task", "task_id": task_id, "status": "review"}],
    }))
    response = member.post("/api/chat/send", {"message": "Move my unsorted task to review"})
    assert response.status_code == 200, response.text
    reply = response.json()["messages"][-1]
    assert reply["action_results"][0]["status"] == "queued"
    request_data = json.loads(gateway.requests[0]["messages"][-1]["content"])
    assert any(row["id"] == task_id and row["project_id"] is None for row in request_data["workspace"]["tasks"])
    assert owner.get(f"{task_url}/details").status_code == 404
    action_url = f"/api/chat/messages/{reply['id']}/action"
    assert member.post(action_url, {"action": "approve"}).json()["action_state"] == "applied"
    assert member.get(f"{task_url}/details").json()["task"]["status"] == "review"
    assert member.post(action_url, {"action": "dismiss"}).json()["action_state"] == "undone"
    assert member.get(f"{task_url}/details").json()["task"]["status"] == original_status


def test_chat_handles_project_removed_during_gateway_wait(member, monkeypatch):
    project = member.post("/api/projects", {"name": "Temporary work"})
    assert project.status_code == 201
    project_id = project.json()["id"]
    before = member.get("/api/state").json()["messages"]

    def finish_gateway(*_):
        with db.get_db() as conn:
            conn.execute("DELETE FROM projects WHERE id=?", (project_id,))
        return None

    monkeypatch.setattr("server.llm.try_live_plan", finish_gateway)
    result = member.post("/api/chat/send", {"project_id": project_id, "message": "Review temporary work"})
    assert result.status_code == 404
    assert member.get("/api/state").json()["messages"] == before


def test_local_manifest_rechecks_schedule_and_preserves_edited_block(member, monkeypatch, morning_calendar):
    monkeypatch.setattr("server.llm.try_live_plan", lambda *args: None)
    response = member.post("/api/chat/send", {"message": "Break down the release and schedule a focus block"})
    assert response.status_code == 200, response.text
    reply = response.json()["messages"][-1]
    step = next(step for step in reply["action"]["steps"] if step["kind"] == "create_block")
    action_url = f"/api/chat/messages/{reply['id']}/action"
    state_url = f"/api/state?schedule_date={step['date']}"
    tasks_before = member.get(state_url).json()["tasks"]

    rule = member.post("/api/memories", {"content": f"No meetings {step['start']}-{step['end']}"}).json()
    assert member.post(action_url, {"action": "approve"}).status_code == 409
    assert member.get(state_url).json()["tasks"] == tasks_before
    assert member.delete(f"/api/memories/{rule['id']}").status_code == 200

    assert member.post(action_url, {"action": "approve"}).json()["action_state"] == "applied"
    after = member.get(state_url).json()
    block = next(row for row in after["schedule"] if row["title"]["zh"] == step["title"])
    assert member.patch(f"/api/schedule/blocks/{block['id']}", {"start": "22:00", "end": "23:00"}).status_code == 200
    assert member.post(action_url, {"action": "dismiss"}).status_code == 409
    assert member.get(state_url).json()["tasks"] == after["tasks"]


def test_shadow_chat_observes_without_workspace_mutations(member, monkeypatch):
    for env in ("ORBIT_LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    before = member.get("/api/state").json()
    navi = next(agent for agent in before["agents"] if agent["slug"] == "navi")
    assert member.patch(f"/api/agents/{navi['id']}", {"autonomy_gear": "shadow"}).status_code == 200
    local = member.post("/api/chat/send", {"message": "Remember Friday afternoon no meetings", "mode": "direct", "target": "orbit"})
    assert local.status_code == 200, local.text
    assert [r["status"] for r in local.json()["action_results"]] == ["observed"]

    _mock_live_gateway(monkeypatch, json.dumps({
        "reply": "I already made the changes.",
        "actions": [{"type": "manifest", "cards": [
            {"type": "create_task", "title": "Live suggestion", "priority": "p1"},
            {"type": "update_task", "task_id": before["tasks"][0]["id"], "status": "done"},
        ]}],
    }))
    live = member.post("/api/chat/send", {"message": "Review my tasks"})
    assert live.status_code == 200, live.text
    assert [r["status"] for r in live.json()["action_results"]] == ["observed", "observed"]
    observed = live.json()["messages"][-1]
    assert observed["action"] is None and "Shadow" in observed["content"]["en"]
    after = member.get("/api/state").json()
    for key in ("memories", "tasks", "schedule", "triage"):
        assert before[key] == after[key]
    assert len(after["autopilot_runs"]) == 2
    assert all(run["gear"] == "shadow" and run["action_type"] == "observe" for run in after["autopilot_runs"])


def test_live_manifest_applies_and_reverses_normalized_actions(member, monkeypatch):
    day = "2030-01-16"
    trip = member.post("/api/projects", {"name": "Weekend away", "domain": "trip", "start_date": day, "end_date": day})
    block = member.post("/api/schedule/blocks", {"title": "Existing work", "date": day, "start": "09:00", "end": "10:00"})
    assert trip.status_code == block.status_code == 201
    block_id = block.json()["id"]
    _mock_live_gateway(monkeypatch, json.dumps({
        "reply": "I drafted changes for your review.",
        "actions": [{"type": "manifest", "cards": [
            *[{"type": "create_task", "title": priority, "priority": priority, "due_date": day} for priority in ("p1", "p2", "p3")],
            {"type": "create_block", "title": "Focus work", "kind": "deep", "date": day, "start_time": "10:00", "end_time": "11:00"},
            {"type": "move_block", "block_id": block_id, "date": day, "start_time": "11:00", "end_time": "12:00"},
            {"type": "create_trip_item", "trip_id": trip.json()["id"], "title": "Hotel reservation", "kind": "hotel"},
            {"type": "create_vault_item", "category": "document", "title": "Travel document", "expires_on": day},
            {"type": "save_memory", "agent_key": "atlas", "category": "preference", "content": "I prefer window seats"},
        ]}],
    }))
    state_url = f"/api/state?schedule_date={day}"
    before = member.get(state_url).json()
    response = member.post("/api/chat/send", {"message": "Prepare my work and trip changes"})
    assert response.status_code == 200, response.text
    reply = response.json()["messages"][-1]
    assert len(reply["action"]["steps"]) == 8
    apply_url = f"/api/chat/messages/{reply['id']}/action"
    assert member.post(apply_url, {"action": "approve"}).json()["action_state"] == "applied"
    state = member.get(state_url).json()
    tasks = {r["title"]["zh"]: (r["priority"], r["due_date"]) for r in state["tasks"]}
    assert [tasks[p] for p in ("p1", "p2", "p3")] == [("P0", day), ("P1", day), ("P2", day)]
    assert [(b["start"], b["end"]) for b in state["schedule"]] == [("10:00", "11:00"), ("11:00", "12:00")]
    assert state["trip_items"][0]["kind"] == "stay"
    assert state["life_vault"][0]["title"]["en"] == "Travel document"
    assert state["memories"][0]["agent_key"] == "atlas"
    replacement = member.post("/api/schedule/blocks", {
        "title": "New commitment", "date": day, "start": "09:00", "end": "10:00",
    }).json()
    assert member.post(apply_url, {"action": "dismiss"}).status_code == 409
    assert member.get(state_url).json()["memories"] == state["memories"]
    assert member.delete(f"/api/schedule/blocks/{replacement['id']}").status_code == 200
    undone = member.post(apply_url, {"action": "dismiss"}).json()
    assert undone["action_state"] == "undone"
    assert {r["status"] for r in undone["action_results"]} == {"undone"}
    state = member.get(state_url).json()
    for key in ("tasks", "schedule", "trip_items", "life_vault", "memories"):
        assert state[key] == before[key]

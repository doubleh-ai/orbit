"""Exercise the application read loop through Orbit's real chat, authentication and gateway adapter."""

import io
import json

import pytest

from server import db, llm, ops, workspace_tools
from test_orbit_api import app, owner, register


def gateway(monkeypatch, handle):
    monkeypatch.setenv("ORBIT_LLM_API_KEY", "fixture-key")
    monkeypatch.setenv("ORBIT_LLM_PROVIDER", "openai-compatible")
    calls = []

    class Transport:
        def open(self, request, **kwargs):
            assert request.full_url.endswith("/chat/completions")
            body = json.loads(request.data)
            payload = json.loads(body["messages"][-1]["content"])
            calls.append(payload)
            result = handle(payload, len(calls))
            return io.BytesIO(json.dumps({
                "choices": [{"message": {"content": json.dumps(result, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 8},
            }).encode())

    monkeypatch.setattr(ops, "build_llm_opener", lambda *_: Transport())
    return calls


def test_find_task_outside_initial_snapshot_through_chat(owner, monkeypatch):
    state = owner.get("/api/state").json()
    pid = next(p["id"] for p in state["projects"] if p["domain"] == "work")
    title = "Needle in the archive"
    task = owner.post("/api/tasks", {"project_id": pid, "title": title}).json()
    assert owner.patch(f"/api/tasks/{task['id']}", {"status": "done"}).status_code == 200

    def handle(payload, n):
        if n == 1:
            assert task["id"] not in [r["id"] for r in payload["workspace"]["tasks"]]
            assert "tasks" in payload["read_tools"]
            return {"read": {"tool": "tasks", "query": "needle", "scope": "all"}}
        record, = payload["read_results"][0]["records"]
        assert (record["id"], record["project_id"], record["title"], record["status"], record["role"]) == (
            task["id"], pid, title, "done", "owner",
        )
        return {"reply": f"已完成 {title}", "reply_kind": "grounded_qa", "actions": []}

    calls = gateway(monkeypatch, handle)
    result = owner.post("/api/chat/send", {"message": "查一下 Needle 任务状态", "cabin": "work", "web_search": True})
    assert result.status_code == 200
    message = result.json()["messages"][-1]
    assert title in message["content"]["zh"]
    assert message["meta"]["citations"] and "任务" in message["meta"]["citations"][0]
    assert len(calls) == 2
    with db.get_db() as conn:
        usage = conn.execute("SELECT SUM(prompt_tokens),SUM(completion_tokens) FROM llm_ledger WHERE mode='router'").fetchone()
        assert tuple(usage) == (80, 16)


def test_read_tools_use_authenticated_owner_and_current_membership(app, owner):
    other = register(app, "outside-reader")
    try:
        uid = other.get("/api/me").json()["user"]["id"]
        st = owner.get("/api/state").json()
        pid = next(p["id"] for p in st["projects"] if p["domain"] == "work")
        task = owner.post("/api/tasks", {"project_id": pid, "title": "Temporary shared task"}).json()
        assert owner.post(f"/api/projects/{pid}/members", {"username": "outside-reader", "role": "viewer"}).status_code == 201
        req = {"tool": "tasks", "record_id": task["id"]}
        with db.get_db() as conn:
            data, _ = workspace_tools.run_read(conn, uid, "en", {"project_id": pid}, req)
        assert data["records"][0]["role"] == "viewer"
        assert owner.delete(f"/api/projects/{pid}/members/outside-reader").status_code in (200, 204)
        with db.get_db() as conn:
            data, receipt = workspace_tools.run_read(conn, uid, "en", {"project_id": pid}, req)
            assert data["records"] == [] and receipt["tool"] == "tasks"
            for name in workspace_tools.SEARCHES:
                result, receipt = workspace_tools.run_read(conn, uid, "en", {}, {"tool": name})
                assert len(result["records"]) <= workspace_tools.MAX_ROWS and receipt["tool"] == name
    finally:
        other.close()


@pytest.mark.parametrize("call", [
    {"tool": "anything"}, {"tool": ["tasks"]}, {"tool": "tasks", "owner_id": 3},
    {"tool": "projects", "date": "2031-04-09"}, {"tool": "tasks", "record_id": True},
    {"tool": "schedule", "scope": "unassigned"},
])
def test_reject_invalid_tool_calls_without_receipts(call):
    result, receipt = workspace_tools.run_read(None, 1, "en", {}, call)
    assert result.get("error") and receipt is None


def test_read_round_limit_produces_no_write_and_counts_all_usage(owner, monkeypatch):
    calls = gateway(monkeypatch, lambda payload, n: {"read": {"tool": "schedule"}})
    data = owner.post("/api/chat/send", {"message": "我的日程是什么？", "cabin": "schedule"}).json()
    assert len(calls) == 3
    assert [len(call.get("read_results", [])) for call in calls] == [0, 1, 2]
    message = data["messages"][-1]
    assert "未能完成" in message["content"]["zh"] and not message["action"]
    with db.get_db() as conn:
        assert conn.execute("SELECT SUM(prompt_tokens) FROM llm_ledger WHERE mode='router'").fetchone()[0] == 120


def test_roundtable_accepts_context_and_reads_before_final(owner, monkeypatch):
    seats = ("navi", "tempo", "forge")

    def handle(payload, n):
        assert payload["page_context"] == {"tab": "list", "scope": "unassigned"}
        if n == 1:
            return {"read": {"tool": "tasks", "scope": "unassigned"}}
        assert all(r["project_id"] is None for r in payload["read_results"][0]["records"])
        return {"turns": [{"seat": s, "reply": f"Reviewed by {s}"} for s in seats], "actions": []}

    calls = gateway(monkeypatch, handle)
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        result = llm.try_live_roundtable(conn, uid, seats, "review unassigned tasks", "en", None,
                                         cabin="work", page_context={"tab": "list", "scope": "unassigned"})
    assert len(calls) == 2
    assert result["evidence"] == result["turns"][-1]["evidence"]
    assert [r["seat"] for r in result["turns"]] == list(seats)


def test_second_round_respects_remaining_seat_budget(owner, monkeypatch):
    calls = gateway(monkeypatch, lambda payload, n: {"read": {"tool": "tasks"}})
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        conn.execute("UPDATE personal_agents SET monthly_budget_cny=0.0001 WHERE user_id=? AND slug='forge'", (uid,))
        agent = conn.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug='forge'", (uid,)).fetchone()
        result = llm.try_live_plan(conn, uid, agent, "查看任务", "zh", None)
    assert len(calls) == 1 and not result["plan"]["actions"]
    assert llm.last_call_diagnostic()["reason"] == "agent_budget_cap"


def test_trip_tool_uses_calendar_dates_and_respects_private_packing(app, owner):
    peer = register(app, "packing-peer")
    try:
        uid = peer.get("/api/me").json()["user"]["id"]
        trip = owner.post("/api/projects", {
            "name": "Calendar test", "domain": "trip", "start_date": "2031-04-10", "end_date": "2031-04-15",
            "timezone": "Asia/Tokyo",
        }).json()["id"]
        assert owner.post(f"/api/projects/{trip}/members", {"username": "packing-peer", "role": "viewer"}).status_code == 201
        for scope in ("shared", "personal"):
            assert owner.post(f"/api/trips/{trip}/items", {
                "kind": "checklist", "title": f"Packing {scope}", "packing_scope": scope,
            }).status_code == 201
        flight = owner.post(f"/api/trips/{trip}/items", {
            "kind": "transit", "title": "FUK to HND", "badge": "NH321",
            "day_index": 4, "start_time": "23:30", "end_time": "01:30", "travelers": ["packing-peer"],
        })
        assert flight.status_code == 201, flight.text
        page = {"tab": "overview", "project_id": trip, "traveler": "packing-peer"}
        with db.get_db() as conn:
            conn.execute("UPDATE trip_items SET origin_tz='Asia/Tokyo',dest_tz='Asia/Tokyo',day_offset=1 WHERE id=?",
                         (flight.json()["id"],))
            records = workspace_tools.run_read(conn, uid, "en", page, {"tool": "trip_items"})[0]["records"]
            assert "Packing personal" not in [r["title"] for r in records]
            assert "Packing shared" in [r["title"] for r in records]
            same_day = workspace_tools.run_read(conn, uid, "en", page, {"tool": "trip_items", "date": "2031-04-13"})[0]
        found, = same_day["records"]
        assert (found["date"], found["badge"], found["origin_tz"], found["day_offset"], found["travelers"]) == (
            "2031-04-13", "NH321", "Asia/Tokyo", 1, ["packing-peer"],
        )
    finally:
        peer.close()


def test_malformed_final_after_successful_read_is_truthfully_reported_with_usage(owner, monkeypatch):
    def handle(payload, n):
        return {"read": {"tool": "projects"}} if n == 1 else {"actions": [{"type": "create_task", "title": "bad"}]}

    calls = gateway(monkeypatch, handle)
    result = owner.post("/api/chat/send", {"message": "查一下项目", "cabin": "work"}).json()
    msg = result["messages"][-1]
    assert "未能完成" in msg["content"]["zh"] and not msg["action"] and "项目" in msg["meta"]["citations"][0]
    assert len(calls) == 2


def test_private_itinerary_lookup_with_web_enabled_stays_local_while_flight_status_uses_web():
    assert not llm._use_chat_web("我和 J 乘坐的航班是同一天吗", {}, "roam", True)
    assert llm._use_chat_web("航班今天是否准点？", {}, "roam", True)


def test_debt_tool_reports_exact_pair_and_rechecks_membership(tmp_path, monkeypatch):
    from test_v0171_coop_fixes import _setup
    from server import db as database, workspace_tools

    maya, jo, _ = _setup(tmp_path, monkeypatch)
    lid = maya.post("/api/ledgers", {"name": "Projector", "kind": "debt"}).json()["id"]
    assert maya.post(f"/api/ledgers/{lid}/participants", {"username": "jodemo"}).status_code == 201
    for op, payer, beneficiary, amount in (("expense", "jodemo", "mayademo", 8421.36), ("settlement", "mayademo", "jodemo", 365)):
        result = maya.post(f"/api/ledgers/{lid}/entries", {"entry_type": op, "payer_key": payer, "beneficiaries": [beneficiary],
                          "amount": amount, "currency": "CNY", "split_mode": "reimburse", "title": "Projector"})
        assert result.status_code == 201, result.text
    uid = jo.get("/api/me").json()["user"]["id"]
    with database.get_db() as db:
        def read():
            return workspace_tools.run_read(db, uid, "zh", {"ledger_id": lid}, {"tool": "debt_balances"})[0]["records"]
        pair, = read()
        assert (pair["debtor"], pair["creditor"], pair["outstanding"]) == ("mayademo", "jodemo", 8056.36)
        db.execute("DELETE FROM ledger_participants WHERE ledger_id=? AND user_id=?", (lid, uid))
        assert read() == []

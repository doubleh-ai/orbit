"""Exercise the proposal and approval boundary through the same endpoints as the chat dock."""
import json

from server import db as database, llm
from test_agent_documents import FLIGHT, mock_vision, upload
from test_orbit_api import app, owner
from test_v0171_coop_fixes import _setup


def test_vault_stream_receipt_and_transactional_approval(tmp_path, monkeypatch):
    maya, jo, trip = _setup(tmp_path, monkeypatch)
    doc = upload(jo, trip)
    mock_vision(monkeypatch, [FLIGHT])
    with database.get_db() as db:
        db.execute("UPDATE personal_agents SET autonomy_gear='autopilot' WHERE slug='roam'")
    request = {"message": "看下 J 上传的存根，帮她添加航班", "mode": "router", "cabin": "trips", "project_id": trip,
               "page_context": {"project_id": trip, "tab": "vault", "traveler": "jodemo"}}
    response = maya.post("/api/chat/stream", request)
    assert response.status_code == 200
    packet = next(json.loads(line[6:]) for line in reversed(response.text.splitlines()) if line.startswith("data: "))
    card = packet["messages"][-1]
    assert card["meta"]["evidence"][0]["document_id"] == doc["id"]
    step = card["action"]["steps"][0]
    assert (step["date"], step["travelers"], step["badge"]) == ("2031-04-10", ["jodemo"], "JL123")
    assert maya.post("/api/chat/send", request).json()["messages"][-1]["action"] is None
    url = f"/api/chat/messages/{card['id']}/action"
    assert jo.patch(f"/api/trips/{trip}/documents/{doc['id']}", {"visibility":"private"}).status_code == 200
    assert maya.post(url, {"action":"approve"}).status_code == 409
    assert jo.patch(f"/api/trips/{trip}/documents/{doc['id']}", {"visibility":"shared"}).status_code == 200
    assert maya.post(url, {"action":"approve"}).status_code == 200
    assert maya.post(url, {"action":"approve"}).status_code == 409
    items = [i for i in jo.get("/api/state").json()["trip_items"] if i["badge"] == "JL123"]
    assert len(items) == 1 and items[0]["travelers"] == ["jodemo"] and items[0]["linked_doc"]["id"] == doc["id"]
    assert maya.post("/api/chat/send", request).json()["messages"][-1]["action"] is None


def test_move_task_is_confirmable_reversible_and_checks_both_projects(owner, monkeypatch):
    st = owner.get("/api/state").json()
    target = next(p for p in st["projects"] if p["domain"] == "work" and p["role"] == "owner")
    task = owner.post("/api/tasks", {"project_id": target["id"], "title": "Sort itinerary receipts"}).json()
    assert owner.patch(f"/api/tasks/{task['id']}", {"project_id": None}).status_code == 200
    proposed = {"type":"move_task","task_id":task["id"],"destination_project_id":target["id"]}
    def fake_plan(*args, **kwargs):
        return {"model":"fixture","prompt_tokens":1,"completion_tokens":1,
                "plan":{"reply":"已拟定任务归档提案。","reply_kind":"proposal","actions":[proposed]}}
    monkeypatch.setattr(llm,"try_live_plan",fake_plan)
    def send():
        return owner.post("/api/chat/send",{"cabin":"work","message":"把这个任务移到指定项目",
                          "page_context":{"scope":"unassigned", "task_id":task["id"]}}).json()["messages"][-1]
    with database.get_db() as db:
        db.execute("UPDATE personal_agents SET autonomy_gear='autopilot' WHERE slug='forge'")
    card=send()
    assert card["action"]["steps"][0]["kind"] == "move_task"
    with database.get_db() as db:
        assert db.execute("SELECT project_id FROM tasks WHERE id=?",(task["id"],)).fetchone()[0] is None
    assert owner.post(f"/api/chat/messages/{card['id']}/action",{"action":"approve"}).status_code==200
    with database.get_db() as db:
        assert db.execute("SELECT project_id FROM tasks WHERE id=?",(task["id"],)).fetchone()[0]==target["id"]
    assert owner.post(f"/api/chat/messages/{card['id']}/action",{"action":"dismiss"}).status_code==200
    proposed["destination_project_id"]=9999999
    assert send()["action_results"][0]["status"]=="skipped"
    with database.get_db() as db:
        assert db.execute("SELECT project_id FROM tasks WHERE id=?",(task["id"],)).fetchone()[0] is None


def test_chat_original_archives_in_confirmed_new_trip_only(tmp_path, monkeypatch):
    from test_trip_document_visibility import chat_file, pdf, visible

    maya, jo, existing = _setup(tmp_path, monkeypatch)
    first = chat_file(jo, "personal-photo.pdf")
    monkeypatch.setattr(llm, "try_live_plan", lambda *a, **kw: {
        "model": "fixture", "prompt_tokens": 1, "completion_tokens": 1,
        "plan": {"reply": "我看到了这张照片。", "reply_kind": "chat", "actions": []},
    })
    assert jo.post("/api/chat/send", {"cabin": "trips", "project_id": existing, "message": "看看这张照片",
                                       "attachment_ids": [first["id"]]}).status_code == 200
    assert not visible(jo, existing)
    original = chat_file(jo, "outbound-flight-ticket.pdf",
                         data_base64=pdf("2031-04-11 XV222 ITM 13:55 -> FUK 15:00"))
    monkeypatch.setattr(llm, "try_live_plan", lambda *a, **kw: {
        "model": "fixture", "prompt_tokens": 1, "completion_tokens": 1,
        "plan": {"reply": "确认后录入。", "reply_kind": "proposal", "actions": [
            {"type": "create_trip", "title": "My new trip", "destination": "Hokkaido",
             "start_date": "2031-04-11", "end_date": "2031-04-14", "timezone": "Asia/Tokyo"},
            {"type": "create_trip_item", "trip_id": "new", "kind": "flight", "title": "ITM to FUK",
             "badge": "XV222", "date": "2031-04-11", "start_time": "13:55"},
        ]},
    })
    response = jo.post("/api/chat/send", {"cabin": "trips", "project_id": existing,
                         "message": "从这份机票创建新行程", "attachment_ids": [original["id"]]})
    assert response.status_code == 200, response.text
    card = response.json()["messages"][-1]
    assert not visible(maya, existing) and not visible(jo, existing)
    applied = jo.post(f"/api/chat/messages/{card['id']}/action", {"action": "approve"})
    assert applied.status_code == 200, applied.text
    new_trip = applied.json()["action_results"][0]["id"]
    assert not visible(jo, new_trip)
    dest = f"/api/chat/attachments/{original['id']}/archive-to-trip"
    selection = {"message_id": card["id"], "visibility": "private"}
    assert jo.post(dest, {**selection, "project_id": existing}).status_code == 404
    confirmed = jo.post(dest, {**selection, "project_id": new_trip})
    assert confirmed.status_code == 201, confirmed.text
    assert set(visible(jo, new_trip)) == {"outbound-flight-ticket.pdf"}
    stored = visible(jo, new_trip)["outbound-flight-ticket.pdf"]
    assert stored["visibility"] == "private"
    assert stored["trip_item_ids"] == [applied.json()["action_results"][1]["id"]]
    assert not visible(jo, existing)


def test_undo_restores_absolute_flight_date_after_another_traveler_arrives_earlier(tmp_path, monkeypatch):
    from server import agent_brain, heartbeat
    from test_trip_calendar_dates import add, rows

    maya, jo, trip = _setup(tmp_path, monkeypatch)
    uid = maya.get("/api/me").json()["user"]["id"]
    item = add(maya, trip, badge="QX836", date="2031-04-10", travelers=["mayademo"])
    with database.get_db() as db:
        action = agent_brain.guard_action(db, uid, {"type": "update_trip_item", "item_id": item,
                                          "date": "2031-04-11"}, trip)
        _, reversal = agent_brain.apply_action(db, uid, "roam", action, trip)
    assert rows(maya, trip)[1][item]["date"] == "2031-04-11"
    earlier = add(jo, trip, badge="JL123", date="2031-04-09", travelers=["jodemo"])
    with database.get_db() as db:
        heartbeat.reverse_run_action(db, uid, reversal)
    _, items = rows(maya, trip)
    assert items[item]["date"] == "2031-04-10"
    assert items[earlier]["date"] == "2031-04-09"

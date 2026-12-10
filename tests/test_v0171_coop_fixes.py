"""v0.17.1 regressions: companion flights via chat, private vault files, merging a personal trip into a shared trip."""

from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from server import app as app_mod, db as db_mod, security

PNG_1PX = base64.b64encode(
    bytes.fromhex(
        "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
        "1f15c4890000000d49444154789c6360000002000154a24f3d0000000049454e44ae426082"
    )
).decode()


class _Actor:
    def __init__(self, app, username: str, display_name: str):
        self.client = TestClient(app)
        res = self.client.post(
            "/api/auth/register",
            json={"username": username, "display_name": display_name, "password": "orbit-password-123"},
        )
        assert res.status_code in (200, 201), res.text
        self.csrf = res.json()["csrf"]

    def get(self, path):
        return self.client.get(path)

    def post(self, path, body=None):
        return self.client.post(path, json=body or {}, headers={"X-Orbit-CSRF": self.csrf})

    def patch(self, path, body=None):
        return self.client.patch(path, json=body or {}, headers={"X-Orbit-CSRF": self.csrf})


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ORBIT_DEMO", "1")
    db_mod.init_db()
    security.reset_throttle()
    maya = _Actor(app_mod.app, "mayademo", "maya")
    jo = _Actor(app_mod.app, "jodemo", "J")
    shared = maya.post("/api/projects", {
        "name": "春季同行样例", "domain": "trip", "destination": "札幌", "timezone": "Asia/Tokyo",
        "start_date": "2031-04-10", "end_date": "2031-04-15",
    }).json()["id"]
    assert maya.post(f"/api/projects/{shared}/members", {"username": "jodemo", "role": "editor"}).status_code == 201
    return maya, jo, shared


def test_web_search_grounded_qa_turn_keeps_companion_flight_actions(tmp_path, monkeypatch):
    maya, jo, shared = _setup(tmp_path, monkeypatch)

    def fake_plan(db, uid, agent, prompt, lang, pid, history=None, attachments=None, mode="router", cabin="triage", **kw):
        return {
            "plan": {
                "reply_kind": "grounded_qa",
                "reply": "拟将 Jodemo 的 2 段航班加入共享行程，确认后才会写入。",
                "citations": ["航旅纵横截图"],
                "actions": [
                    {"type": "create_trip_item", "trip_id": shared, "kind": "flight", "title": "西安咸阳 → 青岛胶东",
                     "badge": "ZQ7323", "date": "2031-04-10", "start_time": "18:05", "end_time": "20:20",
                     "origin_tz": "Asia/Shanghai", "dest_tz": "Asia/Shanghai"},
                    {"type": "create_trip_item", "trip_id": shared, "kind": "flight", "title": "长沙黄花 → 西安咸阳",
                     "badge": "ZQ9817", "date": "2031-04-15", "start_time": "21:20", "end_time": "23:25",
                     "origin_tz": "Asia/Shanghai", "dest_tz": "Asia/Shanghai", "travelers": ["jodemo"]},
                ],
            },
            "model": "test-model", "prompt_tokens": 1, "completion_tokens": 1,
        }

    monkeypatch.setattr("server.llm.try_live_plan", fake_plan)
    res = jo.post("/api/chat/send", {"message": "帮我添加Jodemo的机票信息", "mode": "router", "cabin": "trips",
                                      "target": "roam", "web_search": True})
    assert res.status_code == 200, res.text
    last = res.json()["messages"][-1]
    queued = [r for r in last["action_results"] if r["status"] == "queued"]
    assert len(queued) == 2, last["action_results"]

    assert jo.post(f"/api/chat/messages/{last['id']}/action", {"action": "approve"}).status_code == 200
    items = [i for i in maya.get("/api/state").json()["trip_items"] if i["project_id"] == shared and i["kind"] == "transit"]
    by_badge = {i["badge"]: i for i in items}
    assert by_badge["ZQ7323"]["travelers"] == ["jodemo"]  # defaulted to requester in a multi-traveler trip
    assert by_badge["ZQ9817"]["travelers"] == ["jodemo"] and by_badge["ZQ9817"]["day"] == 6
    assert by_badge["ZQ7323"]["assignee"] == "jodemo"


@pytest.mark.parametrize(("upload_options", "flight_travelers", "stay_travelers"), [
    ({}, ["jodemo"], []),
    ({"transit_traveler": "mayademo"}, ["mayademo"], []),
    ({"travelers": []}, [], []),
    ({"travelers": ["mayademo"]}, ["mayademo"], ["mayademo"]),
])
def test_vault_import_assigns_first_flight_without_affecting_shared_stay(
    tmp_path, monkeypatch, upload_options, flight_travelers, stay_travelers,
):
    maya, jo, shared = _setup(tmp_path, monkeypatch)
    drafts = [
        {"kind": "transit", "title_zh": "名古屋中部 → 福冈", "badge": "JL873", "day_index": 2},
        {"kind": "stay", "title_zh": "同行酒店", "day_index": 2, "end_day": 4},
    ]
    monkeypatch.setattr(app_mod, "_parse_trip_file_or_text", lambda *args, **kwargs: (drafts, None, ""))

    upload = jo.post(f"/api/trips/{shared}/documents", {
        "filename": "booking.png", "mime_type": "image/png",
        "data_url": f"data:image/png;base64,{PNG_1PX}", "auto_commit": True, **upload_options,
    })
    assert upload.status_code == 201, upload.text
    committed = set(upload.json()["committed_ids"])
    items = {item["kind"]: item for item in maya.get("/api/state").json()["trip_items"] if item["id"] in committed}
    assert items["transit"]["travelers"] == flight_travelers
    assert items["stay"]["travelers"] == stay_travelers


def test_private_vault_file_hidden_from_companion_and_toggle(tmp_path, monkeypatch):
    maya, jo, shared = _setup(tmp_path, monkeypatch)
    up = jo.post(f"/api/trips/{shared}/documents", {
        "filename": "passport.png", "mime_type": "image/png", "data_url": f"data:image/png;base64,{PNG_1PX}",
        "auto_parse": False, "visibility": "private",
    })
    assert up.status_code == 201, up.text
    doc = up.json()["document"]
    assert doc["visibility"] == "private"
    assert all(d["id"] != doc["id"] for d in maya.get(f"/api/trips/{shared}/hub").json()["documents"])
    assert maya.get(doc["file_url"]).status_code == 404
    assert any(d["id"] == doc["id"] for d in jo.get(f"/api/trips/{shared}/hub").json()["documents"])
    # Only the uploader may flip visibility; then the companion can see and open it.
    assert jo.patch(f"/api/trips/{shared}/documents/{doc['id']}", {"visibility": "shared"}).status_code == 200
    assert any(d["id"] == doc["id"] for d in maya.get(f"/api/trips/{shared}/hub").json()["documents"])
    assert maya.get(doc["file_url"]).status_code == 200
    assert maya.patch(f"/api/trips/{shared}/documents/{doc['id']}", {"visibility": "private"}).status_code == 403


def test_merge_personal_trip_into_shared_trip_as_personal_track(tmp_path, monkeypatch):
    maya, jo, shared = _setup(tmp_path, monkeypatch)
    own = jo.post("/api/projects", {
        "name": "Hokkaido 2026", "domain": "trip", "destination": "Hokkaido", "timezone": "Asia/Tokyo",
        "start_date": "2031-04-10", "end_date": "2031-04-15",
    }).json()["id"]
    for body in (
        {"kind": "transit", "day_index": 2, "badge": "ZQ730", "title_zh": "青岛胶东 TAO → 名古屋中部 NGO",
         "start_time": "09:10", "end_time": "13:30", "origin_tz": "Asia/Shanghai", "dest_tz": "Asia/Tokyo", "travelers": []},
        {"kind": "stay", "day_index": 4, "end_day": 5, "title_zh": "洞爷湖湖之栖", "start_time": "15:00", "end_time": "11:00",
         "travelers": []},
    ):
        assert jo.post(f"/api/trips/{own}/ingest/commit", body).status_code == 201
    up = jo.post(f"/api/trips/{own}/documents", {
        "filename": "ticket.png", "mime_type": "image/png", "data_url": f"data:image/png;base64,{PNG_1PX}", "auto_parse": False,
    })
    assert up.status_code == 201

    # Maya cannot merge J's trip; J can.
    assert maya.post(f"/api/trips/{shared}/merge", {"source_trip_id": own}).status_code in (403, 404)
    res = jo.post(f"/api/trips/{shared}/merge", {"source_trip_id": own, "stays_shared": True})
    assert res.status_code == 200, res.text
    assert res.json()["moved_items"] == 2 and res.json()["moved_documents"] == 1

    st = maya.get("/api/state").json()
    assert all(p["id"] != own for p in jo.get("/api/state").json()["projects"])
    items = {i["badge"] or i["title"]["zh"]: i for i in st["trip_items"] if i["project_id"] == shared and i["kind"] != "checklist"}
    assert items["ZQ730"]["travelers"] == ["jodemo"] and items["ZQ730"]["day"] == 2
    assert items["洞爷湖湖之栖"]["travelers"] == [] and items["洞爷湖湖之栖"]["end_day"] == 5
    assert len(maya.get(f"/api/trips/{shared}/hub").json()["documents"]) == 1

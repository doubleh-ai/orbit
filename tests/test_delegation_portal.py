"""End-to-end tests for dual-track schedule sharing and confirmed task/event delegation."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ORBIT_DEMO", "1")
    for key in ("ORBIT_LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    from server import security
    from server.app import app as application

    security.reset_throttle()
    return application


class Session:
    def __init__(self, app):
        self.c = TestClient(app, base_url="http://localhost")
        self.c.__enter__()
        self.csrf = ""

    def start(self, response):
        assert response.status_code in (200, 201), response.text
        self.csrf = response.json()["csrf"]
        return response.json()

    def h(self):
        return {"X-Orbit-CSRF": self.csrf}

    def get(self, url, **kw):
        return self.c.get(url, **kw)

    def post(self, url, json=None):
        return self.c.post(url, json=json, headers=self.h())

    def put(self, url, json=None):
        return self.c.put(url, json=json, headers=self.h())

    def patch(self, url, json=None):
        return self.c.patch(url, json=json, headers=self.h())

    def delete(self, url):
        return self.c.delete(url, headers=self.h())


def _demo_session(app) -> Session:
    s = Session(app)
    s.start(s.c.post("/api/auth/demo"))
    return s


def test_public_portal_disabled_passcode_and_token_rotation(app):
    host = _demo_session(app)
    state = host.get("/api/state").json()
    settings = state["delegation"]["settings"]
    assert settings["link_enabled"] is False
    token = settings["link_token"]

    guest = TestClient(app, base_url="http://localhost")
    # Disabled by default -> 404
    assert guest.get(f"/api/public/portal/{token}").status_code == 404

    # Enable with passcode
    upd = host.patch("/api/delegation/settings", json={
        "link_enabled": True,
        "passcode": "orbit-2026",
        "allow_view_schedule": True,
        "schedule_detail_tier": "free_busy",
        "include_trips": True,
        "allow_propose": True,
    })
    assert upd.status_code == 200
    assert upd.json()["has_passcode"] is True

    # Without passcode -> locked=True, no schedule leaked
    locked = guest.get(f"/api/public/portal/{token}")
    assert locked.status_code == 200
    assert locked.json()["locked"] is True
    assert "days" not in locked.json()

    # Wrong passcode -> 401
    wrong = guest.get(f"/api/public/portal/{token}", headers={"X-Orbit-Portal-Code": "wrong"})
    assert wrong.status_code == 401

    # Valid passcode -> unlocked free_busy schedule with server-side redaction
    unlocked = guest.get(f"/api/public/portal/{token}", headers={"X-Orbit-Portal-Code": "orbit-2026"})
    assert unlocked.status_code == 200
    body = unlocked.json()
    assert body["locked"] is False
    assert body["permissions"]["schedule_detail_tier"] == "free_busy"
    assert len(body["days"]) == 7
    # Private titles MUST be redacted in free_busy mode
    all_titles = [b["title"]["zh"] for d in body["days"] for b in d["blocks"]]
    assert all_titles and all(t == "忙碌时段" for t in all_titles)
    assert "牙医预约" not in str(body)
    assert "Orbit 数据模型设计" not in str(body)
    # Trips whereabouts exposed at destination/date level only (no packing/items in free_busy)
    assert len(body["trips"]) >= 1
    assert body["trips"][0]["items"] == []
    assert "护照" not in str(body)

    # Upgrade tier to full -> titles and non-packing trip items visible, still no packing checklist
    assert host.patch("/api/delegation/settings", json={"schedule_detail_tier": "full", "clear_passcode": True}).status_code == 200
    full = guest.get(f"/api/public/portal/{token}")
    assert full.status_code == 200
    full_body = full.json()
    assert full_body["locked"] is False
    assert "牙医预约" in str(full_body)
    assert len(full_body["trips"][0]["items"]) > 0
    assert "护照" not in str(full_body)

    # Rotate token -> old token immediately returns 404, new token works
    rot = host.post("/api/delegation/settings/rotate-token")
    assert rot.status_code == 200
    new_token = rot.json()["link_token"]
    assert new_token != token
    assert guest.get(f"/api/public/portal/{token}").status_code == 404
    assert guest.get(f"/api/public/portal/{new_token}").status_code == 200


def test_public_portal_proposals_require_host_confirmation_in_triage(app, monkeypatch):
    from server import schedule
    clock = schedule._local_now
    monkeypatch.setattr(schedule, "_local_now", lambda db, uid: clock(db, uid).replace(hour=8, minute=0))
    host = _demo_session(app)
    state = host.get("/api/state").json()
    today = state["today"]
    token = state["delegation"]["settings"]["link_token"]
    assert host.patch("/api/delegation/settings", json={"link_enabled": True, "allow_propose": True}).status_code == 200

    guest = TestClient(app, base_url="http://localhost")
    initial_tasks = len(state["tasks"])
    initial_blocks = len(state["schedule"])

    # 1. Guest proposes a to-do task
    r_task = guest.post(f"/api/public/portal/{token}/propose", json={
        "kind": "task",
        "proposer_name": "Mia",
        "title": "核对 Q3 合作报价单",
        "priority": "P0",
        "estimate_min": 45,
        "note": "下周二前反馈即可",
    })
    assert r_task.status_code == 201
    task_triage_id = r_task.json()["triage_id"]

    # 2. Guest proposes a time-slotted schedule event
    r_sched = guest.post(f"/api/public/portal/{token}/propose", json={
        "kind": "schedule",
        "proposer_name": "Mia",
        "title": "产品演示对齐",
        "date": today,
        "start": "16:30",
        "end": "17:15",
        "proposer_tz": "Asia/Shanghai",
        "note": "线上会议",
    })
    assert r_sched.status_code == 201
    sched_triage_id = r_sched.json()["triage_id"]

    # Before host confirmation, NEITHER tasks NOR schedule_blocks should have changed
    mid = host.get("/api/state").json()
    assert len(mid["tasks"]) == initial_tasks
    assert len(mid["schedule"]) == initial_blocks
    triage_kinds = {i["id"]: i["kind"] for i in mid["triage"]}
    assert triage_kinds[task_triage_id] == "delegated_task"
    assert triage_kinds[sched_triage_id] == "delegated_schedule"

    # Host approves both in Triage -> now task & schedule block are created
    assert host.post(f"/api/triage/{task_triage_id}/decide", json={"action": "approve"}).status_code == 200
    assert host.post(f"/api/triage/{sched_triage_id}/decide", json={"action": "approve"}).status_code == 200

    after = host.get("/api/state").json()
    assert any(tk["title"]["zh"] == "核对 Q3 合作报价单" and tk["priority"] == "P0" for tk in after["tasks"])
    assert any("产品演示对齐" in blk["title"]["zh"] and blk["start"] == "16:30" and blk["end"] == "17:15" for blk in after["schedule"])

    # Disabling allow_propose blocks further guest proposals with 403
    assert host.patch("/api/delegation/settings", json={"allow_propose": False}).status_code == 200
    blocked = guest.post(f"/api/public/portal/{token}/propose", json={
        "kind": "task",
        "proposer_name": "Mia",
        "title": "不应被接受",
    })
    assert blocked.status_code == 403


def test_peer_member_grants_and_dismissed_proposal(app):
    host = _demo_session(app)
    state = host.get("/api/state").json()
    # Demo workspace seeds Alex -> host grant so shared_with_me is populated out of the box
    assert any(p["username"] == "alex" for p in state["delegation"]["shared_with_me"])
    alex_sched = host.get("/api/delegation/peers/alex/schedule")
    assert alex_sched.status_code == 200
    assert alex_sched.json()["permissions"]["schedule_detail_tier"] == "free_busy"
    assert "伦敦架构评审" not in str(alex_sched.json())

    # Register a brand-new peer user on the same instance (demo mode allows registration via invite or bootstrap)
    from server.db import get_db
    from server import seed
    with get_db() as db:
        seed.new_user(db, "peer_chen", "Chen", "StrongPass123!", locale="zh", home_tz="Asia/Shanghai")
    peer = Session(app)
    peer.start(peer.c.post("/api/auth/login", json={"username": "peer_chen", "password": "StrongPass123!"}))

    # Without grant -> 403 on both schedule view and propose
    assert peer.get("/api/delegation/peers/avery/schedule").status_code == 403
    assert peer.post("/api/delegation/peers/avery/propose", json={"kind": "task", "title": "未经授权"}).status_code == 403

    # Host grants peer_chen full schedule + propose
    g = host.put("/api/delegation/grants/peer_chen", json={
        "allow_view_schedule": True,
        "schedule_detail_tier": "full",
        "include_trips": False,
        "allow_propose": True,
    })
    assert g.status_code == 200

    # Peer can now see full schedule (without trips since include_trips=False) and propose a task
    ps = peer.get("/api/delegation/peers/avery/schedule")
    assert ps.status_code == 200
    assert ps.json()["trips"] == []
    assert "牙医预约" in str(ps.json())

    prop = peer.post("/api/delegation/peers/avery/propose", json={
        "kind": "task",
        "title": "帮我看一下设计稿",
        "priority": "P2",
    })
    assert prop.status_code == 201
    tid = prop.json()["triage_id"]

    # Host dismisses -> task is NOT created
    before_count = len(host.get("/api/state").json()["tasks"])
    assert host.post(f"/api/triage/{tid}/decide", json={"action": "dismiss"}).status_code == 200
    assert len(host.get("/api/state").json()["tasks"]) == before_count

    # Host revokes grant -> peer immediately gets 403 again
    assert host.delete("/api/delegation/grants/peer_chen").status_code == 200
    assert peer.get("/api/delegation/peers/avery/schedule").status_code == 403

"""End-to-end tests for dual-track schedule sharing and confirmed task/event delegation."""

from contextlib import contextmanager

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
    def __init__(self, client):
        self.c = client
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


@contextmanager
def session(app):
    # Each client starts the app scheduler. Stop it before the next test
    # changes ORBIT_DATA_DIR and installs a different clock.
    with TestClient(app, base_url="http://localhost") as client:
        yield Session(client)


@pytest.fixture
def host(app):
    with session(app) as s:
        s.start(s.c.post("/api/auth/demo"))
        yield s


@pytest.fixture
def peer(app):
    with session(app) as s:
        yield s


@pytest.fixture
def calendar_pair(app):
    with session(app) as host, session(app) as peer:
        for client, username in ((host, "calendar_host"), (peer, "calendar_peer")):
            client.start(client.c.post("/api/auth/register", json={
                "username": username, "display_name": username, "password": "orbit-calendar-test",
                "timezone": "Asia/Shanghai",
            }))
        perms = {"allow_view_schedule": True, "allow_propose": True, "schedule_detail_tier": "free_busy",
                 "include_trips": True}
        settings = host.patch("/api/delegation/settings", json={**perms, "link_enabled": True}).json()
        assert host.put("/api/delegation/grants/calendar_peer", json=perms).is_success
        yield host, peer, f"/api/public/portal/{settings['link_token']}"


def test_calendar_reopening_does_not_reactivate_old_read_or_propose_links(app, calendar_pair):
    host, _, old = calendar_pair
    guest = TestClient(app)
    assert guest.get(old).is_success
    settings = "/api/delegation/settings"
    assert host.patch(settings, {"link_enabled": False}).is_success
    assert guest.get(old).status_code == 404
    fresh = host.patch(settings, {"link_enabled": True}).json()["link_token"]
    assert guest.get(old).status_code == 404
    proposal = {"kind": "task", "title": "Review", "proposer_name": "Visitor"}
    assert guest.post(old + "/propose", json=proposal).status_code == 404
    assert guest.get(f"/api/public/portal/{fresh}").is_success
    assert guest.post(f"/api/public/portal/{fresh}/propose", json=proposal).status_code == 201


def test_free_busy_never_substitutes_a_private_trip_title_for_a_missing_destination(app, calendar_pair):
    host, peer, url = calendar_pair
    name = "Private appointment"
    pid = host.post("/api/projects", {"domain": "trip", "name": name, "timezone": "Asia/Tokyo",
                                     "start_date": "2042-04-10", "end_date": "2042-04-13"}).json()["id"]
    for response in (TestClient(app).get(url), peer.get("/api/delegation/peers/calendar_host/schedule")):
        trip = next(t for t in response.json()["trips"] if t["id"] == pid)
        assert name not in response.text and trip["destination"]["zh"] and trip["destination"]["en"]
    host.patch("/api/delegation/settings", {"schedule_detail_tier": "full"})
    assert name in TestClient(app).get(url).text


def test_shared_calendar_slots_and_proposals_preserve_local_date_and_duration(app, calendar_pair):
    host, peer, url = calendar_pair
    guest = TestClient(app)
    peer_url = "/api/delegation/peers/calendar_host/propose"
    body = {"kind": "schedule", "title": "Review", "proposer_name": "Visitor", "date": "2042-01-10",
            "start": "15:30", "end": "16:30", "proposer_tz": "UTC"}
    before = host.get("/api/state").json()["triage"]
    # 23:30 to 00:30 the next day cannot fit a single-day schedule block.
    for resp in (guest.post(url + "/propose", json=body), peer.post(peer_url, body)):
        assert resp.status_code == 422 and resp.json()["detail"] == "proposal-time-window"
    assert host.get("/api/state").json()["triage"] == before
    data = guest.get(url + "?start_date=2042-01-10&guest_tz=America/Los_Angeles").json()
    slot = data["days"][0]["free_slots"][0]
    assert slot["day_delta"] == -1 and slot["viewer_start"] == "17:00"
    proposal = guest.post(url + "/propose", json={**body, "proposer_tz": data["viewer_tz"], "date": "2042-01-09",
                                                  "start": slot["viewer_start"], "end": slot["viewer_end"]})
    receipt = host.post(f"/api/triage/{proposal.json()['triage_id']}/decide", {"action": "approve"}).json()
    assert (receipt["date"], receipt["start"], receipt["end"]) == ("2042-01-10", "09:00", "10:00")
    # A different visitor would see the first available slot end at midnight.
    data = guest.get(url + "?start_date=2042-01-11&guest_tz=America/Sao_Paulo").json()
    assert all(s["viewer_start"] < s["viewer_end"] for s in data["days"][0]["free_slots"])


def test_public_portal_disabled_passcode_and_token_rotation(app, host):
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


def test_public_portal_proposals_require_host_confirmation_in_triage(app, monkeypatch, host):
    from server import schedule
    clock = schedule._local_now
    monkeypatch.setattr(schedule, "_local_now", lambda db, uid: clock(db, uid).replace(hour=8, minute=0))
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


def test_peer_member_grants_and_dismissed_proposal(host, peer):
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

    # The link from an assistant suggestion must still refer to the
    # same grant. A stale link must not disclose any current blocks.
    shared = peer.get("/api/state").json()["delegation"]["shared_with_me"]
    version = next(item["version"] for item in shared if item["username"] == "avery")
    endpoint = "/api/delegation/peers/avery/schedule"
    assert peer.get(endpoint, params={"grant_version": version}).status_code == 200
    changed = peer.get(endpoint, params={"grant_version": "a" * 64})
    assert changed.status_code == 409 and "牙医预约" not in changed.text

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

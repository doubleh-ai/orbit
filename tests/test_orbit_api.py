import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent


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

    def patch(self, url, json=None):
        return self.c.patch(url, json=json, headers=self.h())

    def delete(self, url):
        return self.c.delete(url, headers=self.h())

    def close(self):
        self.c.__exit__(None, None, None)


@pytest.fixture()
def owner(app):
    s = Session(app)
    s.start(s.c.post("/api/auth/demo"))
    yield s
    s.close()


def register(app, name):
    s = Session(app)
    s.start(s.c.post("/api/auth/register", json={"username": name, "password": "correct-horse-1", "display_name": name}))
    return s


def project_ids(state):
    return {p["slug"]: p["id"] for p in state["projects"]}


def test_transit_keeps_ticket_clocks_separate_from_calendar_geometry(owner):
    from server import db, schedule, seed

    uid = owner.get("/api/state").json()["user"]["id"]
    day = "2031-01-12"
    with db.get_db() as conn:
        pid = seed.add_project(conn, uid, "ticket-clocks", "跨时区", "Ticket", "", "", "",
                               domain="trip", tz="Asia/Tokyo", start=day, end="2031-01-13")
        for badge, start, end, offset in (
            ("test1", "20:10", "23:20", 0),
            ("test2", "23:00", "02:00", 1),
            ("test3", "11:15", "", 0),
            ("test4", "10:20", "09:30", 0),
        ):
            seed.add_trip_item(conn, pid, "transit", "东京 → 杭州", "Tokyo → Hangzhou",
                               start=start, end=end, badge=badge, origin_tz="Asia/Tokyo",
                               dest_tz="Asia/Shanghai", offset=offset)
        blocks = {b["badge"]: b for b in schedule.trip_schedule_blocks(conn, uid, day, day, "Asia/Shanghai")}
    assert (blocks["test1"]["start"], blocks["test1"]["end"]) == ("19:10", "23:20")
    assert blocks["test1"]["transit"] == {
        "departure": day + "T20:10+09:00", "arrival": day + "T23:20+08:00",
    }
    assert blocks["test2"]["transit"]["arrival"] == "2031-01-13T02:00+08:00"
    assert blocks["test3"]["transit"]["arrival"] is None
    assert blocks["test4"]["transit"]["arrival"] == day + "T09:30+08:00"


def test_only_versioned_public_bundles_are_immutable():
    import asyncio
    from fastapi import Request, Response
    from server.app import security_headers

    def cache_policy(path, mime, code=200):
        async def respond(_):
            return Response(status_code=code, media_type=mime)

        request = Request({"type": "http", "path": path, "headers": []})
        response = asyncio.run(security_headers(request, respond))
        return response.headers.get("cache-control", "")

    expected = "public, max-age=31536000, immutable"
    assert cache_policy("/assets/index-abc_12XZ.js", "text/javascript") == expected
    assert cache_policy("/assets/index-abc_12XZ.css", "text/css") == expected
    assert cache_policy("/assets/index-abc_12XZ.js", None, 304) == expected
    assert not cache_policy("/assets/index-abc_12XZ.js", "text/html")
    assert not cache_policy("/assets/index-abc_12XZ.js", "text/javascript", 404)
    assert not cache_policy("/assets/index.js", "text/javascript")
    assert not cache_policy("/sw.js", "text/javascript")
    assert cache_policy("/api/assets/index-abc_12XZ.js", "text/javascript") == "no-store"


def test_auth_csrf_and_preferences(owner):
    assert owner.c.post("/api/schedule/reflow").status_code == 403
    assert owner.post("/api/schedule/reflow").status_code == 200
    r = owner.patch("/api/me/preferences", {"locale": "en", "theme": "dark", "focus_dnd": False})
    user = r.json()["user"]
    assert (user["locale"], user["theme"], user["focus_dnd"]) == ("en", "dark", False)
    assert owner.patch("/api/me/preferences", {"locale": "fr"}).status_code == 422
    assert owner.patch("/api/me/preferences", {"admin": True}).status_code == 422


def test_unauthenticated_and_login(app):
    s = Session(app)
    assert s.get("/api/state").status_code == 401
    assert s.c.post("/api/auth/login", json={"username": "nobody", "password": "whatever-123"}).status_code == 401
    register(app, "dana").close()
    ok = s.c.post("/api/auth/login", json={"username": "dana", "password": "correct-horse-1"})
    assert ok.status_code == 200
    bad = s.c.post("/api/auth/login", json={"username": "dana", "password": "wrong-password"})
    assert bad.status_code == 401
    s.close()


def test_privacy_and_project_roles(app, owner):
    st = owner.get("/api/state").json()
    ids = project_ids(st)
    private, shared = ids["prism-v2"], ids["orbit-launch"]
    bob, carol = register(app, "bob"), register(app, "carol")
    # Strangers cannot see or touch any of the owner's projects.
    assert bob.get(f"/api/state?project_id={private}").status_code == 404
    assert {p["slug"] for p in bob.get("/api/state").json()["projects"]} == {"first-project", "life-rhythm"}
    assert bob.post("/api/tasks", {"project_id": private, "title": "x"}).status_code == 404
    # Only the owner may invite; unknown users are rejected.
    assert owner.post(f"/api/projects/{shared}/members", {"username": "ghost", "role": "editor"}).status_code == 404
    assert owner.post(f"/api/projects/{shared}/members", {"username": "bob", "role": "editor"}).status_code == 201
    assert owner.post(f"/api/projects/{shared}/members", {"username": "carol", "role": "viewer"}).status_code == 201
    assert bob.post(f"/api/projects/{shared}/members", {"username": "carol", "role": "editor"}).status_code == 403
    # Editor can write; viewer can read but not write; the private project stays hidden.
    assert bob.post("/api/tasks", {"project_id": shared, "title": "from bob"}).status_code == 201
    assert carol.post("/api/tasks", {"project_id": shared, "title": "nope"}).status_code == 403
    titles = [t["title"]["en"] for t in carol.get("/api/state").json()["tasks"] if t["project_id"] == shared]
    assert "from bob" in titles
    assert bob.get(f"/api/state?project_id={private}").status_code == 404
    # Personal data never leaks through a shared project.
    assert bob.get("/api/state").json()["schedule"] != owner.get("/api/state").json()["schedule"]
    assert all(a["slug"] != "x" for a in carol.get("/api/state").json()["agents"])
    for s in (bob, carol):
        s.close()


def test_task_patch_requires_write_role(app, owner):
    shared = project_ids(owner.get("/api/state").json())["orbit-launch"]
    task = next(t for t in owner.get("/api/state").json()["tasks"] if t["project_id"] == shared and t["status"] == "backlog")
    assert owner.patch(f"/api/tasks/{task['id']}", {"status": "in_progress"}).json()["status"] == "in_progress"
    assert owner.patch(f"/api/tasks/{task['id']}", {"status": "bogus"}).status_code == 422
    eve = register(app, "eve")
    assert eve.patch(f"/api/tasks/{task['id']}", {"status": "done"}).status_code == 404
    eve.close()


def test_triage_approval_side_effects(owner, morning_calendar):
    st = owner.get("/api/state").json()
    actions = {t["kind"]: t for t in st["triage"] if t["tier"] == "action"}
    before = st["capacity"]["planned"]
    owner.post(f"/api/triage/{actions['schedule_proposal']['id']}/decide", {"action": "approve"})
    after = owner.get("/api/state").json()
    assert after["capacity"]["planned"] == before + 1.5
    assert any(b["title"]["en"] == "Write Orbit PRD" for b in after["schedule"])
    owner.post(f"/api/triage/{actions['milestone_approval']['id']}/decide", {"action": "approve"})
    beta = next(t for t in owner.get("/api/state").json()["tasks"] if t["is_milestone"])
    assert beta["due_date"] != "" and len(owner.get("/api/state").json()["triage"]) == len(st["triage"]) - 2
    assert owner.post(f"/api/triage/{actions['milestone_approval']['id']}/decide", {"action": "approve"}).status_code == 404


@pytest.fixture()
def morning_calendar(monkeypatch):
    """Tests that book a slot today must also run after the working day is over."""
    from server import schedule
    clock = schedule._local_now
    monkeypatch.setattr(schedule, "_local_now", lambda db, uid: clock(db, uid).replace(hour=8, minute=0))


def test_reflow_resolves_conflict(owner, morning_calendar):
    st = owner.get("/api/state").json()
    assert any(b["conflict"] for b in st["schedule"])
    result = owner.post("/api/schedule/reflow").json()
    assert result["moved"] and not result["unresolved"]
    after = owner.get("/api/state").json()["schedule"]
    assert not any(b["conflict"] for b in after)
    focus = next(b for b in after if b["title"]["en"] == "Plan project cycle")
    assert focus["start"] == "15:00" and focus["end"] == "16:30"


def test_chat_apply_and_undo(owner):
    shared = project_ids(owner.get("/api/state").json())["orbit-launch"]
    msgs = owner.post("/api/chat/send", {"message": "Plan the launch", "mode": "roundtable", "project_id": shared}).json()["messages"]
    assert {m["speaker"] for m in msgs if m["sender"] == "agent"} >= {"navi", "tempo", "forge"}
    action_msg = next(m for m in msgs if m["action"])
    n = len(owner.get("/api/state").json()["tasks"])
    assert owner.post(f"/api/chat/messages/{action_msg['id']}/action", {"action": "approve"}).json()["action_state"] == "applied"
    assert len(owner.get("/api/state").json()["tasks"]) == n + 1
    assert owner.post(f"/api/chat/messages/{action_msg['id']}/action", {"action": "approve"}).status_code == 409
    assert owner.post(f"/api/chat/messages/{action_msg['id']}/action", {"action": "dismiss"}).json()["action_state"] == "undone"
    assert len(owner.get("/api/state").json()["tasks"]) == n


def test_agents_channels_and_ics(app, owner):
    st = owner.get("/api/state").json()
    agent = st["agents"][0]
    assert owner.patch(f"/api/agents/{agent['id']}", {"autonomy_gear": "autopilot"}).status_code == 200
    assert owner.patch(f"/api/agents/{agent['id']}", {"autonomy_gear": "yolo"}).status_code == 422
    other = register(app, "frank")
    assert other.patch(f"/api/agents/{agent['id']}", {"autonomy_gear": "shadow"}).status_code == 404
    other.close()
    ics = owner.get(st["user"]["ics_path"])
    assert ics.status_code == 200 and ics.headers["content-type"].startswith("text/calendar")
    assert ics.text.startswith("BEGIN:VCALENDAR") and "SUMMARY:Dentist" in ics.text
    assert "SUMMARY:Morning ritual" not in ics.text  # agent duty stays out of the personal calendar
    assert owner.get("/api/calendar/not-a-token.ics").status_code == 404


def test_demo_login_disabled_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ORBIT_DEMO", raising=False)
    from server.app import app as application

    with TestClient(application) as c:
        assert c.post("/api/auth/demo").status_code == 404


def test_no_emoji_in_frontend_sources():
    pattern = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B50\u2B55]")
    offenders = []
    for path in (ROOT / "web" / "src").rglob("*"):
        if path.suffix in {".ts", ".tsx", ".css"} and pattern.search(path.read_text(encoding="utf-8")):
            offenders.append(str(path))
    assert not offenders, offenders


# ---------- areas, timezones and mascots ----------
def test_timezone_helpers_are_dst_aware():
    from datetime import date

    from server import timezones

    assert timezones.valid_tz("Asia/Tokyo") and not timezones.valid_tz("Mars/Base") and not timezones.valid_tz("../etc")
    assert timezones.convert_hhmm("17:00", "Asia/Shanghai", "Europe/London", date(2026, 1, 15)) == ("09:00", 0)
    assert timezones.convert_hhmm("17:00", "Asia/Shanghai", "Europe/London", date(2026, 7, 15)) == ("10:00", 0)
    assert timezones.convert_hhmm("02:00", "Asia/Shanghai", "America/New_York", date(2026, 1, 15)) == ("13:00", -1)
    assert timezones.golden_overlap("Asia/Shanghai", ["Europe/London"], date(2026, 1, 15)) == [{"start": "16:00", "end": "20:30"}]
    assert timezones.golden_overlap("Asia/Shanghai", ["Europe/London"], date(2026, 7, 15)) == [{"start": "15:00", "end": "20:30"}]
    # Shanghai morning is Los Angeles evening: the only shared window is 08:00-12:30 Shanghai time.
    assert timezones.golden_overlap("Asia/Shanghai", ["America/Los_Angeles"], date(2026, 1, 15)) == [{"start": "08:00", "end": "12:30"}]
    assert timezones.golden_overlap("Asia/Shanghai", ["America/New_York", "Europe/London"], date(2026, 1, 15)) == []


def test_timezone_preferences_and_state(owner):
    assert owner.patch("/api/me/preferences", {"home_timezone": "Mars/Base"}).status_code == 422
    assert owner.patch("/api/me/preferences", {"secondary_timezone": "America/New_York"}).json()["user"]["secondary_timezone"] == "America/New_York"
    tz = owner.get("/api/state").json()["timezones"]
    assert tz["home"]["tz"] == "Asia/Shanghai" and tz["secondary"]["tz"] == "America/New_York"
    assert {m["username"] for m in tz["team"]} == {"alex", "lin"}
    assert {m["timezone"]["tz"] for m in tz["team"]} == {"Europe/London", "Asia/Tokyo"}
    assert tz["overlap_team"] and all(w["start"] < w["end"] for w in tz["overlap_team"])
    assert {z["tz"] for z in tz["catalog"]} >= {"Asia/Shanghai", "Europe/London", "America/Los_Angeles"}


def test_five_mascot_seats_and_switching(app, owner):
    st = owner.get("/api/state").json()
    seats = {a["slug"]: a for a in st["agents"]}
    assert {s: a["animal_id"] for s, a in seats.items()} == {
        "navi": "devon", "tempo": "bluegold", "forge": "cheetahcub",
        "roam": "bengal", "iggy": "iggy", "scout": "aby",
    }
    assert all(a["avatar_style"] == "cel" for a in seats.values())
    assert {"schnauzer", "westie"} <= {a["id"] for a in st["mascots"]["animals"]}
    assert {"id": "polarbear", "name": {"zh": "北极熊", "en": "Polar Bear"}} in st["mascots"]["animals"]
    assert [s["id"] for s in st["mascots"]["styles"]] == ["cel"]
    roam = seats["roam"]
    r_iggy = owner.patch(f"/api/agents/{roam['id']}", {"animal_id": "iggy", "avatar_style": "cel"})
    assert r_iggy.status_code == 200 and r_iggy.json()["avatar_url"] == "/companions/cutouts/medallion/bust_cel_iggy.webp"
    for animal in ("snowleopard", "polarbear"):
        r = owner.patch(f"/api/agents/{roam['id']}", {"animal_id": animal, "avatar_style": "cel"})
        assert r.status_code == 200 and r.json()["avatar_url"] == f"/companions/cutouts/medallion/bust_cel_{animal}.webp"
    for animal in ("schnauzer", "westie"):
        r = owner.patch(f"/api/agents/{roam['id']}", {"animal_id": animal})
        assert r.status_code == 200
        assert r.json()["avatar_url"] == f"/companions/cutouts/medallion/bust_cel_{animal}.png"
    assert owner.patch(f"/api/agents/{roam['id']}", {"animal_id": "dragon"}).status_code == 422
    assert owner.patch(f"/api/agents/{roam['id']}", {"avatar_style": "planar"}).status_code == 422
    assert owner.patch(f"/api/agents/{roam['id']}", {"avatar_style": "neon"}).status_code == 422
    assert owner.patch(f"/api/agents/{roam['id']}", {}).status_code == 422


def test_trip_dual_timezone_items_and_roles(app, owner):
    st = owner.get("/api/state").json()
    trip = project_ids(st)["kyoto-winter"]
    items = [i for i in st["trip_items"] if i["project_id"] == trip]
    flight = next(i for i in items if i["kind"] == "transit")
    assert (flight["origin_tz"], flight["dest_tz"]) == ("Asia/Shanghai", "Asia/Tokyo") and flight["duration_min"] == 155
    dinner = next(i for i in items if i["start"] == "19:00")
    assert dinner["home_hint"]["time"] == "18:00" and dinner["home_hint"]["city"] == "SHA"
    assert st["travel_shield"]["project_id"] == trip and st["travel_shield"]["days_until"] == 5
    assert st["travel_shield"]["timezone"] == "Asia/Tokyo"
    bob, carol, eve = register(app, "bob2"), register(app, "carol2"), register(app, "eve2")
    assert owner.post(f"/api/projects/{trip}/members", {"username": "bob2", "role": "editor"}).status_code == 201
    assert owner.post(f"/api/projects/{trip}/members", {"username": "carol2", "role": "viewer"}).status_code == 201
    made = bob.post(f"/api/trips/{trip}/items", {"kind": "checklist", "title": "Bring umbrella"})
    assert made.status_code == 201
    assert bob.patch(f"/api/trips/items/{made.json()['id']}", {"checked": True}).status_code == 200
    got = [i for i in carol.get("/api/state").json()["trip_items"] if i["title"]["en"] == "Bring umbrella"]
    assert got and got[0]["checked"] is True and got[0]["day"] == 0
    assert carol.post(f"/api/trips/{trip}/items", {"kind": "checklist", "title": "nope"}).status_code == 403
    assert carol.patch(f"/api/trips/items/{made.json()['id']}", {"checked": False}).status_code == 403
    assert eve.post(f"/api/trips/{trip}/items", {"kind": "checklist", "title": "nope"}).status_code == 404
    assert eve.patch(f"/api/trips/items/{made.json()['id']}", {"checked": False}).status_code == 404
    work = project_ids(st)["orbit-launch"]
    assert owner.post(f"/api/trips/{work}/items", {"kind": "checklist", "title": "x"}).status_code == 422
    for s in (bob, carol, eve):
        s.close()


def test_project_domains_are_validated(owner):
    ok = owner.post("/api/projects", {"name": "Lisbon", "domain": "trip", "timezone": "Europe/Lisbon",
                                      "start_date": "2027-03-01", "end_date": "2027-03-05", "destination": "Lisbon"})
    assert ok.status_code == 201
    created = next(p for p in owner.get("/api/state").json()["projects"] if p["id"] == ok.json()["id"])
    assert created["domain"] == "trip" and created["timezone"] == "Europe/Lisbon"
    assert owner.post("/api/projects", {"name": "x", "domain": "hobby"}).status_code == 422
    assert owner.post("/api/projects", {"name": "x", "timezone": "Nope/Zone"}).status_code == 422
    assert owner.post("/api/projects", {"name": "x", "start_date": "tomorrow"}).status_code == 422


def test_chat_converts_peer_time_and_undoes(app, monkeypatch, request):
    from server import app as orbit_app

    # Use a Friday with known offsets and a user without the demo's Friday scheduling rule.
    today = "2026-12-11"
    monkeypatch.setattr(orbit_app, "_today", lambda _user: today)
    from datetime import datetime
    monkeypatch.setattr("server.schedule._local_now", lambda *_: datetime.fromisoformat(today + "T08:00:00"))
    session = register(app, "chat-schedule-user")
    request.addfinalizer(session.close)
    existing = session.post("/api/schedule/blocks", {
        "title": "Existing focus block", "date": today, "start": "09:00", "end": "10:00",
    })
    assert existing.status_code == 201, existing.text

    message = "Sync with Alex at 10:00 to review the API"
    sent = session.post("/api/chat/send", {"message": message, "cabin": "schedule"})
    assert sent.status_code == 200, sent.text
    reply = next(m for m in reversed(sent.json()["messages"]) if m["sender"] == "agent")
    assert reply["speaker"] == "tempo"
    assert reply["action"] == {
        "kind": "create_block", "title": message, "date": today, "start": "18:00", "end": "18:45",
        "peer_time": "10:00", "peer_tz": "Europe/London",
    }

    state_url = f"/api/state?schedule_date={today}"
    before = {block["id"]: block for block in session.get(state_url).json()["schedule"]}
    assert existing.json()["id"] in before
    action_url = f"/api/chat/messages/{reply['id']}/action"
    approved = session.post(action_url, {"action": "approve"})
    assert approved.status_code == 200, approved.text
    applied = approved.json()
    assert applied["action_state"] == "applied"
    intent, = applied["ui_intents"]
    block_id = intent["target_id"]
    assert block_id not in before

    after = {block["id"]: block for block in session.get(state_url).json()["schedule"]}
    block = after.pop(block_id)
    assert (block["date"], block["start"], block["end"], block["kind"], block["source"]) == (
        today, "18:00", "18:45", "meeting", "tempo",
    )
    assert block["title"] == {"zh": message, "en": message}
    assert after == before

    dismissed = session.post(action_url, {"action": "dismiss"})
    assert dismissed.status_code == 200, dismissed.text
    assert dismissed.json()["action_state"] == "undone"
    assert {block["id"]: block for block in session.get(state_url).json()["schedule"]} == before


def test_chat_routes_by_cabin_and_applies_trip_items(owner):
    st = owner.get("/api/state").json()
    trip = project_ids(st)["kyoto-winter"]
    msgs = owner.post("/api/chat/send", {"message": "Fushimi Inari at sunrise", "cabin": "trips"}).json()["messages"]
    reply = next(m for m in reversed(msgs) if m["sender"] == "agent")
    assert reply["speaker"] == "roam" and reply["action"] == {"kind": "create_trip_item", "title": "Fushimi Inari at sunrise", "project_id": trip}
    n = len(st["trip_items"])
    owner.post(f"/api/chat/messages/{reply['id']}/action", {"action": "approve"})
    assert len(owner.get("/api/state").json()["trip_items"]) == n + 1
    owner.post(f"/api/chat/messages/{reply['id']}/action", {"action": "dismiss"})
    assert len(owner.get("/api/state").json()["trip_items"]) == n
    forge = owner.post("/api/chat/send", {"message": "Fix the build", "cabin": "work"}).json()["messages"][-1]
    assert forge["speaker"] == "forge"
    round_table = owner.post("/api/chat/send", {"message": "Plan the trip", "cabin": "trips", "mode": "roundtable"}).json()["messages"]
    assert {m["speaker"] for m in round_table[-3:]} == {"navi", "tempo", "roam"}
    life_reply = owner.post("/api/chat/send", {"message": "Keep up my morning run habit", "cabin": "life"}).json()["messages"][-1]
    assert life_reply["speaker"] == "iggy"
    life_rt = owner.post("/api/chat/send", {"message": "Balance habits and rest", "cabin": "life", "mode": "roundtable"}).json()["messages"]
    assert {m["speaker"] for m in life_rt[-3:]} == {"navi", "tempo", "iggy"}


def test_meeting_proposal_approval_adds_meeting_block(owner, morning_calendar):
    st = owner.get("/api/state").json()
    item = next(t for t in st["triage"] if t["kind"] == "meeting_proposal")
    assert "UTC" not in item["title"]["en"] and "18:00" in item["title"]["en"]
    owner.post(f"/api/triage/{item['id']}/decide", {"action": "approve"})
    block = next(b for b in owner.get("/api/state").json()["schedule"] if b["title"]["en"].startswith("Interface sync"))
    assert block["kind"] == "meeting" and (block["start"], block["end"]) == ("18:00", "18:45")


def test_travel_ingest_flights_and_radar(owner):
    st = owner.get("/api/state").json()
    trip = project_ids(st)["kyoto-winter"]

    # Radar detects missing return flight on Kyoto demo trip & returns 5-day forecast
    radar = owner.get(f"/api/trips/{trip}/radar")
    assert radar.status_code == 200
    rdata = radar.json()
    assert len(rdata["weather"]) == 5 and rdata["city"]["en"] == "Kyoto"
    miss = next(a for a in rdata["alerts"] if a["kind"] == "missing_return")
    assert miss["suggested_search"]["origin"] == "KIX" and miss["suggested_search"]["destination"] == "PVG"

    # Flight search returns dual-timezone options + live comparison links
    sr = owner.post(f"/api/trips/{trip}/flights/search", {"origin": "大阪", "destination": "上海"})
    assert sr.status_code == 200
    sdata = sr.json()
    assert sdata["origin"]["code"] == "KIX" and sdata["destination"]["code"] == "PVG"
    assert len(sdata["flights"]) >= 3 and "google.com/travel/flights" in sdata["links"]["google_flights"]

    # Smart booking parse (flight + hotel) and commit
    parsed = owner.post(f"/api/trips/{trip}/ingest/parse", {
        "text": "返程预订确认：NH959 大阪关西 KIX 14:10 → 上海浦东 PVG 16:00 经济舱 23A 行李 23kg"
    })
    assert parsed.status_code == 200
    draft = parsed.json()["draft"]
    assert draft["kind"] == "transit" and draft["badge"] == "NH959"
    assert draft["origin_tz"] == "Asia/Tokyo" and draft["dest_tz"] == "Asia/Shanghai"
    committed = owner.post(f"/api/trips/{trip}/ingest/commit", {
        "kind": draft["kind"], "day_index": draft["day_index"], "badge": draft["badge"],
        "title_zh": draft["title_zh"], "title_en": draft["title_en"],
        "start_time": draft["start_time"], "end_time": draft["end_time"],
        "origin_tz": draft["origin_tz"], "dest_tz": draft["dest_tz"],
        "day_offset": draft["day_offset"], "meta_zh": draft["meta_zh"], "meta_en": draft["meta_en"],
    })
    assert committed.status_code == 201
    # After return flight is added, missing_return alert disappears
    radar2 = owner.get(f"/api/trips/{trip}/radar").json()
    assert not any(a["kind"] == "missing_return" for a in radar2["alerts"])

    hotel = owner.post(f"/api/trips/{trip}/ingest/parse", {"text": "岚山翠岚温泉旅馆 确认号 #SR-702 入住 15:00 退房 11:00 Day 3"}).json()["draft"]
    assert hotel["kind"] == "stay" and hotel["badge"] == "#SR-702" and hotel["day_index"] == 3


def test_chat_travel_flight_search_and_booking_paste(owner):
    msgs = owner.post("/api/chat/send", {"message": "帮我查大阪 KIX 飞上海 PVG 的返程航班", "cabin": "trips"}).json()["messages"]
    reply = next(m for m in reversed(msgs) if m["sender"] == "agent")
    assert reply["speaker"] == "roam" and reply["action"] is None
    assert "参考班次" in reply["content"]["zh"]
    missing = owner.post("/api/chat/send", {"message":"帮我查大阪 KIX 的返程航班","cabin":"trips"}).json()["messages"][-1]
    assert not missing["action"] and "机场" in missing["content"]["zh"]


def test_no_legacy_muliao_copy_in_frontend():
    offenders = []
    for path in (ROOT / "web" / "src").rglob("*"):
        if path.suffix in {".ts", ".tsx"} and "\u5e55\u50da" in path.read_text(encoding="utf-8"):
            offenders.append(str(path))
    assert not offenders, offenders


def test_ui_hygiene_and_css_invariants():
    import importlib.util

    spec = importlib.util.spec_from_file_location("check_ui_hygiene", ROOT / "scripts" / "check_ui_hygiene.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.run_checks() == []


def test_phase2_multistep_manifest_and_finops(owner, morning_calendar):
    st0 = owner.get("/api/state").json()
    tasks0 = len(st0["tasks"])
    blocks0 = len(st0["schedule"])
    ledger0 = len(st0["llm_ledger"])

    msgs = owner.post("/api/chat/send", {"message": "帮我拆解一下京都行前准备清单", "cabin": "work"}).json()["messages"]
    reply = next(m for m in reversed(msgs) if m["sender"] == "agent")
    assert reply["action"]["kind"] == "manifest"
    assert len(reply["action"]["steps"]) >= 3

    applied = owner.post(f"/api/chat/messages/{reply['id']}/action", {"action": "approve"}).json()
    assert applied["action_state"] == "applied"
    st1 = owner.get("/api/state").json()
    assert len(st1["tasks"]) > tasks0
    assert len(st1["schedule"]) > blocks0
    assert len(st1["llm_ledger"]) > ledger0

    undone = owner.post(f"/api/chat/messages/{reply['id']}/action", {"action": "dismiss"}).json()
    assert undone["action_state"] == "undone"
    st2 = owner.get("/api/state").json()
    assert len(st2["tasks"]) == tasks0 and len(st2["schedule"]) == blocks0


def test_phase2_timeboxing_block_edit_and_departure_tz_jump(owner, morning_calendar):
    st = owner.get("/api/state").json()
    todo = next(t for t in st["tasks"] if t["status"] != "done")
    tb = owner.post("/api/schedule/timebox", {"task_id": todo["id"], "duration_min": 60})
    assert tb.status_code == 201
    bid = tb.json()["id"]
    patched = owner.patch(f"/api/schedule/blocks/{bid}", {"start": "11:00", "end": "12:30"})
    assert patched.status_code == 200 and patched.json()["end"] == "12:30"
    assert owner.delete(f"/api/schedule/blocks/{bid}").status_code == 200

    # Departure date of kyoto-winter exposes tz_jump
    kyoto = next(p for p in st["projects"] if p["slug"] == "kyoto-winter")
    dep = owner.get(f"/api/state?schedule_date={kyoto['start_date']}").json()
    assert dep["schedule_date"] == kyoto["start_date"]
    assert dep["tz_jump"] is not None and dep["tz_jump"]["dest_tz"] == "Asia/Tokyo"


def test_phase2_ics_sync_and_public_guest_booking(owner, app, morning_calendar):
    ics_body = (
        "BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\n"
        "DTSTART:20261207T100000\nDTEND:20261207T110000\nSUMMARY:External Sync\n"
        "END:VEVENT\nEND:VCALENDAR"
    )
    res = owner.post("/api/schedule/ics-sync", {"label": "Work ICS", "raw_ics": ics_body})
    assert res.status_code == 200 and res.json()["imported"] >= 1

    link = owner.post("/api/schedule/booking-links", {"title_en": "1:1 Coffee", "duration_min": 30})
    assert link.status_code == 201
    token = link.json()["token"]

    # Unauthenticated guest can inspect slots and book one
    with TestClient(app, base_url="http://localhost") as guest:
        pub = guest.get(f"/api/public/meet/{token}")
        assert pub.status_code == 200
        slots = pub.json()["slots"]
        assert len(slots) > 0
        picked = slots[0]
        booked = guest.post(
            f"/api/public/meet/{token}/book",
            json={"guest_name": "Ken", "slot_start": picked["host_start"], "guest_tz": "Europe/London"},
        )
        assert booked.status_code == 201
    assert any("Ken" in b["title"]["en"] for b in owner.get("/api/state").json()["triage"])


def test_phase2_trip_route_map_and_fx_ledger(owner):
    st = owner.get("/api/state").json()
    trip = project_ids(st)["kyoto-winter"]

    rm = owner.get(f"/api/trips/{trip}/route-map")
    assert rm.status_code == 200
    rm_data = rm.json()
    assert len(rm_data["stops"]) >= 2
    assert all("local_address" in s for s in rm_data["stops"])

    added = owner.post(f"/api/trips/{trip}/expenses", {"title": "Kaiseki Dinner", "amount": 20000, "currency": "JPY", "payer": "avery"})
    assert added.status_code == 201
    st2 = owner.get("/api/state").json()
    summary = st2["trip_expenses"][str(trip)]
    assert summary["total_cny"] > 0 and any(i["title"]["en"] == "Kaiseki Dinner" for i in summary["items"])
    assert owner.delete(f"/api/trips/{trip}/expenses/{added.json()['id']}").status_code == 200


def test_phase2_life_vault_passport_radar_bridge_and_rituals(owner):
    st = owner.get("/api/state").json()
    trip = project_ids(st)["kyoto-winter"]

    # Seeded passport (< 180d) triggers cross-cabin radar alert
    radar1 = owner.get(f"/api/trips/{trip}/radar").json()
    assert any(a["kind"] == "passport_expiry" for a in radar1["alerts"])

    passport = next(v for v in st["life_vault"] if v["kind"] == "document" and "Passport" in v["title"]["en"])
    assert owner.patch(f"/api/life/vault/{passport['id']}", {"renew_days": 3650}).status_code == 200
    radar2 = owner.get(f"/api/trips/{trip}/radar").json()
    assert not any(a["kind"] == "passport_expiry" for a in radar2["alerts"])

    # Create & delete custom vault item
    nv = owner.post("/api/life/vault", {"title": "Dentist Checkup", "kind": "routine", "expiry_date": "2027-06-01"})
    assert nv.status_code == 201
    assert owner.delete(f"/api/life/vault/{nv.json()['id']}").status_code == 200

    # Rituals + Prism Bridge + Notification test briefing
    todo = next(t for t in st["tasks"] if t["status"] != "done")
    assert owner.post("/api/rituals/kickoff", {"task_ids": [todo["id"]], "capacity_hours": 5.0}).status_code == 200
    assert owner.post("/api/rituals/shutdown", {"note": "Clean close"}).status_code == 200
    pr = owner.post("/api/bridge/prism/demo-sync")
    assert pr.status_code == 201
    nb = owner.post("/api/notifications/test-briefing")
    assert nb.status_code == 200 and "results" in nb.json()


def test_production_bootstrap_invite_gate_and_ops_console(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ORBIT_DEMO", "0")
    monkeypatch.setenv("ORBIT_OPS_TOKEN", "ops-secret-token-123456")
    from server import security
    from server.app import app as prod_app

    security.reset_throttle()
    ops_h = {"X-Orbit-Ops-Token": "ops-secret-token-123456"}
    ops_mut = {"X-Orbit-Ops-Token": "ops-secret-token-123456", "X-Orbit-Ops-Action": "1"}

    with TestClient(prod_app, base_url="http://localhost") as c:
        # Empty production DB is in bootstrap mode
        h0 = c.get("/api/health").json()
        assert h0["demo"] is False and h0["bootstrap"] is True and h0["registration_mode"] == "bootstrap"

        # Ops endpoints reject missing or invalid token
        assert c.get("/api/ops/state").status_code == 403
        assert c.get("/api/ops/state", headers={"X-Orbit-Ops-Token": "wrong"}).status_code == 403
        assert c.get("/api/ops/state", headers=ops_h).status_code == 200
        # Mutation without X-Orbit-Ops-Action is rejected
        assert c.post("/api/ops/invites", json={"label": "friend"}, headers=ops_h).status_code == 403

        # First user claims ownership and auto-locks registration to invite_only
        r1 = c.post("/api/auth/register", json={"username": "founder", "password": "correct-horse-1", "display_name": "Founder"})
        assert r1.status_code == 200
        h1 = c.get("/api/health").json()
        assert h1["bootstrap"] is False and h1["registration_mode"] == "invite_only"

        # Second uninvited signup is blocked
        assert c.post("/api/auth/register", json={"username": "stranger", "password": "correct-horse-1"}).status_code == 403

        # Ops generates single-use invite code
        inv = c.post("/api/ops/invites", json={"label": "Travel buddy", "max_uses": 1, "expires_days": 7}, headers=ops_mut)
        assert inv.status_code == 201
        code = inv.json()["code"]

        # Invited user registers successfully
        with TestClient(prod_app, base_url="http://localhost") as guest:
            r2 = guest.post("/api/auth/register", json={"username": "buddy", "password": "correct-horse-1", "invite_code": code})
            assert r2.status_code == 200
            assert guest.get("/api/state").status_code == 200

            # Exhausted invite code is rejected
            assert c.post("/api/auth/register", json={"username": "third", "password": "correct-horse-1", "invite_code": code}).status_code == 403

            # Disabling buddy from Ops immediately invalidates their active session
            st = c.get("/api/ops/state", headers=ops_h).json()
            buddy_id = next(u["id"] for u in st["users"] if u["username"] == "buddy")
            founder_id = next(u["id"] for u in st["users"] if u["username"] == "founder")
            assert c.patch(f"/api/ops/users/{founder_id}", json={"is_active": False}, headers=ops_mut).status_code == 422
            assert c.patch(f"/api/ops/users/{buddy_id}", json={"is_active": False}, headers=ops_mut).status_code == 200
            assert guest.get("/api/state").status_code == 401
            assert guest.post("/api/auth/login", json={"username": "buddy", "password": "correct-horse-1"}).status_code == 403

        # Ops LLM settings, Bridge Key rotation, and Online SQLite Hot Backup
        assert c.patch("/api/ops/settings", json={"llm_provider": "deepseek", "llm_api_key": "sk-test-1234567890", "global_monthly_budget_cny": 88}, headers=ops_mut).status_code == 200
        st2 = c.get("/api/ops/state", headers=ops_h).json()
        assert st2["llm"]["has_api_key"] is True and "sk-test" not in st2["llm"]["masked_api_key"]

        rot = c.post("/api/ops/rotate-bridge-key", json={}, headers=ops_mut)
        assert rot.status_code == 200
        bkey = rot.json()["bridge_key"]
        br = c.post("/api/bridge/prism", json={"kind": "macro_event", "title_zh": "测试联调"}, headers={"X-Orbit-Bridge-Key": bkey})
        assert br.status_code == 201

        bak = c.get("/api/ops/backup.db", headers=ops_h)
        assert bak.status_code == 200 and bak.content.startswith(b"SQLite format 3\x00")


def test_smart_llm_proxy_routing_and_gemini_normalization(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ORBIT_LLM_PROXY", "http://localhost:7890")
    monkeypatch.setenv("ORBIT_LLM_API_KEY", "environment-key")
    from server import db as orbit_db, ops

    orbit_db.init_db()
    with orbit_db.get_db() as conn:
        ops.set_setting(conn, "llm_provider", "gemini")
        ops.set_setting(conn, "llm_base_url", "https://generativelanguage.googleapis.com/v1beta")
        ops.set_setting(conn, "llm_api_key", "saved-gateway-key")
        ops.set_setting(conn, "llm_model", "saved-gateway-model")
        cfg = ops.get_llm_config(conn)
        assert (cfg["api_key"], cfg["model"]) == ("saved-gateway-key", "saved-gateway-model")
        assert cfg["base_url"] == "https://generativelanguage.googleapis.com/v1beta/openai"
        assert cfg["effective_proxy"] == "http://localhost:7890"

    assert ops._is_domestic_host("https://api.deepseek.com/v1/models") is True
    assert ops._is_domestic_host("https://api.minimaxi.com/v1/chat/completions") is True
    assert ops._is_domestic_host("https://api.openai.com/v1/models") is False
    assert ops._is_domestic_host("https://generativelanguage.googleapis.com/v1beta/openai/models") is False


@pytest.mark.parametrize(("environment", "expected"), [
    ({"DEEPSEEK_API_KEY": "deepseek-key"}, ("deepseek", "https://api.deepseek.com/v1", "deepseek-key", "deepseek-chat")),
    ({"OPENAI_API_KEY": "openai-key", "GEMINI_API_KEY": "gemini-key"},
     ("openai-compatible", "https://api.openai.com/v1", "openai-key", "gpt-6.3-astra")),
    ({"ORBIT_LLM_API_KEY": "orbit-key", "GEMINI_API_KEY": "gemini-key"},
     ("openai-compatible", "https://api.openai.com/v1", "orbit-key", "gpt-6.3-astra")),
    ({"ORBIT_LLM_PROVIDER": "gemini", "OPENAI_API_KEY": "openai-key", "GEMINI_API_KEY": "gemini-key"},
     ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-key", "gemini-2.5-flash")),
    ({"ORBIT_LLM_BASE_URL": "https://generativelanguage.googleapis.com/v1beta", "OPENAI_API_KEY": "openai-key"},
     ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "", "gemini-2.5-flash")),
    ({"ORBIT_LLM_BASE_URL": "https://example.org/v1", "ORBIT_LLM_PROVIDER": "deepseek", "DEEPSEEK_API_KEY": "deepseek-key"},
     ("deepseek", "https://example.org/v1", "", "deepseek-chat")),
    ({"ORBIT_LLM_BASE_URL": "http://api.deepseek.com/v1", "ORBIT_LLM_PROVIDER": "deepseek", "DEEPSEEK_API_KEY": "deepseek-key"},
     ("deepseek", "http://api.deepseek.com/v1", "", "deepseek-chat")),
    ({"ORBIT_LLM_BASE_URL": "https://api.deepseek.com/v1", "DEEPSEEK_API_KEY": "deepseek-key"},
     ("deepseek", "https://api.deepseek.com/v1", "deepseek-key", "deepseek-chat")),
    ({"DEEPSEEK_API_KEY": "deepseek-key", "ORBIT_LLM_MODEL": "configured-model"},
     ("deepseek", "https://api.deepseek.com/v1", "deepseek-key", "configured-model")),
])
def test_llm_key_alias_matches_route(monkeypatch, environment, expected):
    from server import ops

    for name in ("ORBIT_LLM_BASE_URL", "ORBIT_LLM_PROVIDER", "ORBIT_LLM_MODEL", "ORBIT_LLM_API_KEY",
                 "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    config = ops.get_llm_config()
    assert (config["provider"], config["base_url"], config["api_key"], config["model"]) == expected


def test_state_refresh_during_a_concurrent_edit(owner, monkeypatch):
    import sqlite3

    from server import db, schedule

    original_focus_summary = schedule.focus_summary
    attempts = []

    def concurrent_edit(*args, **kwargs):
        with db.get_db() as other:
            other.execute("PRAGMA busy_timeout=0")
            try:
                other.execute("UPDATE users SET theme='dark' WHERE username='avery'")
            except sqlite3.OperationalError as exc:
                assert exc.sqlite_errorcode == sqlite3.SQLITE_BUSY
                attempts.append("waiting")
            else:
                attempts.append("committed")
        return original_focus_summary(*args, **kwargs)

    monkeypatch.setattr(schedule, "focus_summary", concurrent_edit)
    assert owner.get("/api/state").status_code == 200
    assert len(attempts) == 1
    if attempts == ["waiting"]:
        assert owner.patch("/api/me/preferences", {"theme": "dark"}).status_code == 200
    assert owner.get("/api/state").json()["user"]["theme"] == "dark"

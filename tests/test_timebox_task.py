"""Automatic task placement is idempotent per user, task and calendar day."""

from concurrent.futures import ThreadPoolExecutor

from server import db, seed
from test_orbit_api import app, owner, project_ids  # noqa: F401
from test_wave2_work_schedule import _created, _ok, _task, member  # noqa: F401


TIMEBOX = "/api/schedule/timebox"
DAY = "2032-03-10"


def test_concurrent_automatic_placement_uses_estimate_once(owner):
    url, tid = _task(owner)
    _ok(owner.patch(url, {"estimate_min": 90}))
    payload = {"task_id": tid, "date": DAY, "start": "", "end": ""}
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: _created(owner.post(TIMEBOX, payload)), range(2)))
    created, reused = sorted(results, key=lambda block: block["reused"])
    assert created == {"id": created["id"], "date": DAY, "start": "09:00", "end": "10:30", "reused": False}
    assert reused == {**created, "reused": True}
    assert _created(owner.post(TIMEBOX, payload)) == reused
    assert _ok(owner.get(f"{url}/details"))["task"]["status"] == "in_progress"
    blocks = _ok(owner.get(f"/api/schedule/week?start_date={DAY}"))["days"][0]["blocks"]
    assert [b["id"] for b in blocks if b["task_id"] == tid] == [created["id"]]


def test_timebox_respects_google_busy_window_for_automatic_and_manual_placement(owner, monkeypatch):
    user = _ok(owner.get("/api/state"))["user"]
    url, tid = _task(owner)
    _ok(owner.patch(url, {"estimate_min": 90}))

    def busy_minutes(db, uid, day, zone):
        if (uid, day, zone) == (user["id"], DAY, user["home_timezone"]):
            return [(9 * 60, 10 * 60 + 30)]
        return []

    monkeypatch.setattr("server.google_link.private_minutes", lambda *args: (busy_minutes(*args), []))
    payload = {"task_id": tid, "date": DAY}
    block = _created(owner.post(TIMEBOX, payload))
    assert (block["start"], block["end"], block["reused"]) == ("10:30", "12:00", False)
    assert owner.post(TIMEBOX, {**payload, "start": "09:15", "end": "10:15"}).status_code == 409
    assert _created(owner.post(TIMEBOX, payload)) == {**block, "reused": True}
    blocks = _ok(owner.get(f"/api/schedule/week?start_date={DAY}"))["days"][0]["blocks"]
    assert [b["id"] for b in blocks if b["task_id"] == tid] == [block["id"]]


def test_quick_shift_checks_conflict_and_version_without_shortening_the_block(owner, monkeypatch):
    zone = _ok(owner.get("/api/state"))["user"]["home_timezone"]
    original = {"date": DAY, "start": "09:00", "end": "09:20"}
    block = _created(owner.post("/api/schedule/blocks", {**original, "title": "Quick check"}))
    path = f"/api/schedule/blocks/{block['id']}"
    later = {"start": "09:30", "end": "09:50", "previous_slot": {**original, "timezone": zone}}
    busy = [(9 * 60 + 45, 10 * 60)]
    monkeypatch.setattr("server.google_link.private_minutes", lambda *args: (busy, []))
    assert owner.patch(path, later).json()["detail"] == "occupied"
    busy.clear()
    assert owner.patch(path, later).status_code == 200
    assert owner.patch(path, later).json()["detail"] == "changed"
    blocks = _ok(owner.get(f"/api/schedule/week?start_date={DAY}"))["days"][0]["blocks"]
    current, = [b for b in blocks if b["id"] == block["id"]]
    assert (current["start"], current["end"]) == ("09:30", "09:50")


def test_automatic_placement_follows_moved_blocks_and_allows_another_day(owner):
    url, tid = _task(owner)
    _ok(owner.patch(url, {"estimate_min": 45}))
    payload = {"task_id": tid, "date": DAY}
    block = _created(owner.post("/api/schedule/blocks", {
        **payload, "start": "13:00", "end": "14:00", "title": "Review",
    }))
    other = "2032-03-11"
    _ok(owner.patch(f"/api/schedule/blocks/{block['id']}", {"date": other, "start": "13:30"}))
    assert _created(owner.post(TIMEBOX, {**payload, "date": other})) == {
        "id": block["id"], "date": other, "start": "13:30", "end": "14:00", "reused": True,
    }
    # An explicitly supplied 60 must override the estimate even though 60 is the schema default.
    new = _created(owner.post(TIMEBOX, {**payload, "duration_min": 60}))
    assert not new["reused"] and new["id"] != block["id"]
    assert (new["start"], new["end"]) == ("09:00", "10:00")
    _ok(owner.delete(f"/api/schedule/blocks/{new['id']}"))
    fresh = _created(owner.post(TIMEBOX, payload))
    assert not fresh["reused"] and fresh["id"] != new["id"] and fresh["end"] == "09:45"


def test_explicit_placement_can_add_another_slot_but_cannot_overlap_or_reopen(owner):
    url, tid = _task(owner)
    payload = {"task_id": tid, "date": DAY}
    first = _created(owner.post(TIMEBOX, payload))
    manual = {**payload, "start": "14:00", "end": "14:30"}
    second = _created(owner.post(TIMEBOX, manual))
    assert not second["reused"] and second["id"] != first["id"]
    assert _created(owner.post(TIMEBOX, payload)) == {**first, "reused": True}
    assert owner.post(TIMEBOX, manual).status_code == 409
    assert owner.post(TIMEBOX, {**payload, "start": "15:00"}).status_code == 422
    _ok(owner.patch(url, {"status": "done"}))
    assert owner.post(TIMEBOX, {**payload, "date": "2032-03-11"}).status_code == 409
    assert owner.post(TIMEBOX, {**payload, "start": "15:00", "end": "15:30"}).status_code == 409
    assert _ok(owner.get(f"{url}/details"))["task"]["status"] == "done"


def test_reuse_does_not_charge_capacity_again_or_place_in_the_past(owner):
    _, tid = _task(owner)
    uid = _ok(owner.get("/api/state"))["user"]["id"]
    with db.get_db() as conn:
        conn.execute("UPDATE users SET daily_capacity_hours=1 WHERE id=?", (uid,))
    payload = {"task_id": tid, "date": DAY, "duration_min": 60}
    full = _created(owner.post(TIMEBOX, payload))
    assert _created(owner.post(TIMEBOX, payload)) == {**full, "reused": True}
    assert owner.post(TIMEBOX, {**payload, "start": "16:00", "end": "16:15"}).status_code == 409
    past = {**payload, "date": "2020-01-01"}
    assert owner.post(TIMEBOX, past).status_code == 409
    _ok(owner.patch(f"/api/schedule/blocks/{full['id']}", {"date": past["date"]}))
    assert _created(owner.post(TIMEBOX, past)) == {**full, "date": past["date"], "reused": True}
    assert owner.post(TIMEBOX, {**past, "start": "16:00", "end": "16:15"}).status_code == 409


def test_reuse_checks_access_and_only_matches_personal_human_blocks(owner, member):
    state = _ok(owner.get("/api/state"))
    pid = project_ids(state)["orbit-launch"]
    url, tid = _task(owner, project_id=pid)
    payload = {"task_id": tid, "date": DAY}
    members = f"/api/projects/{pid}/members"
    _created(owner.post(members, {"username": "wave2-member", "role": "viewer"}))
    private = _created(member.post(TIMEBOX, payload))
    assert _created(member.post(TIMEBOX, payload)) == {**private, "reused": True}
    assert _ok(owner.get(f"{url}/details"))["task"]["status"] == "backlog"
    with db.get_db() as conn:
        agent = seed.add_block(conn, state["user"]["id"], DAY, "08:00", "08:30", "准备", "Prepare",
                               "agent", "agent_duty", task_id=tid)
    mine = _created(owner.post(TIMEBOX, payload))
    assert not mine["reused"] and mine["id"] not in (private["id"], agent)
    assert _created(owner.post(TIMEBOX, payload)) == {**mine, "reused": True}
    def next_block(client):
        return next(task for task in _ok(client.get("/api/state"))["tasks"] if task["id"] == tid).get("next_block")

    # The next appointment is personal, even on a shared task and when another day is open.
    for client, expected in ((member, private), (owner, mine)):
        assert next_block(client) == {k: expected[k] for k in ("id", "date", "start", "end")}
    later = _created(owner.post(TIMEBOX, {**payload, "date": "2032-03-11"}))
    assert next_block(owner)["id"] == mine["id"]
    _ok(owner.delete(f"/api/schedule/blocks/{mine['id']}"))
    assert next_block(owner)["id"] == later["id"]
    _ok(owner.delete(f"/api/schedule/blocks/{later['id']}"))
    assert next_block(owner) is None
    assert next_block(member)["id"] == private["id"]
    _ok(owner.delete(f"{members}/wave2-member"))
    assert member.post(TIMEBOX, payload).status_code == 404

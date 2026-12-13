"""Trip imports and collaborative editing should never silently replace another person's data."""

from test_v0171_coop_fixes import _setup


def leg(actor, pid, **changes):
    data = {"kind": "transit", "date": "2031-04-10", "badge": "NH959", "title_zh": "KIX → PVG",
            "origin_tz": "Asia/Tokyo", "dest_tz": "Asia/Shanghai", "start_time": "10:00",
            "end_time": "12:30", "travelers": ["mayademo"]}
    return actor.post(f"/api/trips/{pid}/ingest/commit", {**data, **changes})


def test_no_estimated_order_and_no_duplicate_or_passenger_mixup(tmp_path, monkeypatch):
    a, b, pid = _setup(tmp_path, monkeypatch)
    assert a.post(f"/api/trips/{pid}/flights/search", {"origin":"KIX", "destination":"KIX"}).status_code == 422
    reference = a.post(f"/api/trips/{pid}/flights/search", {"origin": "KIX", "destination": "PVG"}).json()
    assert reference["flights"] and not any(f["verified_booking"] for f in reference["flights"])
    assert leg(a, pid, badge="DIRECT-AM").status_code == 422
    first = leg(a, pid).json()["id"]
    assert leg(a, pid, badge="NH 959").json()["id"] == first
    assert leg(b, pid, travelers=["jodemo"]).json()["id"] != first
    assert leg(a, pid, date="2031-04-11").json()["id"] != first


def test_shared_trip_edit_compares_versions_and_warns_only_affected_people(tmp_path, monkeypatch):
    a, b, pid = _setup(tmp_path, monkeypatch)
    iid = leg(a, pid).json()["id"]
    state = a.get("/api/state").json()
    version = next(i["version"] for i in state["trip_items"] if i["id"] == iid)
    trip_version = next(p["version"] for p in state["projects"] if p["id"] == pid)
    path = f"/api/trips/items/{iid}"
    assert b.patch(path, {"start_time": "11:30", "base_version":version}).status_code == 200
    assert a.patch(path, {"end_time": "14:30", "base_version":version}).status_code == 409
    assert "trip_change" in a.get("/api/state").text
    assert "trip_change" not in b.get("/api/state").text
    assert a.patch(path, {"start_time": "12:00"}).status_code == 200
    from server.db import get_db
    with get_db() as db:
        pending = db.execute("SELECT * FROM triage_items WHERE project_id=? AND kind='trip_change' AND status='pending'",
                             (pid,)).fetchall()
        assert len(pending) == 1 and "12:00" in pending[0]["bullets_json"]
    assert a.patch(f"/api/projects/{pid}", {"name":"First edit", "base_version":trip_version}).status_code == 200
    assert b.patch(f"/api/projects/{pid}", {"name":"Second edit", "base_version":trip_version}).status_code == 409


def test_memo_and_todo_on_two_devices_within_one_second(tmp_path, monkeypatch):
    a, b, pid = _setup(tmp_path, monkeypatch)
    path = f"/api/trips/{pid}"
    assert a.post(path + "/todos", {"title":"Check in"}).status_code == 201
    hub = a.get(path + "/hub").json()
    todo = hub["todos"][0]
    edit = {"base_version":todo["version"], "done":True}
    assert a.patch(path + f"/todos/{todo['id']}", edit).status_code == 200
    assert b.patch(path + f"/todos/{todo['id']}", edit).status_code == 409
    def memo(actor, text):
        return actor.client.put(path + "/memo", json={"base_version":hub["memo"]["version"], "body_md":text},
                                headers={"X-Orbit-CSRF":actor.csrf})
    assert memo(a, "meet outside").status_code == 200
    assert memo(b, "meet inside").status_code == 409
    assert b.get(path + "/hub").json()["memo"]["body_md"] == "meet outside"

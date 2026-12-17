"""A saved local trip decision must outlive the Google check, not copy its result."""
from datetime import date, timedelta
import json
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from server import seed
from server.db import get_db, init_db
from test_google_workspace import client, connect  # noqa: F401


def _read(device, base):
    return device.get(base).raise_for_status().json()["watches"][0]


def _checked_connection(device, occupied):
    day = (date.today() + timedelta(days=5)).isoformat()
    trip = device.post("/api/projects", json={
        "name": "Connection", "domain": "trip", "destination": "Kyoto",
        "start_date": day, "end_date": day, "timezone": "Asia/Tokyo",
    }).raise_for_status().json()["id"]
    with get_db() as db:
        flight = seed.add_trip_item(db, trip, "transit", "抵达", "Arrival", 1, "11:00", "15:40",
                                    "Asia/Shanghai", "Asia/Tokyo", badge="QA812")
        train = seed.add_trip_item(db, trip, "transit", "列车", "Train", 1, "17:00", "17:45",
                                   "Asia/Tokyo", "Asia/Tokyo")
    base = f"/api/trips/{trip}/watches"
    setup = {"arrival_item_id": flight, "connection_item_id": train, "buffer_min": 50}
    watch_id = device.post(base, json=setup).raise_for_status().json()["id"]
    path = f"{base}/{watch_id}"
    initial = _read(device, base)
    device.put(path + "/arrival", json={
        "version": initial["version"], "source_version": initial["arrival"]["version"],
        "report_kind": "estimate", "arrival_local": day + "T17:10",
    }).raise_for_status()
    changed = _read(device, base)
    assert changed["connection_state"] == "missed"
    # The demo primary calendar is occupied 19:00–19:30.
    start, end = ("18:30", "19:15") if occupied else ("19:45", "20:30")
    device.put(path + "/option", json={
        "version": changed["version"], "connection_version": changed["connection"]["version"],
        "departure_local": day + "T" + start, "arrival_local": day + "T" + end,
    }).raise_for_status()
    assert _read(device, base)["proposal"]["conflict"]["google"] is None
    query = {"day": day, "zone": "Asia/Tokyo"}
    connect(device, "busy", lifetime="session")
    device.post("/api/google/day", json=query).raise_for_status()
    view = _read(device, base)
    assert view["proposal"]["conflict"]["google"] is occupied
    action = {"version": view["version"], "operation_id": uuid4().hex, "target": view["proposal"]["version"]}
    return base, path, query, action


@pytest.mark.parametrize("occupied", [True, False])
@pytest.mark.parametrize("change", ["remove", "pause"])
def test_same_busy_answer_after_a_new_grant_still_requires_review(client, occupied, change):
    base, path, query, old = _checked_connection(client, occupied)
    # A routine refresh with no change to the check or grant is not a new decision.
    client.post("/api/google/day", json=query).raise_for_status()
    assert _read(client, base)["proposal"]["version"] == old["target"]
    client.post("/api/google/manage", json={"kind": "busy", "action": change}).raise_for_status()
    assert _read(client, base)["proposal"]["conflict"]["google"] is None
    if change == "pause":
        client.post("/api/google/manage", json={"kind": "busy", "action": "resume"}).raise_for_status()
    else:
        connect(client, "busy", lifetime="session")
    client.post("/api/google/day", json=query).raise_for_status()
    current = _read(client, base)
    assert current["proposal"]["conflict"]["google"] is occupied
    rejected = client.post(path + "/apply", json=old)
    assert rejected.status_code == 409 and rejected.json()["detail"] == "watch_stale"
    assert current["proposal"]["version"] != old["target"]
    assert _read(client, base)["applied"] is None
    fresh = dict(old, target=current["proposal"]["version"], operation_id=uuid4().hex)
    client.post(path + "/apply", json=fresh).raise_for_status()


def _receipt_flags(view):
    return [view[key].get("conflict", {}).get("google") for key in ("applied", "last_receipt")]


@pytest.mark.parametrize("occupied", [True, False])
@pytest.mark.parametrize("legacy", [False, True])
def test_session_busy_does_not_escape_into_trip_receipts(client, occupied, legacy):
    base, path, _, action = _checked_connection(client, occupied)
    first = client.post(path + "/apply", json=action).raise_for_status().json()
    assert first["id"] == action["operation_id"]
    if legacy:
        # Simulate a pre-upgrade receipt in the middle of an active installation.
        with get_db() as db:
            row = db.execute("SELECT result_json FROM trip_watch_receipts WHERE operation_id=?",
                             (action["operation_id"],)).fetchone()
            saved = json.loads(row[0])
            saved.setdefault("conflict", {})["google"] = occupied
            db.execute("UPDATE trip_watch_receipts SET result_json=? WHERE operation_id=?",
                       (json.dumps(saved), action["operation_id"]))
    with TestClient(client.app, base_url="http://localhost") as peer:
        peer.headers["X-Orbit-CSRF"] = peer.post("/api/auth/demo").json()["csrf"]
        assert peer.get("/api/me").json()["user"]["id"] == client.get("/api/me").json()["user"]["id"]
        assert not peer.get("/api/google/status").json()["grants"]
        second = _read(peer, base)
        assert second["existing_conflict"]["google"] is None
        other_flags = _receipt_flags(second)
    client.post("/api/google/manage", json={"kind": "busy", "action": "remove"}).raise_for_status()
    removed = _read(client, base)
    assert removed["existing_conflict"]["google"] is None
    replay = client.post(path + "/apply", json=action).raise_for_status().json()
    observed = {
        "other_session": other_flags, "after_remove": _receipt_flags(removed),
        "replay": [replay.get("conflict", {}).get("google")],
    }
    if legacy:
        init_db()
        init_db()  # Upgrade can run repeatedly without changing decisions.
    with get_db() as db:
        raw = db.execute("SELECT result_json FROM trip_watch_receipts WHERE operation_id=?",
                         (action["operation_id"],)).fetchone()[0]
    assert set(json.loads(raw)["conflict"]) == {"local_known", "local_min"}
    assert json.loads(raw) == first == replay
    observed["original"] = [first["conflict"].get("google")]
    assert all(v is None for flags in observed.values() for v in flags), observed
    assert replay["id"] == first["id"] and replay["after"] == first["after"]
    undo = {"version": removed["version"], "operation_id": uuid4().hex, "target": first["id"]}
    client.post(path + "/undo", json=undo).raise_for_status()
    assert _read(client, base)["applied"] is None

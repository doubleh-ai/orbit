"""A lost reply must never duplicate a trip item or restore revoked access."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

from server import db
from test_resumable_upload import _drop_response
from test_v0171_coop_fixes import _setup


STATUS = "/api/creation-receipts/status"


@pytest.fixture(params=["checklist", "activity", "todo"])
def trip(request, tmp_path, monkeypatch):
    owner, member, pid = _setup(tmp_path, monkeypatch)
    kind = request.param
    body = {
        "checklist": {"kind": "checklist", "title": "Travel adapter", "packing_scope": "personal"},
        "activity": {"kind": "activity", "title": "Meet by the pier", "day_index": 2, "start_time": "10:45"},
        "todo": {"title": "Reserve ferry", "stage": "booking", "assignee": "J", "note": "Afternoon return"},
    }[kind]
    body["request_id"] = uuid4().hex
    path = f"/api/trips/{pid}/" + ("todos" if kind == "todo" else "items")
    try:
        yield owner, member, pid, path, body
    finally:
        member.client.close()
        owner.client.close()


def records(body):
    # Each test starts with two new accounts and one empty trip.
    with db.get_db() as conn:
        sql = "SELECT id FROM trip_items" if "kind" in body else "SELECT id FROM trip_todos"
        return {row["id"] for row in conn.execute(sql)}


def post(actor, path, data, code=200):
    response = actor.post(path, data)
    assert response.status_code == code, response.text
    return response.json()


def delete(actor, path):
    response = actor.client.delete(path, headers={"X-Orbit-CSRF": actor.csrf})
    assert response.status_code == 200, response.text
    return response.json()


def test_concurrent_submit_and_deliberate_repeat(trip):
    _, actor, _, path, body = trip
    gate = Barrier(3)

    def submit(_):
        gate.wait(timeout=5)
        return post(actor, path, body, 201)["id"]

    with ThreadPoolExecutor(max_workers=3) as pool:
        saved, *retries = pool.map(submit, range(3))
    assert retries == [saved, saved]
    assert records(body) == {saved}
    another = post(actor, path, dict(body, request_id=uuid4().hex), 201)["id"]
    assert another != saved and records(body) == {saved, another}


def test_lost_response_and_deleted_record(trip):
    _, actor, pid, path, body = trip
    ref = {"request_id": body["request_id"]}
    assert post(actor, STATUS, ref) == {"status": "unknown"}
    assert post(actor, path + "/receipt", body) is None
    assert not records(body)

    _drop_response(actor, "POST", path, {"X-Orbit-CSRF": actor.csrf, "Content-Type": "application/json"},
                   json.dumps(body).encode())
    saved, = records(body)
    revision = actor.get("/api/state").json()["revision"]
    replay = post(actor, path + "/receipt", dict(reversed(list(body.items()))))
    assert replay["id"] == saved
    assert post(actor, path, body, 201) == replay
    result = actor.post(STATUS, ref)
    assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
    assert result.json() == {
        "status": "saved", "id": saved, "project_id": pid, "kind": "tripItem" if "kind" in body else "tripTodo",
        "title": {"zh": body["title"], "en": body["title"]},
    }
    assert actor.get("/api/state").json()["revision"] == revision
    assert records(body) == {saved}

    target = "/api/trips/items" if "kind" in body else path
    trash = delete(actor, f"{target}/{saved}")
    for url in (path + "/receipt", path):
        assert post(actor, url, body, 409)["detail"] == "record moved or removed"
    assert post(actor, STATUS, ref) == {"status": "removed"}
    assert not records(body)
    post(actor, f"/api/trash/{trash['trash_id']}/restore", {})
    assert post(actor, path + "/receipt", body)["id"] == saved
    assert post(actor, path, body, 201)["id"] == saved
    assert records(body) == {saved}


def test_request_binds_contents_action_and_trip(trip):
    _, actor, pid, path, body = trip
    post(actor, path + "/receipt", {"title": "No key"}, 422)
    post(actor, path, dict(body, request_id="bad"), 422)
    saved = post(actor, path, body, 201)["id"]
    other = post(actor, "/api/projects", {"name": "Other journey", "domain": "trip"}, 201)["id"]
    change = ({"packing_scope": "shared"} if body.get("kind") == "checklist" else
              {"start_time": "11:00"} if body.get("kind") == "activity" else {"assignee": "Maya"})
    alternate = "todos" if "kind" in body else "items"
    for suffix in ("", "/receipt"):
        post(actor, path + suffix, {**body, **change}, 409)
        post(actor, path.replace(f"/{pid}/", f"/{other}/") + suffix, body, 409)
        post(actor, f"/api/trips/{pid}/{alternate}" + suffix,
             {"title": body["title"], "request_id": body["request_id"]}, 409)
    assert post(actor, path + "/receipt", body)["id"] == saved
    assert records(body) == {saved}


def test_permissions_precede_lookup_and_replay(trip):
    owner, member, pid, path, body = trip
    ref = {"request_id": body["request_id"]}
    first = post(member, path, body, 201)["id"]
    assert post(owner, STATUS, ref) == {"status": "unknown"}
    assert post(owner, path + "/receipt", body) is None
    if body.get("packing_scope") == "personal":
        assert all(item["id"] != first for item in owner.get("/api/state").json()["trip_items"])
    second = post(owner, path, body, 201)["id"]
    assert first != second
    assert post(member, STATUS, ref)["id"] == first
    assert post(owner, STATUS, ref)["id"] == second

    members = f"/api/projects/{pid}/members"
    delete(owner, members + "/jodemo")
    for code in (404, 403):
        if code == 403:
            post(owner, members, {"username": "jodemo", "role": "viewer"}, 201)
        for url in (path + "/receipt", path):
            post(member, url, body, code)
            post(member, url, dict(body, title="Changed"), code)
        assert body["title"] not in str(post(member, STATUS, ref, code))
        assert post(owner, path + "/receipt", body)["id"] == second
    assert records(body) == {first, second}


def test_receipt_failure_rolls_back_trip_write(trip):
    _, actor, _, path, body = trip
    with db.get_db() as conn:
        conn.execute("CREATE TRIGGER reject_receipt BEFORE INSERT ON creation_receipts "
                     "BEGIN SELECT RAISE(ABORT, 'receipt failed'); END")
    with pytest.raises(sqlite3.IntegrityError, match="receipt failed"):
        actor.post(path, body)
    assert not records(body)
    assert post(actor, path + "/receipt", body) is None
    assert post(actor, STATUS, {"request_id": body["request_id"]}) == {"status": "unknown"}

"""Lost write responses must not create a second appointment, task detail or public URL."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

from server import db, llm
from test_calendar_coverage import TODAY, check, connect, unchecked
from test_orbit_api import app, owner  # noqa: F401
from test_wave2_work_schedule import _task, member  # noqa: F401


def parallel(client, path, data):
    gate = Barrier(3)

    def post(_):
        gate.wait(timeout=5)
        return client.post(path, data).raise_for_status().json()

    with ThreadPoolExecutor(max_workers=3) as pool:
        return list(pool.map(post, range(3)))


def status(client, data):
    return client.post("/api/creation-receipts/status", {"request_id": data["request_id"]})


@pytest.mark.parametrize("part,field", [("subtasks", "title"), ("comments", "body")])
def test_detail_replay_requires_same_request_scope_and_active_row(owner, member, part, field):
    url, tid = _task(owner)
    other, _ = _task(owner)
    path = f"{url}/{part}"
    data = {field: "private test marker", "request_id": uuid4().hex}
    assert owner.post(path + "/receipt", data).raise_for_status().json() is None
    first, second, third = parallel(owner, path, data)
    assert first == second == third and "request_id" not in first
    assert owner.get(url + "/details").json()[part] == [first]
    assert owner.post(path + "/receipt", data).json() == first
    summary = status(owner, data).json()
    assert summary["id"] == tid and summary["kind"] == "task" and data[field] not in str(summary)
    assert status(member, data).json()["status"] == "unknown"
    assert member.post(path + "/receipt", data).status_code == 404
    assert owner.post(other + "/" + part, data).status_code == 409
    assert owner.post(path, {**data, field: "changed"}).status_code == 409
    assert owner.post(path, {**data, "request_id": uuid4().hex}).json()["id"] != first["id"]
    if part == "subtasks":
        owner.patch(path + "/" + first["id"], {"done": True}).raise_for_status()
        assert owner.post(path, data).json()["done"] is True
    owner.delete(path + "/" + first["id"]).raise_for_status()
    assert status(owner, data).json()["status"] == "removed"
    for suffix in ("", "/receipt"):
        assert owner.post(path + suffix, data).status_code == 409
    assert len(owner.get(url + "/details").json()[part]) == 1


def test_breakdown_checks_before_provider_and_keeps_empty_batches(owner, monkeypatch):
    url, tid = _task(owner)
    path = url + "/ai-subtasks"
    data = {"request_id": uuid4().hex}
    calls = []
    monkeypatch.setattr(llm, "try_live_subtasks", lambda *_: calls.append(True))
    assert owner.post(path + "/receipt", data).raise_for_status().json() is None
    first, second, third = parallel(owner, path, data)
    assert first == second == third and first["subtasks"] and len(calls) == 1
    assert owner.post(path + "/receipt", data).json() == first
    assert status(owner, data).json()["id"] == tid
    repeat = {"request_id": uuid4().hex}
    assert not owner.post(path, repeat).json()["subtasks"]
    owner.delete(url + "/subtasks/" + first["subtasks"][0]["id"]).raise_for_status()
    assert owner.post(path, data).status_code == 409
    assert status(owner, data).json()["status"] == "removed"
    assert not owner.post(path, repeat).json()["subtasks"]
    assert len(calls) == 2


def test_timebox_replay_returns_current_time_without_rescheduling(owner):
    url, tid = _task(owner)
    path = "/api/schedule/timebox"
    data = dict(task_id=tid, date=TODAY, start="10:00", end="10:30", request_id=uuid4().hex)
    connect(owner)
    unchecked(owner.post(path, data))
    assert owner.post(path + "/receipt", data).raise_for_status().json() is None
    check(owner)
    rows = parallel(owner, path, data)
    assert len({r["id"] for r in rows}) == 1 and sum(r["reused"] for r in rows) == 2
    bid = rows[0]["id"]
    assert owner.post(path, {**data, "duration_min": 60}).status_code == 409
    assert owner.post(path, {**data, "request_id": uuid4().hex}).status_code == 409
    assert owner.post(path, {**data, "request_id": uuid4().hex, "start": "10:30", "end": "11:00"}).json()["id"] != bid
    auto = dict(task_id=tid, date=TODAY, request_id=uuid4().hex)
    assert owner.post(path, auto).json()["id"] == bid
    assert owner.post(path, {**auto, "duration_min": 60}).status_code == 409
    with db.get_db() as conn:
        conn.execute("UPDATE schedule_blocks SET start_time='11:00',end_time='11:30' WHERE id=?", (bid,))
        conn.execute("UPDATE tasks SET status='done' WHERE id=?", (tid,))
    for submitted in (data, auto):
        for suffix in ("", "/receipt"):
            assert owner.post(path + suffix, submitted).json() == dict(
                id=bid, date=TODAY, start="11:00", end="11:30", reused=True)
        assert status(owner, submitted).json()["kind"] == "block"
    with db.get_db() as conn:
        conn.execute("UPDATE schedule_blocks SET task_id=NULL WHERE id=?", (bid,))
    assert owner.post(path, data).status_code == 409
    assert status(owner, data).json()["status"] == "removed"


def test_booking_receipt_does_not_create_or_reopen_links(owner):
    path = "/api/schedule/booking-links"
    data = dict(target_date=TODAY, request_id=uuid4().hex)
    assert owner.post(path + "/receipt", data).raise_for_status().json() is None
    row, *copies = parallel(owner, path, data)
    assert copies == [row, row] and owner.post(path + "/receipt", data).json() == row
    summary = status(owner, data).json()
    assert summary["status"] == "saved" and row["token"] not in str(summary)
    assert owner.post(path, {**data, "request_id": uuid4().hex}).json()["token"] != row["token"]
    with db.get_db() as conn:
        conn.execute("UPDATE booking_links SET active=0 WHERE token=?", (row["token"],))
    assert owner.post(path, data).status_code == 409
    assert status(owner, data).json()["status"] == "removed"


def test_viewer_can_plan_privately_but_cannot_replay_private_notes(owner, member):
    url, tid = _task(owner)
    pid = owner.get(url + "/details").json()["task"]["project_id"]
    uid = member.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        conn.execute("INSERT INTO project_members(project_id,user_id,role,joined_at) VALUES(?,?,'editor',1)", (pid, uid))
    comment = dict(request_id=uuid4().hex, body="private note", expected_project_id=pid)
    path = url + "/comments"
    assert member.post(path, {**comment, "expected_project_id": pid+1}).status_code == 409
    member.post(path, comment).raise_for_status()
    with db.get_db() as conn:
        conn.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?", (pid, uid))
    assert member.post(path + "/receipt", comment).status_code == 403
    assert status(member, comment).status_code == 403
    box = dict(request_id=uuid4().hex, task_id=tid, date=TODAY, start="11:00", end="11:30")
    member.post("/api/schedule/timebox", box).raise_for_status()
    assert status(member, box).json()["status"] == "saved"
    with db.get_db() as conn:
        conn.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (pid, uid))
    assert status(member, box).status_code == 404
    assert member.post("/api/schedule/timebox/receipt", box).status_code == 404


def test_detail_receipt_and_row_are_atomic(owner):
    url, _ = _task(owner)
    data = dict(request_id=uuid4().hex, title="receipt storage error")
    with db.get_db() as conn:
        conn.execute("CREATE TRIGGER fail_save BEFORE INSERT ON creation_receipts "
                     "BEGIN SELECT RAISE(ABORT, 'receipt failure'); END")
    try:
        with pytest.raises(sqlite3.IntegrityError, match="receipt failure"):
            owner.post(url + "/subtasks", data)
    finally:
        with db.get_db() as conn:
            conn.execute("DROP TRIGGER fail_save")
    assert owner.get(url + "/details").json()["subtasks"] == []
    assert status(owner, data).json()["status"] == "unknown"

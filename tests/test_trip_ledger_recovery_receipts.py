"""Undoing a trip deletion must not replay booking imports or reminders."""
from uuid import uuid4

import pytest

from server import agent_brain, db as db_mod, heartbeat, trip_notifications
from test_booking_recovery import recent, status
from test_booking_review_stage import confirm, local_only as local_only, stage
from test_trip_notifications import add_leg, instant
from test_v0171_coop_fixes import _setup


@pytest.fixture
def trip(tmp_path, monkeypatch):
    owner, member, pid = _setup(tmp_path, monkeypatch)
    try:
        yield owner, member, pid
    finally:
        owner.client.close()
        member.client.close()


def undo(actor, path):
    deletion = actor.client.delete(path, headers={"X-Orbit-CSRF": actor.csrf})
    assert deletion.status_code == 200, deletion.text
    result = actor.post(f"/api/trash/{deletion.json()['trash_id']}/restore")
    assert result.status_code == 200, result.text
    return result.json()["restored_id"]


def test_old_import_retry_still_points_to_the_same_items(trip):
    owner, member, pid = trip
    url = f"/api/trips/{pid}/ingest/commit-batch"
    body = {"items": [{"kind": "activity", "title_zh": "Coffee", "date": "2031-04-13", "start_time": "17:00"}],
            "request_id": uuid4().hex}
    first = owner.post(url, body)
    assert first.status_code == 201, first.text
    assert undo(owner, f"/api/projects/{pid}") == pid
    assert member.post(url, body).status_code in (403, 404)
    assert owner.post(url, body).json()["ids"] == first.json()["ids"]
    assert owner.post(url, dict(body, items=[dict(body["items"][0], title_zh="Tea")])).status_code == 409
    with db_mod.get_db() as db:
        assert db.execute("SELECT count(*) FROM trip_items WHERE project_id=?", (pid,)).fetchone()[0] == 1


def test_private_file_receipt_remains_bound_to_importer_and_requires_access(trip, local_only):
    owner, member, pid = trip
    key, sid = uuid4().hex, stage(member, pid)
    saved = confirm(member, pid, sid, [], key).json()
    original = recent(member, pid)
    assert len(original) == 1
    assert undo(owner, f"/api/projects/{pid}") == pid
    assert recent(owner, pid) == []
    assert status(owner, pid, key) == {"status": "unknown"}
    assert member.get(f"/api/trips/{pid}/ingest/recent").status_code == 404
    assert owner.post(f"/api/projects/{pid}/members", {"username": "jodemo", "role": "editor"}).status_code == 201
    assert recent(member, pid) == original
    assert confirm(member, pid, sid, [], key).json() == saved


@pytest.mark.parametrize("path", ["trip", "leg", "navi"])
def test_undo_does_not_send_same_departure_twice(trip, path):
    owner, _, pid = trip
    with db_mod.get_db() as db:
        uid = db.execute("SELECT owner_id FROM projects WHERE id=?", (pid,)).fetchone()[0]
        db.execute("INSERT INTO push_subscriptions(user_id,endpoint,p256dh,auth,created_at,last_used_at) "
                   "VALUES (?,'orbit-direct://mayademo','','',1,1)", (uid,))
        iid = add_leg(db, pid, "PVG → NRT", "09:00", "13:00")
    now = instant("01:00", "2031-04-10")
    assert trip_notifications.deliver_due(uid, now) == 1
    if path == "navi":
        with db_mod.get_db() as db:
            action = {"type": "delete_trip_item", "item_id": iid, "title": "Delete flight"}
            _, reversal = agent_brain.apply_action(db, uid, "navi", action, pid)
            run = heartbeat.record_autopilot_run(db, uid, "navi", "autopilot", "auto_delete_trip_item",
                                                "Delete flight", "Delete flight", undo_payload=reversal)
            assert "_reminders" not in run["undo_payload"]
            heartbeat.undo_autopilot_run(db, uid, run["id"])
    else:
        undo(owner, f"/api/projects/{pid}" if path == "trip" else f"/api/trips/items/{iid}")
    assert trip_notifications.deliver_due(uid, now) == 0
    assert trip_notifications.deliver_due(uid, instant("04:00", "2031-04-10")) == 1


def test_pending_delivery_resumes_for_current_members_only(trip, monkeypatch):
    owner, _, pid = trip
    with db_mod.get_db() as db:
        members = dict(db.execute("SELECT role,user_id FROM project_members WHERE project_id=?", (pid,)))
        for role, uid in members.items():
            db.execute("INSERT INTO push_subscriptions(user_id,endpoint,p256dh,auth,created_at,last_used_at) "
                       "VALUES (?,?,'','',1,1)", (uid, f"orbit-direct://{role}"))
        add_leg(db, pid, "PVG → NRT", "09:00", "13:00")
    now = instant("01:00", "2031-04-10")
    with monkeypatch.context() as patch:
        patch.setattr(trip_notifications, "_deliver_claimed", lambda *args: False)
        for uid in members.values():
            assert trip_notifications.deliver_due(uid, now) == 0
    undo(owner, f"/api/projects/{pid}")
    with db_mod.get_db() as db:
        targets = db.execute("SELECT user_id,status FROM trip_notification_targets").fetchall()
        assert [tuple(t) for t in targets] == [(members["owner"], "pending")]
    assert trip_notifications.deliver_due(members["owner"], now) == 1
    assert trip_notifications.deliver_due(members["owner"], now) == 0
    assert trip_notifications.deliver_due(members["editor"], now) == 0

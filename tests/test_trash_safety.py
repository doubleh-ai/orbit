"""Destructive actions are limited to the user's reviewed, still visible trash."""

import pytest

from server import db as database, seed, trash
from test_v0171_coop_fixes import _setup


@pytest.fixture
def people(tmp_path, monkeypatch):
    a, b, _ = _setup(tmp_path, monkeypatch)
    with database.get_db() as db:
        uid, other = (db.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()[0]
                      for name in ("mayademo", "jodemo"))
    return a, b, uid, other


def insert(uid, cabin="work", age=0, kind="task", n=1):
    with database.get_db() as db:
        for i in range(n):
            tid = trash.archive_item(db, user_id=uid, cabin=cabin, entity_kind=kind, original_id=i,
                                     title_zh=f"Review {i}", payload={"note": "private contents"})
        if age:
            db.execute("UPDATE trash_items SET deleted_at=deleted_at-? WHERE id=?", (age, tid))
        return tid


def headers(actor, version=None):
    return {"X-Orbit-CSRF": actor.csrf, **({"X-Orbit-Expected": version} if version else {})}


def listing(actor):
    result = actor.get("/api/trash")
    assert result.status_code == 200 and "private contents" not in result.text
    return result.json()


def test_unknown_cabin_and_unreviewed_deletes_never_clear_trash(people):
    a, _, uid, _ = people
    tid = insert(uid)
    for path in ("?cabin=typo", "?cabin=", "", f"/{tid}"):
        response = a.client.delete("/api/trash" + path, headers=headers(a))
        assert response.status_code in (412, 422, 428)
    assert listing(a)["total"] == 1


def test_scope_exactly_matches_visible_list_including_oldest_items(people):
    a, b, uid, other = people
    insert(uid, "work", n=202)
    hidden = insert(uid, "trips", kind="trip_item_version")
    insert(other)
    first = listing(a)
    assert len(first["items"]) == first["total"] == 202
    assert first["items"][-1]["title"]["zh"] == "Review 0"
    version = first["versions"]["work"]
    assert b.client.delete("/api/trash?cabin=work", headers=headers(b, version)).status_code == 412
    assert a.client.delete("/api/trash", headers=headers(a, version)).status_code == 412
    insert(uid, "ledger")
    assert a.client.delete("/api/trash?cabin=work", headers=headers(a, version)).json()["removed"] == 202
    assert listing(a)["total"] == listing(b)["total"] == 1
    assert a.client.delete("/api/trash", headers=headers(a, listing(a)["versions"]["all"])).json()["removed"] == 1
    with database.get_db() as db:
        assert db.execute("SELECT 1 FROM trash_items WHERE id=?", (hidden,)).fetchone()


def test_same_count_replacement_and_changed_single_reject_stale_confirmation(people):
    a, b, uid, _ = people
    tid = insert(uid)
    old = listing(a)
    row = old["items"][0]
    path = f"/api/trash/{tid}"
    assert b.client.delete(path, headers=headers(b, row["version"])).status_code == 404
    with database.get_db() as db:
        db.execute("UPDATE trash_items SET entity_kind='trip_attachment_recovery' WHERE id=?", (tid,))
    assert a.client.delete(path, headers=headers(a, row["version"])).status_code == 412
    assert a.client.delete(path, headers=headers(a, listing(a)["items"][0]["version"])).status_code == 200
    insert(uid)
    assert a.client.delete("/api/trash", headers=headers(a, old["versions"]["all"])).status_code == 412
    assert listing(a)["total"] == 1


def test_retention_rechecks_expiry_and_global_scope_at_commit(people, monkeypatch):
    a, _, uid, _ = people
    now = trash._now()
    monkeypatch.setattr(trash, "_now", lambda: now)
    insert(uid, age=8 * 86400)
    insert(uid, "trips", age=7 * 86400 - 1)
    body = {"retention_days": 7}
    assert a.patch("/api/trash/settings", body).status_code == 428
    assert a.patch("/api/me/preferences", {"trash_retention_days": 7}).status_code == 409
    review = a.get("/api/trash?cabin=work").json()["retention_options"]["7"]
    assert review["expires_now"] == 1
    now += 1
    def shorten(option):
        return a.client.patch("/api/trash/settings", json=body, headers=headers(a, option["version"]))
    assert shorten(review).status_code == 412
    changed = listing(a)
    assert changed["retention_days"] == 30 and changed["total"] == 2
    latest = changed["retention_options"]["7"]
    assert latest["expires_now"] == 2
    insert(uid, "life")
    assert shorten(latest).status_code == 412
    result = shorten(listing(a)["retention_options"]["7"])
    assert result.status_code == 200 and result.json()["total"] == 1
    assert listing(a)["items"][0]["days_left"] == 7


def test_extending_retention_does_not_resurrect_expired_rows(people):
    a, _, uid, _ = people
    tid = insert(uid)
    with database.get_db() as db:
        db.execute("UPDATE trash_items SET purge_after=1 WHERE id=?", (tid,))
    assert a.patch("/api/trash/settings", {"retention_days": 90}).status_code == 200
    assert listing(a)["items"] == []


def test_restore_schedule_checks_current_membership_and_recomputes_conflicts(people):
    a, b, _, other = people
    day = "2031-06-01"
    project = a.post("/api/projects", {"name": "Edited since", "domain": "work"}).json()["id"]
    assert a.post(f"/api/projects/{project}/members", {"username": "jodemo", "role": "editor"}).status_code == 201
    tid = a.post("/api/tasks", {"project_id": project, "title": "Draft"}).json()["id"]
    bid = b.post("/api/schedule/blocks", {
        "date": day, "title": "Review", "start": "13:00", "end": "14:00", "task_id": tid,
    }).json()["id"]
    rid = b.client.delete(f"/api/schedule/blocks/{bid}", headers=headers(b)).json()["trash_id"]
    with database.get_db() as db:
        seed.add_block(db, other, day, "13:30", "14:30", "Call", "Call", "human", "meeting")
        version = db.execute("SELECT members_version FROM projects WHERE id=?", (project,)).fetchone()[0]
    assert a.client.delete(f"/api/projects/{project}/members/jodemo",
                           params={"members_version": version}, headers=headers(a)).status_code == 200
    reply = b.post(f"/api/trash/{rid}/restore").json()
    assert reply["date"] == day and reply["restored_id"] == bid
    event = next(row for row in b.get(f"/api/state?schedule_date={day}").json()["schedule"] if row["id"] == bid)
    assert event["conflict"]
    assert event["task_id"] is None


def test_restore_external_calendar_updates_all_affected_days(people):
    a, _, uid, _ = people
    with database.get_db() as db:
        sid = db.execute("INSERT INTO ics_subscriptions(user_id,label,created_at) VALUES(?,?,?)",
                         (uid, "Review", trash._now())).lastrowid
        for day in ("2031-06-01", "2031-06-02"):
            bid = seed.add_block(db, uid, day, "13:30", "14:30", "Call", "Call", "human", "external_cal")
            db.execute("UPDATE schedule_blocks SET subscription_id=? WHERE id=?", (sid, bid))
            seed.add_block(db, uid, day, "13:00", "14:00", "Review", "Review", "human", "focus")
    rid = a.client.delete(f"/api/schedule/ics-subscriptions/{sid}", headers=headers(a)).json()["trash_id"]
    assert a.post(f"/api/trash/{rid}/restore").status_code == 200
    with database.get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM schedule_blocks WHERE user_id=? AND kind='focus' "
                          "AND date IN ('2031-06-01','2031-06-02') AND conflict=1", (uid,)).fetchone()[0] == 2

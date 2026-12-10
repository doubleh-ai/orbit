"""Undo and recycling retain passenger-specific sources without exposing private files in history."""

import json

from server import agent_brain, db as db_mod, heartbeat, trip_document_links as links
from test_trip_document_links import flights, owner, save
from test_v0171_coop_fixes import _setup


def remove(actor, path):
    res = actor.client.delete(path, headers={"X-Orbit-CSRF": actor.csrf})
    assert res.status_code == 200, res.text
    return res.json()["trash_id"]


def restore(actor, trash_id):
    res = actor.post(f"/api/trash/{trash_id}/restore")
    assert res.status_code == 200, res.text


def test_delete_restore_item_file_and_whole_trip(tmp_path, monkeypatch):
    a, b, pid = _setup(tmp_path, monkeypatch)
    with db_mod.get_db() as db:
        uid = owner(db, pid)
        bid = db.execute("SELECT id FROM users WHERE username='jodemo'").fetchone()[0]
        ids = flights(db, pid)
        private = save(db, pid, bid, visibility="private", trip_item_ids=ids)["id"]
        shared = save(db, pid, uid, visibility="shared", trip_item_ids=ids)["id"]
    tr_item = remove(a, f"/api/trips/items/{ids[0]}")
    assert private not in a.get("/api/trash").text
    restore(a, tr_item)
    tr_file = remove(b, f"/api/trips/{pid}/documents/{private}")
    assert a.get(f"/api/trips/{pid}/documents/{private}/file").status_code == 404
    restore(b, tr_file)
    tr_trip = remove(a, f"/api/projects/{pid}")
    assert private not in a.get("/api/trash").text
    restore(a, tr_trip)
    for actor, expected in [(a, {shared}), (b, {private, shared})]:
        documents = actor.get(f"/api/trips/{pid}/hub").json()["documents"]
        assert {d["id"] for d in documents} == expected
        assert all(d["trip_item_ids"] == ids for d in documents)
        assert all(actor.get(d["file_url"]).content == b"original file" for d in documents)
    with db_mod.get_db() as db:
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_chat_undo_keeps_passenger_absolute_date_and_hides_private_provenance(tmp_path, monkeypatch):
    a, _, pid = _setup(tmp_path, monkeypatch)
    with db_mod.get_db() as db:
        uid = owner(db, pid)
        bid = db.execute("SELECT id FROM users WHERE username='jodemo'").fetchone()[0]
        ids = flights(db, pid, user="jodemo")
        doc = save(db, pid, bid, trip_item_ids=ids, visibility="private")["id"]
        action = {"type":"delete_trip_item","item_id":ids[0],"title":"remove flight"}
        _, reversal = agent_brain.apply_action(db, uid, "roam", action, pid)
        run = heartbeat.record_autopilot_run(db, uid, "roam", "autopilot", "auto_delete_trip_item",
                                             "Delete flight", "Delete flight", undo_payload=reversal)
        assert doc not in json.dumps(run)
        assert doc not in json.dumps(heartbeat.list_autopilot_runs(db, uid))
        db.execute("UPDATE projects SET start_date='2031-04-09' WHERE id=?", (pid,))
        heartbeat.undo_autopilot_run(db, uid, run["id"])
        row = db.execute("SELECT * FROM trip_items WHERE id=?", (ids[0],)).fetchone()
        assert json.loads(row["travelers_json"]) == ["jodemo"] and row["day_index"] == 3
        assert links.item_ids(db, pid, doc) == ids
    assert doc not in a.get(f"/api/trips/{pid}/hub").text

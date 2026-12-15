"""Undo and recycling retain passenger-specific sources without exposing private files in history."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from server import agent_brain, config, db as db_mod, heartbeat, trip_document_links as links
from test_trip_document_links import flights, owner, save
from test_v0171_coop_fixes import _setup


def remove(actor, path):
    res = actor.client.delete(path, headers={"X-Orbit-CSRF": actor.csrf})
    assert res.status_code == 200, res.text
    return res.json()["trash_id"]


def restore(actor, trash_id):
    res = actor.post(f"/api/trash/{trash_id}/restore")
    assert res.status_code == 200, res.text
    return res.json()


def test_delete_restore_item_file_and_whole_trip(tmp_path, monkeypatch):
    a, b, pid = _setup(tmp_path, monkeypatch)
    with db_mod.get_db() as db:
        uid = owner(db, pid)
        bid = db.execute("SELECT id FROM users WHERE username='jodemo'").fetchone()[0]
        ids = flights(db, pid)
        private = save(db, pid, bid, visibility="private", trip_item_ids=ids)["id"]
        shared = save(db, pid, uid, visibility="shared", trip_item_ids=ids)["id"]
    old_coop = a.patch(f"/api/trips/{pid}/coop", {"enabled": True}).json()["coop"]["token"]
    assert a.get(f"/api/public/trip-coop/{old_coop}").status_code == 200
    todo = a.post(f"/api/trips/{pid}/todos", {"title": "Synthetic to-do"})
    assert todo.status_code == 201
    tr_item = remove(a, f"/api/trips/items/{ids[0]}")
    assert private not in a.get("/api/trash").text
    restore(a, tr_item)
    tr_file = remove(b, f"/api/trips/{pid}/documents/{private}")
    assert a.get(f"/api/trips/{pid}/documents/{private}/file").status_code == 404
    restore(b, tr_file)
    tr_trip = remove(a, f"/api/projects/{pid}")
    assert private not in a.get("/api/trash").text
    restore(a, tr_trip)
    assert b.get(f"/api/trips/{pid}/hub").status_code == 404
    assert a.get(f"/api/public/trip-coop/{old_coop}").status_code == 404
    hub = a.get(f"/api/trips/{pid}/hub").json()
    assert not hub["coop"]["enabled"]
    assert hub["todos"][0]["title"] == "Synthetic to-do"
    assert a.post(f"/api/projects/{pid}/members", {"username": "jodemo", "role": "editor"}).status_code == 201
    for actor, expected in [(a, {shared}), (b, {private})]:
        documents = actor.get(f"/api/trips/{pid}/hub").json()["documents"]
        assert {d["id"] for d in documents} == expected
        assert all(d["trip_item_ids"] == ids for d in documents)
        assert all(actor.get(d["file_url"]).content == b"original file" for d in documents)
    with db_mod.get_db() as db:
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_trip_edit_history_uses_preview_and_keeps_the_displaced_version(tmp_path, monkeypatch):
    a, b, pid = _setup(tmp_path, monkeypatch)
    with db_mod.get_db() as db:
        item_id = flights(db, pid)[0]
        doc = save(db, pid, owner(db, pid), trip_item_ids=[item_id])["id"]
    item_url = f"/api/trips/items/{item_id}"
    assert a.patch(item_url, {"title": "Changed", "date": "2031-04-13"}).status_code == 200
    history = a.get("/api/trash?cabin=trips").json()["items"][0]
    url = f"/api/trash/{history['id']}"
    assert history["entity_kind"] == "trip_item_version"
    assert b.get(url + "/preview").status_code == 404
    assert b.post(url + "/restore").status_code == 404
    assert a.post(url + "/restore").status_code == 409

    preview = a.get(url + "/preview").json()
    assert preview["historical"]["date"] == "2031-04-11"
    assert preview["current"]["date"] == "2031-04-13"
    assert doc not in json.dumps(preview)
    assert b.patch(item_url, {"title": "Newer collaborator edit"}).status_code == 200
    assert a.post(url + "/restore", {"base_version": preview["base_version"]}).status_code == 409
    preview = a.get(url + "/preview").json()
    assert preview["current"]["title_en"] == "Newer collaborator edit"
    restored = a.post(url + "/restore", {"base_version": preview["base_version"]})
    assert restored.status_code == 200, restored.text
    undo_url = f"/api/trash/{restored.json()['undo_id']}"
    undo = a.get(undo_url + "/preview").json()
    assert (undo["current"]["title_en"], undo["historical"]["title_en"]) == ("QX836", "Newer collaborator edit")
    assert a.post(undo_url + "/restore", {"base_version": undo["base_version"]}).status_code == 200
    with db_mod.get_db() as db:
        assert links.item_ids(db, pid, doc) == [item_id]
        db.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND role='editor'", (pid,))
    assert b.get("/api/trash?cabin=trips").json()["items"] == []
    with db_mod.get_db() as db:
        bid = db.execute("SELECT id FROM users WHERE username='jodemo'").fetchone()[0]
        inaccessible = db.execute("SELECT id FROM trash_items WHERE user_id=? AND entity_kind='trip_item_version'", (bid,)).fetchone()[0]
    assert b.get(f"/api/trash/{inaccessible}/preview").status_code == 404
    assert b.post(f"/api/trash/{inaccessible}/restore").status_code == 404


def test_document_restore_preserves_new_primary_and_reports_missing_original(tmp_path, monkeypatch):
    a, _, pid = _setup(tmp_path, monkeypatch)
    with db_mod.get_db() as db:
        ids = flights(db, pid)
        doc = save(db, pid, owner(db, pid), trip_item_ids=ids)["id"]
    item = remove(a, f"/api/trips/items/{ids[0]}")
    with db_mod.get_db() as db:
        links.replace_items(db, pid, doc, [ids[2], ids[1], ids[3]])
    restore(a, item)
    with db_mod.get_db() as db:
        assert links.item_ids(db, pid, doc)[0] == ids[2]
        rel = db.execute("SELECT local_rel_path FROM trip_documents WHERE id=?", (doc,)).fetchone()[0]
    archived = remove(a, f"/api/trips/{pid}/documents/{doc}")
    path = Path(config.data_dir(), rel)
    path.unlink()
    assert a.post(f"/api/trash/{archived}/restore").status_code == 409
    path.write_bytes(b"x" * len(b"original file"))
    assert a.post(f"/api/trash/{archived}/restore").status_code == 409
    assert a.post(f"/api/trash/{archived}/restore", {"allow_partial": True}).status_code == 409
    path.write_bytes(b"original file")
    restore(a, archived)
    assert a.get(f"/api/trips/{pid}/documents/{doc}/file").content == b"original file"
    archived = remove(a, f"/api/trips/{pid}/documents/{doc}")
    with db_mod.get_db() as db:
        db.execute("UPDATE trash_items SET purge_after=0 WHERE id=?", (archived,))
    assert a.post(f"/api/trash/{archived}/restore").status_code == 404


def test_partial_trip_restore_keeps_ledger_and_retries_unavailable_documents(tmp_path, monkeypatch):
    a, b, pid = _setup(tmp_path, monkeypatch)
    raw = {"healthy": b"healthy example", "missing": b"missing example", "truncated": b"truncated example",
           "corrupt": b"private example"}
    with db_mod.get_db() as db:
        uid = owner(db, pid)
        bid = db.execute("SELECT id FROM users WHERE username='jodemo'").fetchone()[0]
        ids = flights(db, pid)
        docs = {name: save(db, pid, bid if name == "corrupt" else uid, raw=content, title=name,
                           visibility="private" if name == "corrupt" else "shared", trip_item_ids=ids[:2])["id"]
                for name, content in raw.items()}
        paths = {name: config.data_dir() / db.execute("SELECT local_rel_path FROM trip_documents WHERE id=?", (doc,)).fetchone()[0]
                 for name, doc in docs.items()}
        db.execute("UPDATE trip_documents SET original_name='hidden-private-example.pdf' WHERE id=?", (docs["corrupt"],))
        db.execute("UPDATE trip_documents SET storage_backend='local+gdrive', gdrive_file_id='synthetic', "
                   "gdrive_web_url='https://example.invalid/old-export' WHERE id=?", (docs["healthy"],))
    old_book = next(book for book in a.get("/api/state").json()["ledgers"] if book["project_id"] == pid)
    assert a.post(f"/api/ledgers/{old_book['id']}/entries", {"title": "Synthetic fare", "amount": 10}).status_code == 201
    old_coop = a.patch(f"/api/trips/{pid}/coop", {"enabled": True}).json()["coop"]["token"]
    trash_id = remove(a, f"/api/projects/{pid}")
    url = f"/api/trash/{trash_id}"
    paths["missing"].unlink()
    paths["truncated"].write_bytes(b"short")
    paths["corrupt"].write_bytes(b"!" * len(raw["corrupt"]))

    assert b.get(url + "/preview").status_code == 404
    assert b.post(url + "/restore", {"allow_partial": True}).status_code == 404
    preview = a.get(url + "/preview").json()
    assert preview["available_attachments"] == 1
    assert sorted((r["reason"], r["name"] or "", r["title"] or "") for r in preview["unavailable_attachments"]) == [
        ("damaged", "", ""), ("damaged", "ticket.pdf", "truncated"), ("missing", "ticket.pdf", "missing"),
    ]
    assert docs["corrupt"] not in json.dumps(preview)
    assert "hidden-private-example.pdf" not in json.dumps(preview)
    assert a.post(url + "/restore").status_code == 409
    assert a.post(url + "/restore", {"base_version": preview["base_version"]}).status_code == 409
    assert a.post(url + "/restore", {"allow_partial": True}).status_code == 409
    assert a.post(url + "/restore", {"allow_partial": "true", "base_version": preview["base_version"]}).status_code == 422
    assert a.get(f"/api/trips/{pid}/hub").status_code == 404

    paths["missing"].write_bytes(raw["missing"])
    confirm = {"allow_partial": True, "base_version": preview["base_version"]}
    assert a.post(url + "/restore", confirm).status_code == 409
    confirm["base_version"] = a.get(url + "/preview").json()["base_version"]
    before = next(it for it in a.get("/api/trash").json()["items"] if it["id"] == trash_id)
    restored = a.post(url + "/restore", confirm)
    assert restored.status_code == 200
    assert restored.json()["remaining_attachments"] == 2
    assert a.post(url + "/restore", confirm).status_code == 409
    pending = next(it for it in a.get("/api/trash").json()["items"] if it["id"] == trash_id)
    assert pending["entity_kind"] == "trip_attachment_recovery"
    assert pending["purge_after"] == before["purge_after"]
    assert b.get(url + "/preview").status_code == 404
    assert b.get(f"/api/trips/{pid}/hub").status_code == 404
    assert a.get(f"/api/public/trip-coop/{old_coop}").status_code == 404
    hub = a.get(f"/api/trips/{pid}/hub").json()
    assert {doc["id"] for doc in hub["documents"]} == {docs["healthy"], docs["missing"]}
    assert all(not doc["gdrive_web_url"] and doc["visibility"] == "private" for doc in hub["documents"])
    book = next(book for book in a.get("/api/state").json()["ledgers"] if book["project_id"] == pid)
    assert [entry["title"]["en"] for entry in book["entries"]] == ["Synthetic fare"]
    with db_mod.get_db() as db:
        assert {row[0] for row in db.execute("SELECT id FROM trip_items WHERE project_id=?", (pid,))} == set(ids)

    paths["truncated"].write_bytes(raw["truncated"])
    retry = a.get(url + "/preview").json()
    assert retry["available_attachments"] == 1
    result = a.post(url + "/restore", {"allow_partial": True, "base_version": retry["base_version"]})
    assert result.status_code == 200 and result.json()["remaining_attachments"] == 1
    assert a.get(f"/api/trips/{pid}/documents/{docs['truncated']}/file").content == raw["truncated"]
    paths["corrupt"].write_bytes(raw["corrupt"])
    retry = a.get(url + "/preview").json()
    assert retry["available_attachments"] == 1 and retry["unavailable_attachments"] == []
    assert a.post(url + "/restore", {"base_version": retry["base_version"]}).status_code == 200
    assert a.get(url + "/preview").status_code == 404
    assert a.get(f"/api/trips/{pid}/documents/{docs['corrupt']}/file").status_code == 404
    assert b.get(f"/api/trips/{pid}/documents/{docs['corrupt']}/file").status_code == 404
    assert a.post(f"/api/projects/{pid}/members", {"username": "jodemo", "role": "editor"}).status_code == 201
    assert b.get(f"/api/trips/{pid}/documents/{docs['corrupt']}/file").content == raw["corrupt"]
    with db_mod.get_db() as db:
        assert all(links.item_ids(db, pid, doc) == ids[:2] for doc in docs.values())
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_simultaneous_partial_trip_restore_writes_only_one_trip(tmp_path, monkeypatch):
    a, b, pid = _setup(tmp_path, monkeypatch)
    with db_mod.get_db() as db:
        doc = save(db, pid, owner(db, pid))["id"]
        rel = db.execute("SELECT local_rel_path FROM trip_documents WHERE id=?", (doc,)).fetchone()[0]
    url = f"/api/trash/{remove(a, f'/api/projects/{pid}')}"
    (config.data_dir() / rel).unlink()
    preview = a.get(url + "/preview").json()
    assert preview["available_attachments"] == 0
    consent = {"allow_partial": True, "base_version": preview["base_version"]}
    gate = Barrier(2, timeout=5)

    def concurrent_restore():
        gate.wait()
        return a.post(url + "/restore", consent).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(concurrent_restore) for _ in range(2)]
        assert sorted(request.result(timeout=10) for request in requests) == [200, 409]
    pending = a.get(url + "/preview").json()
    assert pending["kind"] == "trip_attachment_recovery"
    assert a.post(url + "/restore", {"base_version": pending["base_version"], "allow_partial": True}).status_code == 409
    with db_mod.get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM projects WHERE domain='trip'").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM trip_documents").fetchone()[0] == 0
        db.execute("UPDATE project_members SET role='viewer' WHERE project_id=?", (pid,))
    assert a.get(url + "/preview").status_code == 404
    assert a.post(url + "/restore", {"base_version": pending["base_version"]}).status_code == 404
    assert b.get(url + "/preview").status_code == 404


def test_temporary_input_rejects_file_uploads(tmp_path, monkeypatch):
    a, _, pid = _setup(tmp_path, monkeypatch)
    headers = {"X-Orbit-CSRF": a.csrf, "X-Orbit-Temporary": "1"}
    image = "data:image/png;base64,AAAA"
    assert a.client.post("/api/pwa/quick-ingest", json={"image_data_url": image}, headers=headers).status_code == 403
    assert a.client.post(f"/api/trips/{pid}/ingest/parse", json={"image_data_url": image}, headers=headers).status_code == 403
    assert a.client.post("/api/chat/attachments", json={
        "filename": "test.png", "data_base64": "AAAA", "mime_type": "image/png",
    }, headers=headers).status_code == 403


def test_whole_trip_restores_ledger_details_and_a_refund(tmp_path, monkeypatch):
    a, b, pid = _setup(tmp_path, monkeypatch)
    old_book = next(book for book in a.get("/api/state").json()["ledgers"] if book["project_id"] == pid)
    url = f"/api/ledgers/{old_book['id']}"
    expense = a.post(url + "/entries", {"title": "Synthetic fare", "amount": 10, "note": "Synthetic note",
                                        "currency": "USD", "fx_rate_to_base": 7.5})
    assert expense.status_code == 201
    assert a.post(f"{url}/entries/{expense.json()['id']}/refund", {"amount": 1}).status_code == 201
    restore(a, remove(a, f"/api/projects/{pid}"))
    assert b.get(url + "/export.csv").status_code == 404
    state = a.get("/api/state").json()
    book = next(book for book in state["ledgers"] if book["project_id"] == pid)
    original = next(e for e in book["entries"] if e["amount"] > 0)
    refund = next(e for e in book["entries"] if e["amount"] < 0)
    assert (original["note"], original["fx_rate_to_base"], refund["refund_of"]) == ("Synthetic note", 7.5, original["id"])
    assert len(state["trip_expenses"][str(pid)]["items"]) == 2


def test_restored_book_preserves_participants_without_granting_access(tmp_path, monkeypatch):
    a, b, _ = _setup(tmp_path, monkeypatch)
    created = a.post("/api/ledgers", {"name": "Synthetic shared ledger"})
    assert created.status_code == 201
    url = f"/api/ledgers/{created.json()['id']}"
    assert a.post(url + "/participants", {"username": "jodemo"}).status_code == 201
    token = a.patch(url, {"share_enabled": True}).json()["share_token"]
    assert a.get(f"/api/public/ledger/{token}").status_code == 200
    assert b.get(url + "/export.csv").status_code == 200
    restore(a, remove(a, url))
    assert a.get(f"/api/public/ledger/{token}").status_code == 404
    assert b.get(url + "/export.csv").status_code == 404
    assert a.post(url + "/participants", {"username": "jodemo"}).status_code == 201
    assert b.get(url + "/export.csv").status_code == 200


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

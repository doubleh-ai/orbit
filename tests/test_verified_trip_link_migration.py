"""Administrator-verified original voucher links are consumed only on an existing vault's first upgrade."""

import hashlib
import json

import pytest

from server import config, db as db_mod, seed, trip_document_links as links
from test_trip_document_links import save
from test_v0171_coop_fixes import _setup


def legacy_link_schema():
    with db_mod.get_db() as db:
        for name in ("trip_documents_insert_primary", "trip_documents_update_primary", "trip_items_promote_document_primary"):
            db.execute(f"DROP TRIGGER {name}")
        db.execute("DROP TABLE trip_document_items")
        db.execute("DELETE FROM system_settings WHERE key='trip_document_legacy_links_v1'")


def write(manifest):
    (config.data_dir() / "trip-voucher-links.json").write_text(json.dumps(manifest), encoding="utf-8")


def data(db, pid, user="mayademo", code="QX211", departure="08:00", *, historical_assignee=False):
    uid = db.execute("SELECT id FROM users WHERE username=?", (user,)).fetchone()[0]
    ids, legs = [], []
    for day in (2, 5):
        ids.append(seed.add_trip_item(db, pid, "transit", code, code, day=day, start=departure, badge=code,
                                      travelers_json="[]" if historical_assignee else json.dumps([user]),
                                      who=user if historical_assignee else ""))
        legs.append({"flight": code, "date": f"2031-04-{9 + day}", "start_time": departure})
    raw = f"uploaded by {user}".encode()
    doc = save(db, pid, uid, raw=raw, trip_item_id=ids[0], visibility="private")
    return ({"project_id": pid, "document_id": doc["id"], "uploader_username": user,
             "sha256": hashlib.sha256(raw).hexdigest(), "legs": legs}, ids)


def test_verified_first_upgrade_links_each_owners_identical_flight_numbers_once(tmp_path, monkeypatch):
    a, b, pid = _setup(tmp_path, monkeypatch)
    with db_mod.get_db() as db:
        own, own_ids = data(db, pid)
        other, other_ids = data(db, pid, "jodemo", historical_assignee=True)
    legacy_link_schema()
    write({"version": 1, "documents": [own, other]})
    db_mod.init_db()
    assert a.get(f"/api/trips/{pid}/hub").json()["documents"][0]["trip_item_ids"] == own_ids
    assert b.get(f"/api/trips/{pid}/hub").json()["documents"][0]["trip_item_ids"] == other_ids
    with db_mod.get_db() as db:
        links.replace_items(db, pid, own["document_id"], [])
    db_mod.init_db()
    with db_mod.get_db() as db:
        assert links.item_ids(db, pid, own["document_id"]) == []
        assert links.item_ids(db, pid, other["document_id"]) == other_ids
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


@pytest.mark.parametrize("failure", ["wrong_uploader", "wrong_project", "wrong_sha", "changed_bytes", "wrong_date", "wrong_time",
                                     "ambiguous", "other_passenger", "unspecified_passenger", "repeat_leg", "bad_json", "missing"])
def test_one_invalid_leg_skips_entire_original_preserving_legacy_primary(tmp_path, monkeypatch, failure):
    _, _, pid = _setup(tmp_path, monkeypatch)
    with db_mod.get_db() as db:
        doc, ids = data(db, pid)
        docid = doc["document_id"]
        extra = seed.add_trip_item(db, pid, "transit", "QX444", "QX444", day=5, start="09:00", badge="QX444",
                                   travelers_json='["mayademo"]')
        doc["legs"].append({"flight": "QX444", "date": "2031-04-14", "start_time": "09:00"})
        ids.append(extra)
        if failure == "ambiguous":
            seed.add_trip_item(db, pid, "transit", "QX444", "QX444", day=5, start="09:00", badge="QX444",
                               travelers_json='["mayademo"]')
        elif failure in ("other_passenger", "unspecified_passenger"):
            db.execute("UPDATE trip_items SET travelers_json=? WHERE id=?",
                       (json.dumps(["jodemo"] if failure == "other_passenger" else []), extra))
        elif failure == "wrong_uploader":
            doc["uploader_username"] = "jodemo"
        elif failure == "wrong_project":
            doc["project_id"] += 1234
        elif failure == "wrong_sha":
            doc["sha256"] = "0" * 64
        elif failure == "changed_bytes":
            relpath = db.execute("SELECT local_rel_path FROM trip_documents WHERE id=?", (docid,)).fetchone()[0]
            (config.data_dir() / relpath).write_bytes(b"X" * len(b"uploaded by mayademo"))
        elif failure == "wrong_date":
            doc["legs"][-1]["date"] = "2031-04-16"
        elif failure == "wrong_time":
            doc["legs"][-1]["start_time"] = "21:00"
        elif failure == "repeat_leg":
            doc["legs"].append(doc["legs"][0])
    legacy_link_schema()
    if failure == "bad_json":
        (config.data_dir() / "trip-voucher-links.json").write_text("{", encoding="utf-8")
    elif failure != "missing":
        write({"version": 1, "documents": [doc]})
    db_mod.init_db()
    with db_mod.get_db() as db:
        assert links.item_ids(db, pid, docid) == ids[:1]
        assert db.execute("SELECT COUNT(*) FROM trip_documents WHERE project_id=?", (pid,)).fetchone()[0] == 1
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_manifest_validation_is_atomic_per_document_and_new_database_ignores_late_file(tmp_path, monkeypatch):
    _, _, pid = _setup(tmp_path, monkeypatch)
    with db_mod.get_db() as db:
        good, ids = data(db, pid)
        bad, other_ids = data(db, pid, "jodemo")
    write({"version": 1, "documents": [good, bad]})
    db_mod.init_db()  # The schema already existed before the manifest.
    with db_mod.get_db() as db:
        assert links.item_ids(db, pid, good["document_id"]) == ids[:1]
    legacy_link_schema()
    bad["legs"][-1]["start_time"] = "15:34"
    write({"version": 1, "documents": [bad, good]})
    db_mod.init_db()
    with db_mod.get_db() as db:
        assert links.item_ids(db, pid, good["document_id"]) == ids
        assert links.item_ids(db, pid, bad["document_id"]) == other_ids[:1]

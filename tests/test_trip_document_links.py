"""Many itinerary segments share an original, its access rules and its retention lifecycle."""

import json
import sqlite3

import pytest

from server import db as db_mod, seed, trip_document_links as links, trip_hub
from test_trip_attachment_recovery import historical_turn
from test_v0140_trip_hub import make_flate_pdf
from test_v0171_coop_fixes import _setup

CODES = ("QX836", "XV222", "XV689", "QX257")
DAYS = (2, 2, 5, 5)


@pytest.fixture
def trip(tmp_path, monkeypatch):
    return _setup(tmp_path, monkeypatch)


def flights(db, pid, user="mayademo"):
    return [seed.add_trip_item(db, pid, "transit", code, code, day=day, badge=code,
                               travelers_json=json.dumps([user] if user else []))
            for code, day in zip(CODES, DAYS)]


def save(db, pid, uid, raw=b"original file", **kw):
    return trip_hub.save_vault_document(db, project_id=pid, uploader_user_id=uid, raw=raw,
                                        mime_type="application/pdf", ext="pdf", original_name="ticket.pdf", **kw)


def owner(db, pid):
    return db.execute("SELECT owner_id FROM projects WHERE id=?", (pid,)).fetchone()[0]


def test_one_original_many_segments_preserves_scope_and_primary(trip):
    maya, jo, pid = trip
    other_pid = jo.post("/api/projects", {"name": "other", "domain": "trip"}).json()["id"]
    with db_mod.get_db() as db:
        uid, other = owner(db, pid), owner(db, other_pid)
        ids = flights(db, pid)
        other_id = flights(db, other_pid)[0]
        doc = save(db, pid, uid, trip_item_id=ids[0], visibility="private")["id"]
        assert save(db, pid, uid, trip_item_ids=ids, visibility="private")["trip_item_ids"] == ids
        assert links.append_items(db, pid, doc, reversed(ids)) == ids
        with pytest.raises(ValueError, match="this trip"):
            links.replace_items(db, pid, doc, [ids[1], other_id])
        assert links.item_ids(db, pid, doc) == ids
        assert set(links.visible_by_item(db, uid, [pid, other_pid])) == set(ids)
        assert not links.visible_by_item(db, other, [pid, other_pid])
        db.execute("UPDATE trip_documents SET visibility='shared' WHERE id=?", (doc,))
        assert set(links.visible_by_item(db, other, [pid])) == set(ids)
        assert links.document_ids_for_item(db, pid, ids[3]) == [doc]
        assert not links.visible_by_item(db, 123456, [pid])
        db.execute("DELETE FROM trip_items WHERE id=?", (ids[0],))
        assert links.item_ids(db, pid, doc) == ids[1:]
        assert db.execute("SELECT trip_item_id FROM trip_documents WHERE id=?", (doc,)).fetchone()[0] == ids[1]
        assert links.replace_items(db, pid, doc, [ids[3], ids[2]]) == [ids[3], ids[2]]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    document = jo.get(f"/api/trips/{pid}/hub").json()["documents"][0]
    assert document["trip_item_ids"] == [ids[3], ids[2]] and document["trip_item_id"] == ids[3]
    with db_mod.get_db() as db:
        checklist = seed.add_trip_item(db, pid, "checklist", "owner only", "owner only")
        links.replace_items(db, pid, doc, [checklist, ids[2]])
    assert jo.get(f"/api/trips/{pid}/hub").json()["documents"][0]["trip_item_ids"] == [ids[2]]
    assert maya.get(f"/api/trips/{pid}/hub").json()["documents"][0]["trip_item_id"] == checklist
    with db_mod.get_db() as db:
        db.execute("DELETE FROM trip_documents WHERE id=?", (doc,))
        assert not db.execute("SELECT * FROM trip_document_items WHERE document_id=?", (doc,)).fetchall()
        assert db.execute("SELECT count(*) FROM trip_items WHERE id=?", (ids[2],)).fetchone()[0] == 1


def test_legacy_migration_and_two_project_merge(trip):
    maya, _, pid = trip
    new_pid = maya.post("/api/projects", {"domain": "trip", "name": "target"}).json()["id"]
    with db_mod.get_db() as db:
        src = flights(db, pid)
        target = flights(db, new_pid)[0]
        doc = save(db, pid, owner(db, pid), trip_item_id=src[0])["id"]
        db.execute("DELETE FROM trip_document_items")
        db.execute("DELETE FROM system_settings WHERE key='trip_document_legacy_links_v1'")
    db_mod.init_db()
    db_mod.init_db()
    with db_mod.get_db() as db:
        assert links.item_ids(db, pid, doc) == [src[0]]
        links.append_items(db, pid, doc, src)
        links.remap_item(db, src[0], target)
        db.execute("DELETE FROM trip_items WHERE id=?", (src[0],))
        db.execute("UPDATE trip_items SET project_id=? WHERE project_id=?", (new_pid, pid))
        db.execute("UPDATE trip_documents SET project_id=? WHERE project_id=?", (new_pid, pid))
        links.move_project(db, pid, new_pid)
        db.execute("DELETE FROM projects WHERE id=?", (pid,))
        assert links.item_ids(db, new_pid, doc) == [target, *src[1:]]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_database_rejects_cross_project_links_even_outside_helpers(trip):
    maya, _, pid = trip
    other = maya.post("/api/projects", {"domain": "trip", "name": "other"}).json()["id"]
    with db_mod.get_db() as db:
        foreign = flights(db, other)[0]
        doc = save(db, pid, owner(db, pid))["id"]
    with pytest.raises(sqlite3.IntegrityError):
        with db_mod.get_db() as db:
            db.execute("INSERT INTO trip_document_items VALUES(?,?,?)", (pid, doc, foreign))
    with pytest.raises(sqlite3.IntegrityError):
        with db_mod.get_db() as db:
            db.execute("UPDATE trip_documents SET trip_item_id=? WHERE id=?", (foreign, doc))


def test_backfill_requires_owner_exact_turn_bytes_and_four_unambiguous_legs(trip):
    maya, _, pid = trip
    dated = [f"{code} 2031-04-{day + 9:02d}" for code, day in zip(CODES, DAYS)]
    raw = make_flate_pdf(["\n".join(dated)])
    historical_turn(maya, "mayademo", "ticket.pdf", text="我的机票", reply=" / ".join(CODES), file_bytes=raw)
    with db_mod.get_db() as db:
        uid = owner(db, pid)
        ids = flights(db, pid)
        doc = save(db, pid, uid, raw, trip_item_id=ids[0], visibility="private")["id"]
        report = links.backfill_chat_links(db, pid, uid=uid)
        assert report["documents"] == [{"document_id": doc, "status": "eligible", "trip_item_ids": ids}]
        assert links.item_ids(db, pid, doc) == ids[:1]
        assert links.backfill_chat_links(db, pid, uid=uid, apply=True)["applied"] == 1
        assert links.backfill_chat_links(db, pid, uid=uid, apply=True)["documents"][0]["status"] == "already_linked"
        assert links.item_ids(db, pid, doc) == ids
        assert db.execute("SELECT COUNT(*) FROM trip_documents WHERE project_id=?", (pid,)).fetchone()[0] == 1


@pytest.mark.parametrize("issue,reason", [
    ("other_owner", "no_unique_original_turn"),
    ("next_turn", "no_unique_multileg_reply"),
    ("substring", "no_unique_multileg_reply"),
    ("different_bytes", "no_unique_original_turn"),
    ("duplicate_segment", "ambiguous_passenger_or_segment"),
    ("another_passenger", "ambiguous_passenger_or_segment"),
    ("chat_date_conflict", "departure_date_conflict"),
    ("original_date_conflict", "departure_date_conflict"),
    ("unreadable_original_dates", "original_dates_need_review"),
])
def test_backfill_leaves_existing_itinerary_intact(trip, issue, reason):
    maya, jo, pid = trip
    src_actor, username = (jo, "jodemo") if issue == "other_owner" else (maya, "mayademo")
    dates = [f"{code} 2031-04-{day + 9:02d}" for code, day in zip(CODES, DAYS)]
    if issue == "original_date_conflict":
        dates[0] = "QX836 2031-04-10"
    raw = make_flate_pdf(["\n".join(CODES if issue == "unreadable_original_dates" else dates)])
    reply = " / ".join(CODES)
    if issue == "substring":
        reply = reply.replace("QX836", "QX8361")
    elif issue == "chat_date_conflict":
        reply = reply.replace("QX836", "QX836 2031-04-12")
    historical_turn(src_actor, username, "ticket.pdf", reply="" if issue=="next_turn" else reply, file_bytes=raw)
    if issue == "next_turn":
        historical_turn(maya, username, "other.pdf", reply=reply, file_bytes=make_flate_pdf(["different"]))
    with db_mod.get_db() as db:
        uid = owner(db, pid)
        ids = flights(db, pid, user="jodemo" if issue=="another_passenger" else "mayademo")
        if issue == "duplicate_segment":
            seed.add_trip_item(db, pid, "transit", CODES[0], CODES[0], day=2, badge=CODES[0], travelers_json='["mayademo"]')
        doc = save(db, pid, uid, b"unrelated" if issue=="different_bytes" else raw, trip_item_id=ids[0])["id"]
        report = links.backfill_chat_links(db, pid, uid=uid, apply=True)
        assert report["documents"][0]["status"] == reason and report["applied"] == 0
        assert links.item_ids(db, pid, doc) == ids[:1]


@pytest.mark.parametrize("leg_count", [2, 6])
def test_verified_image_can_cover_different_numbers_of_legacy_legs(trip, leg_count):
    import base64

    from test_v0171_coop_fixes import PNG_1PX

    maya, _, pid = trip
    codes = [f"CA{900 + i}" for i in range(leg_count)]
    raw = base64.b64decode(PNG_1PX)
    historical_turn(maya, "mayademo", "booking.png", reply=" / ".join(codes), file_bytes=raw)
    with db_mod.get_db() as db:
        uid = owner(db, pid)
        ids = [seed.add_trip_item(db, pid, "transit", code, code, day=2, badge=code) for code in codes]
        doc = trip_hub.save_vault_document(db, project_id=pid, raw=raw, mime_type="image/png", ext="png",
                                           uploader_user_id=uid, original_name="booking.png")["id"]
        assert links.backfill_chat_links(db, pid)["documents"][0]["status"] == "original_dates_need_review"
        verified = {doc: {code: "2031-04-11" for code in codes}}
        assert links.backfill_chat_links(db, pid, verified_dates=verified, apply=True)["applied"] == 1
        assert links.item_ids(db, pid, doc) == ids


def test_pdf_position_operators_keep_same_line_tokens_and_split_departures():
    ops = (b"BT 1 0 0 1 40 740 Tm (QX) Tj 18 0 Td (836) Tj 1 0 0 1 74 740 Tm ( ITM) Tj "
           b"0 -12 TD (QX257) Tj 1 0 0 1 40 712 Tm (XV222) Tj T* (XV689) Tj ET")
    pdf = b"%PDF-1.4\n1 0 obj\n<< >>\nstream\n" + ops + b"\nendstream\nendobj\n%%EOF\n"
    assert trip_hub.extract_pdf_text(pdf).splitlines() == ["QX836 ITM", "QX257", "XV222", "XV689"]

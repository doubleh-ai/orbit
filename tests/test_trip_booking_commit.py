"""Transactional rebooking/import regression cases. All fixtures and documents are synthetic."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest

from server import agent_documents, app, db as db_mod, travel
from test_v0171_coop_fixes import PNG_1PX, _setup


@pytest.fixture
def pair(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("No external services should be used")

    monkeypatch.setattr("server.notification_http.post", unexpected)
    return _setup(tmp_path, monkeypatch)


def flight(**fields):
    return {"kind": "transit", "date": "2031-04-09", "title_zh": "HND → LAX", "badge": "NH106",
            "start_time": "00:30", "end_time": "18:00", "day_offset": -1, "travelers": ["mayademo"], **fields}


def test_printed_previous_day_is_preserved_by_both_local_importers():
    line = "2031-04-09 NH106 HND 00:30 -> LAX 18:00 (-1)"
    trip = {"start_date": "2031-04-08", "end_date": "2031-04-14", "timezone": "Asia/Tokyo"}
    draft, = agent_documents.text_flights(line, trip)
    assert draft["day_offset"] == -1
    assert travel.parse_booking(line, "", "", trip["timezone"], trip["start_date"], 7, use_gateway=False)["day_offset"] == -1
    assert travel.printed_day_offset("2031-12-11 09:00-10:20") == 0


def test_date_line_agrees_on_map_estimate_and_calendar_in_summer_time():
    trip = {"id": 123, "start_date": "2031-04-09", "timezone": "Asia/Tokyo"}
    item = flight(id=33, day_index=1, code_badge="NH106")
    assert travel._compute_arrival("00:30", 570, "Asia/Tokyo", "America/Los_Angeles",
                                   trip["start_date"]) == ("18:00", -1)
    _, legs, _, _ = travel._build_transit_corridor(trip, [item], 35.5, 139.7, "东京", "Tokyo")
    assert [leg["transit_min"] for leg in legs] == [570]
    ics = travel.trip_itinerary_ics(trip, [item])
    assert "DTSTART:20310408T153000Z" in ics
    assert "DTEND:20310409T010000Z" in ics


def test_forward_clock_change_is_not_an_extra_hour_in_transit():
    trip = {"id": 123, "start_date": "2026-03-08", "timezone": "America/New_York"}
    item = flight(id=33, day_index=1, day_offset=0, title_zh="JFK → BOS", start_time="01:30", end_time="04:30",
                  origin_tz=trip["timezone"], dest_tz=trip["timezone"])
    assert travel._compute_arrival("01:30", 120, trip["timezone"], trip["timezone"],
                                   trip["start_date"]) == ("04:30", 0)
    depart, arrive = travel._itinerary_times(item, trip["timezone"], date.fromisoformat(trip["start_date"]))
    assert arrive.timestamp() - depart.timestamp() == 7200
    ics = travel.trip_itinerary_ics(trip, [item])
    assert "DTSTART:20260308T063000Z" in ics and "DTEND:20260308T083000Z" in ics


@pytest.mark.parametrize("entry", ["create", "guest", "commit"])
def test_date_line_and_impossible_arrival_on_each_creation_path(pair, entry):
    maya, _, pid = pair
    if entry == "guest":
        token = maya.patch(f"/api/trips/{pid}/coop", {"enabled": True, "allow_write": True}).json()["coop"]["token"]

    def save(**fields):
        leg = flight(**fields)
        if entry == "commit":
            return maya.post(f"/api/trips/{pid}/ingest/commit", leg)
        leg["title"] = leg.pop("title_zh")
        if entry == "guest":
            return maya.client.post(f"/api/public/trip-coop/{token}/items", json=leg)
        return maya.post(f"/api/trips/{pid}/items", leg)

    assert save(end_time="08:30").status_code == 422
    assert save(end_time="07:00", origin_tz="Asia/Tokyo", dest_tz="America/Los_Angeles").status_code == 422
    assert save(day_offset=-2).status_code == 422
    result = save()
    assert result.status_code == 201, result.text
    state = maya.get("/api/state").json()
    leg, = [i for i in state["trip_items"] if i["project_id"] == pid]
    assert (leg["date"], leg["day_offset"], leg["duration_min"]) == ("2031-04-09", -1, 570)
    assert next(p for p in state["projects"] if p["id"] == pid)["start_date"] == "2031-04-08"
    assert travel.normalize_booking_draft(flight())["day_offset"] == -1


def test_web_auto_detection_routes_pasted_booking_to_review_without_writing(pair):
    maya, _, pid = pair
    url = "/api/pwa/quick-ingest"
    body = {"text": "NH106 HND 00:30 → LAX 18:00 (-1)", "review_bookings": True, "trip_id": pid}
    assert maya.post(url, {**body, "trip_id": 999999}).status_code == 404
    assert maya.post(url, body).json() == {"ok": True, "kind": "booking", "review_booking": True}
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM trip_items WHERE project_id=?", (pid,)).fetchone()


def test_one_unlabelled_booking_can_retry_without_merging_a_future_import(pair):
    maya, _, pid = pair
    url = f"/api/trips/{pid}/ingest/commit-batch"
    draft = {"kind": "activity", "title_zh": "Coffee", "date": "2031-04-13", "start_time": "17:00"}
    body = {"items": [draft], "request_id": "1" * 32}
    first, = maya.post(url, body).json()["ids"]
    assert maya.post(url, body).json()["ids"] == [first]
    other, = maya.post(url, {**body, "request_id": "2" * 32}).json()["ids"]
    assert other != first
    with db_mod.get_db() as db:
        assert db.execute("SELECT count(*) FROM trip_items WHERE project_id=?", (pid,)).fetchone()[0] == 2


def test_atomic_batch_rollback_access_document_links_and_retries(pair):
    maya, jo, pid = pair
    url = f"/api/trips/{pid}/ingest/commit-batch"
    upload = maya.post(f"/api/trips/{pid}/documents", {
        "filename": "leg.png", "mime_type": "image/png", "visibility": "private",
        "auto_parse": False, "data_url": "data:image/png;base64," + PNG_1PX,
    })
    assert upload.status_code == 201, upload.text
    doc = upload.json()["document"]["id"]
    first = flight(vault_doc_id=doc)
    second = flight(vault_doc_id=doc, title_zh="LAX → HND", badge="NH105", date="2031-04-14",
                    start_time="10:00", end_time="13:20", day_offset=1)
    assert maya.post(url, {"items": []}).status_code == 422
    assert maya.post(url, {"items": [first] * 25}).status_code == 422
    request_id = "a" * 32
    assert maya.post(url, {"items": [first, {**second, "day_offset": 0}], "request_id": request_id}).status_code == 422
    assert jo.post(url, {"items": [{**first, "vault_doc_id": ""}, second]}).status_code == 404
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM trip_items WHERE project_id=?", (pid,)).fetchone()
        assert db.execute("SELECT start_date FROM projects WHERE id=?", (pid,)).fetchone()[0] == "2031-04-10"
        assert db.execute("SELECT parsed_summary FROM trip_documents WHERE id=?", (doc,)).fetchone()[0] == ""
        assert not db.execute("SELECT 1 FROM trip_import_receipts").fetchone()
        db.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND role='editor'", (pid,))
    assert jo.post(url, {"items": [first, second]}).status_code == 403
    saved = maya.post(url, {"items": [first, second], "request_id": request_id})
    assert saved.status_code == 201, saved.text
    ids = saved.json()["ids"]
    assert len(set(ids)) == 2
    assert maya.post(url, {"items": [first, second], "request_id": request_id}).json()["ids"] == ids
    assert maya.post(url, {"items": [first, second]}).json()["ids"] == ids
    assert maya.post(f"/api/trips/{pid}/ingest/commit", second).json()["id"] == ids[1]
    details = maya.get(f"/api/trips/{pid}/hub").json()["documents"]
    assert set(next(d for d in details if d["id"] == doc)["trip_item_ids"]) == set(ids)
    with db_mod.get_db() as db:
        assert db.execute("SELECT count(*) FROM trip_items WHERE project_id=?", (pid,)).fetchone()[0] == 2


def test_concurrent_retry_is_bound_to_actor_project_and_payload_not_similar_text(pair):
    maya, jo, pid = pair
    url = f"/api/trips/{pid}/ingest/commit-batch"
    draft = {"kind": "activity", "title_zh": "Coffee", "date": "2031-04-13", "start_time": "17:00"}
    body = {"items": [draft, draft], "request_id": "a" * 32}
    with ThreadPoolExecutor(max_workers=3) as pool:
        responses = list(pool.map(lambda _: maya.post(url, body), range(3)))
    ids = responses[0].json()["ids"]
    assert len(set(ids)) == 2 and all(r.json()["ids"] == ids for r in responses)
    assert maya.post(url, {**body, "items": [draft, {**draft, "title_zh": "Tea"}]}).status_code == 409
    db_mod.init_db()
    assert maya.post(url, body).json()["ids"] == ids
    next_ids = maya.post(url, {**body, "request_id": "b" * 32}).json()["ids"]
    other = jo.post(url, body).json()["ids"]
    assert len(set(ids + other + next_ids)) == 6
    with db_mod.get_db() as db:
        assert db.execute("SELECT count(*) FROM trip_items WHERE project_id=?", (pid,)).fetchone()[0] == 6
        assert db.execute("SELECT count(*) FROM trip_import_receipts WHERE project_id=?", (pid,)).fetchone()[0] == 3
        db.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND role='editor'", (pid,))
        db.execute("DELETE FROM trip_items WHERE id=?", (ids[0],))
    assert jo.post(url, body).status_code == 403
    assert maya.post(url, body).status_code == 409
    with db_mod.get_db() as db:
        db.execute("DELETE FROM users WHERE username='jodemo'")
        assert db.execute("SELECT count(*) FROM trip_import_receipts WHERE project_id=?", (pid,)).fetchone()[0] == 2
        db.execute("DELETE FROM projects WHERE id=?", (pid,))
        assert not db.execute("SELECT 1 FROM trip_import_receipts").fetchone()


def test_retry_rechecks_document_access_and_retains_distinct_weak_rows(pair):
    maya, jo, pid = pair
    url = f"/api/trips/{pid}/ingest/commit-batch"
    doc = maya.post(f"/api/trips/{pid}/documents", {
        "filename": "rooms.png", "mime_type": "image/png", "visibility": "shared",
        "auto_parse": False, "data_url": "data:image/png;base64," + PNG_1PX,
    }).json()["document"]["id"]
    stay = {"kind": "stay", "title_zh": "Hotel", "vault_doc_id": doc, "date": "2031-04-10"}
    body = {"items": [{**stay, "meta_zh": "Room A"}, {**stay, "meta_zh": "Room B"}], "request_id": "a" * 32}
    ids = jo.post(url, body).json()["ids"]
    assert len(set(ids)) == 2
    assert jo.post(url, body).json()["ids"] == ids
    assert maya.patch(f"/api/trips/{pid}/documents/{doc}", {"visibility": "private"}).status_code == 200
    assert jo.post(url, body).status_code == 404


@pytest.mark.parametrize("entry", ["vault", "guest", "quick"])
def test_invalid_second_leg_rolls_back_automatic_import_including_file(pair, monkeypatch, tmp_path, entry):
    maya, _, pid = pair
    drafts = [flight(), flight(date="2031-04-10", end_time="07:30")]
    monkeypatch.setattr(app, "_parse_trip_file_or_text", lambda *a, **kw: (drafts, {}, ""))
    image = "data:image/png;base64," + PNG_1PX
    data = {"filename": "leg.png", "mime_type": "image/png", "data_url": image,
            "auto_parse": True, "auto_commit": True}
    if entry == "vault":
        result = maya.post(f"/api/trips/{pid}/documents", data)
    elif entry == "guest":
        token = maya.patch(f"/api/trips/{pid}/coop", {
            "enabled": True, "allow_write": True, "include_vault": True,
        }).json()["coop"]["token"]
        result = maya.client.post(f"/api/public/trip-coop/{token}/documents", json=data)
    else:
        result = maya.post("/api/pwa/quick-ingest", {"target": "booking", "trip_id": pid, "image_data_url": image})
    assert result.status_code == 422 and "Arrival must be after" in result.text, result.text
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM trip_items WHERE project_id=?", (pid,)).fetchone()
        assert not db.execute("SELECT 1 FROM trip_documents WHERE project_id=?", (pid,)).fetchone()
        assert db.execute("SELECT start_date FROM projects WHERE id=?", (pid,)).fetchone()[0] == "2031-04-10"
    assert not list((tmp_path / "data" / "trip_vault" / str(pid)).glob("*.png"))

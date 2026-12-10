"""Absolute local booking dates across travelers, imports, calendar edits and trip merges."""

import base64

from server import db as db_mod
from test_v0140_trip_hub import make_flate_pdf
from test_v0171_coop_fixes import PNG_1PX, _setup


def rows(actor, trip):
    state = actor.get("/api/state").json()
    project = next(p for p in state["projects"] if p["id"] == trip)
    return project, {i["id"]: i for i in state["trip_items"] if i["project_id"] == trip}


def add(actor, trip, **fields):
    reply = actor.post(f"/api/trips/{trip}/items", {"kind": "transit", "title": "NGO → FUK", **fields})
    assert reply.status_code == 201, reply.text
    return reply.json()["id"]


def upload(actor, trip, filename, data, **args):
    mime = "application/pdf" if filename.endswith(".pdf") else "image/png"
    reply = actor.post(f"/api/trips/{trip}/documents", {
        "filename": filename, "mime_type": mime, "data_url": f"data:{mime};base64,{data}", **args,
    })
    assert reply.status_code == 201, reply.text
    return reply.json()


def test_ticket_before_group_start_preserves_maya_hotel_and_packing(tmp_path, monkeypatch):
    maya, jo, trip = _setup(tmp_path, monkeypatch)
    assert maya.patch(f"/api/projects/{trip}", {"start_date": "2031-04-11"}).status_code == 200
    sid = add(maya, trip, badge="JL123", date="2031-04-11", day_index=5, travelers=["mayademo"])
    stay = add(maya, trip, kind="stay", day_index=2, end_day=4)
    bag = add(maya, trip, kind="checklist", day_index=0)
    # Exercise the ordinary textual PDF vault route including absolute date retention from the parser.
    pdf = make_flate_pdf(["2031-04-10 NH959 ITM 14:10 -> NKG 16:00"])
    uploaded = upload(jo, trip, "booking.pdf", base64.b64encode(pdf).decode(), auto_parse=True, auto_commit=True)
    assert uploaded["drafts"][0]["date"] == "2031-04-10"
    bid = uploaded["committed_ids"][0]
    project, items = rows(maya, trip)
    assert (project["start_date"], project["end_date"]) == ("2031-04-10", "2031-04-15")
    assert (items[bid]["date"], items[bid]["travelers"]) == ("2031-04-10", ["jodemo"])
    assert (items[sid]["date"], items[sid]["day"], items[sid]["travelers"]) == ("2031-04-11", 2, ["mayademo"])
    assert (items[stay]["date"], items[stay]["end_day"]) == ("2031-04-12", 5)
    assert items[bag]["day"] == 0
    assert maya.patch(f"/api/projects/{trip}", {"start_date": "2031-04-11"}).status_code == 422
    assert maya.patch(f"/api/projects/{trip}", {"start_date": "2031-04-09"}).status_code == 200
    _, moved = rows(jo, trip)
    assert [(moved[x]["date"], moved[x]["day"]) for x in (sid, bid, stay)] == [
        ("2031-04-11", 3), ("2031-04-10", 2), ("2031-04-12", 4)]
    assert moved[stay]["end_day"] == 6
    # Moving J to an earlier real-world local date must not move Maya or truncate the stay.
    result = jo.patch(f"/api/trips/items/{bid}", {"date": "2031-04-08", "day_index": 5})
    assert result.status_code == 200, result.text
    project, moved = rows(maya, trip)
    assert project["start_date"] == "2031-04-08" and moved[bid]["date"] == "2031-04-08"
    assert moved[sid]["date"] == "2031-04-11" and moved[stay]["end_day"] == 7 and moved[bag]["day"] == 0
    assert jo.patch(f"/api/trips/items/{bid}", {"date": "2028-01-01"}).status_code == 422
    assert rows(maya, trip)[1][bid]["date"] == "2031-04-08"


def test_booking_commit_extends_to_local_arrival_and_public_guest_accepts_explicit_date(tmp_path, monkeypatch):
    maya, jo, trip = _setup(tmp_path, monkeypatch)
    result = jo.post(f"/api/trips/{trip}/ingest/commit", {
        "kind": "transit", "date": "2031-04-15", "day_index": 1, "title_zh": "NGO → LAX", "day_offset": 1,
    })
    assert result.status_code == 201
    project, items = rows(maya, trip)
    assert items[result.json()["id"]]["date"] == "2031-04-15" and project["end_date"] == "2031-04-16"
    before = project["start_date"]
    assert maya.patch(f"/api/projects/{trip}", {"end_date": "2031-04-15"}).status_code == 422
    token = maya.patch(f"/api/trips/{trip}/coop", {"enabled": True, "allow_write": True}).json()["coop"]["token"]
    added = maya.client.post(f"/api/public/trip-coop/{token}/items", json={
        "kind": "transit", "title": "Earlier flight", "date": "2031-04-09", "day_index": 4, "travelers": ["jodemo"],
    })
    assert added.status_code == 201, added.text
    project, items = rows(maya, trip)
    assert project["start_date"] == "2031-04-09" < before and items[added.json()["id"]]["day"] == 1
    assert items[result.json()["id"]]["date"] == "2031-04-15"


def test_merge_earlier_personal_trip_keeps_attached_docs_and_distinct_passengers(tmp_path, monkeypatch):
    maya, jo, shared = _setup(tmp_path, monkeypatch)
    assert maya.patch(f"/api/projects/{shared}", {"start_date": "2031-04-11"}).status_code == 200
    other = jo.post("/api/projects", {"name": "J", "domain": "trip", "start_date": "2031-04-10",
                                        "end_date": "2031-04-16"}).json()["id"]
    same = {"badge": "NH959", "start_time": "14:10", "end_time": "16:00"}
    a = add(maya, shared, day_index=1, travelers=["mayademo"], **same)
    b = add(jo, other, day_index=2, **same)
    c = add(jo, other, day_index=1, badge="JL101")
    already = add(jo, shared, day_index=2, travelers=["jodemo"], **same)
    actual_duplicate = add(jo, other, day_index=3, **same)
    doc_a = upload(maya, shared, "original.png", PNG_1PX, trip_item_id=a, auto_parse=False, visibility="private")
    doc_b = upload(jo, other, "b-original.png", PNG_1PX, trip_item_id=b, auto_parse=False)
    pdf = base64.b64encode(make_flate_pdf(["J's same flight"])).decode()
    doc_dup = upload(jo, other, "same.pdf", pdf, trip_item_id=actual_duplicate, auto_parse=False)
    merged = jo.post(f"/api/trips/{shared}/merge", {"source_trip_id": other})
    assert merged.status_code == 200, merged.text
    assert merged.json()["skipped_duplicates"] == 1
    project, items = rows(maya, shared)
    assert project["start_date"] == "2031-04-10" and project["end_date"] == "2031-04-16"
    assert items[a]["date"] == items[b]["date"] == "2031-04-11"
    assert items[a]["travelers"] == ["mayademo"] and items[b]["travelers"] == ["jodemo"]
    assert items[c]["date"] == "2031-04-10" and actual_duplicate not in items
    files = {d["id"]: d for d in maya.get(f"/api/trips/{shared}/hub").json()["documents"]}
    assert files[doc_a["document"]["id"]]["trip_item_id"] == a
    assert files[doc_b["document"]["id"]]["trip_item_id"] == b
    assert files[doc_dup["document"]["id"]]["trip_item_id"] == already
    assert maya.get(files[doc_b["document"]["id"]]["file_url"]).content == base64.b64decode(PNG_1PX)
    with db_mod.get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM trip_items WHERE project_id=?",(other,)).fetchone()[0] == 0

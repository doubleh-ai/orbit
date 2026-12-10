"""One passenger's original can support every leg without crossing trip, document or passenger boundaries."""
import base64

import pytest

from server import app as app_mod
from test_v0140_trip_hub import make_flate_pdf
from test_v0171_coop_fixes import _setup


LEGS = [
    ("NH101", "2031-04-10", "09:05"), ("NH222", "2031-04-11", "14:15"),
    ("NH333", "2031-04-14", "16:45"), ("NH444", "2031-04-15", "19:20"),
]


def lines(legs):
    return [f"{day} {badge} ITM {start} -> NKG 22:00" for badge, day, start in legs]


def encoded(legs):
    return base64.b64encode(make_flate_pdf(lines(legs))).decode()


def upload(legs=LEGS, **kwargs):
    return {"filename": "four.pdf", "mime_type": "application/pdf", "data_url": "data:application/pdf;base64," + encoded(legs),
            "auto_parse": False, **kwargs}


def commit(actor, trip, leg, **kwargs):
    badge, day, start = leg
    return actor.post(f"/api/trips/{trip}/ingest/commit",
                      {"kind": "transit", "title_zh": "ITM → NKG", "badge": badge, "date": day, "start_time": start,
                       "end_time": "22:00", "travelers": ["jodemo"], **kwargs})


def documents(actor, trip):
    return {d["id"]: d for d in actor.get(f"/api/trips/{trip}/hub").json()["documents"]}


def trip_items(actor, trip):
    return {i["id"]: i for i in actor.get(f"/api/state?project_id={trip}").json()["trip_items"]}


def test_one_file_four_preexisting_legs_retries_privacy_and_manual_replacement(tmp_path, monkeypatch):
    a, b, trip = _setup(tmp_path, monkeypatch)
    first = commit(b, trip, LEGS[0]).json()["id"]
    other = commit(a, trip, LEGS[0], travelers=["mayademo"]).json()["id"]
    original = b.post(f"/api/trips/{trip}/documents", upload(visibility="private")).json()["document"]
    doc_id = original["id"]
    assert commit(a, trip, LEGS[1], vault_doc_id=doc_id).status_code == 404
    ids = []
    for leg in LEGS:
        res = commit(b, trip, leg, vault_doc_id=doc_id)
        assert res.status_code == 201, res.text
        ids.append(res.json()["id"])
        assert commit(b, trip, leg, vault_doc_id=doc_id).json()["id"] == ids[-1]
    assert ids[0] == first and other not in ids and len(set(ids)) == 4
    doc = documents(b, trip)[doc_id]
    assert doc["trip_item_ids"] == ids and doc["trip_item_id"] == first
    assert not documents(a, trip) and "linked_doc" not in trip_items(a, trip)[first]
    assert b.patch(f"/api/trips/{trip}/documents/{doc_id}", {"visibility": "shared"}).status_code == 200
    rows = trip_items(a, trip)
    assert all(rows[item]["linked_docs"][0]["id"] == doc_id for item in ids)
    assert "linked_doc" not in rows[other] and len(rows) == 5
    assert a.get(doc["file_url"]).content == base64.b64decode(encoded(LEGS))
    path = f"/api/trips/{trip}/documents/{doc_id}"
    assert b.patch(path, {"trip_item_ids": [first, 999999]}).status_code == 404
    assert documents(b, trip)[doc_id]["trip_item_ids"] == ids
    assert b.patch(path, {"trip_item_ids": ids[1:]}).json()["document"]["trip_item_ids"] == ids[1:]
    assert b.patch(path, {"trip_item_id": first}).json()["document"]["trip_item_ids"] == [first]
    assert b.patch(path, {"trip_item_id": None}).json()["document"]["trip_item_ids"] == []


@pytest.mark.parametrize("surface", ["vault", "shortcut", "guest"])
def test_four_leg_original_at_every_ingest_entry_is_idempotent(tmp_path, monkeypatch, surface):
    a, b, trip = _setup(tmp_path, monkeypatch)
    if surface == "vault":
        send = lambda: b.post(f"/api/trips/{trip}/documents", upload(auto_parse=True, auto_commit=True))
    elif surface == "guest":
        token = a.patch(f"/api/trips/{trip}/coop", {"enabled": True, "allow_write": True, "include_vault": True}).json()["coop"]["token"]
        send = lambda: a.client.post(f"/api/public/trip-coop/{token}/documents", json=upload(
            auto_parse=True, auto_commit=True, guest_name="J", travelers=["jodemo"]))
    else:
        args = {"trip_id": trip, "target": "booking", "filename": "four.pdf", "image_data_url": upload()["data_url"]}
        send = lambda: b.post("/api/pwa/quick-ingest", args)
    response = send()
    assert response.status_code == 201, response.text
    data = response.json()
    ids = data.get("committed_ids", data.get("ids"))
    assert len(set(ids)) == 4
    assert send().json().get("committed_ids", ids) == ids
    rows = trip_items(a, trip)
    assert len(rows) == 4 and all(rows[i]["travelers"] == ["jodemo"] for i in ids)
    doc, = documents(a, trip).values()
    assert doc["trip_item_ids"] == ids
    assert {rows[i]["linked_doc"]["id"] for i in ids} == {doc["id"]}


@pytest.mark.parametrize("gear,batches", [("copilot", [LEGS]), ("copilot", [LEGS[:2], LEGS[2:], []]), ("autopilot", [LEGS[:2], LEGS[2:], []])])
def test_chat_attributes_each_pdf_to_its_own_flights(tmp_path, monkeypatch, gear, batches):
    a, b, trip = _setup(tmp_path, monkeypatch)
    from server.db import get_db
    with get_db() as db:
        db.execute("UPDATE personal_agents SET autonomy_gear=? WHERE slug='roam'", (gear,))

    def plan(*args, **kwargs):
        return {"model": "fixture", "prompt_tokens": 1, "completion_tokens": 1, "plan": {
            "reply_kind": "proposal", "reply": "请核对机票", "actions": [
                {"type": "create_trip_item", "kind": "flight", "trip_id": trip, "title": "ITM → NKG", "date": day,
                 "start_time": start, "badge": badge, "travelers": ["jodemo"]} for badge, day, start in LEGS
            ],
        }}
    monkeypatch.setattr(app_mod.llm, "try_live_plan", plan)
    attachments = []
    for idx, legs in enumerate(batches):
        data = encoded(legs) if legs else base64.b64encode(make_flate_pdf(["Paid receipt for lunch"])).decode()
        response = b.post("/api/chat/attachments", {"filename": f"file{idx}.pdf", "mime_type": "application/pdf", "data_base64": data})
        assert response.status_code == 201, response.text
        attachments.append(response.json()["id"])
    bot = b.post("/api/chat/send", {"message": "添加J的航班并保存凭证", "cabin": "trips", "project_id": trip,
                                    "mode": "direct", "target": "roam", "attachment_ids": attachments})
    assert bot.status_code == 200, bot.text
    reply = bot.json()["messages"][-1]
    if gear == "copilot":
        result = b.post(f"/api/chat/messages/{reply['id']}/action", {"action": "approve"})
        assert result.status_code == 200, result.text
    rows = trip_items(a, trip)
    assert len(rows) == 4
    for doc in documents(a, trip).values():
        claimed = batches[int(doc["original_name"][4])]
        assert {rows[i]["badge"] for i in doc["trip_item_ids"]} == {leg[0] for leg in claimed}

    # Sending the same originals again, even with fresh chat attachment ids, must keep existing legs.
    second_ids = []
    for idx, legs in enumerate(batches):
        data = encoded(legs) if legs else base64.b64encode(make_flate_pdf(["Paid receipt for lunch"])).decode()
        second_ids.append(b.post("/api/chat/attachments", {"filename": f"file{idx}.pdf", "mime_type": "application/pdf",
                                                           "data_base64": data}).json()["id"])
    second = b.post("/api/chat/send", {"message": "再次导入J的航班", "cabin": "trips", "project_id": trip,
                                      "mode": "direct", "target": "roam", "attachment_ids": second_ids}).json()["messages"][-1]
    if gear == "copilot":
        outcomes = b.post(f"/api/chat/messages/{second['id']}/action", {"action": "approve"}).json()["action_results"]
    else:
        outcomes = second["action_results"]
    assert {r.get("effect") for r in outcomes} == {"already_linked"}
    assert set(trip_items(a, trip)) == set(rows)


def test_roam_confirms_association_with_four_existing_legs_undo_only_unlinks(tmp_path, monkeypatch):
    a, b, trip = _setup(tmp_path, monkeypatch)
    ids = [commit(b, trip, leg).json()["id"] for leg in LEGS]
    a_other = commit(a, trip, LEGS[0], travelers=["mayademo"]).json()["id"]
    doc = b.post(f"/api/trips/{trip}/documents", upload()).json()["document"]
    result = a.post("/api/chat/send", {"message": "请用 J 上传的 four.pdf 给 J 添加航班", "cabin": "trips",
                                      "project_id": trip, "page_context": {"project_id": trip, "traveler": "jodemo", "tab": "vault"}})
    assert result.status_code == 200, result.text
    bot = result.json()["messages"][-1]
    assert len(bot["action_results"]) == 4 and documents(a, trip)[doc["id"]]["trip_item_ids"] == []
    path = f"/api/chat/messages/{bot['id']}/action"
    result = a.post(path, {"action": "approve"})
    assert result.status_code == 200, result.text
    assert {r.get("effect") for r in result.json()["action_results"]} == {"linked_existing"}
    assert documents(a, trip)[doc["id"]]["trip_item_ids"] == ids
    assert a.post(path, {"action": "dismiss"}).status_code == 200
    assert documents(a, trip)[doc["id"]]["trip_item_ids"] == []
    assert set(trip_items(a, trip)) == {*ids, a_other}


def test_public_links_cannot_guess_private_original_or_associate_across_trips(tmp_path, monkeypatch):
    a, b, trip = _setup(tmp_path, monkeypatch)
    doc = b.post(f"/api/trips/{trip}/documents", upload(visibility="private")).json()["document"]
    token = a.patch(f"/api/trips/{trip}/coop", {"enabled": True, "allow_write": True, "include_vault": True}).json()["coop"]["token"]
    assert a.client.get(f"/api/public/trip-coop/{token}/documents/{doc['id']}/file").status_code == 404
    assert a.client.post(f"/api/public/trip-coop/{token}/items", json={
        "title": "Original", "kind": "transit", "vault_doc_id": doc["id"],
    }).status_code == 404
    elsewhere = b.post("/api/projects", {"name": "Other", "domain": "trip", "start_date": "2031-04-10"}).json()["id"]
    leg = commit(b, elsewhere, LEGS[0]).json()["id"]
    assert b.patch(f"/api/trips/{trip}/documents/{doc['id']}", {"trip_item_ids": [leg]}).status_code == 404
    assert commit(b, elsewhere, LEGS[1], vault_doc_id=doc["id"]).status_code == 404
    assert not trip_items(b, trip)


def test_files_for_two_passengers_on_the_same_flight_use_the_named_passenger(tmp_path, monkeypatch):
    a, b, trip = _setup(tmp_path, monkeypatch)
    badge, day, start = LEGS[0]
    actions = [{"type": "create_trip_item", "kind": "flight", "trip_id": trip, "title": badge,
                "badge": badge, "date": day, "start_time": start, "travelers": [person]}
               for person in ("jodemo", "mayademo")]
    monkeypatch.setattr(app_mod.llm, "try_live_plan", lambda *args, **kw: {
        "model": "fixture", "prompt_tokens": 1, "completion_tokens": 1,
        "plan": {"reply_kind": "proposal", "reply": "确认两位乘客", "actions": actions}})
    files = []
    for name, label in (("one", "J"), ("two", "maya"), ("three", "Unknown")):
        data = base64.b64encode(make_flate_pdf([f"Passenger: {label}", *lines(LEGS[:1])])).decode()
        files.append(b.post("/api/chat/attachments", {"filename": f"{name}.pdf", "mime_type": "application/pdf",
                                                      "data_base64": data}).json()["id"])
    chat = b.post("/api/chat/send", {"message": "添加这两位乘客的航班", "cabin": "trips", "project_id": trip,
                                     "mode": "direct", "target": "roam", "attachment_ids": files})
    assert chat.status_code == 200, chat.text
    bot = chat.json()["messages"][-1]
    assert b.post(f"/api/chat/messages/{bot['id']}/action", {"action": "approve"}).status_code == 200
    rows = trip_items(a, trip)
    docs = {d["original_name"]: d["trip_item_ids"] for d in documents(a, trip).values()}
    assert [rows[i]["travelers"] for i in docs["one.pdf"]] == [["jodemo"]]
    assert [rows[i]["travelers"] for i in docs["two.pdf"]] == [["mayademo"]]
    assert docs["three.pdf"] == []


def test_voucher_does_not_silently_claim_a_leg_with_conflicting_known_airports(tmp_path, monkeypatch):
    a, b, trip = _setup(tmp_path, monkeypatch)
    existing = commit(b, trip, LEGS[0], title_zh="NGO → PEK").json()["id"]
    doc = b.post(f"/api/trips/{trip}/documents", upload(LEGS[:1])).json()["document"]
    result = a.post("/api/chat/send", {"message": "请用 J 上传的 four.pdf 给 J 添加航班", "cabin": "trips",
                                      "project_id": trip, "page_context": {"project_id": trip, "traveler": "jodemo", "tab": "vault"}})
    bot = result.json()["messages"][-1]
    assert not bot["action_results"] and not documents(a, trip)[doc["id"]]["trip_item_ids"]
    confirmed = commit(b, trip, LEGS[0], vault_doc_id=doc["id"]).json()["id"]
    assert confirmed != existing
    assert documents(b, trip)[doc["id"]]["trip_item_ids"] == [confirmed]

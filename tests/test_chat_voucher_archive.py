"""Only identifiable user originals go to a safely resolved writable trip."""

import json

from server import app as app_mod, chat_vouchers, db as database
from test_trip_document_visibility import pdf, visible
from test_v0171_coop_fixes import PNG_1PX, _setup
from test_voucher_multileg_api import LEGS, commit, encoded, model_leg


def upload(who, filename, *, data=None, visibility=None):
    is_image = filename.endswith(".png")
    body = {"filename": filename, "mime_type": "image/png" if is_image else "application/pdf",
            "data_base64": data or (PNG_1PX if is_image else pdf("Hotel booking confirmation"))}
    if visibility:
        body["visibility"] = visibility
    response = who.post("/api/chat/attachments", body)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def send(who, message, ids, **context):
    response = who.post("/api/chat/send", {"message": message, "attachment_ids": ids, **context})
    assert response.status_code == 200, response.text
    return response.json()["messages"][-1]


def gateway(monkeypatch, actions=(), images=None, flights=None):
    monkeypatch.setattr(app_mod.llm, "try_live_plan", lambda *a, **kw: {
        "model":"fixture", "prompt_tokens":1, "completion_tokens":1, "voucher_images":images or {},
        "voucher_flights":flights or {},
        "plan":{"reply_kind":"proposal" if actions else "grounded_qa", "reply":"Here are the details.", "actions":list(actions)}})


def proposals(reply):
    return reply["meta"].get("trip_archive_candidates", [])


def archive(who, reply, attachment, trip, **body):
    return who.post(f"/api/chat/attachments/{attachment}/archive-to-trip", {
        "project_id": trip, "message_id": reply["id"], **body,
    })


def test_qa_suggests_recognized_sources_and_archives_only_after_individual_consent(tmp_path, monkeypatch):
    owner, guest, trip = _setup(tmp_path, monkeypatch)
    gateway(monkeypatch, images={1: "flight"})
    guest.patch("/api/me/preferences", {"trip_document_visibility":"shared"})
    files = [upload(guest, "scan.pdf"), upload(guest, "IMG_1001.png"), upload(guest, "cat.png")]
    reply = send(guest, "Which day?", files, cabin="trips", project_id=trip)
    assert {d["original_name"] for d in proposals(reply)} == {"scan.pdf", "IMG_1001.png"}
    assert not visible(guest, trip) and not visible(owner, trip)
    assert archive(guest, reply, files[0], trip).status_code == 422
    assert archive(owner, reply, files[0], trip, visibility="shared").status_code == 404
    assert archive(guest, reply, files[2], trip, visibility="shared").status_code == 404
    assert archive(guest, reply, files[0], trip, visibility="shared").status_code == 201
    assert set(visible(guest, trip)) == {"scan.pdf"}
    assert archive(guest, reply, files[1], trip, visibility="private").status_code == 201
    mine = visible(guest, trip)
    assert set(mine) == {"scan.pdf", "IMG_1001.png"}
    assert mine["scan.pdf"]["doc_kind"] == "hotel"
    assert mine["IMG_1001.png"]["doc_kind"] == "flight"
    assert mine["IMG_1001.png"]["uploader_user_id"] == guest.get("/api/me").json()["user"]["id"]
    assert set(visible(owner, trip)) == {"scan.pdf"}
    assert owner.get(mine["IMG_1001.png"]["file_url"]).status_code == 404
    persisted = next(m for m in guest.get("/api/state").json()["messages"] if m["id"] == reply["id"])
    assert {p["archived_doc"]["id"] for p in proposals(persisted)} == {doc["id"] for doc in mine.values()}
    assert not reply["action_results"]


def test_named_trip_outside_trips_and_missing_or_ambiguous_target(tmp_path, monkeypatch):
    owner, guest, trip = _setup(tmp_path, monkeypatch)
    gateway(monkeypatch)
    names = [p for p in guest.get("/api/state").json()["projects"] if p["id"] == trip]
    name = names[0]["name"]["zh"]
    def another(title):
        return guest.post("/api/projects", {"name":title, "domain":"trip", "timezone":"Asia/Tokyo"}).json()["id"]
    second = another("Holiday with Lee")
    assert not proposals(send(guest, "Which date?", [upload(guest, "unspecified.pdf")], cabin="trips"))
    assert not visible(guest, trip) and not visible(guest, second)
    attachment = upload(guest, "named.pdf")
    reply = send(guest, f"{name} 的入住时间是什么？", [attachment], cabin="triage")
    assert [p["project_id"] for p in proposals(reply)] == [trip]
    assert archive(guest, reply, attachment, second, visibility="shared").status_code == 404
    assert archive(guest, reply, attachment, trip, visibility="shared").status_code == 201
    assert set(visible(guest, trip)) == {"named.pdf"}
    assert not proposals(send(guest, f"Compare {name} and Holiday with Lee", [upload(guest, "ambiguous.pdf")], cabin="triage"))
    assert not visible(guest, second) and set(visible(guest, trip)) == {"named.pdf"}
    assert owner.client.delete(f"/api/projects/{trip}/members/jodemo", headers={"X-Orbit-CSRF":owner.csrf}).status_code == 200
    assert owner.post(f"/api/projects/{trip}/members", {"username":"jodemo","role":"viewer"}).status_code == 201
    assert not proposals(send(guest, "Which dates?", [upload(guest, "viewer.pdf")], cabin="trips", project_id=trip))
    assert set(visible(guest, trip)) == {"named.pdf"}


def test_confirmed_cross_cabin_trip_and_deleted_archive_receipt(tmp_path, monkeypatch):
    _, guest, trip = _setup(tmp_path, monkeypatch)
    def plan(legs):
        return [{"type":"create_trip_item","kind":"flight","trip_id":trip,"title":"ITM → NKG",
                 "badge":code,"date":day,"start_time":hour,"travelers":["jodemo"]} for code,day,hour in legs]
    gateway(monkeypatch, plan(LEGS[:2]))
    source = upload(guest, "image-export.pdf", data=encoded(LEGS[:2]))
    cat = upload(guest, "cat.png")
    card = send(guest, "把这两个航班添加到日程", [source,cat], cabin="triage", mode="direct", target="roam")
    assert not visible(guest, trip)
    assert guest.post(f"/api/chat/messages/{card['id']}/action", {"action":"approve"}).status_code == 200
    assert not visible(guest, trip)
    assert archive(guest, card, source, trip, visibility="shared").status_code == 201
    doc = visible(guest, trip)["image-export.pdf"]
    assert len(doc["trip_item_ids"]) == 2 and set(visible(guest,trip)) == {"image-export.pdf"}
    with database.get_db() as db:
        meta = json.loads(db.execute("SELECT meta_json FROM agent_messages WHERE id=?", (card["id"],)).fetchone()[0])
        assert [p["archived_doc"]["id"] for p in meta["trip_archive_candidates"]] == [doc["id"]]

    gateway(monkeypatch, plan(LEGS[2:]))
    new = upload(guest, "other.pdf", data=encoded(LEGS[2:]))
    pending = send(guest,"帮我添加航班",[new],cabin="trips",project_id=trip,mode="direct",target="roam")
    assert guest.post(f"/api/chat/messages/{pending['id']}/action", {"action":"approve"}).status_code == 200
    assert archive(guest, pending, new, trip, visibility="shared").status_code == 201
    to_delete = visible(guest, trip)["other.pdf"]["id"]
    deleted = guest.client.delete(f"/api/trips/{trip}/documents/{to_delete}", headers={"X-Orbit-CSRF":guest.csrf})
    assert deleted.status_code == 200
    assert archive(guest, pending, new, trip, visibility="shared").status_code == 409
    assert "other.pdf" not in visible(guest, trip)
    assert guest.post("/api/chat/send", {"message":"again","cabin":"trips","project_id":trip,"attachment_ids":[new]}).status_code == 409
    gateway(monkeypatch)
    retry_upload = upload(guest, "other.pdf", data=encoded(LEGS[2:]))
    reply = send(guest,"What time?",[retry_upload],cabin="trips",project_id=trip)
    if proposals(reply):
        assert archive(guest, reply, retry_upload, trip, visibility="shared").status_code == 409
    assert "other.pdf" not in visible(guest, trip)


def test_optout_and_unrelated_single_image_never_archive(tmp_path, monkeypatch):
    _, guest, trip = _setup(tmp_path, monkeypatch)
    gateway(monkeypatch)
    for text, filename in [("帮我看看猫，另外机票价格怎么样？","cat.png"), ("不要保存这份机票","ticket.pdf")]:
        reply = send(guest,text,[upload(guest,filename)],cabin="trips",project_id=trip)
        assert not proposals(reply)
    assert not visible(guest, trip)



def test_conversational_privacy_optout_prevents_archive_suggestion(tmp_path, monkeypatch):
    owner, guest, trip = _setup(tmp_path, monkeypatch)
    gateway(monkeypatch, images={1: "flight"})
    requests = (
        "只给我看，别让其他人看到这张图。",
        "不要公开，这份订单是哪一天？",
        "Please don’t let my coworkers see this. What day is it?",
        "Keep this private. Can you read the date?",
    )
    for index, question in enumerate(requests):
        source = upload(guest, f"flight-ticket-{index}.png", visibility="shared")
        reply = send(guest, question, [source], cabin="trips", project_id=trip)
        assert not proposals(reply)
    assert not visible(owner, trip) and not visible(guest, trip)


def test_image_evidence_indices_dates_and_public_service_must_be_valid():
    good={"image":1,"kind":"flight","date":"2031-04-12","service":"NH123"}
    assert chat_vouchers.vision_kinds({"voucher_images":[good]},2) == {1:"flight"}
    for replacement in ({"image":0},{"image":True},{"image":4},{"date":"2031-02-29"},{"service":"maybe"},{"kind":"photo"}):
        assert not chat_vouchers.vision_kinds({"voucher_images":[{**good, **replacement}]},2)
    assert not chat_vouchers.vision_kinds({"voucher_images":[good,good]},2)


def test_offline_question_can_offer_an_archive_without_itinerary_edits(tmp_path, monkeypatch):
    _, guest, trip = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(app_mod.llm, "try_live_plan", lambda *args, **kwargs: None)
    with database.get_db() as db:
        db.execute("UPDATE personal_agents SET autonomy_gear='autopilot' WHERE slug='roam'")
    src = upload(guest, "itinerary.pdf", data=encoded(LEGS))
    reply = send(guest, "What time do I fly?", [src], cabin="trips", project_id=trip, mode="direct", target="roam")
    assert reply["action_results"] == [] and reply["action"] is None
    assert not visible(guest, trip)
    assert [p["attachment_id"] for p in proposals(reply)] == [src]
    assert archive(guest, reply, src, trip, visibility="private").status_code == 201
    doc = visible(guest,trip)["itinerary.pdf"]
    assert not doc["trip_item_ids"] and doc["doc_kind"] == "flight"


def test_chat_stream_can_archive_an_explicitly_selected_non_voucher(tmp_path, monkeypatch):
    owner, guest, trip = _setup(tmp_path, monkeypatch)

    def unexpected_model(*args, **kwargs):
        raise AssertionError("explicit attachment archiving must resolve locally")

    monkeypatch.setattr(app_mod.llm, "try_live_plan", unexpected_model)
    source = upload(guest, "ordinary-photo.png", visibility="shared")
    response = guest.post("/api/chat/stream", {
        "message": "把这张图片归档到当前行程", "attachment_ids": [source],
        "cabin": "trips", "page_context": {"project_id": trip},
    })
    assert response.status_code == 200, response.text
    packet = next(json.loads(line[6:]) for line in reversed(response.text.splitlines()) if line.startswith("data: "))
    reply = packet["messages"][-1]
    assert [p["attachment_id"] for p in proposals(reply)] == [source]
    assert proposals(reply)[0]["requested"] is True
    assert reply["action"] is None and not visible(guest, trip)
    assert archive(guest, reply, source, trip).status_code == 422
    assert archive(owner, reply, source, trip, visibility="shared").status_code == 404
    saved = archive(guest, reply, source, trip, visibility="private")
    assert saved.status_code == 201, saved.text
    document = saved.json()["document"]
    assert document["doc_kind"] == "other" and not document["trip_item_ids"]
    assert guest.get(document["file_url"]).content == guest.get(f"/api/chat/attachments/{source}").content
    replay = archive(guest, reply, source, trip, visibility="shared").json()["document"]
    assert (replay["id"], replay["visibility"]) == (document["id"], "private")
    receipt = send(guest, "Archive the uploaded attachment to this trip", [], cabin="trips", project_id=trip)
    assert [p["archived_doc"]["id"] for p in proposals(receipt)] == [document["id"]]
    assert not visible(owner, trip)


def test_direct_chat_archive_stays_with_recipient_even_when_roam_answers(tmp_path, monkeypatch):
    _, guest, trip = _setup(tmp_path, monkeypatch)
    gateway(monkeypatch)
    ctx = {"cabin": "trips", "project_id": trip, "mode": "direct"}
    original = upload(guest, "navi-note.png")
    send(guest, "Look at this", [original], target="navi", **ctx)
    assert not proposals(send(guest, "Archive navi-note.png to this trip", [], target="forge", **ctx))
    second = upload(guest, "forge-note.png")
    send(guest, "Look at this", [second], target="forge", **ctx)
    for target, expected in (("navi", original), ("forge", second)):
        reply = send(guest, "Archive the last attachment to this trip", [], target=target, **ctx)
        assert reply["speaker"] == "roam" and reply["meta"]["direct_target"] == target
        assert [p["attachment_id"] for p in proposals(reply)] == [expected]
    assert not visible(guest, trip)


def test_archive_named_visible_chat_file_rechecks_source_access(tmp_path, monkeypatch):
    owner, guest, trip = _setup(tmp_path, monkeypatch)
    gateway(monkeypatch)
    source_trip = owner.post("/api/projects", {"name": "Original chat trip", "domain": "trip"}).json()["id"]
    membership = f"/api/projects/{source_trip}/members"
    assert owner.post(membership, {"username": "jodemo", "role": "editor"}).status_code == 201
    ours = upload(guest, "written-note.png")
    second = upload(guest, "other-photo.png")
    theirs = upload(owner, "owner-photo.png")
    send(owner, "Look at this picture", [theirs], cabin="trips", project_id=source_trip)
    send(guest, "Look at these pictures", [ours, second], cabin="trips", project_id=source_trip)

    def request(message):
        return send(guest, message, [], cabin="trips", project_id=trip)

    assert not proposals(request("Archive the last attachment to this trip"))
    assert not proposals(request("Archive owner-photo.png to this trip"))
    assert not proposals(request("Archive written-note.png to Original chat trip"))
    reply = request("Please archive written-note.png to this trip")
    assert [p["attachment_id"] for p in proposals(reply)] == [ours]
    assert archive(guest, reply, second, trip, visibility="shared").status_code == 404
    assert owner.client.delete(f"{membership}/jodemo", headers={"X-Orbit-CSRF": owner.csrf}).status_code == 200
    assert archive(guest, reply, ours, trip, visibility="shared").status_code == 404
    assert not proposals(request("Archive written-note.png to this trip"))
    assert not visible(owner, trip) and not visible(guest, trip)


def test_one_chat_image_can_link_every_verified_leg_after_confirmation(tmp_path, monkeypatch):
    owner, guest, trip = _setup(tmp_path, monkeypatch)
    ids = [commit(guest, trip, leg).json()["id"] for leg in LEGS]
    other = commit(owner, trip, LEGS[0], travelers=["mayademo"]).json()["id"]
    flight_rows = [model_leg(leg) for leg in LEGS]
    gateway(monkeypatch, images={2: "flight"}, flights={2: flight_rows})
    photo = upload(guest, "pet.png")
    ticket = upload(guest, "IMG_123.png")
    reply = send(guest, "What time do I fly?", [photo, ticket], cabin="trips", project_id=trip)
    assert [p["attachment_id"] for p in proposals(reply)] == [ticket]
    assert other not in proposals(reply)[0]["item_ids"]
    assert not visible(owner, trip)
    response = archive(guest, reply, ticket, trip, visibility="shared")
    assert response.status_code == 201, response.text
    assert set(visible(owner, trip)["IMG_123.png"]["trip_item_ids"]) == set(ids)


def test_live_chat_and_roundtable_map_only_valid_image_positions(tmp_path, monkeypatch):
    _, guest, trip = _setup(tmp_path, monkeypatch)
    monkeypatch.setenv("ORBIT_LLM_API_KEY", "fixture-key")
    monkeypatch.setenv("ORBIT_LLM_PROVIDER", "openai-compatible")

    def completed(db, uid, participants, config, system, payload, images, *args, **kwargs):
        assert "voucher_images" in system and len(images) == 2
        obj = {"actions": [], "voucher_images": [{"image":2, "kind":"hotel","date":"2031-04-12","service":"Kansai Inn"}]}
        if "seats" in payload:
            obj["turns"] = [{"seat":s, "reply":"Checked."} for s in payload["seats"]]
        else:
            obj["reply"] = "Checked."
        return json.dumps(obj), {"model":"fixture","prompt_tokens":20,"completion_tokens":5}, []
    monkeypatch.setattr(app_mod.llm, "_workspace_completion", completed)
    for mode in ("direct", "roundtable"):
        image = upload(guest, mode + "-room.png")
        other = upload(guest, mode + "-pet.png")
        reply = send(guest, "What time?", [other, image], cabin="trips", project_id=trip, mode=mode, target="roam")
        assert [p["attachment_id"] for p in proposals(reply)] == [image]
        assert mode + "-room.png" not in visible(guest, trip)
        assert archive(guest, reply, image, trip, visibility="private").status_code == 201
    assert set(visible(guest,trip)) == {"direct-room.png","roundtable-room.png"}

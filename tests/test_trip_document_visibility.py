"""Per-account trip-original defaults and per-file overrides through every authenticated upload surface."""

import base64

import pytest
from fastapi.testclient import TestClient

from server import app as app_mod, db as db_mod, trip_hub
from test_v0140_trip_hub import make_flate_pdf
from test_v0171_coop_fixes import _setup


@pytest.fixture()
def travel_pair(tmp_path, monkeypatch):
    return _setup(tmp_path, monkeypatch)


def pdf(title):
    return base64.b64encode(make_flate_pdf([title])).decode()


def chat_file(actor, filename, **extra):
    response = actor.post("/api/chat/attachments", {
        "filename": filename, "mime_type": "application/pdf", "data_base64": pdf(filename), **extra,
    })
    assert response.status_code == 201, response.text
    return response.json()


def visible(actor, trip):
    return {d["original_name"]: d for d in actor.get(f"/api/trips/{trip}/hub").json()["documents"]}


def set_default(actor, value):
    res = actor.patch("/api/me/preferences", {"trip_document_visibility": value})
    assert res.status_code == 200
    assert res.json()["user"]["trip_document_visibility"] == value


def test_default_persists_across_sessions_and_reclassifies_only_the_selected_file(travel_pair, monkeypatch):
    maya, jo, trip = travel_pair
    assert jo.get("/api/me").json()["user"]["trip_document_visibility"] == "shared"
    set_default(jo, "private")
    with TestClient(app_mod.app) as next_session:
        login = next_session.post("/api/auth/login", json={"username": "jodemo", "password": "orbit-password-123"})
        assert login.status_code == 200
        assert next_session.get("/api/state").json()["user"]["trip_document_visibility"] == "private"
    assert maya.get("/api/me").json()["user"]["trip_document_visibility"] == "shared"

    def upload(name, **extra):
        res = jo.post(f"/api/trips/{trip}/documents", {
            "filename": name, "mime_type": "application/pdf", "auto_parse": False,
            "data_url": "data:application/pdf;base64," + pdf(name), **extra,
        })
        assert res.status_code == 201, res.text
        return res.json()["document"]

    private = upload("my-ticket.pdf")
    shared = upload("our-booking.pdf", visibility="shared")
    assert private["visibility"] == "private" and shared["visibility"] == "shared"
    assert set(visible(maya, trip)) == {"our-booking.pdf"}
    assert maya.get(private["file_url"]).status_code == 404
    assert maya.patch(f"/api/trips/{trip}/documents/{shared['id']}", {"visibility": "private"}).status_code == 403

    # Trip-wide Drive backup must never receive J's private originals, even on the owner's account.
    synced = []
    monkeypatch.setattr(trip_hub, "sync_doc_to_gdrive", lambda db, owner, row: synced.append(row["id"]))
    assert maya.post(f"/api/trips/{trip}/gdrive/sync-all", {}).status_code == 200
    assert synced == [shared["id"]]
    assert jo.post(f"/api/trips/{trip}/documents/{private['id']}/sync-gdrive", {}).status_code == 409
    assert maya.post(f"/api/trips/{trip}/documents/{private['id']}/sync-gdrive", {}).status_code == 404

    set_default(jo, "shared")
    assert set(visible(maya, trip)) == {"our-booking.pdf"}
    assert jo.patch(f"/api/trips/{trip}/documents/{shared['id']}", {"visibility": "private"}).status_code == 200
    assert maya.get(shared["file_url"]).status_code == 404
    assert jo.patch(f"/api/trips/{trip}/documents/{private['id']}", {"visibility": "shared"}).status_code == 200
    assert set(visible(maya, trip)) == {"my-ticket.pdf"}


def test_check_current_audience_before_widening_access(travel_pair):
    maya, jo, trip = travel_pair
    body = {"filename": "mine.pdf", "mime_type": "application/pdf", "auto_parse": False,
            "data_url": "data:application/pdf;base64," + pdf("mine"), "visibility": "private"}
    doc = jo.post(f"/api/trips/{trip}/documents", body).json()["document"]
    url = f"/api/trips/{trip}/documents/{doc['id']}"
    version = next(p["members_version"] for p in jo.get("/api/state").json()["projects"] if p["id"] == trip)
    assert jo.patch(url, {"visibility": "shared", "members_version": "old"}).status_code == 409
    assert "mine.pdf" not in visible(maya, trip)
    assert jo.patch(url, {"visibility": "shared", "members_version": version}).status_code == 200
    assert "mine.pdf" in visible(maya, trip)
    assert jo.patch(url, {"visibility": "private", "members_version": "old"}).status_code == 200
    assert "mine.pdf" not in visible(maya, trip)


def test_duplicate_original_does_not_create_second_drive_copy(travel_pair, monkeypatch):
    _, jo, trip = travel_pair
    sent = []

    def sync(db, owner, row):
        sent.append(row["id"])
        db.execute("UPDATE trip_documents SET gdrive_file_id='sent' WHERE id=?", (row["id"],))
        return trip_hub.serialize_document(db.execute("SELECT * FROM trip_documents WHERE id=?", (row["id"],)).fetchone(), db=db)

    monkeypatch.setattr(trip_hub, "sync_doc_to_gdrive", sync)
    monkeypatch.setattr(trip_hub, "get_gdrive_config_public", lambda db, owner: {"configured": True, "auto_sync": True})
    body = {"filename": "shared.pdf", "mime_type": "application/pdf", "auto_parse": False,
            "data_url": "data:application/pdf;base64," + pdf("shared"), "visibility": "shared"}
    ids = [jo.post(f"/api/trips/{trip}/documents", body).json()["document"]["id"] for _ in range(2)]
    assert ids[0] == ids[1]
    assert sent == [ids[0]]


def test_booking_parse_and_bearer_shortcut_honor_default_and_file_override(travel_pair):
    maya, jo, trip = travel_pair
    set_default(jo, "private")
    parse = jo.post(f"/api/trips/{trip}/ingest/parse", {
        "filename": "parser.pdf", "image_data_url": "data:application/pdf;base64," + pdf("2031-04-12 NH959 ITM 14:10 -> NKG 16:00"),
    })
    assert parse.status_code == 200, parse.text
    assert parse.json()["vault_doc"]["visibility"] == "private"
    token = jo.get("/api/pwa/status").json()["ingest_token"]
    with TestClient(app_mod.app) as shortcut:
        for name, extra in (("shortcut-default.pdf", {}), ("shortcut-shared.pdf", {"visibility": "shared"})):
            result = shortcut.post("/api/pwa/quick-ingest", headers={"Authorization": f"Bearer {token}"}, json={
                "trip_id": trip, "target": "booking", "filename": name,
                "image_data_url": "data:application/pdf;base64," + pdf(name), **extra,
            })
            assert result.status_code == 201 and result.json()["document_id"]
    assert set(visible(maya, trip)) == {"shortcut-shared.pdf"}
    assert visible(jo, trip)["shortcut-default.pdf"]["visibility"] == "private"


def test_chat_archive_uses_per_file_consent_and_keeps_later_privacy_changes(travel_pair, monkeypatch):
    maya, jo, trip = travel_pair
    set_default(jo, "private")
    first = chat_file(jo, "first-flight-ticket.pdf")
    second = chat_file(jo, "second-flight-ticket.pdf", visibility="shared")
    assert first["visibility"] is None and second["visibility"] == "shared"
    set_default(jo, "shared")
    # Simulate a final plan from the configured model; storage, permissions and approval use real code.
    def plan(*args, **kwargs):
        return {"model": "fixture", "prompt_tokens": 10, "completion_tokens": 10,
                "plan": {"reply_kind": "proposal", "reply": "请确认航班", "actions": [{
                    "type": "create_trip_item", "trip_id": trip, "kind": "flight", "title": "ITM → NKG",
                    "badge": "NH123", "date": "2031-04-12", "start_time": "09:00", "travelers": ["jodemo"],
                }]}}
    monkeypatch.setattr(app_mod.llm, "try_live_plan", plan)
    invalid = jo.post("/api/chat/send", {"message": "files", "attachment_ids": [first["id"]],
                                          "attachment_visibility": {second["id"]: "private"}})
    assert invalid.status_code == 422
    send = jo.post("/api/chat/send", {
        "message": "请添加J的航班", "cabin": "trips", "project_id": trip, "attachment_ids": [first["id"], second["id"]],
        "attachment_visibility": {second["id"]: "shared"},
    })
    assert send.status_code == 200, send.text
    bot = send.json()["messages"][-1]
    assert not visible(jo, trip) and not visible(maya, trip)
    apply = jo.post(f"/api/chat/messages/{bot['id']}/action", {"action": "approve"})
    assert apply.status_code == 200, apply.text
    assert not visible(jo, trip) and not visible(maya, trip)
    archive_body = {"project_id": trip, "message_id": bot["id"]}
    for attachment, visibility in ((first, "private"), (second, "shared")):
        archived = jo.post(f"/api/chat/attachments/{attachment['id']}/archive-to-trip", {**archive_body, "visibility": visibility})
        assert archived.status_code == 201, archived.text
        assert archived.json()["document"]["visibility"] == visibility
    assert set(visible(maya, trip)) == {"second-flight-ticket.pdf"}
    original = visible(jo, trip)["second-flight-ticket.pdf"]
    assert jo.patch(f"/api/trips/{trip}/documents/{original['id']}", {"visibility": "private"}).status_code == 200
    assert not visible(maya, trip)
    assert len(visible(jo, trip)) == 2 and visible(jo, trip)["second-flight-ticket.pdf"]["id"] == original["id"]
    retry = jo.post(f"/api/chat/attachments/{second['id']}/archive-to-trip", {**archive_body, "visibility": "shared"})
    assert retry.status_code == 201 and retry.json()["document"]["id"] == original["id"]
    assert retry.json()["document"]["visibility"] == "private"


def test_chat_send_override_does_not_archive_and_unstamped_legacy_is_private(travel_pair):
    maya, jo, trip = travel_pair
    first = chat_file(jo, "sent-as-private-boarding-pass.pdf", visibility="shared")
    other = chat_file(jo, "legacy.pdf")
    pending = chat_file(jo, "manual-override.pdf", visibility="private")
    path = f"/api/chat/attachments/{pending['id']}/archive-to-trip"
    stale = jo.post(path, {"project_id": trip, "visibility": "shared", "members_version": "old"})
    assert stale.status_code == 409 and "manual-override.pdf" not in visible(maya, trip)
    shared = jo.post(path, {"project_id": trip, "visibility": "shared"})
    assert shared.status_code == 201 and shared.json()["document"]["visibility"] == "shared"
    send = jo.post("/api/chat/send", {"message": "请看看凭证", "cabin": "trips", "project_id": trip,
                                       "attachment_ids": [first["id"]], "attachment_visibility": {first["id"]: "private"}})
    assert send.status_code == 200
    assert "sent-as-private-boarding-pass.pdf" not in visible(jo, trip)
    reply = send.json()["messages"][-1]
    confirmed = jo.post(f"/api/chat/attachments/{first['id']}/archive-to-trip", {
        "project_id": trip, "message_id": reply["id"], "visibility": "private",
    })
    assert confirmed.status_code == 201, confirmed.text
    assert visible(jo, trip)["sent-as-private-boarding-pass.pdf"]["visibility"] == "private"
    with db_mod.get_db() as db:
        db.execute("UPDATE chat_attachments SET visibility=NULL WHERE id=?", (other["id"],))
    set_default(jo, "private")
    manual = jo.post(f"/api/chat/attachments/{other['id']}/archive-to-trip", {"project_id": trip})
    assert manual.status_code == 201 and manual.json()["document"]["visibility"] == "private"
    assert set(visible(maya, trip)) == {"manual-override.pdf"}


def test_distinct_files_can_be_toggled_independently_and_guest_links_only_offer_shared(travel_pair):
    maya, jo, trip = travel_pair
    payload = {"filename": "first.pdf", "mime_type": "application/pdf", "auto_parse": False,
               "data_url": "data:application/pdf;base64," + pdf("same contents")}
    dest = f"/api/trips/{trip}/documents"
    first = jo.post(dest, payload).json()["document"]
    assert jo.post(dest, payload).json()["document"]["id"] == first["id"]
    second = jo.post(dest, {**payload, "filename": "second.pdf"}).json()["document"]
    assert first["id"] != second["id"]
    assert jo.patch(f"{dest}/{second['id']}", {"visibility": "private"}).status_code == 200
    assert set(visible(maya, trip)) == {"first.pdf"}

    coop = maya.patch(f"/api/trips/{trip}/coop", {"enabled": True, "allow_write": True, "include_vault": True}).json()
    path = f"/api/public/trip-coop/{coop['coop']['token']}/documents"
    with TestClient(app_mod.app) as guest:
        assert guest.post(path, json={**payload, "visibility": "private"}).status_code == 422
        guest_doc = guest.post(path, json=payload).json()["document"]
        assert guest_doc["visibility"] == "shared" and guest_doc["uploader_user_id"] is None


@pytest.mark.parametrize("visibility", ["private", "shared"])
def test_parse_saved_booking_requires_own_document_in_writable_trip(travel_pair, visibility):
    maya, jo, trip = travel_pair
    base = f"/api/trips/{trip}"
    path = base + "/ingest/parse"
    src = "data:application/pdf;base64," + pdf("2031-04-12 NH959 ITM 14:10 -> NKG 16:00")
    doc = jo.post(base + "/documents", {
        "filename": "legs.pdf", "mime_type": "application/pdf", "data_url": src,
        "auto_parse": False, "auto_commit": False, "visibility": visibility,
    }).json()["document"]
    request = {"vault_doc_id": doc["id"], "visibility": "shared", "text": "Flight"}
    assert maya.post(path, request).status_code == 404
    assert jo.post(path, {**request, "image_data_url": src}).status_code == 422
    other = jo.post("/api/projects", {"name": "Other", "domain": "trip", "timezone": "Asia/Tokyo"}).json()["id"]
    assert jo.post(f"/api/trips/{other}/ingest/parse", request).status_code == 404
    for _ in range(2):
        parsed = jo.post(path, request)
        assert parsed.status_code == 200, parsed.text
        result = parsed.json()
        assert result["vault_doc"]["id"] == doc["id"]
        assert result["vault_doc"]["visibility"] == visibility
        assert any(row["badge"] == "NH959" for row in result["drafts"])
    assert len(jo.get(base + "/hub").json()["documents"]) == 1
    assert not any(row["project_id"] == trip for row in jo.get("/api/state").json()["trip_items"])
    with db_mod.get_db() as db:
        db.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND role='editor'", (trip,))
    assert jo.post(path, request).status_code == 403

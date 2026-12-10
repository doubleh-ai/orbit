"""Historical originals are suggested privately; the owner chooses whether and how to archive them."""

import base64
import json

import pytest

from server import agent_brain, db as db_mod
from test_v0140_trip_hub import make_flate_pdf
from test_v0171_coop_fixes import PNG_1PX, _setup


def historical_turn(actor, username, filename, *, project=None, text="", reply="", result=None, file_bytes=None):
    if file_bytes is None:
        file_bytes = make_flate_pdf([filename]) if filename.endswith(".pdf") else base64.b64decode(PNG_1PX)
    att = actor.post("/api/chat/attachments", {
        "filename": filename, "mime_type": "application/pdf" if filename.endswith(".pdf") else "image/png",
        "data_base64": base64.b64encode(file_bytes).decode(),
    }).json()
    with db_mod.get_db() as db:
        uid = db.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()[0]
        insert = ("INSERT INTO agent_messages (user_id,project_id,mode,sender_kind,speaker_slug,speaker_zh,speaker_en,"
                  "content_zh,content_en,action_json,created_at) VALUES(?,?,'router',?,'roam','Roam','Roam',?,'',?,1)")
        mid = db.execute(insert, (uid, project, "user", text, "")).lastrowid
        db.execute("UPDATE chat_attachments SET message_id=? WHERE id=? AND user_id=?", (mid, att["id"], uid))
        plan = json.dumps({"kind": "structured_plan", "results": result}) if result else ""
        db.execute(insert, (uid, project, "agent", reply, plan))
    return att["id"]


def candidates(actor, trip):
    return actor.get(f"/api/trips/{trip}/hub").json()["recoverable_attachments"]


def test_null_project_same_turn_flight_codes_are_suggestions_not_auto_shared(case_data):
    maya, jo, trip = case_data
    for badge in ("QX836", "XV222", "XV689", "QX257"):
        assert maya.post(f"/api/trips/{trip}/items", {"kind": "transit", "title": badge, "badge": badge}).status_code == 201
    hand = historical_turn(maya, "mayademo", "palm.png", project=trip, text="你好", reply="我看到的是手掌照片，继续看札幌行程吗？")
    low = historical_turn(maya, "mayademo", "a.pdf", text="看看这张", reply="QX8360 / XV2221 / 札幌")
    suggested = historical_turn(maya, "mayademo", "weekend_scan_01.pdf", text="这是我的行程",
                                reply="已从电子票看到 QX836 / XV222，再经 XV689、QX257 返回。")
    exact = historical_turn(maya, "mayademo", "weekend_scan_02.pdf", text="处理一下",
                            result=[{"type": "create_trip", "id": trip, "status": "applied"}])
    other = historical_turn(jo, "jodemo", "other-ticket.pdf", project=trip, text="机票")
    rows = candidates(maya, trip)
    assert [(r["id"], r["match"]) for r in rows] == [(exact, "confirmed"), (suggested, "suggested")]
    assert not {r["id"] for r in rows} & {hand, low, other}
    assert {r["id"] for r in candidates(jo, trip)} == {other}
    assert maya.get(f"/api/trips/{trip}/hub").json()["documents"] == []
    assert jo.get(f"/api/chat/attachments/{suggested}").status_code == 404
    assert jo.post(f"/api/chat/attachments/{suggested}/archive-to-trip", {"project_id": trip}).status_code == 404
    endpoint = f"/api/chat/attachments/{suggested}/archive-to-trip"
    private = maya.post(endpoint, {"project_id": trip, "visibility": "private"})
    assert private.status_code == 201 and private.json()["document"]["visibility"] == "private"
    assert maya.post(endpoint, {"project_id": trip, "visibility": "private"}).json()["document"]["id"] == private.json()["document"]["id"]
    assert {r["id"] for r in candidates(maya, trip)} == {exact}
    assert not jo.get(f"/api/trips/{trip}/hub").json()["documents"]
    shared = maya.post(f"/api/chat/attachments/{exact}/archive-to-trip", {"project_id": trip, "visibility": "shared"})
    assert shared.status_code == 201
    assert {d["id"] for d in jo.get(f"/api/trips/{trip}/hub").json()["documents"]} == {shared.json()["document"]["id"]}
    with db_mod.get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM trip_items WHERE project_id=?", (trip,)).fetchone()[0] == 4


def test_missing_files_repeated_digests_and_revoked_sources(case_data):
    maya, jo, trip = case_data
    linked = maya.post(f"/api/trips/{trip}/items", {"kind": "transit", "title": "QX836", "badge": "QX836"}).json()["id"]
    original = make_flate_pdf(["same bytes"])
    result = [{"type": "create_trip_item", "id": linked, "status": "applied"}]
    a = historical_turn(maya, "mayademo", "a.pdf", result=result, file_bytes=original)
    b = historical_turn(maya, "mayademo", "b.pdf", result=result, file_bytes=original)
    missing = historical_turn(maya, "mayademo", "missing.pdf", project=trip, text="这是电子客票")
    source = jo.post("/api/projects", {"name": "old shared project", "domain": "trip"}).json()["id"]
    assert jo.post(f"/api/projects/{source}/members", {"username": "mayademo", "role":"editor"}).status_code == 201
    revoked = historical_turn(maya, "mayademo", "old.pdf", project=source, result=result)
    with db_mod.get_db() as db:
        uid = db.execute("SELECT id FROM users WHERE username='mayademo'").fetchone()[0]
        agent_brain.remove_chat_attachment(uid, missing, "pdf")
        db.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (source, uid))
    selected = {r["id"] for r in candidates(maya, trip)}
    assert len(selected) == 1 and selected <= {a, b}
    assert maya.post(f"/api/chat/attachments/{revoked}/archive-to-trip", {"project_id": trip}).status_code == 404
    assert maya.post(f"/api/chat/attachments/{missing}/archive-to-trip", {"project_id": trip}).status_code == 404
    # A newer unrelated user message is a hard boundary, even when its response later creates this trip.
    unrelated = historical_turn(maya, "mayademo", "another.pdf", text="随便看看", reply="这张图看不清")
    historical_turn(maya, "mayademo", "ticket.pdf", text="帮我添加航班", result=result)
    assert unrelated not in {r["id"] for r in candidates(maya, trip)}


@pytest.fixture()
def case_data(tmp_path, monkeypatch):
    return _setup(tmp_path, monkeypatch)


def test_chat_suggests_only_own_confirmed_vouchers_and_requires_per_file_visibility(case_data):
    maya, jo, trip = case_data
    ticket = historical_turn(jo, "jodemo", "flight-ticket.pdf", project=trip)
    hotel = historical_turn(jo, "jodemo", "hotel-confirmation.pdf", project=trip, text="这是酒店订单")
    legacy = historical_turn(jo, "jodemo", "legacy-boarding-pass.pdf", project=trip)
    historical_turn(maya, "mayademo", "other-flight-ticket.pdf", project=trip)
    historical_turn(jo, "jodemo", "palm.png", project=trip, text="这是什么照片")
    with db_mod.get_db() as db:
        db.execute("UPDATE chat_attachments SET visibility='private' WHERE id=?", (hotel,))
        db.execute("UPDATE chat_attachments SET visibility=NULL WHERE id=?", (legacy,))
    def send(message, pid=None):
        resp = jo.post("/api/chat/send", {"mode":"direct", "cabin":"trips", "target":"roam", "message":message, "project_id":pid})
        assert resp.status_code == 200, resp.text
        return resp.json()["messages"][-1]
    prompt = "把我之前聊天里的凭证补到这趟行程"
    assert "先在出行舱选中" in send(prompt)["content"]["zh"]
    assert "可逐份核对" in send("找找我之前聊天里的凭证", trip)["content"]["zh"]
    assert not jo.get(f"/api/trips/{trip}/hub").json()["documents"]
    msg = send(prompt, trip)
    proposals = msg["meta"]["trip_archive_candidates"]
    assert {p["attachment_id"] for p in proposals} == {ticket, hotel, legacy}
    assert not jo.get(f"/api/trips/{trip}/hub").json()["documents"]
    for att, visibility in ((ticket, "shared"), (hotel, "private")):
        path = f"/api/chat/attachments/{att}/archive-to-trip"
        body = {"project_id": trip, "message_id": msg["id"]}
        assert jo.post(path, body).status_code == 422
        archived = jo.post(path, {**body, "visibility": visibility})
        assert archived.status_code == 201, archived.text
    assert {d["original_name"] for d in maya.get(f"/api/trips/{trip}/hub").json()["documents"]} == {"flight-ticket.pdf"}
    assert [p["attachment_id"] for p in send(prompt, trip)["meta"]["trip_archive_candidates"]] == [legacy]
    with db_mod.get_db() as db:
        assert {r[0] for r in db.execute("SELECT attachment_id FROM chat_trip_archives")} == {ticket, hotel}


def test_old_hotel_image_matched_by_booking_and_existing_stay_stays_for_review(case_data):
    maya, jo, trip = case_data
    maya.post(f"/api/trips/{trip}/items", {"kind":"stay", "title":"札幌站南口JR酒店"})
    hotel = historical_turn(jo, "jodemo", "IMG_001.png", reply="从这份酒店确认单读到：札幌站南口JR酒店，12 月 11 日入住。")
    historical_turn(jo, "jodemo", "IMG_002.pdf", reply="札幌站南口JR酒店附近有什么好吃的？")
    assert [(r["id"], r["match"]) for r in candidates(jo, trip)] == [(hotel, "suggested")]
    response = jo.post("/api/chat/send", {"cabin":"trips", "project_id":trip, "message":"把我之前聊天里的凭证补到这趟行程"})
    assert response.status_code == 200 and not response.json()["messages"][-1]["meta"].get("trip_archive_candidates")
    assert candidates(maya, trip) == []

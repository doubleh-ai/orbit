"""Tests for v0.14.0 Multi-person Trip Co-op Hub: PDF/Photo Stub Vault, Agent PDF Extraction, Google Drive Sync, Todos & Shared Memo."""

import base64
import io
import json
import zlib
from fastapi.testclient import TestClient

from server import ops, trip_hub
from test_orbit_api import app, owner, register


def make_flate_pdf(lines: list[str], *, use_tounicode_cjk: bool = False) -> bytes:
    """Construct a valid FlateDecode PDF (optionally with /ToUnicode CMap for CJK characters)."""
    cmap_obj = b""
    if use_tounicode_cjk:
        # Build a 2-byte /ToUnicode CMap for every unique character
        chars = list(dict.fromkeys("".join(lines)))
        code_map = {ch: idx + 1 for idx, ch in enumerate(chars)}
        bf_lines = [f"<{code:04X}> <{ord(ch):04X}>".encode("ascii") for ch, code in code_map.items()]
        cmap_stream = (
            b"/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
            + f"{len(bf_lines)} beginbfchar\n".encode("ascii")
            + b"\n".join(bf_lines)
            + b"\nendbfchar\nendcmap\n"
        )
        cmap_comp = zlib.compress(cmap_stream)
        cmap_obj = (
            f"5 0 obj\n<< /Length {len(cmap_comp)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
            + cmap_comp
            + b"\nendstream\nendobj\n"
        )
        content_ops = [b"BT /F1 12 Tf 40 740 Td"]
        for ln in lines:
            hex_str = "".join(f"{code_map[ch]:04X}" for ch in ln).encode("ascii")
            content_ops.append(b"<" + hex_str + b"> Tj 0 -18 Td")
        content_ops.append(b"ET")
        content_raw = b"\n".join(content_ops)
    else:
        content_ops = [b"BT /F1 12 Tf 40 740 Td"]
        for ln in lines:
            esc = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("utf-8")
            content_ops.append(b"(" + esc + b") Tj 0 -18 Td")
        content_ops.append(b"ET")
        content_raw = b"\n".join(content_ops)

    comp = zlib.compress(content_raw)
    pdf = (
        b"%PDF-1.4\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>\nendobj\n"
        + f"4 0 obj\n<< /Length {len(comp)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
        + comp
        + b"\nendstream\nendobj\n"
        + cmap_obj
        + b"%%EOF\n"
    )
    return pdf


def test_pure_stdlib_pdf_text_extraction_ascii_and_cjk_tounicode():
    pdf_ascii = make_flate_pdf(["Booking Confirmed: NH959 KIX 14:10 -> PVG 16:00 Economy 23A"])
    txt1 = trip_hub.extract_pdf_text(pdf_ascii)
    assert "NH959" in txt1 and "KIX" in txt1 and "14:10" in txt1

    pdf_cjk = make_flate_pdf(["返程机票确认单：CA725 杭州萧山 HGH 08:20 → 大阪关西 KIX 11:35"], use_tounicode_cjk=True)
    txt2 = trip_hub.extract_pdf_text(pdf_cjk)
    assert "CA725" in txt2 and "杭州萧山" in txt2 and "大阪关西" in txt2


def test_agent_chat_pdf_upload_parses_itinerary_and_archives_trip_stub(owner):
    # Create a trip first
    r_trip = owner.post("/api/projects", {
        "name": "关西冬日行", "domain": "trip", "destination": "Osaka",
        "timezone": "Asia/Tokyo", "start_date": "2026-12-15", "end_date": "2026-12-19",
    })
    assert r_trip.status_code == 201
    trip_id = r_trip.json()["id"]

    # Upload an airline e-ticket PDF to Agent Chat (/api/chat/attachments)
    pdf_bytes = make_flate_pdf([
        "ANA E-Ticket Itinerary Receipt",
        "NH959 KIX 14:10 -> PVG 16:00 2026-12-19 Seat 18A",
    ], use_tounicode_cjk=True)
    r_att = owner.post("/api/chat/attachments", {
        "filename": "ANA_NH959_Ticket.pdf",
        "mime_type": "application/pdf",
        "data_base64": base64.b64encode(pdf_bytes).decode("ascii"),
    })
    assert r_att.status_code == 201, r_att.text
    att_id = r_att.json()["id"]

    # Verify PDF attachment can be previewed inline
    r_get_att = owner.get(f"/api/chat/attachments/{att_id}")
    assert r_get_att.status_code == 200
    assert r_get_att.headers["content-type"] == "application/pdf"
    assert r_get_att.content.startswith(b"%PDF-")

    # Roam proposes the flight and an archive choice for the original.
    r_chat = owner.post("/api/chat/send", {
        "message": "帮我把这张机票 PDF 转换到行程里并留存存根",
        "cabin": "trips",
        "project_id": trip_id,
        "attachment_ids": [att_id],
    })
    assert r_chat.status_code == 200, r_chat.text
    last_msg = r_chat.json()["messages"][-1]
    assert [p["attachment_id"] for p in last_msg["meta"]["trip_archive_candidates"]] == [att_id]
    assert last_msg["action"] is not None
    assert not owner.get(f"/api/trips/{trip_id}/hub").json()["documents"]

    # Approving the itinerary and archiving the original are independent choices.
    r_act = owner.post(f"/api/chat/messages/{last_msg['id']}/action", {"action": "approve"})
    assert r_act.status_code == 200, r_act.text
    assert not owner.get(f"/api/trips/{trip_id}/hub").json()["documents"]
    archived = owner.post(f"/api/chat/attachments/{att_id}/archive-to-trip", {
        "message_id": last_msg["id"], "project_id": trip_id, "visibility": "private",
    })
    assert archived.status_code == 201, archived.text

    hub = owner.get(f"/api/trips/{trip_id}/hub").json()
    assert len(hub["documents"]) == 1
    doc = hub["documents"][0]
    assert doc["original_name"] == "ANA_NH959_Ticket.pdf"
    assert doc["doc_kind"] == "flight"
    assert doc["trip_item_id"] is not None

    # State endpoint surfaces linked_doc directly on the created flight item
    st = owner.get("/api/state").json()
    flight_item = next(i for i in st["trip_items"] if i["id"] == doc["trip_item_id"])
    assert flight_item["linked_doc"]["id"] == doc["id"]


def test_trip_hub_coop_link_guest_pdf_todos_memo_trash_and_gdrive_sync(app, owner, monkeypatch):
    trip_id = owner.post("/api/projects", {
        "name": "北海道四人同行", "domain": "trip", "destination": "Sapporo",
        "timezone": "Asia/Tokyo", "start_date": "2026-12-20", "end_date": "2026-12-25",
    }).json()["id"]

    # 1. Owner enables multi-person Co-op link with passcode & write permission
    r_coop = owner.patch(f"/api/trips/{trip_id}/coop", {
        "enabled": True,
        "allow_write": True,
        "include_vault": True,
        "include_memo": True,
        "passcode": "8899",
    })
    assert r_coop.status_code == 200
    coop_tok = r_coop.json()["coop"]["token"]
    assert r_coop.json()["coop"]["has_passcode"] is True

    # 2. Guest opens Co-op link without Orbit account
    guest = TestClient(app)
    locked = guest.get(f"/api/public/trip-coop/{coop_tok}").json()
    assert locked["locked"] is True

    assert guest.get(f"/api/public/trip-coop/{coop_tok}", headers={"X-Orbit-Trip-Code": "0000"}).status_code == 401
    unlocked = guest.get(f"/api/public/trip-coop/{coop_tok}", headers={"X-Orbit-Trip-Code": "8899"})
    assert unlocked.status_code == 200
    assert unlocked.json()["allow_write"] is True

    # 3. Guest uploads a Hotel Confirmation PDF with auto_parse + auto_commit!
    hotel_pdf = make_flate_pdf([
        "札幌JR塔日航酒店 确认号 #JR-808 入住 15:00 退房 11:00 Day 1"
    ], use_tounicode_cjk=True)
    r_gdoc = guest.post(
        f"/api/public/trip-coop/{coop_tok}/documents",
        headers={"X-Orbit-Trip-Code": "8899"},
        json={
            "filename": "Sapporo_Nikko_Hotel.pdf",
            "mime_type": "application/pdf",
            "data_url": "data:application/pdf;base64," + base64.b64encode(hotel_pdf).decode("ascii"),
            "auto_parse": True,
            "auto_commit": True,
            "guest_name": "小美",
        },
    )
    assert r_gdoc.status_code == 201, r_gdoc.text
    gdoc = r_gdoc.json()["document"]
    assert gdoc["uploader_name"] == "小美"
    assert len(r_gdoc.json()["committed_ids"]) >= 1

    # Guest can download/preview the archived PDF stub using code query param
    r_gfile = guest.get(f"{gdoc['file_url']}?code=8899")
    assert r_gfile.status_code == 200 and r_gfile.content == hotel_pdf

    # 4. Guest adds an unfinished trip todo & updates shared memo pad
    r_gtodo = guest.post(
        f"/api/public/trip-coop/{coop_tok}/todos",
        headers={"X-Orbit-Trip-Code": "8899"},
        json={"title": "预订蟹本家札幌站前本店晚餐", "stage": "booking", "guest_name": "阿杰"},
    )
    assert r_gtodo.status_code == 201
    todo_id = r_gtodo.json()["todo"]["id"]

    r_gmemo = guest.put(
        f"/api/public/trip-coop/{coop_tok}/memo",
        headers={"X-Orbit-Trip-Code": "8899"},
        json={"body_md": "### 民宿信息\n- 门锁密码：`#4512`\n- 退房时间：11:00", "guest_name": "小美"},
    )
    assert r_gmemo.status_code == 200
    assert r_gmemo.json()["memo"]["updated_by"] == "小美"

    # Guest checks off the unfinished todo
    r_chk = guest.patch(
        f"/api/public/trip-coop/{coop_tok}/todos/{todo_id}",
        headers={"X-Orbit-Trip-Code": "8899"},
        json={"done": True},
    )
    assert r_chk.status_code == 200 and r_chk.json()["todo"]["done"] is True

    # 5. Owner configures Google Drive backup & syncs all trip stubs
    uploaded_drive_reqs = []

    class FakeDriveOpener:
        def open(self, req, timeout=15.0):
            uploaded_drive_reqs.append(req.full_url)
            if "oauth2.googleapis.com/token" in req.full_url:
                return io.BytesIO(json.dumps({"access_token": "ya29.fake_drive_tok"}).encode("utf-8"))
            return io.BytesIO(json.dumps({
                "id": "1DriveFileId999",
                "name": "Sapporo_Nikko_Hotel.pdf",
                "webViewLink": "https://drive.google.com/file/d/1DriveFileId999/view",
            }).encode("utf-8"))

    monkeypatch.setattr(trip_hub, "_gdrive_opener", lambda _db: FakeDriveOpener())
    r_gd_cfg = owner.c.put("/api/trips/gdrive/config", json={
        "auth_mode": "oauth_refresh",
        "folder_input": "https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUvWxYz",
        "folder_name": "Orbit 行程存根",
        "auto_sync": True,
        "client_id": "cid.apps.googleusercontent.com",
        "client_secret": "csec_123",
        "refresh_token": "1//0g_refresh_xyz",
    }, headers=owner.h())
    assert r_gd_cfg.status_code == 200
    assert r_gd_cfg.json()["gdrive"]["configured"] is True
    assert r_gd_cfg.json()["gdrive"]["folder_id"] == "1AbCdEfGhIjKlMnOpQrStUvWxYz"

    r_sync = owner.post(f"/api/trips/{trip_id}/gdrive/sync-all", {})
    assert r_sync.status_code == 200 and r_sync.json()["synced"] == 1
    assert len(uploaded_drive_reqs) == 2

    hub_after = owner.get(f"/api/trips/{trip_id}/hub").json()
    assert hub_after["documents"][0]["storage_backend"] == "local+gdrive"
    assert hub_after["documents"][0]["gdrive_file_id"] == "1DriveFileId999"
    assert hub_after["storage"]["server_free_bytes"] > 0

    # 6. Deleting document & todo moves them to 30-day Trash and restores cleanly
    del_doc = owner.delete(f"/api/trips/{trip_id}/documents/{gdoc['id']}").json()
    del_todo = owner.delete(f"/api/trips/{trip_id}/todos/{todo_id}").json()
    assert len(owner.get(f"/api/trips/{trip_id}/hub").json()["documents"]) == 0
    assert len(owner.get(f"/api/trips/{trip_id}/hub").json()["todos"]) == 0

    assert owner.post(f"/api/trash/{del_doc['trash_id']}/restore", {}).status_code == 200
    assert owner.post(f"/api/trash/{del_todo['trash_id']}/restore", {}).status_code == 200
    restored_hub = owner.get(f"/api/trips/{trip_id}/hub").json()
    assert len(restored_hub["documents"]) == 1
    assert len(restored_hub["todos"]) == 1

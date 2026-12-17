import csv
import io
import json
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from server import config, db, llm, ops, travel
from test_orbit_api import app, morning_calendar, owner, register
from test_wave1_brain import _mock_live_gateway


@pytest.fixture
def member(app):
    session = register(app, "wave3-member")
    try:
        yield session
    finally:
        session.close()


def result(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def make_trip(session, **fields):
    return result(session.post("/api/projects", {
        "name": "A weekend away", "domain": "trip", "destination": "Kyoto",
        "start_date": "2026-09-18", "end_date": "2026-09-21", **fields,
    }), 201)["id"]


def test_expense_summary_share_totals_permissions_and_revocation(app, owner, member):
    trip_id = make_trip(owner)
    trip = f"/api/trips/{trip_id}"
    result(owner.post(f"/api/projects/{trip_id}/members", {"username": "wave3-member"}), 201)
    result(owner.post(f"{trip}/expenses", {"title": "Private dinner", "payer": "avery", "amount": 120,
                                             "currency": "CNY", "beneficiaries": ["avery", "wave3-member"]}), 201)
    result(owner.post(f"{trip}/expenses", {"title": "Private ticket", "payer": "wave3-member", "amount": 30,
                                             "currency": "CNY", "beneficiaries": ["wave3-member"]}), 201)
    with db.get_db() as conn:
        conn.execute("UPDATE users SET display_name='Traveler (@wave3-member)' WHERE username='wave3-member'")
    endpoint = f"{trip}/expense-summary-share"
    assert member.post(endpoint).status_code == 403
    assert result(owner.get(endpoint))["share_path"] == ""
    share = result(owner.post(endpoint))
    assert result(owner.post(endpoint)) == share
    token = share["share_path"].split("=", 1)[1]
    with TestClient(app) as guest:
        response = guest.get(f"/api/public/trip-expense-summary/{token}")
        payload = result(response)
        assert response.headers["cache-control"] == "no-store"
        assert set(payload) == {"title", "total_cny", "people", "settlements"}
        assert payload["total_cny"] == 150
        assert "wave3-member" not in response.text and "avery" not in response.text.casefold()
        assert sorted((p["paid_cny"], p["owed_cny"], p["balance_cny"]) for p in payload["people"]) == [(30, 90, -60), (120, 60, 60)]
        assert len(payload["settlements"]) == 1 and payload["settlements"][0]["amount_cny"] == 60
        assert "Private dinner" not in response.text and "Private ticket" not in response.text
        assert member.delete(endpoint).status_code == 403
        result(owner.delete(endpoint))
        assert guest.get(f"/api/public/trip-expense-summary/{token}").status_code == 404


def test_public_trip_pass_is_sanitized_revocable_and_expirable(app, owner, member):
    trip = make_trip(owner, name="A weekend away · internal@example.test", destination="Kyoto · CAD 19991",
                     description="Private planning discussion only")
    path = f"/api/trips/{trip}"
    result(owner.post(f"/api/projects/{trip}/members", {"username": "wave3-member"}), 201)
    assert member.post(f"{path}/share").status_code == 403
    result(owner.post(f"{path}/ingest/commit", {
        "kind": "activity", "day_index": 2, "title_zh": "Museum", "start_time": "10:30",
        "meta_en": "Meet at the north entrance",
    }), 201)
    result(owner.post(f"{path}/items", {"kind": "checklist", "title": "Private checklist"}), 201)
    result(owner.post(f"{path}/expenses", {
        "payer": "avery", "title": "Private receipt", "amount": 9977.23, "currency": "USD",
    }), 201)
    link = result(owner.post(f"{path}/share"))
    assert result(owner.post(f"{path}/share")) == link
    assert link["share_path"] == f'/?trip={link["token"]}'
    public = f'/api/public/trip/{link["token"]}'
    with TestClient(app) as guest:
        assert guest.post(f"{path}/share").status_code == 401
        response = guest.get(public)
        payload = result(response)
        assert response.headers["cache-control"] == "no-store"
        assert set(payload) == {"trip", "items"}
        assert set(payload["trip"]) == {"title", "destination", "start_date", "end_date", "status", "summary"}
        assert payload["trip"]["title"]["en"] == "A weekend away"
        assert payload["trip"]["destination"]["en"] == "Kyoto"
        assert payload["trip"]["summary"] == {"zh": "", "en": ""}
        item, = payload["items"]
        assert set(item) == {"title", "kind", "date", "time", "location", "notes"}
        assert (item["title"]["en"], item["date"], item["time"]) == ("Museum", "2026-09-19", "10:30")
        assert item["notes"] == {"zh": "", "en": ""}
        for sensitive in (
            "internal@example.test", "19991", "9977.23", "Private receipt", "Private checklist",
            "Private planning discussion only", "Meet at the north entrance",
        ):
            assert sensitive not in response.text
        assert member.delete(f"{path}/share").status_code == 403
        result(owner.delete(f"{path}/share"))
        assert guest.get(public).status_code == 404
        fresh = result(owner.post(f"{path}/share"))
        assert fresh["token"] != link["token"]
        with db.get_db() as conn:
            conn.execute("UPDATE trip_shares SET expires_at='2000-01-01T00:00:00+00:00' WHERE token=?", (fresh["token"],))
        assert guest.get(f'/api/public/trip/{fresh["token"]}').status_code == 404


def test_detailed_trip_share_keeps_existing_links_private_and_uses_confirmed_timing(app, owner, member):
    trip = make_trip(owner, name="札幌往返 | 12 月 11–14 日", destination="札幌",
                     start_date="2026-12-10", end_date="2026-12-15")
    path = f"/api/trips/{trip}"
    result(owner.post(f"/api/projects/{trip}/members", {"username": "wave3-member"}), 201)
    legacy = result(owner.post(f"{path}/share"))
    assert result(owner.get(f"{path}/share")) == {"share_path": ""}
    result(owner.post(f"{path}/ingest/commit", {
        "kind": "transit", "title_zh": "上海浦东 PVG → 大连周水子 DLC", "date": "2026-12-10",
        "start_time": "21:00", "end_time": "23:20", "origin_tz": "Asia/Shanghai",
        "dest_tz": "Asia/Shanghai", "badge": "CZ6212", "travelers": ["avery"],
    }), 201)
    result(owner.post(f"{path}/items", {
        "kind": "stay", "title": "机场附近酒店", "address": "大连市甘井子区示例路123号", "badge": "#ROOM-99",
        "day_index": 1, "end_day": 2, "start_time": "14:00", "end_time": "12:00", "travelers": ["avery"],
        "meta": "预订号 ROOM-99，仅限读者与 private@example.test",
    }), 201)
    result(owner.post(f"{path}/ingest/commit", {
        "kind": "transit", "title_zh": "杭州萧山 HGH → 大阪关西 KIX", "date": "2026-12-11",
        "start_time": "23:15", "end_time": "02:15", "day_offset": 1, "origin_tz": "Asia/Shanghai",
        "dest_tz": "Asia/Tokyo", "badge": "CA725", "travelers": ["wave3-member"],
    }), 201)
    result(owner.post(f"{path}/items", {
        "kind": "stay", "title": "札幌同行住宿", "address": "札幌市示例路999号", "day_index": 2, "end_day": 5,
        "start_time": "14:00", "end_time": "10:00", "travelers": [],
    }), 201)
    result(owner.post(f"{path}/ingest/commit", {
        "kind": "transit", "title_zh": "札幌新千岁 CTS → 东京成田 NRT", "date": "2026-12-15",
        "start_time": "10:30", "end_time": "12:10", "origin_tz": "Asia/Tokyo", "dest_tz": "Asia/Tokyo",
        "badge": "AB123", "meta_en": "Booking No. AB123", "travelers": ["avery"],
    }), 201)
    assert member.post(f"{path}/share", {"include_details": True}).status_code == 403
    assert member.get(f"{path}/share").status_code == 403
    rich = result(owner.post(f"{path}/share", {"include_details": True}))
    active = owner.get(f"{path}/share")
    assert result(active) == {"share_path": rich["share_path"]}
    assert active.headers["cache-control"] == "no-store"
    assert rich["token"] != legacy["token"]
    assert result(owner.post(f"{path}/share", {"include_details": True})) == rich
    assert result(owner.post(f"{path}/share")) == legacy

    with TestClient(app) as guest:
        old = result(guest.get(f'/api/public/trip/{legacy["token"]}'))
        assert set(old) == {"trip", "items"}
        assert all("traveler_ids" not in item and "end_time" not in item for item in old["items"])

        response = guest.get(f'/api/public/trip/{rich["token"]}')
        data = result(response)
        assert response.headers["cache-control"] == "no-store"
        assert data["trip"]["display_title"]["zh"] == "札幌往返"
        assert data["trip"]["shared_start_date"] == "2026-12-11"
        assert data["trip"]["shared_end_date"] == "2026-12-14"
        assert data["travelers"] == [
            {"id":"A","start_date":"2026-12-10","end_date":"2026-12-15"},
            {"id":"B","start_date":"2026-12-11","end_date":"2026-12-14"},
        ]
        hotel = next(x for x in data["items"] if x["title"]["zh"] == "机场附近酒店")
        assert (hotel["location"]["zh"], hotel["traveler_ids"], hotel["time"], hotel["end_date"]) == (
            "大连", ["A"], "14:00", "2026-12-11",
        )
        overnight = next(x for x in data["items"] if x.get("flight_number") == "CA725")
        assert (overnight["origin"]["zh"], overnight["destination_timezone"], overnight["end_time"],
                overnight["end_date"], overnight["traveler_ids"]) == (
            "杭州萧山 HGH", "Asia/Tokyo", "02:15", "2026-12-12", ["B"],
        )
        assert next(x for x in data["items"] if x["title"]["zh"] == "札幌同行住宿")["traveler_ids"] == []
        for private in ("wave3-member", "Avery", "ROOM-99", "示例路", "private@example.test", "AB123"):
            assert private not in response.text
        result(owner.delete(f"{path}/share"))
        assert result(owner.get(f"{path}/share")) == {"share_path": ""}
        for link in (rich, legacy):
            assert guest.get(f'/api/public/trip/{link["token"]}').status_code == 404


def test_smart_packing_deduplication_and_expense_csv(owner, member):
    trip_id = make_trip(owner)
    trip = f"/api/trips/{trip_id}"
    generate = f"{trip}/packing/generate"
    assert member.post(generate).status_code == 404
    existing = result(owner.post(f"{trip}/items", {"kind": "checklist", "title": "  SOCKS  "}), 201)
    result(owner.patch(f'/api/trips/items/{existing["id"]}', {"checked": True}))
    first = result(owner.post(generate))
    assert first["added"] >= 8
    assert {row["packing_category"] for row in first["items"]} >= {"essentials", "clothing", "tech", "weather"}
    socks = [row for row in first["items"] if row["title"]["en"].casefold() == "socks"]
    assert len(socks) == 1 and socks[0]["checked"]
    assert next(row for row in first["items"] if row["title"]["en"] == "Underwear")["meta"]["en"] == "×4"
    assert result(owner.post(generate)) == {"items": first["items"], "added": 0}
    assert member.get(f"{trip}/expenses.csv").status_code == 404

    result(owner.post(f"/api/projects/{trip_id}/members", {"username": "wave3-member"}), 201)
    assert owner.post(f"{trip}/expenses", {"title": "Train seat", "payer": "unlisted", "amount": 12}).status_code == 422
    expense = result(owner.post(f"{trip}/expenses", {
        "title": 'Dinner, "north room"', "payer": "wave3-member", "amount": 12.75, "category": "dining", "currency": "EUR",
    }), 201)
    row_path = f'{trip}/expenses/{expense["id"]}'
    assert member.delete(row_path).status_code == 404
    response = owner.get(f"{trip}/expenses.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    header, row = csv.reader(io.StringIO(response.text))
    assert header == ["Date", "Category", "Title", "Amount", "Currency"]
    assert date.fromisoformat(row[0])
    assert row[1:] == ["dining", 'Dinner, "north room"', "12.75", "EUR"]
    assert member.get(f"{trip}/expenses.csv").content == response.content
    result(owner.delete(row_path))
    assert owner.delete(row_path).status_code == 404
    assert list(csv.reader(io.StringIO(owner.get(f"{trip}/expenses.csv").text))) == [header]


def test_smart_packing_owns_generated_items_and_limits_model_input(owner, member, monkeypatch):
    trip_id = make_trip(owner)
    trip = f"/api/trips/{trip_id}"
    result(owner.post(f"/api/projects/{trip_id}/members", {"username": "wave3-member"}), 201)
    result(owner.post(f"{trip}/items", {"kind": "checklist", "title": "Shared umbrella"}), 201)
    result(member.post(f"{trip}/items", {"kind": "checklist", "title": "Shared travel plug"}), 201)
    prompts = []

    def packing(db, uid, agent, itinerary, existing):
        prompts.append([row["title_en"] for row in existing])
        return None

    monkeypatch.setattr(llm, "try_live_packing", packing)
    owner_items = result(owner.post(f"{trip}/packing/generate"))["items"]
    member_items = result(member.post(f"{trip}/packing/generate"))["items"]
    assert prompts == [["Shared umbrella"], ["Shared travel plug"]]
    generated = {row["id"] for row in owner_items if row["packing_category"]}
    assert generated and generated.isdisjoint(row["id"] for row in member_items)
    owner_item = next(iter(generated))
    assert member.patch(f"/api/trips/items/{owner_item}", {"checked": True}).status_code == 404
    member_state = result(member.get("/api/state"))["trip_items"]
    assert generated.isdisjoint(row["id"] for row in member_state)
    assert {row["title"]["en"] for row in member_state if row["project_id"] == trip_id} >= {
        "Shared umbrella", "Shared travel plug",
    }


def test_guest_booking_and_calendar_use_public_projections(app, member, morning_calendar):
    assert member.post("/api/schedule/booking-links", {"target_date": "2026-02-30"}).status_code == 422
    info = result(member.get("/api/me"))["user"]
    result(member.post("/api/schedule/blocks", {"title": "Personal calendar event", "start": "06:30", "end": "07:00"}), 201)
    link = result(member.post("/api/schedule/booking-links", {"title_en": "Planning session · internal@example.test"}), 201)
    path = f'/api/public/meet/{link["token"]}'
    with TestClient(app) as guest:
        response = guest.get(path)
        booking = result(response)
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["cache-control"] == "no-store"
        assert booking["title"]["en"] == "Planning session"
        assert set(booking) == {"host_city", "guest_tz", "guest_city", "title", "target_date", "duration_min", "slots", "catalog"}
        assert info["display_name"] not in response.text and link["token"] not in response.text
        assert guest.post(f"{path}/book", json={"guest_name": "Visitor", "slot_start": "07:15"}).status_code == 409
        slot = booking["slots"][0]["host_start"]
        assert result(guest.post(f"{path}/book", json={"guest_name": "Visitor", "slot_start": slot}), 201) == {"ok": True}
        calendar = guest.get(info["ics_path"])
        assert calendar.status_code == 200 and calendar.headers["cache-control"] == "no-store"
        assert info["display_name"] not in calendar.text
        assert re.search(r"^UID:[a-f0-9]{64}@", calendar.text, re.MULTILINE)
        assert "SUMMARY:Personal calendar event" in calendar.text
        with db.get_db() as conn:
            conn.execute("UPDATE users SET is_active=0 WHERE id=?", (info["id"],))
        assert guest.get(path).status_code == 404
        assert guest.post(f"{path}/book", json={"guest_name": "Visitor", "slot_start": slot}).status_code == 404
        assert guest.get(info["ics_path"]).status_code == 404


def test_booking_parser_routes_gemini_credential_only_to_native_host(monkeypatch):
    requests = []

    class FixtureGateway:
        def open(self, request, timeout):
            requests.append(request)
            draft = {"kind": "stay", "title_zh": "Station hotel"}
            data = {"candidates": [{"content": {"parts": [{"text": json.dumps(draft)}]}}]}
            return io.BytesIO(json.dumps(data).encode())

    monkeypatch.setattr(ops, "build_llm_opener", lambda url, proxy: FixtureGateway())
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("ORBIT_LLM_API_KEY", "gateway-fixture")
    monkeypatch.setenv("ORBIT_LLM_BASE_URL", "https://example.org/v1")
    local = travel.parse_booking("Hotel near station 2026-02-30", trip_start="2026-02-27")
    assert local["engine"] == "rules" and local["day_index"] == 1 and not requests

    monkeypatch.setenv("ORBIT_LLM_PROVIDER", "gemini")
    monkeypatch.delenv("ORBIT_LLM_BASE_URL")
    assert travel.parse_booking("Station hotel")["engine"] == "gemini-text"
    request, = requests
    assert request.host == "generativelanguage.googleapis.com"
    assert "gateway-fixture" not in request.full_url
    assert request.get_header("X-goog-api-key") == "gateway-fixture"


def test_booking_ingest_uses_configured_openai_gateway_vision_and_multi_leg(owner, monkeypatch):
    trip = make_trip(owner, name="Sapporo Trip", destination="Sapporo", start_date="2026-12-11", end_date="2026-12-14")
    captured = []

    class VisionGateway:
        def open(self, request, timeout):
            captured.append(request)
            reply = {
                "bookings": [
                    {
                        "kind": "flight",
                        "badge": "CA725",
                        "date": "2026-12-11",
                        "origin_code": "HGH",
                        "dest_code": "KIX",
                        "title_zh": "杭州萧山 → 大阪关西",
                        "title_en": "Hangzhou → Osaka Kansai",
                        "start_time": "8:00",
                        "end_time": "11:15",
                        "origin_tz": "Asia/Shanghai",
                        "dest_tz": "Asia/Tokyo",
                        "day_offset": 0,
                        "meta_zh": "T4 -> T1 联系电话 13800138000",
                        "meta_en": "T4 -> T1 phone 13800138000",
                    },
                    {
                        "kind": "transit",
                        "badge": "MM111",
                        "date": "2026-12-14",
                        "origin_code": "KIX",
                        "dest_code": "CTS",
                        "title_zh": "大阪关西 KIX → 札幌新千岁 CTS",
                        "title_en": "Osaka Kansai KIX → Sapporo CTS",
                        "start_time": "13:55",
                        "end_time": "15:50",
                        "origin_tz": "Asia/Tokyo",
                        "dest_tz": "Asia/Tokyo",
                        "day_offset": 0,
                        "meta_zh": "T2 -> D 经济舱",
                        "meta_en": "T2 -> D Economy",
                    },
                ]
            }
            payload = {
                "choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 320, "completion_tokens": 180},
            }
            return io.BytesIO(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr(ops, "build_llm_opener", lambda url, proxy: VisionGateway())
    with db.get_db() as conn:
        ops.set_setting(conn, "llm_provider", "openai-compatible")
        ops.set_setting(conn, "llm_base_url", "https://gateway.example.test/v1")
        ops.set_setting(conn, "llm_model", "gpt-6.2-sol")
        ops.set_setting(conn, "llm_api_key", "sk-booking-fixture")

    png_1x1 = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
    parsed = result(owner.post(f"/api/trips/{trip}/ingest/parse", {
        "filename": "roundtrip.png",
        "image_data_url": png_1x1,
    }))
    assert len(captured) == 1
    req = captured[0]
    assert req.full_url == "https://gateway.example.test/v1/chat/completions"
    assert req.get_header("Authorization") == "Bearer sk-booking-fixture"
    sent = json.loads(req.data.decode("utf-8"))
    assert sent["model"] == "gpt-6.2-sol"
    assert sent["max_completion_tokens"] >= 4096 and "temperature" not in sent
    user_parts = sent["messages"][1]["content"]
    assert isinstance(user_parts, list) and any(p.get("type") == "image_url" for p in user_parts)

    assert parsed["engine"]["mode"] == "live_gateway"
    assert parsed["engine"]["model"] == "gpt-6.2-sol"
    assert len(parsed["drafts"]) == 2
    assert parsed["draft"] == parsed["drafts"][0]
    first, second = parsed["drafts"]
    assert first["badge"] == "CA725" and first["day_index"] == 1 and first["start_time"] == "08:00"
    assert "HGH" in first["title_zh"] and "KIX" in first["title_zh"]
    assert "13800138000" not in first["meta_zh"] and "[redacted]" in first["meta_zh"]
    assert second["badge"] == "MM111" and second["day_index"] == 4

    with db.get_db() as conn:
        row = conn.execute(
            "SELECT agent_slug, model, mode FROM llm_ledger WHERE mode='booking_vision' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert row is not None and row["agent_slug"] == "roam" and row["model"] == "gpt-6.2-sol"

    # Text-only model with image attachment falls back gracefully with explicit vision_unsupported reason
    with db.get_db() as conn:
        ops.set_setting(conn, "llm_model", "deepseek-chat")
    fallback = result(owner.post(f"/api/trips/{trip}/ingest/parse", {
        "filename": "ticket.png",
        "image_data_url": png_1x1,
    }))
    assert fallback["engine"]["mode"] == "gateway_error"
    assert fallback["engine"]["reason"] == "vision_unsupported"
    assert fallback["drafts"] == [] and fallback["draft"] is None


@pytest.mark.parametrize("budget_available", [True, False])
def test_smart_packing_gateway_and_budget(owner, monkeypatch, budget_available):
    trip = make_trip(owner)
    mock = _mock_live_gateway(monkeypatch, json.dumps(
        [{"title_zh": "晾衣绳", "title_en": "Travel clothesline", "category": "clothing", "quantity": 2}],
    ))
    if not budget_available:
        uid = result(owner.get("/api/me"))["user"]["id"]
        with db.get_db() as conn:
            conn.execute("UPDATE personal_agents SET monthly_budget_cny=1 WHERE user_id=? AND slug='roam'", (uid,))
            conn.execute(
                "INSERT INTO llm_ledger(user_id,agent_slug,model,cost_cny,created_at) VALUES(?, 'roam', 'fixture', 1, unixepoch())",
                (uid,),
            )
    packed = result(owner.post(f"/api/trips/{trip}/packing/generate"))
    assert bool(mock.requests) == budget_available
    assert any(row["title"]["en"] == "Travel clothesline" for row in packed["items"]) == budget_available
    assert packed["added"] > 0


def test_habits_crud_window_and_streaks(app, owner, member, monkeypatch):
    from server import app as orbit_app

    today = date(2026, 9, 21)  # Monday, so weekdays can cross a weekend at the edge of the matrix.
    monkeypatch.setattr(orbit_app, "_today", lambda _user: today.isoformat())
    habit = result(member.post("/api/habits", {"title": "Morning walk"}), 201)
    url = f'/api/habits/{habit["id"]}'
    assert (habit["cadence"], habit["target_per_week"], habit["logs"]) == ("daily", 7, [])
    assert owner.patch(url, {"active": False}).status_code == 404
    assert owner.post(f"{url}/toggle", {"log_date": today.isoformat()}).status_code == 404
    assert owner.delete(url).status_code == 404
    for days_ago in range(18, -1, -1):
        updated = result(member.post(f"{url}/toggle", {"log_date": (today - timedelta(days=days_ago)).isoformat()}))
    assert len(updated["logs"]) == 14
    assert (updated["current_streak"], updated["longest_streak"]) == (19, 19)
    updated = result(member.post(f"{url}/toggle", {"log_date": (today - timedelta(days=1)).isoformat()}))
    assert (updated["current_streak"], updated["longest_streak"]) == (1, 17)
    updated = result(member.patch(url, {"title": "Walk before work", "cadence": "weekdays", "target_per_week": 4}))
    assert (updated["current_streak"], updated["longest_streak"]) == (13, 13)
    assert member.post(f"{url}/toggle", {"log_date": "2026-09-20"}).status_code == 422
    assert member.post(f"{url}/toggle", {"log_date": "2026-02-30"}).status_code == 422
    assert member.post(f"{url}/toggle", {"log_date": "2026-09-22"}).status_code == 422
    assert result(member.patch(url, {"active": False}))["active"] == 0
    assert member.post(f"{url}/toggle", {"log_date": today.isoformat()}).status_code == 422
    assert result(member.patch(url, {"active": True}))["active"] == 1
    assert result(member.get("/api/state"))["habits"] == result(member.get("/api/habits"))["habits"]
    result(member.delete(url))
    assert result(member.get("/api/habits")) == {"habits": []}
    with db.get_db() as conn:
        assert conn.execute("SELECT 1 FROM habit_logs WHERE habit_id=?", (habit["id"],)).fetchone() is None


def test_journal_crud_shutdown_upsert_and_demo_backfill(owner, member):
    seeded = result(owner.get("/api/state"))
    assert len(seeded["habits"]) == 3
    assert all(10 <= len(habit["logs"]) <= 14 for habit in seeded["habits"])
    assert {entry["source"] for entry in seeded["journal_entries"]} == {"manual", "shutdown"}
    owner.start(owner.c.post("/api/auth/demo"))
    backfilled = result(owner.get("/api/state"))
    assert backfilled["habits"] == seeded["habits"]
    assert backfilled["journal_entries"] == seeded["journal_entries"]
    for habit in seeded["habits"]:
        result(owner.delete(f'/api/habits/{habit["id"]}'))
    for entry in seeded["journal_entries"]:
        result(owner.delete(f'/api/journal/{entry["id"]}'))
    owner.start(owner.c.post("/api/auth/demo"))
    assert result(owner.get("/api/habits")) == {"habits": []}
    assert result(owner.get("/api/journal")) == {"journal_entries": []}

    entry = result(member.post("/api/journal", {"title": "Quiet morning", "body": "Cleared my desk", "mood": "focused"}), 201)
    entry_path = f'/api/journal/{entry["id"]}'
    assert entry["source"] == "manual"
    assert owner.delete(entry_path).status_code == 404
    assert owner.patch(entry_path, {"body": "Private edit"}).status_code == 404
    assert result(member.patch(entry_path, {"body": "Cleared my inbox", "mood": "energized"}))["mood"] == "energized"
    result(member.post("/api/rituals/shutdown", {"note": "   ", "roll_unfinished": False, "enable_dnd": False}))
    assert result(member.get("/api/journal"))["journal_entries"][0]["id"] == entry["id"]
    result(member.post("/api/rituals/shutdown", {"note": "Finished the outline"}))
    first = next(row for row in result(member.get("/api/journal"))["journal_entries"] if row["source"] == "shutdown")
    result(member.post("/api/rituals/shutdown", {"note": "Sent the outline for review"}))
    state = result(member.get("/api/state"))
    shutdown, = [row for row in state["journal_entries"] if row["source"] == "shutdown"]
    assert (shutdown["id"], shutdown["entry_date"], shutdown["body"]) == (first["id"], state["today"], "Sent the outline for review")
    result(member.delete(entry_path))
    assert result(member.get("/api/journal"))["journal_entries"] == [shutdown]


def test_export_is_complete_and_user_scoped(app, owner, member):
    shared = make_trip(owner, name="Shared owner's itinerary")
    result(owner.post(f"/api/projects/{shared}/members", {"username": "wave3-member"}), 201)
    result(member.post(f"/api/trips/{shared}/items", {"kind": "checklist", "title": "Personal travel plug"}), 201)
    result(member.post(f"/api/trips/{shared}/expenses", {"title": "Personal train seat", "payer": "avery", "amount": 23}), 201)
    result(owner.post(f"/api/trips/{shared}/expenses", {"title": "Other owner's seat", "payer": "wave3-member", "amount": 51}), 201)
    result(member.post("/api/journal", {"body": "Private entry from export owner"}), 201)
    result(owner.post("/api/journal", {"body": "Other user's private entry"}), 201)
    habit = result(member.post("/api/habits", {"title": "Read a chapter"}), 201)
    today = result(member.get("/api/state"))["today"]
    result(member.post(f'/api/habits/{habit["id"]}/toggle', {"log_date": today}))
    response = member.get("/api/me/export.json")
    payload = result(response)
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"] == f'attachment; filename="orbit-export-{today}.json"'
    assert set(payload) >= {
        "profile", "projects", "tasks", "task_subtasks", "task_comments", "schedule_blocks", "focus_sessions", "trips",
        "trip_items", "trip_expenses", "trip_packing", "vault_items", "habits", "habit_logs", "journal_entries",
        "memories", "autopilot_runs", "exported_at",
    }
    assert payload["profile"]["username"] == "wave3-member"
    assert "password_hash" not in payload["profile"] and "ics_token" not in payload["profile"]
    assert all(row["owner_id"] == payload["profile"]["id"] for row in payload["projects"] + payload["tasks"])
    assert [row["title_en"] for row in payload["trip_packing"]] == ["Personal travel plug"]
    assert [row["title_en"] for row in payload["trip_expenses"]] == ["Personal train seat"]
    assert [row["habit_id"] for row in payload["habit_logs"]] == [habit["id"]]
    assert [row["body"] for row in payload["journal_entries"]] == ["Private entry from export owner"]
    for foreign_value in ("Shared owner's itinerary", "Other user's private entry", "Other owner's seat"):
        assert foreign_value not in response.text
    with TestClient(app) as guest:
        assert guest.get("/api/me/export.json").status_code == 401


def test_ops_audit_and_snapshot_rolling_vault(owner, member, tmp_path, monkeypatch):
    token = "fixture-ops-token"
    monkeypatch.setenv("ORBIT_OPS_TOKEN", token)
    ops_headers = {"X-Orbit-Ops-Token": token, "X-Orbit-Ops-Principal": "fixture-operator"}
    action_headers = {**ops_headers, "X-Orbit-Ops-Action": "1"}
    client = owner.c
    vault = "/api/ops/snapshots"
    for route in ("/api/ops/audit", vault, f"{vault}/orbit-snapshot-20260101-000000.db", "/api/ops/backup.db"):
        assert client.get(route).status_code == 403
        assert client.get(route, headers={"X-Orbit-Ops-Token": "invalid"}).status_code == 403
    assert client.post("/api/ops/snapshots", headers=ops_headers).status_code == 403
    result(client.post("/api/ops/registration", headers=action_headers, json={"registration_mode": "invite_only"}))
    result(client.post("/api/ops/test-llm", headers=action_headers))
    key = "fixture-private-model-key"
    result(client.post("/api/ops/llm", headers=action_headers, json={"llm_model": "fixture-model", "llm_api_key": key}))
    invite = result(client.post("/api/ops/invites", headers=action_headers, json={"label": "Guest"}), 201)
    result(client.delete(f'/api/ops/invites/{invite["code"]}', headers=action_headers))
    member_id = result(member.get("/api/me"))["user"]["id"]
    result(client.patch(f"/api/ops/users/{member_id}", headers=action_headers, json={"is_owner": True}))
    result(client.patch(f"/api/ops/users/{member_id}", headers=action_headers, json={"is_active": False}))

    created = []
    directory = config.db_path().parent / "snapshots"
    directory.mkdir()
    malformed = "orbit-snapshot-20261939-000000.db"
    (directory / malformed).touch()
    assert result(client.get(vault, headers=ops_headers)) == {"snapshots": []}
    assert client.get(f"{vault}/{malformed}", headers=ops_headers).status_code == 404
    assert client.delete(f"{vault}/{malformed}", headers=action_headers).status_code == 404
    for i in range(9):
        snapshots = result(client.post(vault, headers=action_headers), 201)["snapshots"]
        assert len(snapshots) == min(i + 1, 7)
        created.append(snapshots[0]["name"])
    assert len(set(created)) == 9
    snapshots = result(client.get(vault, headers=ops_headers))["snapshots"]
    assert [row["name"] for row in snapshots] == created[-7:][::-1]
    assert all(re.fullmatch(r"orbit-snapshot-\d{8}-\d{6}\.db", row["name"]) for row in snapshots)
    assert {path.name for path in directory.glob("*.db")} == {*created[-7:], malformed}
    assert client.get(f"{vault}/{created[0]}", headers=ops_headers).status_code == 404
    symlink = "orbit-snapshot-20000101-000000.db"
    (config.db_path().parent / "snapshots" / symlink).symlink_to(config.db_path())
    for name in ("%2e%2e%2Forbit.db", symlink):
        assert client.get(f"{vault}/{name}", headers=ops_headers).status_code == 404
        assert client.delete(f"{vault}/{name}", headers=action_headers).status_code == 404
    downloaded = client.get(f"{vault}/{created[-1]}", headers=ops_headers)
    assert downloaded.status_code == 200 and f'filename="{created[-1]}"' in downloaded.headers["content-disposition"]
    assert len(downloaded.content) == snapshots[0]["size_bytes"]
    copy = tmp_path / "downloaded.db"
    copy.write_bytes(downloaded.content)
    with closing(sqlite3.connect(copy)) as restored:
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert restored.execute("SELECT COUNT(*) FROM habits").fetchone() == (3,)
        assert ops.get_setting(restored, "llm_model") == "fixture-model"
    assert len(result(client.delete(f"{vault}/{created[-1]}", headers=action_headers))["snapshots"]) == 6
    assert client.get(f"{vault}/{created[-1]}", headers=ops_headers).status_code == 404
    audit = client.get("/api/ops/audit?limit=50", headers=ops_headers)
    entries = result(audit)["entries"]
    actions = [row["action"] for row in entries]
    assert actions[0] == "snapshot_delete" and actions.count("snapshot_create") == 9
    assert [row["target"] for row in entries if row["action"] == "snapshot_prune"] == created[:2][::-1]
    assert [row["target"] for row in entries if row["action"] == "snapshot_download"] == created[-1:]
    assert set(actions) >= {
        "llm_config_update", "llm_test", "registration_mode_update", "invite_create", "invite_revoke",
        "user_role_update", "user_disable",
    }
    assert all(row["actor"] == "fixture-operator" for row in entries)
    assert key not in audit.text and invite["code"] not in audit.text
    assert result(client.get("/api/ops/audit?limit=2", headers=ops_headers))["entries"] == entries[:2]

    def audit_unavailable(*args, **kwargs):
        raise sqlite3.OperationalError("test audit write failed")

    before = result(client.get(vault, headers=ops_headers))
    with monkeypatch.context() as patch:
        patch.setattr(ops, "log_ops_action", audit_unavailable)
        with pytest.raises(sqlite3.OperationalError):
            client.delete(f"{vault}/{created[-2]}", headers=action_headers)
        with pytest.raises(sqlite3.OperationalError):
            client.post(vault, headers=action_headers)
    assert result(client.get(vault, headers=ops_headers)) == before
    assert result(client.get("/api/ops/audit", headers=ops_headers))["entries"] == entries

    temporary_backup = tmp_path / "temporary-backup.db"
    temporary_backup.write_bytes(b"temporary backup fixture")
    monkeypatch.setattr(ops, "_write_backup", lambda: temporary_backup)
    response = client.get("/api/ops/backup.db", headers={**ops_headers, "Range": "bytes=16384-"})
    assert response.status_code == 416
    assert not temporary_backup.exists()


def test_sensitive_ops_reads_and_mutations_require_configured_token_in_demo(owner, monkeypatch):
    monkeypatch.setenv("ORBIT_DEMO", "1")
    monkeypatch.delenv("ORBIT_OPS_TOKEN", raising=False)
    client = owner.c
    routes = ("/api/ops/audit", "/api/ops/snapshots", "/api/ops/snapshots/orbit-snapshot-20260101-000000.db",
              "/api/ops/backup.db")
    assert client.get("/api/ops/state").status_code == 200
    for route in routes:
        assert client.get(route).status_code == 503
    assert client.post(routes[1], headers={"X-Orbit-Ops-Action": "1"}).status_code == 503
    assert client.delete(routes[2], headers={"X-Orbit-Ops-Action": "1"}).status_code == 503


@pytest.mark.parametrize("link_type", ["meet", "trip"])
def test_guest_shell_has_private_response_headers(owner, link_type, tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<title>Orbit</title>", encoding="utf-8")
    monkeypatch.setattr(config, "WEB_DIST", tmp_path)
    response = owner.c.get("/", params={link_type: "sample-link"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-robots-tag"] == "noindex, nofollow"

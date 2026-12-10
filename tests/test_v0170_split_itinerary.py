"""Tests for v0.17.0 Shared Spine + Personal Tracks (Multi-Traveler Split & Converging Itineraries)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from server import app as app_mod, db as db_mod, security


class _Actor:
    def __init__(self, app, username: str, display_name: str):
        self.client = TestClient(app)
        res = self.client.post(
            "/api/auth/register",
            json={"username": username, "display_name": display_name, "password": "orbit-password-123"},
        )
        assert res.status_code in (200, 201), res.text
        self.csrf = res.json()["csrf"]
        self.user = res.json()["user"]

    def get(self, path: str):
        return self.client.get(path)

    def post(self, path: str, body: dict | None = None):
        return self.client.post(path, json=body or {}, headers={"X-Orbit-CSRF": self.csrf})

    def patch(self, path: str, body: dict | None = None):
        return self.client.patch(path, json=body or {}, headers={"X-Orbit-CSRF": self.csrf})

    def delete(self, path: str):
        return self.client.delete(path, headers={"X-Orbit-CSRF": self.csrf})


def test_split_flights_shared_hotel_convergence_radar_and_calendar_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ORBIT_DEMO", "1")
    db_mod.init_db()
    security.reset_throttle()
    simon = _Actor(app_mod.app, "simon", "Simon")
    briedgy = _Actor(app_mod.app, "briedgy", "Briedgy")

    made = simon.post(
        "/api/projects",
        {
            "name": "北海道冬日同行",
            "domain": "trip",
            "destination": "札幌",
            "timezone": "Asia/Tokyo",
            "start_date": "2026-12-11",
            "end_date": "2026-12-14",
        },
    )
    assert made.status_code == 201
    trip_id = made.json()["id"]

    inv = simon.post(f"/api/projects/{trip_id}/members", {"username": "briedgy", "role": "editor"})
    assert inv.status_code == 201

    # Shared multi-night hotel (Day 1 check-in -> Day 4 check-out, travelers=[])
    stay_res = simon.post(
        f"/api/trips/{trip_id}/ingest/commit",
        {
            "kind": "stay",
            "day_index": 1,
            "end_day": 4,
            "badge": "#JRT-808",
            "title_zh": "札幌 JR Tower 日航酒店",
            "title_en": "JR Tower Hotel Nikko Sapporo",
            "start_time": "15:00",
            "end_time": "11:00",
            "dest_tz": "Asia/Tokyo",
            "meta_zh": "连住 3 晚 · 札幌站直连",
            "meta_en": "3 nights · Direct Sapporo Station access",
            "travelers": [],
        },
    )
    assert stay_res.status_code == 201

    # Simon's personal outbound: HGH -> KIX (08:00-11:15), KIX -> CTS (13:55-15:50)
    assert simon.post(
        f"/api/trips/{trip_id}/ingest/commit",
        {
            "kind": "transit",
            "day_index": 1,
            "badge": "CA145",
            "title_zh": "杭州 HGH → 大阪 KIX",
            "title_en": "Hangzhou HGH → Osaka KIX",
            "start_time": "08:00",
            "end_time": "11:15",
            "origin_tz": "Asia/Shanghai",
            "dest_tz": "Asia/Tokyo",
            "travelers": ["simon"],
        },
    ).status_code == 201
    assert simon.post(
        f"/api/trips/{trip_id}/ingest/commit",
        {
            "kind": "transit",
            "day_index": 1,
            "badge": "MM105",
            "title_zh": "大阪 KIX → 札幌 CTS",
            "title_en": "Osaka KIX → Sapporo CTS",
            "start_time": "13:55",
            "end_time": "15:50",
            "origin_tz": "Asia/Tokyo",
            "dest_tz": "Asia/Tokyo",
            "travelers": ["simon"],
        },
    ).status_code == 201

    # Simon's personal return on Day 4: CTS -> HGH
    assert simon.post(
        f"/api/trips/{trip_id}/ingest/commit",
        {
            "kind": "transit",
            "day_index": 4,
            "badge": "CA146",
            "title_zh": "札幌 CTS → 杭州 HGH",
            "title_en": "Sapporo CTS → Hangzhou HGH",
            "start_time": "17:10",
            "end_time": "20:40",
            "origin_tz": "Asia/Tokyo",
            "dest_tz": "Asia/Shanghai",
            "travelers": ["simon"],
        },
    ).status_code == 201

    # Briedgy's personal outbound on Day 1: PVG -> CTS (12:30-16:35), NO return flight yet!
    # Note: 12:30 PVG is only 1h15m after Simon's 11:15 KIX landing, which MUST NOT trigger a false cross-airport transfer!
    assert briedgy.post(
        f"/api/trips/{trip_id}/ingest/commit",
        {
            "kind": "transit",
            "day_index": 1,
            "badge": "MU279",
            "title_zh": "上海 PVG → 札幌 CTS",
            "title_en": "Shanghai PVG → Sapporo CTS",
            "start_time": "12:30",
            "end_time": "16:35",
            "origin_tz": "Asia/Shanghai",
            "dest_tz": "Asia/Tokyo",
            "travelers": ["briedgy"],
        },
    ).status_code == 201

    # Shared activity on Day 2
    assert simon.post(
        f"/api/trips/{trip_id}/items",
        {"kind": "activity", "day_index": 2, "start_time": "18:30", "title": "薄野汤咖喱晚餐", "travelers": []},
    ).status_code == 201

    # 1. Verify Radar: Convergence hint at CTS (45m wait), zero false cross-airport transfer, missing_return ONLY for Briedgy
    radar = simon.get(f"/api/trips/{trip_id}/radar").json()
    convergences = radar["convergences"]
    assert len(convergences) == 1
    c0 = convergences[0]
    assert c0["day"] == 1 and c0["kind"] == "meetup"
    assert c0["location_code"] == "CTS" and c0["wait_min"] == 45
    assert "札幌 JR Tower 日航酒店" in c0["detail"]["zh"]

    cross_alerts = [a for a in radar["alerts"] if a["kind"] == "cross_airport_transfer"]
    assert cross_alerts == [], f"Unexpected cross-traveler transfer alert: {cross_alerts}"

    missing_returns = [a for a in radar["alerts"] if a["kind"] == "missing_return"]
    assert len(missing_returns) == 1
    assert missing_returns[0]["travelers"] == ["briedgy"]
    assert "Briedgy" in missing_returns[0]["title"]["zh"]
    assert missing_returns[0]["suggested_search"] == {"origin": "CTS", "destination": "PVG", "date": "2026-12-14"}

    # 2. Verify Personal Calendar & Timezone Jump Isolation
    simon_day1 = simon.get("/api/state?schedule_date=2026-12-11").json()
    simon_trip_badges = {b.get("badge") for b in simon_day1["schedule"] if b["kind"] == "trip"}
    assert "CA145" in simon_trip_badges and "MM105" in simon_trip_badges
    assert "MU279" not in simon_trip_badges
    assert simon_day1["tz_jump"]["badge"] == "CA145"

    briedgy_day1 = briedgy.get("/api/state?schedule_date=2026-12-11").json()
    briedgy_trip_badges = {b.get("badge") for b in briedgy_day1["schedule"] if b["kind"] == "trip"}
    assert "MU279" in briedgy_trip_badges
    assert "CA145" not in briedgy_trip_badges and "MM105" not in briedgy_trip_badges
    assert briedgy_day1["tz_jump"]["badge"] == "MU279"

    # Both see the shared Day 2 dinner on their personal schedules
    simon_day2 = simon.get("/api/state?schedule_date=2026-12-12").json()
    briedgy_day2 = briedgy.get("/api/state?schedule_date=2026-12-12").json()
    assert any("薄野汤咖喱晚餐" in b["title"]["zh"] for b in simon_day2["schedule"])
    assert any("薄野汤咖喱晚餐" in b["title"]["zh"] for b in briedgy_day2["schedule"])

    # 3. Verify Multi-Track Route Map & Traveler-Scoped Route Map
    full_map = simon.get(f"/api/trips/{trip_id}/route-map").json()
    full_badges = {lg["badge"] for lg in full_map.get("transit_legs", [])}
    assert {"CA145", "MM105", "CA146", "MU279"} <= full_badges

    briedgy_map = simon.get(f"/api/trips/{trip_id}/route-map?traveler=briedgy").json()
    briedgy_legs = briedgy_map.get("transit_legs", [])
    assert [lg["badge"] for lg in briedgy_legs] == ["MU279"]
    assert any(st["kind"] == "stay" for st in briedgy_map["stops"])


def test_dual_layer_shared_vs_personal_packing_and_external_companion_track(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ORBIT_DEMO", "1")
    db_mod.init_db()
    security.reset_throttle()
    simon = _Actor(app_mod.app, "simon2", "Simon")
    friend = _Actor(app_mod.app, "lin2", "Lin")

    trip_id = simon.post(
        "/api/projects",
        {
            "name": "东京双人行",
            "domain": "trip",
            "destination": "东京",
            "timezone": "Asia/Tokyo",
            "start_date": "2026-12-20",
            "end_date": "2026-12-23",
        },
    ).json()["id"]
    assert simon.post(f"/api/projects/{trip_id}/members", {"username": "lin2", "role": "editor"}).status_code == 201

    # Shared checklist item vs personal checklist item
    sh_id = simon.post(
        f"/api/trips/{trip_id}/items",
        {"kind": "checklist", "title": "一次性泡澡垫", "packing_scope": "shared"},
    ).json()["id"]
    ps_id = simon.post(
        f"/api/trips/{trip_id}/items",
        {"kind": "checklist", "title": "Simon 的隐形眼镜", "packing_scope": "personal"},
    ).json()["id"]

    # Smart packing generates private items for each user independently
    assert simon.post(f"/api/trips/{trip_id}/packing/generate").status_code == 200
    gen_lin = friend.post(f"/api/trips/{trip_id}/packing/generate")
    assert gen_lin.status_code == 200 and gen_lin.json()["added"] > 0

    lin_items = [
        it for it in friend.get("/api/state").json()["trip_items"]
        if it["project_id"] == trip_id and it["kind"] == "checklist"
    ]
    lin_ids = {it["id"] for it in lin_items}
    assert sh_id in lin_ids, "Shared gear must be visible to companion"
    assert ps_id not in lin_ids, "Simon's private item must stay private"
    assert sum(1 for it in lin_items if it["packing_scope"] == "personal") >= 4

    # Companion can check off shared gear
    assert friend.patch(f"/api/trips/items/{sh_id}", {"checked": True}).status_code == 200

    # Add an external unregistered companion track ("Kenji") + split expense + public co-op payload
    comp_res = simon.post(f"/api/trips/{trip_id}/companions", {"display_name": "Kenji", "handle": "@kenji"})
    assert comp_res.status_code == 201
    assert any(tv["username"] == "kenji" and tv["is_external"] for tv in comp_res.json()["travelers"])

    assert simon.post(
        f"/api/trips/{trip_id}/ingest/commit",
        {
            "kind": "transit",
            "day_index": 1,
            "badge": "JL082",
            "title_zh": "上海 SHA → 东京 HND",
            "title_en": "Shanghai SHA → Tokyo HND",
            "start_time": "09:10",
            "end_time": "12:50",
            "origin_tz": "Asia/Shanghai",
            "dest_tz": "Asia/Tokyo",
            "travelers": ["kenji"],
        },
    ).status_code == 201

    # Expense split accepts external companion as payer/beneficiary
    exp_res = simon.post(
        f"/api/trips/{trip_id}/expenses",
        {
            "payer": "kenji",
            "amount": 9000,
            "currency": "JPY",
            "category": "dining",
            "title": "银座烧肉",
            "beneficiaries": ["simon2", "lin2", "kenji"],
        },
    )
    assert exp_res.status_code == 201

    # Public zero-signup co-op view exposes travelers & item.travelers
    coop = simon.patch(f"/api/trips/{trip_id}/coop", {"enabled": True}).json()["coop"]
    pub = simon.get(f"/api/public/trip-coop/{coop['token']}").json()
    assert any(tv["username"] == "kenji" for tv in pub["trip"]["travelers"])
    assert any(it["badge"] == "JL082" and it["travelers"] == ["kenji"] for it in pub["items"])

    # Remove external companion track cleanly
    assert simon.delete(f"/api/trips/{trip_id}/companions/kenji").status_code == 200

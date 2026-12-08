"""Tests for Orbit v0.6.1: geographic map bbox, month view API, bilingual city names, and clean starter seed."""

from __future__ import annotations

from test_orbit_api import app, owner, register  # noqa: F401


def test_route_map_returns_aspect_locked_bbox_and_anchors(owner):
    trip_id = owner.post("/api/projects", {
        "name": "Sapporo Loop",
        "domain": "trip",
        "destination": "北海道",
        "timezone": "Asia/Tokyo",
        "start_date": "2026-12-11",
        "end_date": "2026-12-14",
    }).json()["id"]

    for day, badge, zh, en, st, et, otz, dtz in [
        (1, "CA725", "杭州萧山 HGH → 大阪关西 KIX", "Hangzhou HGH → Osaka KIX", "08:00", "11:15", "Asia/Shanghai", "Asia/Tokyo"),
        (1, "MM111", "大阪关西 KIX → 札幌新千岁 CTS", "Osaka KIX → Sapporo CTS", "13:55", "15:50", "Asia/Tokyo", "Asia/Tokyo"),
        (4, "MM578", "札幌新千岁 CTS → 东京成田 NRT", "Sapporo CTS → Tokyo NRT", "15:35", "17:25", "Asia/Tokyo", "Asia/Tokyo"),
        (4, "CA146", "东京成田 NRT → 杭州萧山 HGH", "Tokyo NRT → Hangzhou HGH", "20:10", "23:20", "Asia/Tokyo", "Asia/Shanghai"),
    ]:
        r = owner.post(f"/api/trips/{trip_id}/ingest/commit", {
            "kind": "transit", "day_index": day, "badge": badge,
            "title_zh": zh, "title_en": en, "start_time": st, "end_time": et,
            "origin_tz": otz, "dest_tz": dtz,
        })
        assert r.status_code == 201, r.text

    rm = owner.get(f"/api/trips/{trip_id}/route-map").json()
    assert rm["mode"] == "transit"
    bbox = rm["bbox"]
    assert bbox["min_lat"] < 30.23 < 42.78 < bbox["max_lat"]
    assert bbox["min_lon"] < 120.43 < 141.69 < bbox["max_lon"]
    assert all("gx" in s and "gy" in s for s in rm["stops"])


def test_schedule_month_endpoint_and_validation(owner):
    trip_id = owner.post("/api/projects", {
        "name": "December Trip",
        "domain": "trip",
        "destination": "札幌",
        "timezone": "Asia/Tokyo",
        "start_date": "2026-12-11",
        "end_date": "2026-12-14",
    }).json()["id"]
    owner.post(f"/api/trips/{trip_id}/ingest/commit", {
        "kind": "transit", "day_index": 1, "badge": "CA725",
        "title_zh": "杭州萧山 HGH → 大阪关西 KIX", "title_en": "HGH → KIX",
        "start_time": "08:00", "end_time": "11:15", "origin_tz": "Asia/Shanghai", "dest_tz": "Asia/Tokyo",
    })
    owner.post("/api/schedule/blocks", {"title": "Month Focus", "date": "2026-12-09", "start": "09:30", "end": "10:30"})

    res = owner.get("/api/schedule/month?month=2026-12")
    assert res.status_code == 200
    data = res.json()
    assert data["month"] == "2026-12"
    assert len(data["days"]) in (35, 42)
    by_day = {d["date"]: d for d in data["days"]}
    assert by_day["2026-12-09"]["in_month"] is True
    assert any(b["title"]["zh"] == "Month Focus" for b in by_day["2026-12-09"]["blocks"])
    assert by_day["2026-12-11"]["trip"] is not None
    assert any(b["kind"] == "trip" for b in by_day["2026-12-11"]["blocks"])

    assert owner.get("/api/schedule/month?month=2026-13").status_code == 422
    assert owner.get("/api/schedule/month?month=invalid").status_code == 422


def test_bilingual_timezone_city_names_and_clean_starter_schedule(app):
    fresh = register(app, "clean_user_v061")
    try:
        st = fresh.get("/api/state").json()
        # Bilingual city names present on home, secondary, and catalog
        assert st["timezones"]["home"]["city_name"]["zh"] == "上海"
        assert st["timezones"]["secondary"]["city_name"]["zh"] == "伦敦"
        cat_by_tz = {c["tz"]: c for c in st["timezones"]["catalog"]}
        assert cat_by_tz["Asia/Tokyo"]["city_name"]["zh"] == "东京"
        assert cat_by_tz["America/New_York"]["city_name"]["zh"] == "纽约"

        # Clean starter schedule: zero pre-seeded agent_duty blocks
        assert st["schedule"] == []
        week = fresh.get("/api/schedule/week").json()
        assert all(d["blocks"] == [] for d in week["days"])

        # Forge charter does not advertise Prism
        forge = next(a for a in st["agents"] if a["slug"] == "forge")
        assert "Prism" not in forge["charter"]["zh"]
        assert "Prism MCP" not in forge["connectors"]
    finally:
        fresh.close()

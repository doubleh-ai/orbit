"""Tests for Orbit v0.6.3: sequenced flight legs, 240+ global airports, SQLite geocoding cache, and map tile proxy."""

from __future__ import annotations

import io
import json

from server import geo_catalog, map_tiles, travel
from test_orbit_api import app, owner  # noqa: F401


class _FakeResp:
    def __init__(self, payload: bytes):
        self._buf = io.BytesIO(payload)

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_route_map_leg_sequence_and_extended_global_airports(owner):
    trip_id = owner.post("/api/projects", {
        "name": "Global Hop",
        "domain": "trip",
        "destination": "清迈",
        "timezone": "Asia/Bangkok",
        "start_date": "2026-12-11",
        "end_date": "2026-12-16",
    }).json()["id"]

    # Newly added global & domestic tourism airports (LJG, CNX, DPS, KEF, AAT, MXP)
    for code in ("LJG", "CNX", "HKT", "DPS", "KEF", "AAT", "MXP", "MLE", "KWL"):
        hit = travel.resolve_airport(code)
        assert hit is not None and hit[0] == code

    for day, badge, zh, en, st, et, otz, dtz in [
        (1, "MU101", "丽江 LJG → 清迈 CNX", "Lijiang LJG → Chiang Mai CNX", "09:00", "11:00", "Asia/Shanghai", "Asia/Bangkok"),
        (3, "FD202", "清迈 CNX → 普吉岛 HKT", "Chiang Mai CNX → Phuket HKT", "13:00", "15:00", "Asia/Bangkok", "Asia/Bangkok"),
        (6, "MU102", "普吉岛 HKT → 丽江 LJG", "Phuket HKT → Lijiang LJG", "16:30", "21:10", "Asia/Bangkok", "Asia/Shanghai"),
    ]:
        r = owner.post(f"/api/trips/{trip_id}/ingest/commit", {
            "kind": "transit", "day_index": day, "badge": badge,
            "title_zh": zh, "title_en": en, "start_time": st, "end_time": et,
            "origin_tz": otz, "dest_tz": dtz,
        })
        assert r.status_code == 201, r.text

    rm = owner.get(f"/api/trips/{trip_id}/route-map").json()
    assert rm["mode"] == "transit"
    assert len(rm["stops"]) >= 3
    assert [lg["seq"] for lg in rm["legs"]] == [1, 2, 3]
    assert [lg["from_code"] for lg in rm["legs"]] == ["LJG", "CNX", "HKT"]
    assert [lg["to_code"] for lg in rm["legs"]] == ["CNX", "HKT", "LJG"]
    assert rm["total_km"] > 2000


def test_geocode_place_sqlite_cache_and_rail_transit_fallback(owner, monkeypatch):
    geo_catalog._MEM_GEO_CACHE.clear()
    calls = {"n": 0}

    def fake_urlopen(req, timeout=2.0):
        calls["n"] += 1
        data = {
            "results": [
                {"name": "黄山", "latitude": 29.7147, "longitude": 118.3375, "admin1": "安徽", "country": "中国", "timezone": "Asia/Shanghai"},
            ]
        }
        return _FakeResp(json.dumps(data).encode("utf-8"))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    first = geo_catalog.geocode_place("黄山", allow_network=True)
    assert first is not None
    assert abs(first["lat"] - 29.7147) < 0.01
    assert calls["n"] == 1

    # Clear in-memory cache; second lookup MUST hit SQLite geo_cache without network
    geo_catalog._MEM_GEO_CACHE.clear()
    second = geo_catalog.geocode_place("黄山", allow_network=False)
    assert second is not None
    assert abs(second["lat"] - 29.7147) < 0.01
    assert calls["n"] == 1

    # Rail leg using cached city ("杭州 → 黄山") now plots on transit map instead of empty
    trip_id = owner.post("/api/projects", {
        "name": "Huangshan Rail",
        "domain": "trip",
        "destination": "黄山",
        "timezone": "Asia/Shanghai",
        "start_date": "2026-12-20",
        "end_date": "2026-12-22",
    }).json()["id"]
    owner.post(f"/api/trips/{trip_id}/ingest/commit", {
        "kind": "transit", "day_index": 1, "badge": "G7307",
        "title_zh": "杭州 → 黄山", "title_en": "Hangzhou → Huangshan",
        "start_time": "08:10", "end_time": "09:45",
        "origin_tz": "Asia/Shanghai", "dest_tz": "Asia/Shanghai",
    })
    rm = owner.get(f"/api/trips/{trip_id}/route-map").json()
    assert rm["mode"] == "transit"
    assert len(rm["legs"]) == 1
    assert rm["legs"][0]["seq"] == 1
    assert rm["total_km"] > 150


def test_map_tile_proxy_auth_bounds_cache_and_amap_fallback(app, owner, monkeypatch):
    # Unauthenticated request rejected
    from fastapi.testclient import TestClient

    anon = TestClient(app)
    assert anon.get("/api/maps/tiles/dark/4/13/6").status_code == 401

    # Invalid style or out-of-bounds tile returns 400
    assert owner.get("/api/maps/tiles/invalid/4/1/1").status_code == 400
    assert owner.get("/api/maps/tiles/dark/2/9/1").status_code == 400

    # Mock upstream: AMap returns 179B blank PNG -> auto-falls back to street PNG & caches on disk
    fake_blank = b"\x89PNG\r\n\x1a\n" + (b"\x00" * 171)
    fake_street = b"\x89PNG\r\n\x1a\n" + (b"\x01" * 400)
    seen_urls: list[str] = []

    def fake_urlopen(req, timeout=3.5):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        seen_urls.append(url)
        if "autonavi.com" in url:
            return _FakeResp(fake_blank)
        return _FakeResp(fake_street)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    r1 = owner.get("/api/maps/tiles/amap/6/56/25")
    assert r1.status_code == 200
    assert r1.headers["content-type"] == "image/png"
    assert "max-age=" in r1.headers.get("cache-control", "")
    assert r1.content == fake_street
    assert len(seen_urls) == 2  # amap blank -> arcgis street fallback

    # Second fetch served from disk cache (no new upstream calls)
    r2 = owner.get("/api/maps/tiles/amap/6/56/25")
    assert r2.status_code == 200
    assert r2.content == fake_street
    assert len(seen_urls) == 2

"""Actual venue addresses take precedence on multi-city routes and survive editing and upgrades."""

import json

import pytest

from server import db as db_mod, geo_catalog, seed, travel
from test_v0171_coop_fixes import _Actor, _setup

TOKYO = "〒105-0014 東京都港区芝2丁目5-2"
SAPPORO = "〒060-0806 北海道札幌市北区北6条西4丁目"
LEGACY = "地址：東京都港区芝２丁目５－２，邮编 105-0014（2-5-2 Shiba, Minato-ku, Tokyo）"


def create(actor, pid, title="Tokyo Grand Hotel", **values):
    res = actor.post(f"/api/trips/{pid}/items", {"kind": "stay", "title": title, **values})
    assert res.status_code == 201, res.text
    return res.json()["id"]


def route(actor, pid):
    res = actor.get(f"/api/trips/{pid}/route-map?location_schema=2")
    assert res.status_code == 200, res.text
    return res.json()


def test_post_edit_clear_and_shared_read_with_distinct_same_name_stays(tmp_path, monkeypatch):
    a, b, pid = _setup(tmp_path, monkeypatch)
    first = create(a, pid, address=SAPPORO)
    second = create(a, pid, address=SAPPORO)
    assert min(s["lat"] for s in route(a, pid)["stops"]) > 43
    assert b.patch(f"/api/trips/items/{second}", {"address": TOKYO}).status_code == 200
    stops = {s["id"]: s for s in route(a, pid)["stops"]}
    assert stops[first]["address"] == SAPPORO and stops[first]["lat"] > 43
    assert stops[second]["local_address"] == TOKYO and stops[second]["position_source"] == "catalog"
    assert (stops[second]["lat"], stops[second]["lon"]) == (35.65274065, 139.75114537)
    rows = [i for i in b.get("/api/state").json()["trip_items"] if i["id"] == second]
    assert rows[0]["address"] == TOKYO
    unknown = "東京都港区芝2丁目5-20"
    assert a.patch(f"/api/trips/items/{second}", {"address": unknown}).status_code == 200
    changed = route(b, pid)
    assert [i["id"] for i in changed["stops"]] == [first]
    missing, = changed["unlocated_stops"]
    assert missing["id"] == second and missing["address"] == unknown
    assert missing["position_source"] == "unresolved" and "lat" not in missing and "lon" not in missing
    assert a.patch(f"/api/trips/items/{second}", {"address": ""}).status_code == 200
    after = next(s for s in route(b, pid)["stops"] if s["id"] == second)
    assert after["address"] == "" and after["local_address"] == TOKYO
    assert a.patch(f"/api/trips/items/{second}", {"address": "a"*401}).status_code == 422


def test_old_bilingual_booking_metadata_migrates_once_and_never_overwrites_edit(tmp_path, monkeypatch):
    a, _, pid = _setup(tmp_path, monkeypatch)
    with db_mod.get_db() as db:
        iid = seed.add_trip_item(db, pid, "stay", "住宿", "Hotel", day=5, mz=LEGACY, me=LEGACY, end_day=6)
        db.execute("ALTER TABLE trip_items DROP COLUMN address")
    db_mod.init_db()
    snap = next(s for s in a.get("/api/state").json()["trip_items"] if s["id"] == iid)
    assert snap["address"] == LEGACY.removeprefix("地址：")
    stop, = route(a, pid)["stops"]
    assert stop["local_name"] == "東京グランドホテル" and stop["lat"] == 35.65274065
    assert stop["address"] == snap["address"]
    a.patch(f"/api/trips/items/{iid}", {"address": ""})
    db_mod.init_db()
    assert not next(s for s in a.get("/api/state").json()["trip_items"] if s["id"] == iid)["address"]
    assert [s["id"] for s in route(a, pid)["unlocated_stops"]] == [iid]


def test_only_members_read_and_only_editors_write_a_trip_address(tmp_path, monkeypatch):
    a, _, pid = _setup(tmp_path, monkeypatch)
    iid = create(a, pid, title="Hotel", address=TOKYO)
    other = _Actor(a.client.app, "outsideacct", "Outsider")
    assert other.get(f"/api/trips/{pid}/route-map").status_code == 404
    assert other.patch(f"/api/trips/items/{iid}", {"address": SAPPORO}).status_code == 404
    assert TOKYO not in other.get("/api/state").text
    assert a.post(f"/api/projects/{pid}/members", {"username":"outsideacct", "role":"viewer"}).status_code == 201
    assert other.patch(f"/api/trips/items/{iid}", {"address": SAPPORO}).status_code == 403
    assert route(other, pid)["stops"][0]["address"] == TOKYO


@pytest.mark.parametrize("value", ["〒105-0014 東京都港区芝２－５－２", "东京都港区芝 2 丁目 5-2",
                                   "2 Chome-5-2 Shiba, Minato City, Tokyo 105-0014, Japan"])
def test_tokyo_address_variants_resolve_without_geocoding_private_text(value, monkeypatch):
    monkeypatch.setattr(geo_catalog, "geocode_place", lambda *args, **kw: pytest.fail("address left the process"))
    result = travel.resolve_spot_and_card({"kind":"stay", "title_zh":"暂定酒店", "meta_zh":"此前札幌站", "address":value})
    assert result["position_source"] == "catalog" and result["local_address"] == value and result["lat"] == 35.65274065
    for addr in ("〒060-0000 東京都港区芝2-5-2", "芝2-5-2", "東京都港区芝25-2"):
        hit = travel.resolve_spot_and_card({"kind":"stay", "title_zh":"Tokyo Grand Hotel", "address":addr})
        assert hit["position_source"] == "unresolved"


def test_unknown_stop_creates_a_gap_in_route_and_cached_city_does_not_become_hotel(tmp_path, monkeypatch):
    a, _, pid = _setup(tmp_path, monkeypatch)
    geo_catalog._MEM_GEO_CACHE.clear()
    title = "Remote Test Hotel"
    geo_catalog._db_geo_put("remote test@43.1,141.4", {"lat":43.06,"lon":141.35,"name_zh":"札幌","name_en":"Sapporo"})
    one = create(a, pid, address=SAPPORO)
    unknown = create(a, pid, title=title, meta="大通 / 薄野，待核对")
    three = create(a, pid, address=TOKYO)
    data = route(a, pid)
    assert [s["id"] for s in data["stops"]] == [one, three]
    assert [s["id"] for s in data["unlocated_stops"]] == [unknown]
    assert data["legs"] == [] and data["total_km"] == 0


def test_exact_provider_match_ignores_city_distance_and_rejects_ambiguous_names(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    from test_v063_hybrid_map_geocoding import _FakeResp
    geo_catalog._MEM_GEO_CACHE.clear()
    for title, results, expected in (
        ("Remote Alpine Venue", [{"name":"Remote Alpine Venue","latitude":45.1,"longitude":6.4,"feature_code":"HTL"}], True),
        ("Remote City Hotel", [{"name":"Remote City","latitude":43,"longitude":141,"feature_code":"PPLA"}], False),
        ("Town Label", [{"name":"Town Label","latitude":43,"longitude":141,"feature_code":"PPLA"}], False),
        ("Unclear Inn", [{"name":"Unclear Inn","latitude":x,"longitude":141,"feature_code":"HTL"} for x in [43,35]], False),
    ):
        monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout: _FakeResp(json.dumps({"results":results}).encode()))
        hit = geo_catalog.geocode_place(title, exact_venue=True, allow_network=True)
        assert bool(hit) == expected
        data = travel.resolve_spot_and_card({"kind":"stay","title_en":title})
        if expected:
            assert data["position_source"] == "geocoder" and data["lat"] == 45.1
        else:
            assert data["position_source"] == "unresolved"


def test_historical_unlabelled_home_and_hotel_streets_are_searchable_not_airport_pins(tmp_path, monkeypatch):
    a, _, pid = _setup(tmp_path, monkeypatch)
    streets = ["云岚市北辰区青石路76-3号", "48 Kita 7-jo Nishi 4-chome，北海道"]
    with db_mod.get_db() as db:
        ids = [seed.add_trip_item(db, pid, "stay", title, title, mz=address + "；4月10日14:00后入住")
               for title, address in zip(("云岚机场酒店", "札幌站酒店"), streets)]
        no_address = seed.add_trip_item(db, pid, "stay", "旅馆", "Inn", mz="4月11日入住；早餐 7:00")
        db.execute("ALTER TABLE trip_items DROP COLUMN address")
    db_mod.init_db()
    stops = route(a, pid)
    assert stops["stops"] == [] and stops["total_km"] == 0
    assert {s["id"]:s["local_address"] for s in stops["unlocated_stops"]} == dict(zip(ids + [no_address], streets + [""]))


@pytest.mark.parametrize("value,expected", [
    ("35.65274065, 139.75114537", (35.65274065, 139.75114537)),
    ("坐标：-33.867，151.207", (-33.867, 151.207)),
    ("https://www.google.com/maps/search/?api=1&query=35.6527%2C139.7511", (35.6527, 139.7511)),
    ("https://www.google.co.jp/maps/place/Tokyo/@43.0,141.0,16z/data=!4m5!3d35.6527!4d139.7511!16s", (35.6527, 139.7511)),
    ("https://maps.google.com/?q=35.6527,139.7511", (35.6527, 139.7511)),
    ("https://www.google.com/maps/place/35.6527,139.7511/@43.0,141.0,16z", (35.6527, 139.7511)),
    ("https://www.google.com/maps/place/Tokyo/@43.0,141.0,16z", None),
    ("https://www.google.com/maps/dir/A/J/@43,141,16z/data=!3d35.1!4d139.2", None),
    ("https://google.com.evil.example/maps/place/35.6527,139.7511", None),
    ("https://www.google.com/maps/place/A/data=!3d31!4d90!3d35!4d139", None),
    ("https://maps.app.goo.gl/shortId", None),
    ("91,170", None), ("35,181", None),
])
def test_manual_coordinates_and_google_place_pins_use_no_network(value, expected, monkeypatch):
    monkeypatch.setattr(geo_catalog, "geocode_place", lambda *args, **kw: pytest.fail("local pin resolver made a lookup"))
    stop = travel.resolve_spot_and_card({"kind":"stay", "title_zh":"Tokyo Grand Hotel", "address":value})
    assert stop["local_address"] == value
    if expected:
        assert stop["position_source"] == "coordinates" and (stop["lat"], stop["lon"]) == expected
    else:
        assert stop["position_source"] == "unresolved" and "lat" not in stop


def test_pre_upgrade_trash_snapshot_recovers_original_address(tmp_path, monkeypatch):
    a, _, pid = _setup(tmp_path, monkeypatch)
    iid = create(a, pid, title="住宿", meta=LEGACY)
    deleted = a.client.delete(f"/api/trips/items/{iid}", headers={"X-Orbit-CSRF":a.csrf}).json()["trash_id"]
    with db_mod.get_db() as db:
        record = json.loads(db.execute("SELECT payload_json FROM trash_items WHERE id=?", (deleted,)).fetchone()[0])
        del record["trip_item"]["address"]
        db.execute("UPDATE trash_items SET payload_json=? WHERE id=?", (json.dumps(record), deleted))
    assert a.post(f"/api/trash/{deleted}/restore").status_code == 200
    restored, = route(a, pid)["stops"]
    assert restored["lat"] == 35.65274065 and restored["address"] == LEGACY.removeprefix("地址：")


def test_venue_cache_rejects_expired_or_city_precision_results(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    geo_catalog._MEM_GEO_CACHE.clear()
    cached = {"lat":43.06, "lon":141.35, "name_zh":"old", "name_en":"old"}
    geo_catalog._db_geo_put("venue-v2:expired inn", cached)
    with db_mod.get_db() as db:
        db.execute("UPDATE geo_cache SET updated_at=1")
    assert geo_catalog.geocode_place("Expired Inn", exact_venue=True, allow_network=False) is None


def test_driver_card_uses_current_address_and_keeps_other_notes_in_two_languages(tmp_path, monkeypatch):
    a, _, pid = _setup(tmp_path, monkeypatch)
    with db_mod.get_db() as db:
        iid = seed.add_trip_item(db, pid, "stay", "住宿", "Hotel", mz="区域：札幌；" + LEGACY + "；入住 14:00，退房 10:00",
                                 me="Sapporo · Address: 2-5-2 Shiba, Minato City, Tokyo; Check-in 14:00")
    assert a.patch(f"/api/trips/items/{iid}", {"address": SAPPORO}).status_code == 200
    saved = next(i for i in a.get("/api/state").json()["trip_items"] if i["id"] == iid)
    assert "2-5-2 Shiba" in saved["meta"]["zh"] and "2-5-2 Shiba" in saved["meta"]["en"]
    assert saved["location_note"] == {"zh":"区域：札幌 · 入住 14:00，退房 10:00", "en":"Sapporo · Check-in 14:00"}
    stop, = route(a, pid)["stops"]
    assert stop["location_note"] == saved["location_note"]
    assert stop["local_address"] == SAPPORO and stop["local_note"] == saved["location_note"]["zh"]

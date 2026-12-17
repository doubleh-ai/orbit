"""Rail evidence must survive imports, serialization, route maps and airport-only advice."""

import json

import pytest

from server import travel
from test_orbit_api import app, owner  # noqa: F401
from test_trip_radar_clocks import PROJECT, leg


ZH = "上海虹桥站 → 杭州东站"
EN = "Shanghai Hongqiao Railway Station → Hangzhou East Railway Station"


@pytest.mark.parametrize("title, badge", [
    (ZH, ""), (EN, ""), ("東京駅 → 新大阪駅", ""), ("東京 → 大阪", "新幹線"),
    ("JR 成田空港 → 东京", ""), ("Narita Express → Shinjuku", ""),
    ("札幌 → 小樽", "JR"), ("上海 → 杭州", "G103"), ("杭州 → 黄山", "D25"),
    ("Tokyo Station to Kyoto Station", ""), ("G103 上海虹桥 → 杭州东", ""),
])
def test_stations_and_train_numbers_take_precedence_over_city_aliases(title, badge):
    assert travel.is_rail_transit(title, badge=badge)
    assert travel.infer_transit_codes(title, badge=badge) == ("", "")


@pytest.mark.parametrize("route", [
    "Shanghai Bus Station → Hangzhou Bus Station", "长途汽车站 → 杭州客运站", "公交车站 → 市中心",
    "杭州加油站 → 上海充电站", "Coach Station → Petrol Station",
])
def test_other_station_names_are_not_rail_tickets_or_airport_pairs(route):
    assert not travel.is_rail_transit(route)
    assert travel.infer_transit_codes(route) == ("", "")
    assert not travel.parse_bookings_local(route + " 11:00-13:00")


@pytest.mark.parametrize("title, badge, note", [
    ("SHA → HGH", "MU123", "抵达后换乘地铁"),
    ("上海虹桥 T2 → 杭州萧山", "", "登机口待定"),
    ("上海虹桥 → 杭州萧山 登机口 G12", "", ""),
    ("SHA → HGH", "G9123", "Train to the city after arrival"),
    ("上海虹桥 → 杭州萧山", "MU123", "地铁到达机场"),
    ("SHA → HGH", "", "terminal T2"),
])
def test_train_notes_terminals_and_gates_do_not_change_flights(title, badge, note):
    assert not travel.is_rail_transit(title, "", note, badge)
    assert travel.infer_transit_codes(title, "", note, badge) == ("SHA", "HGH")


def test_local_rail_import_preserves_station_names_and_separates_legs():
    drafts = travel.parse_bookings_local(
        f"2026-04-11 G103 {ZH} 09:30-10:15\n2026-04-11 G103 上海站 → 杭州站 09:30-10:20",
        trip_tz="Asia/Shanghai", trip_start=PROJECT["start_date"], require_all=True)
    assert len(travel.distinct_booking_drafts(drafts)) == 2
    assert drafts[0]["title_zh"] == ZH
    short, = travel.parse_bookings_local("请帮我录入 2026-04-11 D55 上海虹桥 → 杭州东 10:30-11:25")
    assert short["badge"] == "D55" and short["title_zh"] == "上海虹桥 → 杭州东"
    assert (drafts[0]["badge"], drafts[0]["start_time"], drafts[0]["end_time"]) == ("G103", "09:30", "10:15")
    assert travel.parse_bookings_local("G103 上海虹桥站 09:30") == []


def test_printed_rail_connection_survives_mixed_pdf(owner, monkeypatch):
    from server import app as orbit, db
    monkeypatch.setattr(orbit.llm, "try_live_booking_parse", lambda *args, **kwargs: None)
    uid = owner.get("/api/me").json()["user"]["id"]
    project = {**PROJECT, "end_date": "2026-04-13"}
    text = "2026-04-11 QA303 CTS -> NRT 07:30-09:30\n2026-04-11 G103 Shanghai Hongqiao Station -> Hangzhou East Station 13:00-14:00"
    with db.get_db() as conn:
        drafts, _, _ = orbit._parse_trip_file_or_text(conn, uid, project, pdf_text=text, pdf_bytes=b"")
    assert [row["badge"] for row in drafts] == ["QA303", "G103"]
    assert drafts[1]["title_zh"] == "Shanghai Hongqiao Station → Hangzhou East Station"


def test_gateway_rail_draft_does_not_acquire_airport_codes_or_zones():
    raw = {"kind": "train", "title_zh": ZH, "title_en": EN, "badge": "G103",
           "origin_code": "HND", "dest_code": "NRT"}
    draft = travel.normalize_booking_draft(raw, trip_tz="Asia/Shanghai")
    assert (draft["title_zh"], draft["title_en"]) == (ZH, EN)
    assert draft["origin_tz"] == draft["dest_tz"] == "Asia/Shanghai"


def test_rail_trip_state_and_map_use_stations_instead_of_airports(owner):
    pid = owner.post("/api/projects", {"name": "Rail", "domain": "trip", "destination": "杭州",
                     "timezone": "Asia/Shanghai", "start_date": PROJECT["start_date"]}).json()["id"]
    iid = owner.post(f"/api/trips/{pid}/items", {"kind": "transit", "title": ZH, "badge": "G103",
                     "day_index": 1, "start_time": "10:00", "end_time": "11:10",
                     "origin_tz": "Asia/Shanghai", "dest_tz": "Asia/Shanghai"}).json()["id"]
    row = next(t for t in owner.get("/api/state").json()["trip_items"] if t["id"] == iid)
    assert row["transport_mode"] == "rail" and row["title"]["zh"] == ZH and row["duration_min"] == 70
    assert not row.get("origin_code") and not row.get("dest_code")
    mapped = owner.get(f"/api/trips/{pid}/route-map").json()
    assert [s["title"]["zh"] for s in mapped["stops"]] == ["上海虹桥站", "杭州东站"]
    assert mapped["legs"][0]["transit_min"] == 70
    assert not any(code in json.dumps(mapped) for code in ("SHA", "HGH"))
    for stop, airport in zip(mapped["stops"], ("SHA", "HGH")):
        assert stop["lon"] != travel.AIRPORTS[airport]["lon"]


def test_unknown_stations_remain_visible_without_fabricating_map_positions(owner):
    trip = leg(1, "上海未知站 → 杭州未知站", "08:00", "09:00", code_badge="G103")
    mapped = travel.build_route_map(PROJECT, [trip])
    assert mapped["stops"] == mapped["legs"] == []
    assert mapped["unlocated_stops"][0]["title"]["zh"] == trip["title_zh"]


def test_rail_transfers_and_return_prompts_never_offer_flights(monkeypatch):
    project = {**PROJECT, "end_date": "2026-04-13"}
    trip = leg(1, "上海虹桥 → 杭州东", "08:00", "09:00", code_badge="G103")
    onward = leg(2, "杭州东站 → 北京南站", "09:45", "16:00", code_badge="G104")
    warning, = travel.detect_transfer_alerts(project, [trip, onward])
    assert warning["kind"] == "tight_transfer"
    assert "换乘" in warning["title"]["zh"] and "航站楼" not in warning["detail"]["zh"]
    monkeypatch.setattr(travel, "_fetch_weather", lambda *args: ("estimate", []))
    for members in [None, [{"username": user, "display_name": user} for user in ("amy", "ben")]]:
        result = travel.trip_radar(project, [trip], travelers=members)
        alerts = [a for a in result["alerts"] if a["kind"] == "missing_return"]
        assert len(alerts) == len(members or ["solo"])
        assert all("suggested_search" not in a and "flight" not in a["title"]["en"] for a in alerts)


@pytest.mark.parametrize("people", [[], [{"username": p, "display_name": p} for p in ("amy", "ben")]])
def test_radar_keeps_flight_endpoints_only_for_explicit_arrival_airport_pickup(monkeypatch, people):
    monkeypatch.setattr(travel, "_fetch_weather", lambda *args: ("estimate", []))
    project = {**PROJECT, "end_date": "2026-04-13"}
    flight = leg(1, "上海浦东 PVG → 大阪关西 KIX", "09:15", "12:50", code_badge="NH960",
                 origin_tz="Asia/Shanghai", dest_tz="Asia/Tokyo")
    airport_train = leg(2, "JR 关西机场 KIX → 京都站", "13:55", "15:15", origin_tz="Asia/Tokyo")

    def prompts(items):
        alerts = travel.trip_radar(project, items, travelers=people or None)["alerts"]
        return [a for a in alerts if a["kind"] == "missing_return"]

    found = prompts([airport_train, flight])
    assert len(found) == (len(people) or 1)
    for alert in found:
        assert alert["suggested_search"] == {"origin": "KIX", "destination": "PVG", "date": project["end_date"]}

    for invalid in ({"title_zh": "JR 大阪站 → 京都站"}, {"title_zh": "京都站 → 关西机场 KIX"},
                    {"title_zh": "JR NRT → 东京站"}, {"start_time": "10:00"}, {"origin_tz": "Asia/Shanghai"}):
        assert not any("suggested_search" in a for a in prompts([flight, {**airport_train, **invalid}]))
    assert not prompts([flight, airport_train, leg(3, "KIX → PVG", "17:00", "20:00", day=3)])

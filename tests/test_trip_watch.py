from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import ModuleType
import sys

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from server import app as orbit, config, db, seed, trip_calendar, trip_changes, trip_notifications, trip_watch
from server.security import token_hash


def stamp(value):
    return int(datetime.fromisoformat(value).timestamp())


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ORBIT_DEMO", "0")
    clock = [stamp("2030-06-10T13:00:00+09:00")]
    monkeypatch.setattr(trip_watch, "_now", lambda: clock[0])
    db.init_db()
    isolated = FastAPI()
    trip_watch.install(isolated, orbit.auth)
    with db.get_db() as conn:
        accounts = {}
        for username in ("arya", "ben", "outsider"):
            uid = conn.execute(
                "INSERT INTO users(username,display_name,password_hash,home_timezone,ics_token,created_at) "
                "VALUES(?,?,'unused','Asia/Shanghai',?,0)", (username, username, username),
            ).lastrowid
            accounts[username] = uid
            conn.execute("INSERT INTO sessions VALUES(?,?,?,?,?)",
                         (token_hash("fixture-" + username), uid, "csrf-" + username, 4102444800, 0))
        pid = conn.execute(
            "INSERT INTO projects(owner_id,slug,name_zh,name_en,domain,timezone,start_date,end_date,created_at,updated_at) "
            "VALUES(?,'test','测试','Fixture','trip','Asia/Tokyo','2030-06-10','2030-06-10',0,0)", (accounts["arya"],),
        ).lastrowid
        conn.executemany("INSERT INTO project_members VALUES(?,?,?,0)",
                         [(pid, accounts["arya"], "owner"), (pid, accounts["ben"], "viewer")])
        flight = seed.add_trip_item(conn, pid, "transit", "抵达", "Flight", 1, "11:00", "15:40",
                                    "Asia/Shanghai", "Asia/Tokyo", travelers_json='["arya"]')
        train = seed.add_trip_item(conn, pid, "transit", "京都列车", "Kyoto train", 1, "17:00", "17:45")
        other = seed.add_trip_item(conn, pid, "transit", "同行航班", "Other flight", 1, "12:00", "15:00",
                                    "Asia/Shanghai", "Asia/Tokyo", travelers_json='["ben"]')
        seed.add_block(conn, accounts["arya"], "2030-06-10", "18:00", "18:30", "个人会议", "Private title",
                       "human", "meeting")
        seed.add_block(conn, accounts["ben"], "2030-06-10", "17:30", "18:30", "同行私事", "Other private title",
                       "human", "meeting")
    base = f"/api/trips/{pid}/watches"

    def client(username, csrf=True):
        return TestClient(isolated, cookies={config.SESSION_COOKIE: "fixture-" + username},
                          headers={config.CSRF_HEADER: "csrf-" + username} if csrf else {})

    return client, clock, base, flight, train, other, accounts, pid


def watch(client, base):
    response = client.get(base)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert "Private title" not in response.text and "Other private title" not in response.text
    return response.json()["watches"][0]


def create(client, base, flight, train):
    created = client.post(base, json={"arrival_item_id": flight, "connection_item_id": train, "buffer_min": 50})
    assert created.status_code == 201, created.text
    return f"{base}/{created.json()['id']}"


def report(client, path, data, value, kind="estimate"):
    result = client.put(path + "/arrival", json={
        "version": data["version"], "source_version": data["arrival"]["version"],
        "report_kind": kind, "arrival_local": value,
    })
    assert result.status_code == 200, result.text


def option(client, path, data, start="18:30", end="19:15"):
    result = client.put(path + "/option", json={
        "version": data["version"], "connection_version": data["connection"]["version"],
        "departure_local": f"2030-06-10T{start}", "arrival_local": f"2030-06-10T{end}",
    })
    assert result.status_code == 200, result.text


def decision(data, op="a", target=None):
    return {"version": data["version"], "target": target or data["proposal"]["version"], "operation_id": op * 32}


def tick():
    with db.get_db() as conn:
        return trip_watch.tick(conn)


def test_kyoto_recalc_google_revocation_apply_undo_and_idempotence(setup, monkeypatch):
    client, _, base, flight, train, _, accounts, _ = setup
    arya = client("arya")
    path = create(arya, base, flight, train)
    starting = watch(arya, base)
    assert starting["connection_gap_min"] == 30
    assert starting["baseline"]["zone"] == "Asia/Tokyo"
    assert starting["arrival"]["start"]["zone"] == "Asia/Shanghai"
    report(arya, path, starting, "2030-06-10T17:10")
    changed = watch(arya, base)
    assert changed["arrival_delta"] == 90 and changed["connection_gap_min"] == -60
    assert changed["ready"]["at"] == stamp("2030-06-10T18:00:00+09:00")
    option(arya, path, changed)

    google = ModuleType("server.google_link")
    busy = [True]
    def cached_busy(conn, uid, start, end):
        assert uid == accounts["arya"] and type(start) is int and end > start
        return busy[0]
    google.cached_busy = cached_busy
    google.busy_revision = lambda conn, uid: "fixture-grant" if busy[0] is not None else None
    monkeypatch.setitem(sys.modules, "server.google_link", google)
    proposed = watch(arya, base)
    assert proposed["proposal"]["after"]["end"]["at"] == stamp("2030-06-10T19:15:00+09:00")
    assert proposed["proposal"]["conflict"] == {"local_min": 15, "local_known": True, "google": True}
    assert proposed["proposal"]["departure_delta"] == proposed["proposal"]["arrival_delta"] == 90
    busy[0] = None
    assert arya.post(path + "/apply", json=decision(proposed)).status_code == 409
    proposed = watch(arya, base)
    assert proposed["proposal"]["conflict"]["google"] is None
    submitted = decision(proposed)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: client("arya").post(path + "/apply", json=submitted), range(2)))
    assert [r.status_code for r in results] == [200, 200]
    applied = results[0].json()
    assert results[1].json() == applied
    after = watch(arya, base)
    assert after["connection_gap_min"] == 30 and after["proposal"] is None
    assert after["applied"]["after"] == applied["after"] and after["last_receipt"] == applied
    assert arya.post(path + "/apply", json={**submitted, "target": "e" * 64}).status_code == 409
    undo = decision(after, "b", applied["id"])
    reversed_receipt = arya.post(path + "/undo", json=undo)
    assert reversed_receipt.status_code == 200
    assert arya.post(path + "/undo", json=undo).json() == reversed_receipt.json()
    restored = watch(arya, base)
    assert restored["applied"] is None and restored["connection_gap_min"] == -60
    with db.get_db() as conn:
        assert conn.execute("SELECT start_time FROM trip_items WHERE id=?", (train,)).fetchone()[0] == "17:00"
        assert conn.execute("SELECT COUNT(*) FROM trip_watch_receipts").fetchone()[0] == 2


@pytest.mark.parametrize("legacy", [False, True])
def test_reindex_preserves_arrival_and_saved_plan_but_rebooking_invalidates_them(setup, legacy):
    client, clock, base, flight, train, _, accounts, pid = setup
    arya = client("arya")
    path = create(arya, base, flight, train)
    report(arya, path, watch(arya, base), "2030-06-10T17:10")
    option(arya, path, watch(arya, base))
    saved = arya.post(path + "/apply", json=decision(watch(arya, base)))
    assert saved.status_code == 200
    now = datetime.fromtimestamp(clock[0], UTC)
    with db.get_db() as conn:
        if legacy:
            project = conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
            a, b = [trip_changes.item_version(
                conn.execute("SELECT * FROM trip_items WHERE id=?", (i,)).fetchone(), project
            ) for i in (flight, train)]
            conn.execute("UPDATE trip_watches SET report_json=json_set(report_json,'$.source_version',?), "
                         "option_json=json_set(option_json,'$.connection_version',?)", (a, b))
            conn.execute("UPDATE trip_watch_receipts SET result_json=json_set(result_json,"
                         "'$.arrival_version',?,'$.connection_version',?)", (a, b))
        trip_calendar.ensure_trip_date(conn, pid, "2030-06-09")
        assert trip_notifications._reported_arrivals(conn, accounts["arya"], now) == {
            flight: stamp("2030-06-10T17:10:00+09:00")
        }
    stable = watch(arya, base)
    assert stable["report"]["freshness"] == "current"
    assert stable["connection_gap_min"] == 30 and stable["applied"]["source_changed"] is False
    assert stable["option"] is None or stable["option"]["state"] == "unneeded"
    orbit.patch_trip_item(flight, orbit.TripItemPatch(end_time="16:10"), ctx={"user": {"id": accounts["arya"]}})
    stale = watch(arya, base)
    assert stale["report"]["freshness"] == "changed"
    assert stale["applied"]["source_changed"] and stale["connection_state"] == "uncertain"
    assert stale["connection_gap_min"] == 0
    with db.get_db() as conn:
        assert not trip_notifications._reported_arrivals(conn, accounts["arya"], now)


@pytest.mark.parametrize("action", ["delete", "reassign", "cancel"])
def test_invalidated_personal_plan_is_marked_even_if_arrival_no_longer_visible(setup, action):
    client, _, base, flight, train, _, accounts, pid = setup
    arya = client("arya")
    path = create(arya, base, flight, train)
    report(arya, path, watch(arya, base), "2030-06-10T17:10")
    option(arya, path, watch(arya, base))
    submitted = decision(watch(arya, base))
    saved = arya.post(path + "/apply", json=submitted).json()
    ctx = {"user": {"id": accounts["arya"]}}
    if action == "delete":
        orbit.delete_trip_item(flight, ctx=ctx)
    elif action == "reassign":
        orbit.patch_trip_item(flight, orbit.TripItemPatch(travelers=["ben"]), ctx=ctx)
    else:
        with db.get_db() as conn:
            conn.execute("UPDATE projects SET status='Cancelled' WHERE id=?", (pid,))
    stale = watch(arya, base)
    assert stale["status"] == "unavailable" and stale["proposal"] is None
    assert stale["applied"]["source_changed"] is True and stale["last_receipt"] == saved
    assert not client("ben").get(base).json()["watches"]


def test_two_travelers_csrf_scope_and_stale_report_and_proposal(setup):
    client, _, base, flight, train, other, _, _ = setup
    arya, ben, outsider = [client(name) for name in ("arya", "ben", "outsider")]
    assert outsider.get(base).status_code == 404
    assert client("arya", csrf=False).post(base, json={"arrival_item_id": flight}).status_code == 403
    assert ben.post(base, json={"arrival_item_id": flight}).status_code == 422
    assert arya.post(base, json={"arrival_item_id": other}).status_code == 422
    path = create(arya, base, flight, train)
    ben_path = create(ben, base, other, train)
    assert path != ben_path and watch(ben, base)["traveler"] == "ben"
    assert ben.post(path + "/control", json={"version": 1, "action": "stop"}).status_code == 404
    original = watch(arya, base)
    report(arya, path, original, "2030-06-10T17:10")
    option(arya, path, watch(arya, base))
    old = watch(arya, base)
    with db.get_db() as conn:
        conn.execute("UPDATE trip_items SET end_time='16:00' WHERE id=?", (flight,))
    stale = watch(arya, base)
    assert stale["report"]["freshness"] == "changed" and stale["proposal"] is None
    assert arya.post(path + "/apply", json=decision(old)).status_code == 409
    assert arya.put(path + "/arrival", json={
        "version": stale["version"], "source_version": old["arrival"]["version"],
        "report_kind": "estimate", "arrival_local": "2030-06-10T17:20",
    }).status_code == 409
    assert watch(ben, base)["report"] is None


@pytest.mark.parametrize("action", ["delete", "reassign", "reschedule"])
def test_trip_edit_withdraws_snoozed_connection_without_waiting_for_tick(setup, action):
    client, clock, base, flight, train, _, accounts, _ = setup
    arya = client("arya")
    path = create(arya, base, flight, train)
    report(arya, path, watch(arya, base), "2030-06-10T17:10")
    clock[0] += trip_watch.CHECK_SECONDS
    assert tick()
    with db.get_db() as conn:
        assert conn.execute("UPDATE triage_items SET status='snoozed',wake_at=1 WHERE kind='trip_watch'").rowcount == 1
    ctx = {"user": {"id": accounts["arya"]}}
    if action == "delete":
        orbit.delete_trip_item(train, ctx=ctx)
    elif action == "reassign":
        orbit.patch_trip_item(flight, orbit.TripItemPatch(travelers=["ben"]), ctx=ctx)
    else:
        orbit.patch_trip_item(train, orbit.TripItemPatch(start_time="18:30", end_time="19:30"), ctx=ctx)
    with db.get_db() as conn:
        row, = conn.execute("SELECT status,wake_at FROM triage_items WHERE kind='trip_watch'")
        assert tuple(row) == ("dismissed", None)
        assert not conn.execute("SELECT 1 FROM notification_logs").fetchone()


def test_tick_deduplicates_pauses_expires_and_has_no_external_queue(setup, monkeypatch):
    client, clock, base, flight, train, _, accounts, pid = setup
    arya = client("arya")
    path = create(arya, base, flight, train)
    report(arya, path, watch(arya, base), "2030-06-10T17:10")
    baseline = clock[0]
    def notices():
        with db.get_db() as conn:
            return [(row["user_id"], row["status"]) for row in conn.execute(
                "SELECT user_id,status FROM triage_items WHERE kind='trip_watch' ORDER BY id")]
    assert notices() == []
    clock[0] += trip_watch.CHECK_SECONDS
    assert tick()
    assert not tick()
    assert notices() == [(accounts["arya"], "pending")]
    report(arya, path, watch(arya, base), "2030-06-10T17:10")
    clock[0] += trip_watch.CHECK_SECONDS
    tick()
    assert len(notices()) == 1
    view = watch(arya, base)
    response = arya.post(path + "/control", json={
        "version": view["version"], "action": "pause", "pause_local": "2030-06-11T10:00",
    })
    assert response.status_code == 200, response.text
    assert watch(arya, base)["status"] == "paused"
    assert notices() == [(accounts["arya"], "dismissed")]
    def no_google(*args):
        pytest.fail("paused or ended watch must not inspect Google")
    monkeypatch.setattr(trip_watch, "_google_busy", no_google)
    clock[0] = stamp("2030-06-11T00:00:00+09:00")
    assert tick()
    assert watch(arya, base)["status"] == "ended"
    assert len(notices()) == 1
    with db.get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM direct_notification_queue").fetchone()[0] == 0
        assert conn.execute("SELECT status FROM trip_watches WHERE project_id=?", (pid,)).fetchone()[0] == "ended"
    assert clock[0] > baseline


def test_permission_loss_and_cancel_retire_pending_actions(setup):
    client, clock, base, flight, train, other, accounts, pid = setup
    arya, ben = client("arya"), client("ben")
    path = create(arya, base, flight, train)
    create(ben, base, other, train)
    report(arya, path, watch(arya, base), "2030-06-10T17:10")
    option(arya, path, watch(arya, base))
    proposed = watch(arya, base)
    assert arya.post(path + "/control", json={"version": proposed["version"], "action": "stop"}).status_code == 200
    assert arya.post(path + "/apply", json=decision(proposed)).status_code == 409
    assert watch(arya, base)["proposal"] is None
    with db.get_db() as conn:
        conn.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (pid, accounts["ben"]))
    assert ben.get(base).status_code == 404
    assert tick()
    with db.get_db() as conn:
        assert conn.execute("SELECT status FROM trip_watches WHERE user_id=?", (accounts["ben"],)).fetchone()[0] == "unavailable"
    clock[0] += trip_watch.CHECK_SECONDS
    assert not tick()


def test_cross_midnight_and_dst_explicit_offset():
    wall = trip_watch._local_value
    with pytest.raises(HTTPException):
        wall("2030-11-03T01:30", "America/New_York")
    first = wall("2030-11-03T01:30-04:00", "America/New_York")
    second = wall("2030-11-03T01:30-05:00", "America/New_York")
    assert second - first == 3600
    with pytest.raises(HTTPException):
        wall("2030-03-10T02:30-05:00", "America/New_York")
    assert wall("2030-06-11T00:15", "Asia/Tokyo") - wall("2030-06-10T23:45", "Asia/Tokyo") == 1800
    project = {"start_date": "2030-06-10", "timezone": "Asia/Tokyo"}
    leg = {"id": 1, "day_index": 1, "day_offset": 1, "kind": "transit", "start_time": "23:30",
           "end_time": "06:30", "origin_tz": "Asia/Shanghai", "dest_tz": "Asia/Tokyo",
           "title_zh": "夜航", "title_en": "Overnight", "meta_zh": "", "code_badge": ""}
    timed = trip_watch._leg(project, leg)
    assert timed["end"]["at"] == stamp("2030-06-11T06:30:00+09:00")
    assert timed["end"]["at"] - timed["start"]["at"] == 6 * 3600


def test_actual_arrival_is_distinct_from_stale_estimate(setup):
    client, clock, base, flight, train, _, _, _ = setup
    arya = client("arya")
    path = create(arya, base, flight, train)
    report(arya, path, watch(arya, base), "2030-06-10T17:10")
    clock[0] = stamp("2030-06-10T18:10:00+09:00")
    data = watch(arya, base)
    assert data["report"]["freshness"] == "old"
    assert data["connection_state"] == "uncertain"
    report(arya, path, data, "2030-06-10T17:10", "arrived")
    result = watch(arya, base)
    assert result["report"]["freshness"] == "current" and result["report"]["kind"] == "arrived"
    assert result["connection_state"] == "missed"


def test_same_delay_recurring_after_connection_recovered_gets_one_new_notice(setup):
    client, clock, base, flight, train, _, accounts, _ = setup
    arya = client("arya")
    path = create(arya, base, flight, train)

    def set_arrival(at):
        report(arya, path, watch(arya, base), "2030-06-10T" + at)
        clock[0] += trip_watch.CHECK_SECONDS
        tick()
        with db.get_db() as conn:
            return [r[0] for r in conn.execute(
                "SELECT status FROM triage_items WHERE kind='trip_watch' AND user_id=? ORDER BY id",
                (accounts["arya"],),
            )]

    assert set_arrival("17:10") == ["pending"]
    assert set_arrival("17:10") == ["pending"]
    assert set_arrival("15:40") == ["dismissed"]
    assert set_arrival("17:10") == ["dismissed", "pending"]
    assert set_arrival("17:10") == ["dismissed", "pending"]
    assert set_arrival("17:20") == ["dismissed", "dismissed", "pending"]
    # Oscillating estimates during one uninterrupted delay keep exactly one live notice.
    assert set_arrival("17:10") == ["dismissed", "dismissed", "pending"]

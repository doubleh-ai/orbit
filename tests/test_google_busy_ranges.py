"""Recent personal Google checks compose by UTC coverage. No provider access."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from threading import Event
from zoneinfo import ZoneInfo

import pytest

from server import google_link as gl, google_workspace as gw, schedule
from server.db import get_db
from test_google_workspace import as_request, client, connect, oauth_devices  # noqa: F401
from test_orbit_api import app, owner  # noqa: F401
from test_triage_slots import approve, card, proposal


DAY = "2035-01-09"
HOME = "Asia/Shanghai"
UTC_DAY = int(datetime(2035, 1, 9, tzinfo=timezone.utc).timestamp())
HOUR = 3600


def check(device, day=DAY, zone=HOME):
    return device.post("/api/google/day", json={"day": day, "zone": zone}).raise_for_status().json()


def test_checking_another_day_never_unblocks_the_original_approval(owner):
    uid = owner.get("/api/me").json()["user"]["id"]
    for kind in ("busy", "events"):
        owner.post("/api/google/begin", {"kind": kind, "demo": True}).raise_for_status()
    item = proposal(uid, date=DAY, start="19:00", end="19:30")
    for day in (DAY, "2035-01-10"):
        check(owner, day)
        listing = owner.post("/api/google/day", {"day": DAY, "zone": HOME, "details": True}).json()
        assert listing["events"][0]["start"].startswith(DAY + "T19:00")
        state = owner.get("/api/state?schedule_date=" + DAY).json()
        assert all(slot["start"] != "19:00" for slot in state["free_slots"])
        assert card(owner, item)["slot_reason"] == "occupied"
        assert approve(owner, item).status_code == 409


def test_only_contiguous_checked_ranges_count_as_known_and_age_independently(client, monkeypatch):
    at = gl.now()
    monkeypatch.setattr(gl, "now", lambda: at)
    connect(client, "busy")
    uid = client.get("/api/me").json()["user"]["id"]
    first = check(client)
    at += 15
    third = check(client, "2035-01-11")
    with as_request(client), get_db() as db:
        assert gl.cached_busy(db, uid, first["end"] - 10, third["start"] + 10) is None
        assert gl.cached_busy(db, uid, first["end"] - 10, first["end"] + 1) is None
    at += 15
    middle = check(client, "2035-01-10")
    at += 270
    with as_request(client), get_db() as db:
        assert gl.cached_busy(db, uid, *first["intervals"][0]) is None
        assert gl.cached_busy(db, uid, *middle["intervals"][0]) is True
        assert gl.cached_busy(db, uid, middle["end"] - 10, third["start"] + 10) is False
        assert gl.cached_busy(db, uid, middle["start"], third["end"]) is True
        assert gl.busy_minutes(db, uid, DAY, HOME) == []
        at += 15
        assert gl.cached_busy(db, uid, *third["intervals"][0]) is None
        assert gl.cached_busy(db, uid, *middle["intervals"][0]) is True
        at += 15
        assert gl.busy_window(db, uid) is None


def test_session_does_not_leak_to_another_browser_or_survive_reauthorization(client):
    from fastapi.testclient import TestClient
    connect(client, "busy")
    uid = client.get("/api/me").json()["user"]["id"]
    first = check(client)
    with get_db() as db, as_request(client):
        revision = gl.busy_revision(db, uid)
        assert revision == client.get("/api/google/status").json()["grants"][0]["revision"]
    with TestClient(client.app, base_url="http://localhost") as other:
        other.headers["X-Orbit-CSRF"] = other.post("/api/auth/demo").json()["csrf"]
        assert other.get("/api/me").json()["user"]["id"] == uid
        with get_db() as db, as_request(other):
            assert gl.busy_window(db, uid) is None
            assert gl.busy_revision(db, uid) is None
        version = other.get("/api/google/status").json()["access_revision"]
        denied = other.post("/api/google/begin", json={"kind": "busy", "demo": True, "access_revision": version})
        assert denied.status_code == 409 and denied.json()["detail"] == "google_other_session"
        with get_db() as db, as_request(client):
            assert gl.cached_busy(db, uid, *first["intervals"][0]) is True
        connect(other, "busy", replace_session=True, access_revision=version)
        second = check(other, "2035-01-10")
        with get_db() as db, as_request(other):
            assert gl.cached_busy(db, uid, *first["intervals"][0]) is None
            assert gl.cached_busy(db, uid, *second["intervals"][0]) is True
            assert gl.busy_revision(db, uid) not in (revision, None)
        with get_db() as db, as_request(client):
            assert gl.busy_window(db, uid) is None
            assert gl.busy_revision(db, uid) is None


def grant(device):
    user = device.get("/api/me").json()["user"]
    ctx = {"user": user, "csrf": device.headers["X-Orbit-CSRF"]}
    with get_db() as db:
        gl.save(db, ctx, "busy", {"sub": "example", "email": "example@example.invalid"},
                {"access_token": "test", "expiry": gl.now() + 3600}, 0, False)
    return user["id"]


def provider(*ranges, zone=HOME):
    def stamp(offset):
        return datetime.fromtimestamp(UTC_DAY + HOUR * offset, timezone.utc).isoformat()
    result = [{"start": stamp(a), "end": stamp(b)} for a, b in ranges]
    start = datetime.fromisoformat(DAY).replace(tzinfo=ZoneInfo(zone))
    return json.dumps({"timeMin": start.isoformat(), "timeMax": (start + timedelta(days=1)).isoformat(),
                       "calendars": {"primary": {"busy": result}}}).encode()


def test_new_empty_ranges_clear_only_their_overlap_and_preserve_neighbor_expiry(oauth_devices, monkeypatch):
    device, _ = oauth_devices
    uid = grant(device)
    at = gl.now()
    monkeypatch.setattr(gl, "now", lambda: at)
    replies = iter([provider((-10, 1), (6, 12), (15, 20)), provider(zone="UTC"),
                    provider((3, 4), zone="UTC"), provider(zone="UTC")])
    monkeypatch.setattr(gl, "request", lambda *a, **kw: next(replies))
    first = check(device)
    assert first["intervals"][0][0] == first["start"] and first["intervals"][-1][1] == first["end"]
    at += 60
    assert not check(device, zone="UTC")["intervals"]
    with get_db() as db:
        assert gl.busy_minutes(db, uid, DAY, HOME) == [(0, 480)]
        assert gl.cached_busy(db, uid, UTC_DAY, UTC_DAY + 24 * HOUR) is False
    check(device, zone="UTC")
    with get_db() as db:
        assert gl.busy_minutes(db, uid, DAY, HOME) == [(0, 480), (660, 720)]
    check(device, zone="UTC")
    at += 240
    with get_db() as db:
        assert gl.cached_busy(db, uid, UTC_DAY - HOUR, UTC_DAY) is None
        assert gl.cached_busy(db, uid, UTC_DAY, UTC_DAY + 24 * HOUR) is False
        assert all("intervals" not in r[0] for r in db.execute("SELECT value FROM google_cache"))


def test_failed_refresh_does_not_report_free_or_extend_a_previous_check(oauth_devices, monkeypatch):
    device, _ = oauth_devices
    uid = grant(device)
    at = gl.now()
    monkeypatch.setattr(gl, "now", lambda: at)
    replies = iter([provider((1, 2)), provider((3, 2)), provider((4, 5)).replace(b"+00:00", b"")])
    monkeypatch.setattr(gl, "request", lambda *a, **kw: next(replies))
    first = check(device)
    at += 120
    for _ in range(2):
        response = device.post("/api/google/day", json={"day": DAY, "zone": HOME})
        assert response.status_code == 502
        with get_db() as db:
            assert gl.cached_busy(db, uid, *first["intervals"][0]) is True
    at += 180
    with get_db() as db:
        assert gl.busy_window(db, uid) is None


@pytest.mark.parametrize("change", ["same", "partial", "pause", "remove", "reconnect"])
def test_late_reply_cannot_resurrect_busy_time_or_a_retired_grant(oauth_devices, monkeypatch, change):
    reader, manager = oauth_devices
    uid = grant(reader)
    entered, release = Event(), Event()

    def remote(method, url, **kw):
        assert method == "POST" and url == gw.CAL + "/freeBusy"
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
            return provider((-1, 1), (10, 11))
        return provider((4, 5), zone="UTC" if change == "partial" else HOME)

    monkeypatch.setattr(gl, "request", remote)
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(reader.post, "/api/google/day", json={"day": DAY, "zone": HOME})
        try:
            assert entered.wait(5)
            if change in ("pause", "remove"):
                manager.post("/api/google/manage", json={"kind": "busy", "action": change}).raise_for_status()
                if change == "pause":
                    manager.post("/api/google/manage", json={"kind": "busy", "action": "resume"}).raise_for_status()
            elif change == "reconnect":
                grant(manager)
            else:
                check(manager, zone="UTC" if change == "partial" else HOME)
        finally:
            release.set()
        response = pending.result(timeout=5)
    with get_db() as db:
        if change not in ("same", "partial"):
            assert response.status_code == 403
            assert gl.busy_window(db, uid) is None
            return
        expected = [[UTC_DAY + 4 * HOUR, UTC_DAY + 5 * HOUR]]
        if change == "partial":
            expected.insert(0, [UTC_DAY - HOUR, UTC_DAY])
        assert response.raise_for_status().json()["intervals"] == expected
        assert gl.busy_window(db, uid)["intervals"] == expected
        assert gl.cached_busy(db, uid, UTC_DAY, UTC_DAY + HOUR) is False


def test_unverified_provider_range_never_opens_a_day_or_replaces_a_good_check(oauth_devices, monkeypatch):
    device, _ = oauth_devices
    uid = grant(device)
    at = gl.now()
    monkeypatch.setattr(gl, "now", lambda: at)
    valid = json.loads(provider())
    calendars = valid["calendars"]
    invalid = [
        {"calendars": calendars},
        {"calendars": calendars, "timeMax": valid["timeMax"]},
        dict(valid, timeMin=DAY + "T00:00:00"),
        dict(valid, timeMin=DAY + "T00:00:01+08:00"),
        dict(valid, timeMax=DAY + "T12:00:00+08:00"),
        json.loads(provider(zone="UTC")),
    ]
    replies = iter([json.dumps(invalid[0]).encode(), provider((1, 2)),
                    *(json.dumps(item).encode() for item in invalid)])
    monkeypatch.setattr(gl, "request", lambda *a, **kw: next(replies))
    assert device.post("/api/google/day", json={"day": DAY, "zone": HOME}).status_code == 502
    with get_db() as db:
        assert gl.unchecked_minutes(db, uid, DAY, HOME) == [(0, 1440)]
    good = check(device)
    at += 120
    for _ in invalid:
        response = device.post("/api/google/day", json={"day": DAY, "zone": HOME})
        assert response.status_code == 502 and response.json()["detail"] == "google_unavailable"
        with get_db() as db:
            assert gl.cached_busy(db, uid, *good["intervals"][0]) is True
    at += 180
    with get_db() as db:
        assert gl.busy_window(db, uid) is None


@pytest.mark.parametrize("day,lo,hi", [("2035-03-11", "2035-03-11T05:00:00Z", "2035-03-12T04:00:00Z"),
                                        ("2035-11-04", "2035-11-04T04:00:00Z", "2035-11-05T05:00:00Z")])
def test_equivalent_utc_bounds_are_allowed_on_short_and_long_days(oauth_devices, monkeypatch, day, lo, hi):
    device, _ = oauth_devices
    uid = grant(device)
    reply = dict(json.loads(provider()), timeMin=lo, timeMax=hi)
    monkeypatch.setattr(gl, "request", lambda *a, **kw: json.dumps(reply).encode())
    result = check(device, day, "America/New_York")
    with get_db() as db:
        assert gl.cached_busy(db, uid, result["start"], result["end"]) is False
        assert gl.cached_busy(db, uid, result["start"], result["end"] + 1) is None


def test_missing_configuration_blocks_private_placement_only_with_a_valid_grant(oauth_devices, monkeypatch):
    device, _ = oauth_devices
    uid = grant(device)
    monkeypatch.setattr(gl, "request", lambda *a, **kw: provider())
    check(device)
    monkeypatch.delenv("ORBIT_GOOGLE_TOKEN_KEY")
    with get_db() as db:
        assert gl.busy_window(db, uid) is None
        assert gl.unchecked_minutes(db, uid, DAY, HOME) == [(0, 1440)]
        assert not schedule.upcoming_slots(db, uid, DAY, 60, private_calendar=True)
        assert schedule.upcoming_slots(db, uid, DAY, 60)
        db.execute("UPDATE google_grants SET paused=1 WHERE uid=?", (uid,))
        assert gl.unchecked_minutes(db, uid, DAY, HOME) == []
        assert schedule.upcoming_slots(db, uid, DAY, 60, private_calendar=True)


def test_partial_coverage_can_prove_a_conflict_but_never_availability(oauth_devices, monkeypatch):
    device, _ = oauth_devices
    uid = grant(device)
    monkeypatch.setattr(gl, "request", lambda *a, **kw: provider((15, 16)))
    end = check(device)["end"]
    with get_db() as db:
        assert gl.cached_busy(db, uid, end - 1, end + HOUR) is True
        assert gl.cached_busy(db, uid, end, end + HOUR) is None
        assert gl.cached_busy(db, uid, end - HOUR, end - HOUR) is None


@pytest.mark.parametrize("path", ["schedule", "triage", "life", "kickoff"])
def test_refresh_during_placement_never_combines_empty_old_busy_and_complete_new_coverage(owner, monkeypatch, path):
    from server import life_calendar, rituals, triage_schedule

    user = owner.get("/api/me").json()["user"]
    uid = user["id"]
    start = UTC_DAY - 8 * HOUR
    snapshots = [
        {"coverage": [], "intervals": []},
        {"coverage": [[start, start + 24 * HOUR]], "intervals": [[start, start + 24 * HOUR]]},
    ]
    reads = []

    def snapshot(db, key):
        reads.append(key)
        return snapshots[min(1, len(reads) - 1)]

    monkeypatch.setattr(gl, "_busy_snapshot", snapshot)
    with get_db() as db:
        if path == "schedule":
            assert not schedule.is_slot_free(db, uid, DAY, "09:00", "09:30", private_calendar=True)
        elif path == "triage":
            assert triage_schedule.window_problem(db, user, DAY, "09:00", "09:30") == "unchecked"
        elif path == "life":
            assert (0, 1440) in life_calendar.excluded_windows(db, user, DAY)
        else:
            assert rituals._Day(db, user, DAY, 8).slot(30, None) is None
        assert reads == [uid]

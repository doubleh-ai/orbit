"""Synthetic Calendar writes, including retries that no longer have the original ticket."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event

import pytest

from server import google_link as gl
from server import google_workspace as gw
from test_google_connections import client, oauth_devices, setup_grant  # noqa: F401
from test_google_write_receipts import API, EVENT, check, confirm


SAME = {"title": "  Check in  ", "start": "2030-04-02T10:00:00+09:00", "end": "2030-04-02T10:30:00+09:00"}
NEXT = {**EVENT, "title": "Pick up keys"}
UNKNOWN = {"status": "unknown"}
DUPLICATE = {"status": "duplicate"}


def preview(device, event=EVENT):
    return device.post(API + "event", json=event).raise_for_status().json()


def write(device, ticket):
    return confirm(device, ticket, "calendar")


def receipt(device, ticket):
    return check(device, ticket, "calendar")


def reconcile(device, ticket):
    return device.post(API + "event/check", json={"ticket": ticket})


class Calendar:
    def __init__(self):
        self.creations = []
        self.inserts = []
        self.reads = []
        self.events = {}
        self.lose_create = self.lose_insert = self.offline = False
        self.hold = None
        self.entered, self.release = Event(), Event()

    def wait(self, phase):
        if self.hold == phase:
            self.hold = None
            self.entered.set()
            assert self.release.wait(5)

    def __call__(self, method, url, **kwargs):
        if url == gl.REVOKE:
            assert method == "POST"
            return b""
        if url == gl.TOKEN:
            assert method == "POST" and kwargs["data"]["grant_type"] == "refresh_token"
            return b'{"access_token":"synthetic-renewed","expires_in":86400}'
        if url == gw.CAL + "/calendars":
            assert method == "POST" and kwargs["json"] == {"summary": "Orbit"}
            target = "secondary-" + str(len(self.creations))
            self.creations.append(target)
            self.wait("create")
            if self.lose_create:
                raise gl.HTTPException(502, "google_unavailable")
            return json.dumps({"id": target}).encode()
        if method == "POST":
            assert url in [gw.CAL + "/calendars/" + name + "/events" for name in self.creations]
            assert kwargs["params"]["sendUpdates"] == "none"
            event = kwargs["json"]
            assert event["visibility"] == "private" and not event.get("attendees")
            self.inserts.append(event)
            key = url + "/" + event["id"]
            self.events[key] = {**event, "status": "confirmed", "htmlLink": "https://calendar.google.com/synthetic"}
            self.wait("insert")
            if self.lose_insert:
                raise gl.HTTPException(502, "google_unavailable")
            return json.dumps(self.events[key]).encode()
        assert method == "GET" and url in self.events
        self.reads.append(url)
        if self.offline:
            raise gl.HTTPException(502, "google_unavailable")
        return json.dumps(self.events[url]).encode()


@pytest.fixture
def calendar(oauth_devices, monkeypatch):
    provider = Calendar()
    monkeypatch.setattr(gl, "request", provider)
    setup_grant(oauth_devices[0], "calendar")
    return provider


@pytest.fixture
def advance(monkeypatch):
    at = gl.now()

    def move(seconds):
        nonlocal at
        at += seconds

    monkeypatch.setattr(gl, "now", lambda: at)
    monkeypatch.setattr(gw, "now", gl.now)
    return move


def test_second_preview_does_not_repeat_a_completed_insert_or_expose_its_receipt(oauth_devices, calendar):
    one, two = oauth_devices
    original = preview(one, SAME)
    first = original["ticket"]
    assert original["preview"]["title"] == EVENT["title"]
    assert write(one, first).json()["status"] == "done"
    assert calendar.inserts[0]["summary"] == EVENT["title"]
    copies = []
    for device in (one, two):
        draft = preview(device)
        assert draft["ticket"] != first and draft["receipt"] == DUPLICATE
        assert first not in json.dumps(draft)
        copies.append(draft["ticket"])
        assert receipt(device, draft["ticket"]).json() == write(device, draft["ticket"]).json() == DUPLICATE
    assert copies[0] != copies[1]
    assert receipt(two, first).status_code == 409
    assert len(calendar.inserts) == 1 and not calendar.reads
    for event in ({**EVENT, "title": "Check  in"}, {**EVENT, "title": "check in"},
                  {**EVENT, "end": "2030-04-02T01:45:00Z"}, {**EVENT, "start": "2030-04-02T00:55:00Z"}):
        assert write(two, preview(two, event)["ticket"]).json()["status"] == "done"
    assert len(calendar.creations) == 1 and len(calendar.inserts) == 5


def test_silent_event_is_read_back_and_does_not_change_future_defaults(oauth_devices, calendar):
    one, two = oauth_devices
    planned = preview(one, {**EVENT, "reminders": "none"})
    assert planned["preview"]["reminders"] == "none"
    assert write(one, planned["ticket"]).json()["status"] == "done"
    assert calendar.inserts[0]["reminders"] == {"useDefault": False}
    assert calendar.reads == list(calendar.events)
    assert preview(two, SAME)["receipt"] == DUPLICATE
    assert write(two, preview(two, NEXT)["ticket"]).json()["status"] == "done"
    assert "reminders" not in calendar.inserts[1] and len(calendar.reads) == 1


@pytest.mark.parametrize("reminders", [None, {}, {"useDefault": True},
                                       {"useDefault": False, "overrides": [{"method": "popup", "minutes": 5}]}])
def test_silent_event_recovery_rechecks_original_choice_across_devices(oauth_devices, calendar, reminders):
    one, two = oauth_devices
    ticket = preview(one, {**EVENT, "reminders": "none"})["ticket"]
    calendar.offline = True
    assert write(one, ticket).status_code == 502
    calendar.offline = False
    event = next(iter(calendar.events.values()))
    event["reminders"] = reminders
    copy = preview(two, SAME)["ticket"]
    assert reconcile(two, copy).status_code == 502
    assert write(one, ticket).json() == UNKNOWN
    event["reminders"] = {"useDefault": False, "overrides": []}
    assert reconcile(two, copy).json() == DUPLICATE
    assert receipt(one, ticket).json()["status"] == "done"
    assert len(calendar.inserts) == 1


@pytest.mark.parametrize("check_copy", [False, True])
def test_lost_insert_can_only_be_reconciled_by_an_explicit_read(oauth_devices, calendar, check_copy):
    one, two = oauth_devices
    first = preview(one)["ticket"]
    calendar.lose_insert = calendar.offline = True
    assert write(one, first).status_code == 502
    assert len(calendar.reads) == 1
    calendar.offline = False
    copy = preview(two, SAME)
    second = copy["ticket"]
    assert first != second and copy["receipt"] == UNKNOWN
    assert first not in json.dumps(copy)
    assert reconcile(two, first).status_code == reconcile(one, second).status_code == 409
    for device, ticket in ((one, first), (two, second)):
        assert receipt(device, ticket).json() == write(device, ticket).json() == UNKNOWN
    assert len(calendar.reads) == len(calendar.inserts) == 1
    if check_copy:
        assert reconcile(two, second).json() == DUPLICATE
    else:
        assert reconcile(one, first).json()["status"] == "done"
    saved = receipt(one, first).json()
    assert saved["id"] == first and saved["status"] == "done"
    assert write(one, first).json() == saved
    assert receipt(two, second).json() == write(two, second).json() == DUPLICATE
    assert len(calendar.reads) == 2 and calendar.reads[0] == calendar.reads[1]
    assert len(calendar.inserts) == len(calendar.creations) == 1


@pytest.mark.parametrize("change", [
    {"status": "tentative"}, {"attendees": [{"email": "peer@example.invalid"}]},
    {"recurrence": ["RRULE:FREQ=DAILY;COUNT=2"]}, {"summary": "Changed"},
    {"visibility": "public"}, {"start": {"dateTime": "2030-04-02T01:05:00Z"}},
])
def test_reconciliation_never_claims_a_different_or_shared_event(oauth_devices, calendar, change):
    one, _ = oauth_devices
    first = preview(one)["ticket"]
    calendar.lose_insert = calendar.offline = True
    assert write(one, first).status_code == 502
    calendar.offline = False
    calendar.events[calendar.reads[0]].update(change)
    result = reconcile(one, first)
    assert result.status_code == 502 or result.json() == UNKNOWN
    assert receipt(one, first).json() == write(one, first).json() == UNKNOWN
    assert len(calendar.inserts) == 1 and len(calendar.reads) == 2


@pytest.mark.parametrize("phase", ["create", "insert"])
@pytest.mark.parametrize("elapsed", [0, 181])
def test_prepared_tickets_never_both_insert_even_after_a_slow_reply(oauth_devices, calendar, advance, phase, elapsed):
    one, two = oauth_devices
    first, second = preview(one)["ticket"], preview(two, SAME)["ticket"]
    assert first != second
    calendar.hold = phase
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(write, one, first)
        try:
            assert calendar.entered.wait(5)
            advance(elapsed)
            result = write(two, second)
            assert result.status_code == 503 or result.json() == UNKNOWN
        finally:
            calendar.release.set()
        assert pending.result(timeout=5).json()["status"] == "done"
    assert receipt(two, second).json() == write(two, second).json() == DUPLICATE
    assert len(calendar.creations) == len(calendar.inserts) == 1


@pytest.mark.parametrize("action", ["pause", "reauthorize", "remove", "disconnect"])
def test_calendar_binding_and_history_follow_the_grant_lifecycle(oauth_devices, calendar, action):
    one, two = oauth_devices
    first = preview(one)["ticket"]
    assert write(one, first).json()["status"] == "done"
    if action != "reauthorize":
        two.post(API + "manage", json={"kind": "calendar", "action": action}).raise_for_status()
        assert receipt(one, first).status_code == 403
    if action == "pause":
        two.post(API + "manage", json={"kind": "calendar", "action": "resume"}).raise_for_status()
    else:
        setup_grant(two, "calendar")
    assert receipt(one, first).status_code == reconcile(one, first).status_code == 409
    copy = preview(two, SAME)
    if action in ("pause", "reauthorize"):
        assert copy["receipt"] == write(two, copy["ticket"]).json() == DUPLICATE
        assert len(calendar.inserts) == 1
        assert write(two, preview(two, NEXT)["ticket"]).json()["status"] == "done"
        assert len(calendar.creations) == 1
    else:
        assert write(two, copy["ticket"]).json()["status"] == "done"
        assert len(calendar.creations) == 2
    assert len(calendar.inserts) == 2


def test_delayed_second_resume_does_not_erase_new_receipts(oauth_devices, calendar):
    one, two = oauth_devices
    one.post(API + "manage", json={"kind": "calendar", "action": "pause"}).raise_for_status()
    revision = two.get(API + "status").json()["grants"][0]["revision"]
    form = {"kind": "calendar", "action": "resume", "revision": revision}
    one.post(API + "manage", json=form).raise_for_status()
    ticket = preview(one)["ticket"]
    saved = write(one, ticket).raise_for_status().json()
    assert two.post(API + "manage", json=form).status_code in (200, 409)
    assert receipt(one, ticket).json() == saved
    assert preview(two)["receipt"] == DUPLICATE
    assert len(calendar.inserts) == 1


def test_calendar_creation_loss_holds_other_events_for_five_minutes(oauth_devices, calendar, advance):
    one, two = oauth_devices
    calendar.lose_create = True
    first = preview(one)["ticket"]
    assert write(one, first).status_code == 502 and receipt(one, first).json() == UNKNOWN
    calendar.lose_create = False
    advance(299)
    ticket = preview(two, NEXT)["ticket"]
    blocked = write(two, ticket)
    assert blocked.status_code == 409 and blocked.json() == {"detail": "google_calendar_pending"}
    assert len(calendar.creations) == 1 and not calendar.inserts
    advance(2)
    assert receipt(two, ticket).status_code == 409
    assert write(two, ticket).status_code == 409
    assert write(two, preview(two, NEXT)["ticket"]).json()["status"] == "done"
    assert len(calendar.creations) == 2 and len(calendar.inserts) == 1


def test_lost_calendar_creation_does_not_block_an_unsent_event_for_a_day(oauth_devices, calendar, advance):
    one, two = oauth_devices
    calendar.lose_create = True
    first = preview(one)["ticket"]
    assert write(one, first).status_code == 502
    assert len(calendar.creations) == 1 and not calendar.inserts
    calendar.lose_create = False
    advance(301)
    fresh = preview(two, SAME)
    assert fresh["ticket"] != first and not fresh.get("receipt")
    assert write(two, fresh["ticket"]).json()["status"] == "done"
    assert len(calendar.creations) == 2
    assert [event["id"] for event in calendar.inserts] == [fresh["ticket"]]


def test_duplicate_window_is_bounded_and_new_previews_do_not_extend_it(oauth_devices, calendar, advance):
    one, two = oauth_devices
    first = preview(one)["ticket"]
    assert write(one, first).json()["status"] == "done"
    advance(86399)
    assert preview(two, SAME)["receipt"] == DUPLICATE
    advance(2)
    assert write(two, preview(two)["ticket"]).json()["status"] == "done"
    assert len(calendar.creations) == 1 and len(calendar.inserts) == 2


@pytest.mark.parametrize("change", ["reauthorize", "pause"])
@pytest.mark.parametrize("phase", ["create", "insert"])
def test_grant_replaced_while_calendar_request_is_in_flight(oauth_devices, calendar, change, phase):
    one, two = oauth_devices
    ticket = preview(one)["ticket"]
    calendar.hold = phase
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(write, one, ticket)
        try:
            assert calendar.entered.wait(5)
            if change == "reauthorize":
                setup_grant(two, "calendar")
            else:
                for action in ("pause", "resume"):
                    two.post(API + "manage", json={"kind": "calendar", "action": action}).raise_for_status()
        finally:
            calendar.release.set()
        assert not pending.result(timeout=5).is_success
    assert receipt(one, ticket).status_code == 409
    if phase == "create":
        assert not calendar.inserts
        blocked = write(two, preview(two, NEXT)["ticket"])
        assert blocked.status_code == 409 and blocked.json()["detail"] == "google_calendar_pending"
    else:
        fresh = preview(two, SAME)
        assert fresh["receipt"] == write(two, fresh["ticket"]).json() == UNKNOWN
        assert not calendar.reads
        assert reconcile(two, fresh["ticket"]).json() == DUPLICATE
        assert len(calendar.inserts) == len(calendar.reads) == 1
    assert len(calendar.creations) == 1


@pytest.mark.parametrize("action", ["remove", "disconnect"])
@pytest.mark.parametrize("phase", ["create", "insert"])
def test_reconnect_during_calendar_post_never_dispatches_twice(oauth_devices, calendar, advance, action, phase):
    one, two = oauth_devices
    first = preview(one)["ticket"]
    calendar.hold = phase
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(write, one, first)
        try:
            assert calendar.entered.wait(5)
            two.post(API + "manage", json={"action": action, "kind": "calendar"}).raise_for_status()
            setup_grant(two, "calendar")
            advance(299)
            other = preview(two, NEXT if phase == "create" else SAME)
            assert first not in str(other)
            blocked = write(two, other["ticket"])
            reason = "google_calendar_pending" if phase == "create" else "google_event_pending"
            assert blocked.status_code == 409 and blocked.json() == {"detail": reason}
            assert len(calendar.creations) == 1 and len(calendar.inserts) == int(phase == "insert")
        finally:
            calendar.release.set()
        assert not pending.result(timeout=5).is_success
    assert receipt(one, first).status_code == 409
    assert not calendar.reads
    if phase == "insert":
        # An unrelated event may still be confirmed after the new grant.
        assert write(two, preview(two, NEXT)["ticket"]).json()["status"] == "done"
        assert write(two, preview(two, SAME)["ticket"]).status_code == 409
        assert len(calendar.inserts) == 2
    # A late tab could otherwise reuse this rejected preview for another 299s.
    advance(2)
    for operation in (write, receipt, reconcile):
        refused = operation(two, other["ticket"])
        assert refused.status_code == 409 and refused.json() == {"detail": reason}
    assert not calendar.reads and len(calendar.creations) == (2 if phase == "insert" else 1)
    assert len(calendar.inserts) == (2 if phase == "insert" else 0)
    assert write(two, preview(two, SAME)["ticket"]).json()["status"] == "done"


def test_check_only_reads_an_unknown_event_with_the_current_revision(oauth_devices, calendar):
    one, _ = oauth_devices
    first = preview(one)["ticket"]
    assert reconcile(one, first).json() == {"status": "ready"}
    calendar.lose_insert = calendar.offline = True
    assert write(one, first).status_code == 502
    calendar.offline = False
    stale = one.post(API + "event/check", json={"ticket": first, "revision": "0" * 24})
    assert stale.status_code == 409 and len(calendar.reads) == 1
    saved = reconcile(one, first).json()
    assert saved["status"] == "done"
    assert reconcile(one, first).json() == saved
    assert len(calendar.reads) == 2 and len(calendar.inserts) == 1


@pytest.mark.parametrize("stage", ["create", "insert"])
def test_limited_calendar_post_invalidates_only_its_ticket(oauth_devices, calendar, monkeypatch, stage):
    one, two = oauth_devices
    first = preview(one)["ticket"]

    def limited(method, url, **kwargs):
        if method == "POST" and url.endswith("/calendars" if stage == "create" else "/events"):
            raise gl.HTTPException(429, "google_limited")
        return calendar(method, url, **kwargs)

    monkeypatch.setattr(gl, "request", limited)
    for result in (write(one, first), receipt(one, first), write(one, first), reconcile(one, first)):
        assert result.status_code == 429 and result.json()["detail"] == "google_limited"
    assert not calendar.inserts and not calendar.reads
    assert receipt(two, first).status_code == 409
    monkeypatch.setattr(gl, "request", calendar)
    fresh = preview(two, SAME)
    assert "receipt" not in fresh
    assert write(two, fresh["ticket"]).json()["status"] == "done"
    assert write(one, first).status_code == 429
    assert preview(one)["receipt"] == DUPLICATE
    assert len(calendar.creations) == len(calendar.inserts) == 1


@pytest.mark.parametrize("response", ["valid", "public", "limited", "lost_then_limited"])
def test_partial_calendar_response_requires_readback_without_rewrite(oauth_devices, calendar, monkeypatch, response):
    one, two = oauth_devices
    first = preview(one)["ticket"]
    queries = []

    def provider(method, url, **kwargs):
        if method == "GET":
            queries.append(url)
            if response in ("limited", "lost_then_limited"):
                raise gl.HTTPException(429, "google_limited")
        raw = calendar(method, url, **kwargs)
        if method == "POST" and url.endswith("/events"):
            if response == "lost_then_limited":
                raise gl.HTTPException(502, "google_unavailable")
            if response == "public":
                calendar.events[url + "/" + first]["visibility"] = "public"
            return json.dumps({"id": first}).encode()
        return raw

    monkeypatch.setattr(gl, "request", provider)
    result = write(one, first)
    assert len(queries) == 1 and queries[0].endswith("/events/" + first)
    if response == "valid":
        assert result.json()["status"] == "done"
        assert preview(two)["receipt"] == DUPLICATE
    else:
        assert result.status_code == 502
        assert receipt(one, first).json() == write(one, first).json() == UNKNOWN
        assert preview(two)["receipt"] == UNKNOWN
        if response != "public":
            monkeypatch.setattr(gl, "request", calendar)
            assert reconcile(one, first).json()["status"] == "done"
    assert len(calendar.inserts) == 1


def test_second_device_can_clear_an_inflight_then_declined_event(oauth_devices, calendar, monkeypatch):
    one, two = oauth_devices
    first = preview(one)["ticket"]
    alias = {}

    def provider(method, url, **kwargs):
        if method == "POST" and url.endswith("/events"):
            alias.update(preview(two, SAME))
            raise gl.HTTPException(429, "google_limited")
        return calendar(method, url, **kwargs)

    monkeypatch.setattr(gl, "request", provider)
    assert write(one, first).status_code == 429
    assert alias["receipt"] == UNKNOWN and first not in json.dumps(alias)
    monkeypatch.setattr(gl, "request", calendar)
    assert write(one, preview(one)["ticket"]).json()["status"] == "done"
    for response in (receipt(two, alias["ticket"]), reconcile(two, alias["ticket"]), write(two, alias["ticket"])):
        assert response.status_code == 429 and response.json() == {"detail": "google_limited"}
    assert preview(two)["receipt"] == DUPLICATE
    assert len(calendar.inserts) == 1 and not calendar.reads

"""Use the real Orbit ticket store and synthetic Google responses only."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
from urllib.parse import unquote

import pytest

from server import google_link as gl
from server import google_workspace as gw
from server.db import get_db
from test_google_connections import client, oauth_devices, setup_grant
from test_google_workspace import connect


API = "/api/google/"
CELL = {"file_id": "local-fixture", "area": "B2"}
EDIT = {**CELL, "old": "before", "value": "after", "version": "1"}
EVENT = {"title": "Check in", "start": "2030-04-02T01:00:00Z", "end": "2030-04-02T01:30:00Z"}


def confirm(device, ticket, kind="files"):
    return device.post(API + "confirm", json={"ticket": ticket, "kind": kind, "confirm": True})


def check(device, ticket, kind="files"):
    return device.get(f"{API}receipt/{kind}/{ticket}")


def plan(device):
    device.post(API + "file", json=CELL).raise_for_status()
    return device.post(API + "cell", json=EDIT).raise_for_status().json()


def test_demo_ranges_use_the_requested_rectangle_and_keep_edits_in_place(client):
    connect(client, "files")

    def read(area):
        return client.post(API + "file", json={"file_id": "sample-sheet", "area": area})

    assert read("B2:B3").json()["rows"] == [["1300"], ["-300"]]
    assert read("B3:D12").json()["rows"] == [["-300"]]
    assert read("Z1:AB2").json()["rows"] == []
    assert read("A1:Y1").status_code == read("B2:B102").status_code == 413
    assert read("B3:A1").status_code == 422
    sample = read("AA8").json()
    draft = client.post(API + "cell", json={"file_id": "sample-sheet", "area": "AA8", "old": "",
                                            "version": sample["version"], "value": "right here"}).json()
    assert confirm(client, draft["ticket"]).json()["status"] == "done"
    assert read("Z7:AB9").json()["rows"] == [[], ["", "right here"]]
    assert read("B2:B3").json()["rows"] == [["1300"], ["-300"]]


class Spreadsheet:
    def __init__(self):
        self.file = {"id": CELL["file_id"], "name": "Trip", "mimeType": "application/vnd.google-apps.spreadsheet",
                     "version": "1", "shared": False, "ownedByMe": True, "capabilities": {"canEdit": True}}
        self.area = "'Trip costs'!B2"
        self.current = "before"
        self.updates = []
        self.read_error = self.during_read = self.after_write = None

    def __call__(self, method, url, **kwargs):
        if url == gw.DRIVE + self.file["id"]:
            assert method == "GET"
            return json.dumps(self.file).encode()
        assert url.startswith(gw.SHEETS + CELL["file_id"] + "/values/")
        if method == "GET":
            if self.read_error:
                raise self.read_error
            if self.during_read:
                self.during_read()
            return json.dumps({"range": self.area, "values": [[self.current]]}).encode()
        assert method == "PUT" and kwargs["params"]["valueInputOption"] == "RAW"
        self.updates.append(unquote(url.split("/values/")[1]))
        self.current = kwargs["json"]["values"][0][0]
        self.file["version"] = "2"
        response = {"updatedRange": self.area, "updatedCells": 1, "spreadsheetId": self.file["id"]}
        if self.after_write:
            self.after_write(response)
        return json.dumps(response).encode()


@pytest.fixture
def sheet(oauth_devices, monkeypatch):
    setup_grant(oauth_devices[0], "files")
    source = Spreadsheet()
    monkeypatch.setattr(gl, "request", source)
    return source


def test_cannot_promote_a_shared_read_or_substitute_the_old_value(oauth_devices, sheet):
    one, two = oauth_devices
    sheet.file["shared"] = True
    assert one.post(API + "file", json=CELL).json()["shared"]
    sheet.file["shared"] = False
    assert one.post(API + "cell", json=EDIT).status_code in (403, 409)
    one.post(API + "file", json=CELL).raise_for_status()
    assert two.post(API + "cell", json=EDIT).status_code == 409
    sheet.current = "replacement"
    assert one.post(API + "cell", json={**EDIT, "old": "replacement"}).status_code == 409
    assert not sheet.updates


def test_old_grid_type_cannot_be_silently_changed_under_an_identical_label(oauth_devices, sheet):
    one, _ = oauth_devices
    sheet.current = 1300
    one.post(API + "file", json=CELL).raise_for_status()
    draft = one.post(API + "cell", json={**EDIT, "old": "1300"}).raise_for_status().json()
    sheet.current = "1300"
    assert confirm(one, draft["ticket"]).status_code == 409
    assert not sheet.updates


@pytest.mark.parametrize("kind,endpoint,data", [
    ("files", "cell", EDIT), ("files", "file", CELL), ("calendar", "event", EVENT),
    ("events", "day", {"day": "2030-04-02", "zone": "Asia/Shanghai", "details": True}),
    ("busy", "day", {"day": "2030-04-02", "zone": "Asia/Shanghai"}),
])
def test_old_tab_cannot_read_or_prepare_a_write_under_replacement_grant(oauth_devices, monkeypatch, kind, endpoint, data):
    one, two = oauth_devices
    setup_grant(one, kind)
    revision = one.get(API + "status").json()["grants"][0]["revision"]
    setup_grant(two, kind)
    monkeypatch.setattr(gw, "access", lambda *args: pytest.fail("must reject before refreshing a replacement token"))
    result = one.post(API + endpoint, json={**data, "revision": revision})
    assert result.status_code == 409 and result.json() == {"detail": "google_changed"}


def test_matching_revision_is_not_copied_into_a_write_preview(oauth_devices, sheet):
    one, _ = oauth_devices
    revision = one.get(API + "status").json()["grants"][0]["revision"]
    one.post(API + "file", json={**CELL, "revision": revision}).raise_for_status()
    preview = one.post(API + "cell", json={**EDIT, "revision": revision}).raise_for_status().json()
    assert set(preview["preview"]) == set(EDIT) | {"name", "resolved_area"}
    assert confirm(one, preview["ticket"]).json()["status"] == "done"


@pytest.mark.parametrize("change,code", [
    ({"shared": True}, 403), ({"shared": None}, 403), ({"ownedByMe": False}, 403),
    ({"capabilities": {"canEdit": False}}, 403), ({"version": "2"}, 409),
])
def test_file_changed_during_last_read_rejects_without_an_ambiguous_receipt(oauth_devices, sheet, change, code):
    one, _ = oauth_devices
    ticket = plan(one)["ticket"]
    sheet.during_read = lambda: sheet.file.update(change)
    assert confirm(one, ticket).status_code == code
    sheet.during_read = None
    sheet.file.update(shared=False, version="1", ownedByMe=True, capabilities={"canEdit": True})
    assert check(one, ticket).status_code == code
    assert confirm(one, ticket).status_code == code
    assert not sheet.updates


def test_target_sheet_is_bound_and_another_tab_with_the_same_value_cannot_replace_it(oauth_devices, sheet):
    one, _ = oauth_devices
    draft = plan(one)
    assert draft["preview"]["resolved_area"] == sheet.area
    sheet.area = "Other!B2"
    assert confirm(one, draft["ticket"]).status_code == 409
    assert not sheet.updates


def test_failure_before_dispatch_is_retryable_and_success_replay_is_local(oauth_devices, sheet, monkeypatch):
    one, _ = oauth_devices
    ticket = plan(one)["ticket"]
    sheet.read_error = gl.HTTPException(502, "google_unavailable")
    assert confirm(one, ticket).status_code == 502
    assert check(one, ticket).json() == {"status": "ready"}
    sheet.read_error = None
    saved = confirm(one, ticket).raise_for_status().json()
    assert saved["status"] == "done" and sheet.updates == [sheet.area]
    monkeypatch.setattr(gw, "access", lambda *args: pytest.fail("replaying a receipt refreshed a token"))
    assert confirm(one, ticket).json() == check(one, ticket).json() == saved


def test_paused_or_different_session_cannot_recover_ready_or_done_receipts(oauth_devices, sheet):
    one, two = oauth_devices
    ticket = plan(one)["ticket"]
    assert check(two, ticket).status_code == confirm(two, ticket).status_code == 409
    assert check(one, ticket).json() == {"status": "ready"}
    assert not sheet.updates
    saved = confirm(one, ticket).raise_for_status().json()
    assert saved == check(one, ticket).json() == {"status": "done", "id": "B2"}
    assert check(two, ticket).status_code == confirm(two, ticket).status_code == 409
    one.post(API + "manage", json={"kind": "files", "action": "pause"}).raise_for_status()
    assert check(one, ticket).status_code == 403
    one.post(API + "manage", json={"kind": "files", "action": "resume"}).raise_for_status()
    assert check(one, ticket).status_code == confirm(one, ticket).status_code == 409
    assert len(sheet.updates) == 1


def test_ticket_must_still_be_active_just_before_mutation(oauth_devices, sheet):
    one, _ = oauth_devices
    ticket = plan(one)["ticket"]

    def expire():
        with get_db() as db:
            db.execute("UPDATE google_cache SET expires=1 WHERE name=?", ("confirm/" + ticket,))

    sheet.during_read = expire
    assert confirm(one, ticket).status_code == check(one, ticket).status_code == 409
    assert not sheet.updates


def test_simultaneous_confirmations_and_two_previews_cannot_both_mutate(oauth_devices, sheet):
    one, two = oauth_devices
    first, second = plan(one)["ticket"], plan(two)["ticket"]
    entered, resume = Event(), Event()

    def hold():
        sheet.during_read = None
        entered.set()
        assert resume.wait(5)

    sheet.during_read = hold
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(confirm, one, first)
        try:
            assert entered.wait(5)
            assert check(one, first).json() == {"status": "unknown"}
            assert confirm(one, first).json() == {"status": "unknown"}
            assert check(two, first).status_code == confirm(two, first).status_code == 409
            assert confirm(two, second).status_code in (409, 503)
            assert not sheet.updates
        finally:
            resume.set()
        result = pending.result(timeout=5).raise_for_status().json()
    assert result["status"] == "done" and check(one, first).json() == result
    assert confirm(two, second).status_code == 409 and len(sheet.updates) == 1


@pytest.mark.parametrize("wrong", [{"spreadsheetId": "other"}, {"updatedRange": "Other!B2"}, {"updatedCells": 2},
                                     {"updatedColumns": 2}, {"updatedRows": True}])
def test_mismatched_write_receipt_never_counts_as_success_or_retries(oauth_devices, sheet, wrong):
    one, _ = oauth_devices
    ticket = plan(one)["ticket"]
    sheet.after_write = lambda response: response.update(wrong)
    assert confirm(one, ticket).status_code == 502
    assert check(one, ticket).json() == confirm(one, ticket).json() == {"status": "unknown"}
    assert len(sheet.updates) == 1


@pytest.mark.parametrize("status,reason", [(403, "google_denied"), (429, "google_limited"), (409, "google_changed")])
def test_denied_readback_after_dispatch_never_reports_definite_failure(oauth_devices, sheet, status, reason):
    one, _ = oauth_devices
    ticket = plan(one)["ticket"]
    sheet.after_write = lambda _: setattr(sheet, "read_error", gl.HTTPException(status, reason))
    assert confirm(one, ticket).status_code == 502
    assert check(one, ticket).json() == confirm(one, ticket).json() == {"status": "unknown"}
    assert len(sheet.updates) == 1


@pytest.mark.parametrize("lost", ["readable", "unavailable", "shared"])
def test_sheet_put_reply_lost_reconciles_only_an_exact_private_readback(oauth_devices, sheet, lost):
    one, _ = oauth_devices
    ticket = plan(one)["ticket"]

    def drop(_):
        if lost == "unavailable":
            sheet.read_error = gl.HTTPException(502, "google_unavailable")
        if lost == "shared":
            sheet.file["shared"] = True
        raise gl.HTTPException(502, "google_unavailable")

    sheet.after_write = drop
    response = confirm(one, ticket)
    receipt = check(one, ticket).json()
    assert receipt["status"] == ("done" if lost == "readable" else "unknown")
    assert response.is_success == (lost == "readable")
    assert confirm(one, ticket).json() == receipt and len(sheet.updates) == 1


@pytest.mark.parametrize("loss", ["timeout", "conflict", "other-event"])
def test_event_readback_confirms_identity_time_and_content(oauth_devices, monkeypatch, loss):
    one, _ = oauth_devices
    setup_grant(one, "calendar")
    ticket = one.post(API + "event", json=EVENT).raise_for_status().json()["ticket"]
    created = []

    def calendar(method, url, **kwargs):
        if url == gw.CAL + "/calendars":
            return b'{"id":"orbit-calendar"}'
        if method == "POST":
            assert url == gw.CAL + "/calendars/orbit-calendar/events"
            created.append(kwargs["json"])
            raise gl.HTTPException(502 if loss == "timeout" else 409, "google_unavailable")
        assert method == "GET" and url.endswith("/events/" + ticket)
        event = dict(created[0])
        if loss == "other-event":
            event["start"] = {"dateTime": "2030-04-02T02:00:00Z"}
        return json.dumps(event).encode()

    monkeypatch.setattr(gl, "request", calendar)
    reply = confirm(one, ticket, "calendar")
    receipt = check(one, ticket, "calendar").json()
    assert receipt["status"] == ("unknown" if loss == "other-event" else "done")
    assert reply.is_success == (loss != "other-event")
    assert confirm(one, ticket, "calendar").json() == receipt and len(created) == 1


@pytest.mark.parametrize("target", ["primary", "ALEX@example.invalid"])
def test_legacy_calendar_cache_cannot_target_the_users_primary_calendar(oauth_devices, monkeypatch, target):
    one, _ = oauth_devices
    setup_grant(one, "calendar")
    with get_db() as db:
        grant = db.execute("SELECT * FROM google_grants WHERE kind='calendar'").fetchone()
        gl.put(db, grant, "secondary", target, 0)
    monkeypatch.setattr(gl, "request", lambda *a, **kw: pytest.fail("unexpected write to primary calendar"))
    ticket = one.post(API + "event", json=EVENT).json()["ticket"]
    assert confirm(one, ticket, "calendar").status_code == 502


def test_distinct_calendar_tickets_only_create_one_secondary_calendar(oauth_devices, monkeypatch):
    one, two = oauth_devices
    setup_grant(one, "calendar")
    first = one.post(API + "event", json=EVENT).json()["ticket"]
    second = two.post(API + "event", json={**EVENT, "title": "Pick up keys"}).json()["ticket"]
    created, events = [], []
    entered, release = Event(), Event()

    def calendar(method, url, **kwargs):
        assert method == "POST"
        if url == gw.CAL + "/calendars":
            created.append(url)
            entered.set()
            assert release.wait(5)
            return b'{"id":"orbit-secondary"}'
        assert url == gw.CAL + "/calendars/orbit-secondary/events"
        events.append(kwargs["json"]["id"])
        return json.dumps(kwargs["json"]).encode()

    monkeypatch.setattr(gl, "request", calendar)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(confirm, one, first, "calendar")
        try:
            assert entered.wait(5)
            assert confirm(one, first, "calendar").json() == {"status": "unknown"}
            assert confirm(two, second, "calendar").status_code == 503
            assert check(two, second, "calendar").json() == {"status": "ready"}
        finally:
            release.set()
        assert pending.result(timeout=5).json()["status"] == "done"
    assert confirm(two, second, "calendar").json()["status"] == "done"
    assert len(created) == 1 and events == [first, second]

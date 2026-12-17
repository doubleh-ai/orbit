"""Single-cell writes with delayed delivery and lost replies. No Google traffic."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event

import pytest

from server import google_link as gl
from test_google_calendar_recovery import advance  # noqa: F401
from test_google_connections import client, oauth_devices, setup_grant  # noqa: F401
from test_google_write_receipts import API, CELL, EDIT, Spreadsheet, check, confirm, plan


UNKNOWN = {"status": "unknown"}
DONE = {"status": "done", "id": CELL["area"]}


class DelayedSheet(Spreadsheet):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.before_save = None

    def __call__(self, method, url, **kwargs):
        self.calls.append((method, url))
        if url == gl.REVOKE:
            assert method == "POST"
            return b""
        if url == gl.TOKEN:
            assert method == "POST" and kwargs["data"]["grant_type"] == "refresh_token"
            return b'{"access_token":"synthetic-renewed","expires_in":86400}'
        if method == "PUT" and self.before_save:
            self.before_save()
        return super().__call__(method, url, **kwargs)

    @property
    def puts(self):
        # Count attempts even if the provider has yet to process the request.
        return sum(method == "PUT" for method, _ in self.calls)


@pytest.fixture
def source(oauth_devices, monkeypatch):
    setup_grant(oauth_devices[0], "files")
    provider = DelayedSheet()
    monkeypatch.setattr(gl, "request", provider)
    return provider


def reconcile(device, ticket, **extra):
    return device.post(API + "cell/check", json={"ticket": ticket, **extra})


def read(device, area=CELL["area"]):
    return device.post(API + "file", json={**CELL, "area": area}).raise_for_status().json()


def timeout():
    raise gl.HTTPException(502, "google_unavailable")


def dispatch_without_reply(device, source):
    ticket = plan(device)["ticket"]
    source.before_save = timeout
    assert confirm(device, ticket).status_code == 502
    source.before_save = None
    assert check(device, ticket).json() == UNKNOWN
    return ticket


def change_grant(device, action):
    if action != "reauthorize":
        device.post(API + "manage", json={"kind": "files", "action": action}).raise_for_status()
    if action == "pause":
        device.post(API + "manage", json={"kind": "files", "action": "resume"}).raise_for_status()
    else:
        setup_grant(device, "files")


def assert_blocked(response):
    assert response.status_code == 409
    assert response.json()["detail"] in ("google_cell_pending", "google_changed", "google_conflict")


def test_put_429_rejects_only_the_old_ticket_and_allows_a_fresh_preview(oauth_devices, source):
    one, two = oauth_devices
    ticket = plan(one)["ticket"]

    def limited():
        raise gl.HTTPException(429, "google_limited")

    source.before_save = limited
    result = confirm(one, ticket)
    source.before_save = None
    before = len(source.calls)
    for response in (result, check(one, ticket), confirm(one, ticket)):
        assert response.status_code == 429 and response.json() == {"detail": "google_limited"}
    assert len(source.calls) == before and source.puts == 1 and not source.updates
    assert not read(two).get("pending")
    fresh = two.post(API + "cell", json=EDIT).raise_for_status().json()["ticket"]
    assert fresh != ticket and confirm(two, fresh).json() == DONE
    assert confirm(one, ticket).status_code == 429
    assert source.puts == 2 and source.updates == [source.area]


def test_readback_429_keeps_the_cell_pending_until_verified_without_repeating_the_put(oauth_devices, source):
    one, two = oauth_devices
    ticket = plan(one)["ticket"]
    source.after_write = lambda _: setattr(source, "read_error", gl.HTTPException(429, "google_limited"))
    assert confirm(one, ticket).status_code == 502
    assert check(one, ticket).json() == confirm(one, ticket).json() == UNKNOWN
    assert source.current == "after" and source.updates == [source.area]
    source.read_error = None
    source.file["version"] = "1"  # Drive has not confirmed a later version yet.
    assert read(two)["pending"] is True
    assert_blocked(two.post(API + "cell", json={**EDIT, "old": "after", "value": "second"}))
    source.file["version"] = "2"
    assert reconcile(one, ticket).json() == check(one, ticket).json() == DONE
    assert not read(two).get("pending") and source.puts == 1


@pytest.mark.parametrize("case", [
    "delayed", "during_read", "still_old", "regressed", "other_value", "renamed", "shared",
    "empty_ack", "lost_ack", "pause", "later_edit",
])
def test_drive_version_lag_can_only_repeat_the_private_read(oauth_devices, source, monkeypatch, case):
    from server import google_workspace as gw

    one, two = oauth_devices
    ticket = plan(one)["ticket"]
    waits = []

    def lag(response):
        source.file["version"] = "1"
        if case in ("during_read", "regressed"):
            source.during_read = lambda: source.file.update(version="2")
        if case == "other_value":
            source.current = "someone else"
        if case == "renamed":
            source.file["name"] = "Renamed"
        if case == "shared":
            source.file["shared"] = True
        if case == "empty_ack":
            response.clear()
        if case == "lost_ack":
            timeout()

    def wait(seconds):
        waits.append(seconds)
        if case == "pause":
            change_grant(two, "pause")
        if case == "later_edit":
            source.current = "another edit"
        source.file["version"] = {"still_old": "1", "regressed": "1"}.get(case, "2")
        source.during_read = None

    source.after_write = lag
    monkeypatch.setattr(gw, "sleep", wait)
    result = confirm(one, ticket)
    assert source.puts == 1
    assert len(waits) == int(case in ("delayed", "during_read", "still_old", "regressed", "pause", "later_edit"))
    after_put = source.calls[next(i for i, (m, _) in enumerate(source.calls) if m == "PUT") + 1:]
    assert all(method == "GET" for method, _ in after_put) and len(after_put) <= 6
    if case == "pause":
        assert not result.is_success and len(after_put) == 3
        return
    done = case in ("delayed", "during_read")
    assert result.is_success == done
    calls = len(source.calls)
    assert check(one, ticket).json() == confirm(one, ticket).json() == (DONE if done else UNKNOWN)
    assert len(source.calls) == calls


def test_timeout_blocks_prepared_and_new_edits_only_for_the_resolved_cell(oauth_devices, source):
    one, two = oauth_devices
    source.area = "'Trip'!B2"
    read(two)
    second = two.post(API + "cell", json={**EDIT, "value": "second"}).raise_for_status().json()["ticket"]
    first = dispatch_without_reply(one, source)
    assert_blocked(confirm(two, second))
    source.area = "TRIP!B2"
    for alias in ("B2", "'Trip'!b2", "TRIP!B2"):
        file = read(two, alias)
        assert file["pending"] is True and file["rows"] == [["before"]]
        assert first not in str(file) and EDIT["value"] not in str(file)
        assert_blocked(two.post(API + "cell", json={**EDIT, "area": alias, "value": "replacement"}))
    for other in ("Trip!C2", "Elsewhere!B2"):
        source.area = other
        assert not read(two, other).get("pending")
        two.post(API + "cell", json={**EDIT, "area": other}).raise_for_status()
    assert check(one, first).json() == UNKNOWN and source.puts == 1


@pytest.mark.parametrize("change", ["lease_expired", "pause", "reauthorize", "remove", "disconnect"])
def test_delayed_put_cannot_overwrite_a_newer_orbit_write(oauth_devices, source, advance, change):
    one, two = oauth_devices
    first, second = plan(one)["ticket"], plan(two)["ticket"]
    sent, release = Event(), Event()

    def hold():
        source.before_save = None
        sent.set()
        assert release.wait(5)

    source.before_save = hold
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(confirm, one, first)
        try:
            assert sent.wait(5)
            if change == "lease_expired":
                advance(181)
                assert_blocked(confirm(two, second))
            else:
                change_grant(two, change)
                assert check(one, first).status_code == 409
            assert read(two)["pending"] is True
            assert_blocked(two.post(API + "cell", json={**EDIT, "value": "second"}))
            assert source.current == "before" and source.puts == 1
        finally:
            release.set()
        result = running.result(timeout=5)
    if change != "lease_expired":
        assert not result.is_success
    assert source.current == "after" and source.puts == 1


@pytest.mark.parametrize("action", ["pause", "reauthorize", "remove", "disconnect"])
def test_grant_change_drops_the_ticket_and_never_extends_the_guard(oauth_devices, source, advance, action):
    one, two = oauth_devices
    ticket = dispatch_without_reply(one, source)
    advance(600)
    change_grant(two, action)
    for device in (one, two):
        assert check(device, ticket).status_code == reconcile(device, ticket).status_code == 409
    if action in ("pause", "reauthorize"):
        advance(86400 - 601)
        file = read(two)
        assert file["pending"] is True and ticket not in str(file)
        assert_blocked(two.post(API + "cell", json=EDIT))
        advance(2)
    assert not read(two).get("pending")
    two.post(API + "cell", json=EDIT).raise_for_status()
    assert source.puts == 1


def test_only_the_original_session_can_explicitly_verify_a_lost_reply(oauth_devices, source):
    one, two = oauth_devices
    revision = one.get(API + "status").json()["grants"][0]["revision"]
    ticket = plan(one)["ticket"]

    def drop(_):
        source.read_error = gl.HTTPException(502, "google_unavailable")
        timeout()

    source.after_write = drop
    assert confirm(one, ticket).status_code == 502
    source.read_error = None
    before = len(source.calls)
    assert confirm(one, ticket).json() == check(one, ticket).json() == UNKNOWN
    assert reconcile(two, ticket).status_code == check(two, ticket).status_code == 409
    assert reconcile(one, ticket, revision="0" * 24).status_code == 409
    assert len(source.calls) == before
    assert reconcile(one, ticket, revision=revision).raise_for_status().json() == DONE
    assert any("/values/" in url for method, url in source.calls[before:] if method == "GET")
    before = len(source.calls)
    assert check(one, ticket).json() == confirm(one, ticket).json() == reconcile(one, ticket).json() == DONE
    assert len(source.calls) == before and source.puts == 1
    assert not read(one).get("pending")


@pytest.mark.parametrize("version", ["9", "8"])
@pytest.mark.parametrize("reply", ["missing", "empty"])
def test_equal_or_regressed_version_is_no_proof_even_with_the_requested_value(oauth_devices, source, version, reply):
    one, _ = oauth_devices
    source.file["version"] = "9"
    read(one)
    ticket = one.post(API + "cell", json={**EDIT, "version": "9"}).raise_for_status().json()["ticket"]

    def weak(response):
        source.file["version"] = version
        if reply == "missing":
            timeout()
        response.clear()

    source.after_write = weak
    assert confirm(one, ticket).status_code == 502
    assert read(one)["pending"] is True
    assert reconcile(one, ticket).json() != DONE and check(one, ticket).json() == UNKNOWN
    source.file["version"] = "10"
    assert reconcile(one, ticket).raise_for_status().json() == DONE
    assert source.puts == 1


@pytest.mark.parametrize("wrong", [
    {"updatedRange": "Other!B2"}, {"spreadsheetId": "other"}, {"updatedCells": 2},
])
def test_contradictory_ack_cannot_be_repaired_by_a_coincidental_value(oauth_devices, source, wrong):
    one, _ = oauth_devices
    ticket = plan(one)["ticket"]
    source.after_write = lambda response: response.update(wrong)
    assert confirm(one, ticket).status_code == 502
    assert reconcile(one, ticket).json() != DONE
    assert read(one)["pending"] is True
    assert check(one, ticket).json() == confirm(one, ticket).json() == UNKNOWN
    assert source.puts == 1


@pytest.mark.parametrize("change", [
    {"shared": True}, {"ownedByMe": False}, {"capabilities": {"canEdit": False}},
    {"name": "Renamed"}, {"version": ""}, {"version": "not-a-number"},
    {"area": "Other!B2"}, {"area": "'Trip costs'!B3"}, {"current": "other"}, {"current": 42},
])
def test_recovery_requires_the_original_private_sheet_and_exact_text(oauth_devices, source, change):
    one, _ = oauth_devices
    read(one)
    ticket = one.post(API + "cell", json={**EDIT, "value": "42"}).raise_for_status().json()["ticket"]
    source.before_save = timeout
    assert confirm(one, ticket).status_code == 502
    source.before_save = None
    source.current = change.get("current", "42")
    source.area = change.get("area", source.area)
    source.file.update(version="2")
    source.file.update({k: v for k, v in change.items() if k in source.file})
    result = reconcile(one, ticket)
    assert result.status_code in (403, 409, 502) or result.json() == UNKNOWN
    assert check(one, ticket).json() == confirm(one, ticket).json() == UNKNOWN
    assert source.puts == 1


def test_pending_write_does_not_keep_grant_data_or_block_another_google_account(oauth_devices, source, advance):
    one, two = oauth_devices
    ticket = dispatch_without_reply(one, source)
    two.post(API + "manage", json={"action": "disconnect"}).raise_for_status()
    user = two.get("/api/me").json()["user"]
    ctx = {"user": user, "csrf": two.headers["X-Orbit-CSRF"]}
    with gl.get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM google_grants").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM google_cache").fetchone()[0] == 0
        row = db.execute("SELECT * FROM google_dispatches").fetchone()
        assert set(row.keys()) == {"uid", "target", "owner", "expires"}
        assert len(row["target"]) == 32 and row["owner"] == gl.digest(ticket)
        assert row["expires"] == gl.now() + 600
        gl.save(db, ctx, "files", {"sub": "someone-else", "email": "other@example.invalid"}, {
            "access_token": "other", "scope": gl.SCOPE + gl.SCOPES["files"], "expiry": gl.now() + 3600,
        }, 0, False)
    assert not read(two).get("pending")
    assert check(two, ticket).status_code == 409
    two.post(API + "manage", json={"action": "disconnect"}).raise_for_status()
    setup_grant(two, "files")
    assert read(two)["pending"]
    advance(601)
    with gl.get_db() as db:
        gl.expire(db)
        assert db.execute("SELECT COUNT(*) FROM google_dispatches").fetchone()[0] == 0
    assert not read(two).get("pending")


def test_disconnected_write_blocks_only_its_cell_and_never_revives_a_ticket(oauth_devices, source, advance):
    one, two = oauth_devices
    ticket = dispatch_without_reply(one, source)
    advance(300)
    change_grant(two, "disconnect")
    for alias in ("B2", "'Trip costs'!b2"):
        view = read(two, alias)
        assert view["pending"] and "selection" not in view and ticket not in str(view)
        assert_blocked(two.post(API + "cell", json={**EDIT, "area": alias, "value": "later"}))
    source.area = "'Trip costs'!C3"
    assert not read(two, "C3").get("pending")
    two.post(API + "cell", json={**EDIT, "area": "C3"}).raise_for_status()
    source.area = "'Trip costs'!B2"
    advance(299)
    change_grant(two, "remove")
    assert read(two)["pending"]
    advance(2)
    assert not read(two).get("pending")
    assert check(one, ticket).status_code == 409
    assert source.puts == 1
    assert confirm(two, plan(two)["ticket"]).json() == DONE


def test_reading_the_cell_only_clears_pending_for_an_exact_later_value(oauth_devices, source):
    one, two = oauth_devices
    ticket = dispatch_without_reply(one, source)
    source.file["version"] = "2"
    source.current = "other change"
    assert read(two)["pending"] is True
    source.current = EDIT["value"]
    source.file["version"] = "3"
    assert not read(two).get("pending")
    two.post(API + "cell", json={**EDIT, "version": "3", "old": source.current, "value": "next"}).raise_for_status()
    assert check(two, ticket).status_code == 409 and source.puts == 1


def test_a_match_before_the_put_reply_cannot_override_a_contradictory_ack(oauth_devices, source, advance):
    one, two = oauth_devices
    ticket = plan(one)["ticket"]
    saved, release = Event(), Event()

    def hold_reply(response):
        saved.set()
        assert release.wait(5)
        response["updatedRange"] = "Other!B2"

    source.after_write = hold_reply
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(confirm, one, ticket)
        try:
            assert saved.wait(5)
            advance(181)  # The file lease expired but the PUT is still in flight.
            file = read(two)
            assert file["rows"] == [[EDIT["value"]]] and file["pending"] is True
            assert reconcile(one, ticket).json() == check(one, ticket).json() == UNKNOWN
            assert_blocked(two.post(API + "cell", json={**EDIT, "old": "after", "value": "next", "version": "2"}))
        finally:
            release.set()
        assert running.result(timeout=5).status_code == 502
    assert reconcile(one, ticket).json() == UNKNOWN
    assert read(two)["pending"] is True and source.puts == 1


@pytest.mark.parametrize("field", ["ownedByMe", "canEdit", "capabilities", "version"])
def test_missing_drive_evidence_blocks_an_already_prepared_edit(oauth_devices, source, field):
    one, _ = oauth_devices
    ticket = plan(one)["ticket"]
    target = source.file["capabilities"] if field == "canEdit" else source.file
    del target[field]
    assert confirm(one, ticket).status_code in (403, 409)
    assert read(one)["shared"] is True
    assert one.post(API + "cell", json=EDIT).status_code in (403, 409)
    assert source.puts == 0


@pytest.mark.parametrize("version", ["not-a-number", "-1", "1.2", "9" * 21])
def test_invalid_drive_versions_never_enable_edits(oauth_devices, source, version):
    one, _ = oauth_devices
    source.file["version"] = version
    assert read(one)["shared"] is True
    assert one.post(API + "cell", json={**EDIT, "version": version}).status_code in (403, 409)
    assert source.puts == 0


@pytest.mark.parametrize("area", [None, "B2"])
def test_missing_sheet_identity_cannot_confirm_or_recover_a_cell(oauth_devices, source, monkeypatch, area):
    one, _ = oauth_devices
    ticket = dispatch_without_reply(one, source)
    source.current, source.file["version"] = "after", "2"

    def no_tab(method, url, **kwargs):
        result = source(method, url, **kwargs)
        if method == "GET" and "/values/" in url:
            data = json.loads(result)
            if area is None:
                del data["range"]
            else:
                data["range"] = area
            return json.dumps(data).encode()
        return result

    monkeypatch.setattr(gl, "request", no_tab)
    assert one.post(API + "file", json=CELL).status_code in (409, 502)
    assert reconcile(one, ticket).status_code in (409, 502)
    assert check(one, ticket).json() == UNKNOWN and source.puts == 1


@pytest.mark.parametrize("value, text", [
    (1e-5, "1e-05"), (1e-7, "1e-07"), (2e21, "2000000000000000000000"),
    (0, "0"), (False, "false"), (True, "true"),
])
def test_cell_text_round_trips_without_reformatting_or_losing_type(oauth_devices, source, value, text):
    one, _ = oauth_devices
    source.current = value
    selected = read(one)
    assert selected["cell_text"] == text
    assert type(selected["rows"][0][0]) is type(value)
    edit = {**EDIT, "old": selected["cell_text"]}
    draft = one.post(API + "cell", json=edit).raise_for_status().json()
    assert draft["preview"]["old"] == text
    source.current = text
    assert confirm(one, draft["ticket"]).status_code == 409 and source.puts == 0

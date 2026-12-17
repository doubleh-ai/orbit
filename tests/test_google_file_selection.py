"""File previews and cell edits on a local Orbit with synthetic Drive and Sheets."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event

import pytest

from server import google_link as gl, google_workspace as gw
from test_google_connections import client, oauth_devices, setup_grant  # noqa: F401
from test_google_workspace import connect
from test_google_write_receipts import API, CELL, EDIT, check, confirm, plan, sheet  # noqa: F401


def read(device, area):
    return device.post(API + "file", json={"file_id": "sample-sheet", "area": area}).raise_for_status().json()


def test_two_tabs_keep_distinct_selections_but_cannot_reuse_a_stale_file_version(client):
    connect(client, "files")
    a, b = read(client, "B2"), read(client, "B3")
    assert a["selection"] != b["selection"]

    def preview(result, area, selection):
        return client.post(API + "cell", json={"file_id": "sample-sheet", "area": area, "selection": selection,
                           "old": result["cell_text"], "value": "updated", "version": result["version"]})

    assert preview(b, "B3", a["selection"]).status_code == 409
    first = preview(a, "B2", a["selection"]).raise_for_status().json()
    second = preview(b, "B3", b["selection"]).raise_for_status().json()
    assert "selection" not in first["preview"]
    assert confirm(client, first["ticket"]).json()["status"] == "done"
    assert confirm(client, second["ticket"]).json() == {"detail": "google_conflict"}
    assert read(client, "B3")["cell_text"] == "-300"


def test_expired_or_foreign_selection_never_falls_back_to_the_latest(oauth_devices, sheet, monkeypatch):
    one, two = oauth_devices
    first = one.post(API + "file", json=CELL).json()["selection"]
    two.post(API + "file", json=CELL).raise_for_status()
    assert two.post(API + "cell", json={**EDIT, "selection": first}).status_code == 409
    start = gl.now()
    monkeypatch.setattr(gl, "now", lambda: start + 601)
    one.post(API + "file", json=CELL).raise_for_status()
    assert one.post(API + "cell", json={**EDIT, "selection": first}).status_code == 409
    assert not sheet.updates


def test_an_older_doc_response_does_not_displace_new_sheet_for_legacy_clients(oauth_devices, sheet, monkeypatch):
    one, _ = oauth_devices
    started, release = Event(), Event()

    def provider(method, url, **kwargs):
        if url == gw.DRIVE + "other-doc":
            return b'{"id":"other-doc","name":"Doc","mimeType":"application/vnd.google-apps.document"}'
        if url == gw.DRIVE + "other-doc/export":
            started.set()
            assert release.wait(5)
            return b"x" * 12001
        return sheet(method, url, **kwargs)

    monkeypatch.setattr(gl, "request", provider)
    with ThreadPoolExecutor(1) as pool:
        doc = pool.submit(one.post, API + "file", json={"file_id": "other-doc"})
        try:
            assert started.wait(5)
            one.post(API + "file", json=CELL).raise_for_status()
        finally:
            release.set()
        result = doc.result().raise_for_status().json()
    assert one.post(API + "cell", json=EDIT).status_code == 200
    assert result["truncated"] and len(result["text"]) == 12000 and "selection" not in result


@pytest.mark.parametrize("area,resolved,rows,code", [
    ("A1:Y1", "Tab!A1:Y1", [], 413), ("A1:B101", "Tab!A1:B101", [], 413),
    ("C3:A1", "Tab!C3:A1", [], 422), ("Tab!B2:C3", "Other!B2:C3", [], 409),
    ("B2:C3", "Tab!C2:D3", [], 409), ("B2:C3", "Tab!B2:C3", [[1, 2, 3]], 409),
    ("B2:C3", "Tab!B2:C3", [[], [], [3]], 409), ("B2", "Tab!B2:", [[3]], 409),
    ("'Trip costs'!b2:c3", "'Trip costs'!B2:C3", [[1], [2, 3]], 200),
])
def test_live_rectangle_validates_request_and_resolved_values(oauth_devices, sheet, monkeypatch, area, resolved, rows, code):
    calls = []

    def provider(method, url, **kwargs):
        if url.startswith(gw.SHEETS):
            calls.append(url)
            return json.dumps({"range": resolved, "values": rows}).encode()
        return sheet(method, url, **kwargs)

    monkeypatch.setattr(gl, "request", provider)
    resp = oauth_devices[0].post(API + "file", json={**CELL, "area": area})
    assert resp.status_code == code
    if code in (413, 422):
        assert not calls
    if code == 200:
        assert resp.json()["rows"] == rows and "selection" not in resp.json()


def test_open_range_receipt_is_not_a_single_cell_even_if_the_readback_matches(oauth_devices, sheet):
    one, _ = oauth_devices
    ticket = plan(one)["ticket"]
    sheet.after_write = lambda response: response.update(updatedRange=sheet.area + ":")
    assert confirm(one, ticket).status_code == 502
    assert check(one, ticket).json() == {"status": "unknown"}
    assert confirm(one, ticket).json() == {"status": "unknown"} and len(sheet.updates) == 1


@pytest.mark.parametrize("shared,area", [(True, "B2"), (False, "B2:B3")])
def test_readonly_sheet_does_not_return_old_metadata_with_new_content(oauth_devices, sheet, shared, area):
    sheet.file["shared"] = shared
    sheet.area = "Trip!" + area
    sheet.during_read = lambda: sheet.file.update(version="2")
    reply = oauth_devices[0].post(API + "file", json={**CELL, "area": area})
    assert reply.status_code == 409 and reply.json()["detail"] == "google_changed"


@pytest.mark.parametrize("length", [12000, 12001])
def test_doc_preview_reports_truncation_in_characters_only(oauth_devices, sheet, monkeypatch, length):
    def doc(method, url, **kwargs):
        if url.endswith("/export"):
            return ("车" * length).encode()
        return json.dumps({**sheet.file, "mimeType": "application/vnd.google-apps.document"}).encode()
    monkeypatch.setattr(gl, "request", doc)
    info = oauth_devices[0].post(API + "file", json=CELL).raise_for_status().json()
    assert info["text"] == "车" * 12000 and bool(info.get("truncated")) == (length > 12000)


def test_demo_tab_aliases_retain_the_saved_value_and_other_tabs_do_not(client):
    connect(client, "files")
    area = "'Trip'!b2"
    cell = read(client, area)
    req = {"area": area, "file_id": "sample-sheet", "selection": cell["selection"], "version": cell["version"],
           "old": cell["cell_text"], "value": "saved"}
    ticket = client.post(API + "cell", json=req).raise_for_status().json()["ticket"]
    assert confirm(client, ticket).json()["status"] == "done"
    assert read(client, "TRIP!B2")["cell_text"] == "saved"
    assert read(client, "Other!B2")["cell_text"] == "1300"


def test_same_contents_in_another_document_cannot_reuse_its_selection(oauth_devices, sheet, monkeypatch):
    one, _ = oauth_devices
    first = one.post(API + "file", json=CELL).json()["selection"]
    other = "other-sheet"

    def second(method, url, **kwargs):
        if url == gw.DRIVE + other:
            return json.dumps({**sheet.file, "id": other}).encode()
        assert method == "GET"
        return json.dumps({"range": sheet.area, "values": [[sheet.current]]}).encode()

    monkeypatch.setattr(gl, "request", second)
    one.post(API + "file", json={**CELL, "file_id": other}).raise_for_status()
    assert one.post(API + "cell", json={**EDIT, "file_id": other, "selection": first}).status_code == 409


def test_contradictory_updated_data_invalidates_success_even_with_matching_top_level(oauth_devices, sheet):
    one, _ = oauth_devices
    ticket = plan(one)["ticket"]
    sheet.after_write = lambda response: response.update(updatedData={"range": "Other!B2"})
    assert confirm(one, ticket).status_code == 502
    assert check(one, ticket).json() == {"status": "unknown"}
    assert confirm(one, ticket).json() == {"status": "unknown"} and len(sheet.updates) == 1


def test_selection_expiring_while_reading_cannot_issue_a_fresh_preview(oauth_devices, sheet, monkeypatch):
    one, _ = oauth_devices
    selection = one.post(API + "file", json=CELL).json()["selection"]
    start = gl.now()
    sheet.during_read = lambda: monkeypatch.setattr(gl, "now", lambda: start + 601)
    reply = one.post(API + "cell", json={**EDIT, "selection": selection})
    assert reply.status_code == 409 and reply.json()["detail"] == "google_changed"


def test_new_grant_cannot_reuse_the_previous_selection_even_with_the_same_file(oauth_devices, sheet):
    one, _ = oauth_devices
    first = one.post(API + "file", json=CELL).json()["selection"]
    setup_grant(one, "files")
    second = one.post(API + "file", json=CELL).json()["selection"]
    assert one.post(API + "cell", json={**EDIT, "selection": first}).status_code == 409
    assert one.post(API + "cell", json={**EDIT, "selection": second}).status_code == 200


@pytest.mark.parametrize("kind", ["document", "pdf"])
def test_moved_or_renamed_file_during_export_does_not_mix_two_versions(oauth_devices, sheet, monkeypatch, kind):
    def provider(method, url, **kwargs):
        if url.endswith("/export") or kwargs.get("params", {}).get("alt") == "media":
            sheet.file.update(version="2", name="New file")
            return b"new content" if kind == "document" else b"%PDF-1.4"
        mime = "application/vnd.google-apps.document" if kind == "document" else "application/pdf"
        return json.dumps({**sheet.file, "mimeType": mime}).encode()

    monkeypatch.setattr(gl, "request", provider)
    result = oauth_devices[0].post(API + "file", json=CELL)
    assert result.status_code == 409 and result.json()["detail"] == "google_changed"

"""Isolated Sheets link identity checks. The fake account never calls a provider."""
import json
from urllib.parse import unquote

import pytest

from server import google_link as gl, google_workspace as gw
from test_google_connections import client, oauth_devices  # noqa: F401
from test_google_write_receipts import API, CELL, EDIT, confirm, sheet  # noqa: F401


@pytest.fixture
def linked(sheet, monkeypatch):
    book = {"spreadsheetId": CELL["file_id"], "sheets": [
        {"properties": {"sheetId": 8, "title": "Wrong tab"}},
        {"properties": {"sheetId": 0, "title": "Trip costs"}},
    ]}
    reads = []

    def provider(method, url, **kwargs):
        if url == gw.SHEETS + CELL["file_id"]:
            assert method == "GET"
            assert kwargs["params"] == {"fields": "spreadsheetId,sheets.properties(sheetId,title)"}
            return json.dumps(book).encode()
        if "/values/" in url and method == "GET":
            reads.append(unquote(url.split("/values/")[1]))
        return sheet(method, url, **kwargs)

    monkeypatch.setattr(gl, "request", provider)
    return book, reads


def test_gid_zero_reads_the_named_tab_through_confirmation_and_readback(oauth_devices, linked, sheet):
    client, _ = oauth_devices
    book, reads = linked
    selected = client.post(API + "file", json={**CELL, "gid": 0}).raise_for_status().json()
    assert selected["resolved_area"] == sheet.area
    request = {**EDIT, "selection": selected["selection"]}
    assert client.post(API + "cell", json={**request, "gid": 8}).status_code == 422
    plan = client.post(API + "cell", json=request).raise_for_status().json()
    book["sheets"].reverse()
    assert confirm(client, plan["ticket"]).json()["status"] == "done"
    assert reads == [sheet.area] * 4 and sheet.updates == [sheet.area]


@pytest.mark.parametrize("bad", [-1, 1.1, False, "0", 2147483648])
def test_invalid_gid_never_reads_default_sheet(oauth_devices, linked, bad):
    assert oauth_devices[0].post(API + "file", json={**CELL, "gid": bad}).status_code == 422
    assert not linked[1]


@pytest.mark.parametrize("gid,area", [(888, "B2"), (0, "Other!B2")])
def test_missing_or_mismatched_tab_fails_before_read(oauth_devices, linked, gid, area):
    response = oauth_devices[0].post(API + "file", json={**CELL, "gid": gid, "area": area})
    assert response.status_code == 409 and response.json()["detail"] == "google_tab"
    assert not linked[1]


def test_quoted_tab_and_rectangular_range(oauth_devices, linked, sheet):
    book, reads = linked
    book["sheets"][1]["properties"]["title"] = "O'Neil"
    sheet.area = "'O''Neil'!G17:H18"
    selected = oauth_devices[0].post(API + "file", json={**CELL, "area": "G17:H18", "gid": 0}).raise_for_status().json()
    assert reads == [sheet.area] and selected["resolved_area"] == sheet.area
    assert "selection" not in selected


def test_tab_replaced_under_same_name_before_write_is_blocked(oauth_devices, linked, sheet):
    client, _ = oauth_devices
    book, reads = linked
    selected = client.post(API + "file", json={**CELL, "gid": 0}).raise_for_status().json()
    request = {**EDIT, "selection": selected["selection"]}
    plan = client.post(API + "cell", json=request).raise_for_status().json()
    book["sheets"][1]["properties"]["sheetId"] = 436
    assert confirm(client, plan["ticket"]).json() == {"detail": "google_conflict"}
    assert reads == [sheet.area] * 2 and not sheet.updates


def test_provider_cannot_substitute_a_different_tab(oauth_devices, linked, sheet):
    sheet.area = "'Wrong tab'!B2"
    result = oauth_devices[0].post(API + "file", json={**CELL, "gid": 0})
    assert result.status_code == 409 and not sheet.updates

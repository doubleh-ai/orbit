"""Two Orbit tabs may briefly share the same cookie but hold different sessions."""

import test_orbit_api as orbit_api

app = orbit_api.app
owner = orbit_api.owner


def test_previous_tab_cannot_refresh_from_a_new_session(owner):
    before = owner.h()
    new = owner.start(owner.c.post("/api/auth/register", json={
        "username": "second_user", "password": "correct-horse-1", "display_name": "Second user",
    }))
    for path in ("/api/me", "/api/state", "/api/pwa/status"):
        stale = owner.c.get(path, headers=before)
        assert stale.status_code == 409
        assert stale.json() == {"detail": "session changed"}
    assert owner.c.post("/api/auth/logout", headers=before).status_code == 403
    assert owner.c.get("/api/me").json()["user"]["id"] == new["user"]["id"]
    assert owner.c.get("/api/state", headers=owner.h()).json()["user"]["id"] == new["user"]["id"]


def test_expired_session_has_distinct_sign_out_response(owner):
    owner.post("/api/auth/logout").raise_for_status()
    assert owner.post("/api/auth/logout").status_code == 401
    assert owner.c.get("/api/me", headers=owner.h()).status_code == 401


def test_guest_retries_are_scoped_to_the_book_and_current_link(owner):
    book = owner.post("/api/ledgers", {"name": "Shared expenses", "kind": "shared"}).json()
    path = f"/api/ledgers/{book['id']}"
    owner.patch(path, {"share_enabled": True, "share_allow_write": True}).raise_for_status()
    ledger = next(row for row in owner.get("/api/state").json()["ledgers"] if row["id"] == book["id"])
    url = f"/api/public/ledger/{ledger['share_token']}/entries"
    entry = {"guest_name": "Guest", "title": "Lunch", "amount": 45, "currency": "CNY",
             "request_id": "ab12cd34ef56ab78"}
    first = owner.c.post(url, json=entry)
    first.raise_for_status()
    assert owner.c.post(url, json=entry).json() == first.json()
    assert owner.c.post(url, json=dict(entry, amount=47)).status_code == 409
    second = owner.c.post(url, json=dict(entry, request_id="ab12cd34ef56cd90"))
    assert second.json()["id"] != first.json()["id"]
    owner.patch(path, {"share_allow_write": False}).raise_for_status()
    assert owner.c.post(url, json=entry).status_code == 403
    owner.patch(path, {"share_enabled": False}).raise_for_status()
    assert owner.c.post(url, json=entry).status_code == 404
    saved = next(row for row in owner.get("/api/state").json()["ledgers"] if row["id"] == book["id"])
    assert len(saved["entries"]) == 2

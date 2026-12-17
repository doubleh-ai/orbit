"""Pending requests, private profiles, invite scope and stale cross-cabin actions."""
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from test_orbit_api import app, owner, register

BASE = "/api/connections"
LINK = BASE + "/friend-link"
BUNDLE = LINK + "/invite-bundle"
CONTACT = BASE + "/contacts"


def contact(client, name="Travel", handle="@other", note="Private"):
    response = client.post(CONTACT, {"display_name": name, "handle": handle, "notes": note, "circle": "travel"})
    assert response.status_code == 201, response.text
    return response.json()["contact"]


def connections(client):
    return client.get("/api/state").json()["connections"]


def friend(client, username="visitor"):
    return next(f for f in connections(client)["friends"] if f["username"] == username)


def grant(client, user):
    result = client.c.put("/api/delegation/grants/" + user, json={"allow_view_schedule": True}, headers=client.h())
    assert result.status_code == 200


def expired(code):
    from server import db
    with db.get_db() as conn:
        row = conn.execute("SELECT expires_at FROM invite_codes WHERE code=?", (code,)).fetchone()
        return row["expires_at"] <= int(time.time())


def test_named_request_binds_exact_profile_and_never_reassigns_it(app, owner):
    visitor = register(app, "visitor")
    first = contact(owner, "Alias", "@visitor", "Do not merge")
    target = contact(owner, "Alias", "local phone", "Window seat")
    other = contact(owner, "Alias", "@visitor", "Another person")
    assert owner.post(BASE + "/requests", {"username": "visitor", "circle": "work"}).status_code == 201
    bound = owner.post(f"{CONTACT}/{target['id']}/bind", {"username": "visitor"})
    assert bound.json()["status"] == "request_sent"
    assert owner.post(f"{CONTACT}/{other['id']}/bind", {"username": "visitor"}).status_code == 422
    fid = bound.json()["friendship_id"]
    path = f"{BASE}/requests/{fid}/decide"
    assert visitor.post(path, {"action": "accept"}).status_code == 200
    assert owner.post(BASE + "/requests", {"username": "visitor"}).json()["status"] == "already_friends"
    current = friend(owner)
    assert (current["contact_id"], current["notes"], current["circle"]) == (target["id"], "Window seat", "travel")
    assert {first["id"], other["id"]} <= {c["id"] for c in connections(owner)["external_contacts"]}
    assert "Window seat" not in visitor.get("/api/state").text
    assert owner.post(f"{CONTACT}/{other['id']}/bind", {"username": "visitor"}).status_code == 422
    assert owner.post(path, {"action": "decline"}).status_code == 404
    outsider = register(app, "outside")
    assert outsider.post(path, {"action": "accept"}).status_code == 403
    assert friend(owner)["friendship_id"] == fid
    outsider.close()
    visitor.close()


@pytest.mark.parametrize("revoke", [True, False])
def test_disconnect_keeps_private_contact_and_respects_calendar_choice(app, owner, revoke):
    visitor = register(app, "visitor")
    card = contact(owner)
    visitor.post(BASE + "/requests", {"username": "avery"})
    assert owner.post(f"{CONTACT}/{card['id']}/bind", {"username": "visitor"}).json()["status"] == "merged"
    fid = friend(owner)["friendship_id"]
    grant(owner, "visitor")
    grant(visitor, "avery")
    path = f"{BASE}/friends/{fid}?revoke_calendar={str(revoke).lower()}"
    assert owner.delete(path + "&expected_calendar=false").status_code == 409
    assert friend(owner)["friendship_id"] == fid
    assert owner.delete(path + "&expected_calendar=true").status_code == 200
    state = owner.get("/api/state").json()
    restored = next(c for c in state["connections"]["external_contacts"] if c["id"] == card["id"])
    assert restored["handle"] == card["handle"] and restored["notes"] == "Private"
    assert restored["bind_token"] != card["bind_token"]
    assert any(g["username"] == "visitor" for g in state["delegation"]["grants"]) != revoke
    assert any(g["username"] == "avery" for g in visitor.get("/api/state").json()["delegation"]["grants"])
    trip = next(p for p in state["projects"] if p["domain"] == "trip" and p["role"] == "owner")
    book = next(b for b in state["ledgers"] if not b["project_id"] and b["is_owner"])
    for url in [f"/api/projects/{trip['id']}/members", f"/api/ledgers/{book['id']}/participants"]:
        assert owner.post(url, {"username": "visitor", "friendship_id": fid, "role": "viewer"}).status_code == 409
    visitor.close()


@pytest.mark.parametrize("change", [{"enabled": False}, {"rotate_token": True}])
def test_link_change_expires_only_its_unused_signup_codes(app, owner, change):
    from server import db
    with db.get_db() as con:
        con.execute("INSERT INTO invite_codes(code,expires_at,created_at) VALUES('INDEPENDENT',?,?)",
                    (int(time.time()) + 100, int(time.time())))
    link = owner.post(BUNDLE, {"include_signup_code": True}).json()
    token = parse_qs(urlsplit(link["path"]).query)["friend"][0]
    assert not expired(link["signup_code"])
    assert owner.patch(LINK, change).status_code == 200
    if "enabled" in change:
        assert owner.post(BUNDLE, {"include_signup_code": True}).status_code == 409
        assert not connections(owner)["friend_link"]["enabled"]
        assert owner.patch(LINK, {"enabled": True}).status_code == 200
    assert owner.get("/api/public/friend/" + token).status_code == 404
    assert expired(link["signup_code"]) and not expired("INDEPENDENT")


@pytest.mark.parametrize("consume", [False, True])
def test_deleted_or_used_binding_never_falls_back_to_generic_invitation(app, owner, consume):
    guest = register(app, "visitor")
    card = contact(owner)
    data = {"contact_id": card["id"], "include_signup_code": True}
    assert guest.post(BUNDLE, {"contact_id": card["id"]}).status_code == 404
    result = owner.post(BUNDLE, data).json()
    qs = parse_qs(urlsplit(result["path"]).query)
    token, bind = qs["friend"][0], qs["bind"][0]
    assert qs["invite"][0] == result["signup_code"]
    url = "/api/public/friend/" + token
    assert "Private" not in guest.get(url + "?bind=" + bind).text
    if consume:
        assert guest.post(url + "/connect", {"bind_token": bind}).status_code == 200
        assert friend(owner)["contact_id"] == card["id"]
    else:
        assert owner.delete(f"{CONTACT}/{card['id']}").status_code == 200
    assert expired(result["signup_code"])
    assert owner.post(BUNDLE, data).status_code == 404
    outsider = register(app, "outsider")
    assert outsider.get(url + "?bind=" + bind).status_code == 404
    assert outsider.post(url + "/connect", {"bind_token": bind}).status_code == 404
    assert not connections(outsider)["friends"]
    outsider.close()
    guest.close()


def test_repeat_guest_after_response_loss_cannot_create_second_participant(owner):
    book = next(b for b in owner.get("/api/state").json()["ledgers"] if not b["project_id"] and b["is_owner"])
    path = f"/api/ledgers/{book['id']}/participants"
    body = {"display_name": "Traveler 1", "require_new": True, "role": "viewer"}
    assert owner.post(path, body).status_code == 201
    assert owner.post(path, body).status_code == 409
    assert owner.post(path, dict(body, display_name="Ｔraveler   1")).status_code == 409
    assert owner.post(path, dict(body, display_name="Traveler 2")).status_code == 201


def test_trip_contact_registration_is_atomic_and_separate_from_link(owner):
    state = owner.get("/api/state").json()
    trip = next(p for p in state["projects"] if p["domain"] == "trip" and p["role"] == "owner")
    base = f"/api/trips/{trip['id']}"
    before = owner.get(base + "/hub").json()["coop"]
    data = {"display_name": "New traveler", "require_new": True, "save_contact_handle": "@my-private-handle"}
    result = owner.post(base + "/companions", data)
    assert result.status_code == 201
    assert "my-private-handle" not in result.text
    assert len([c for c in connections(owner)["external_contacts"] if c["handle"] == "@my-private-handle"]) == 1
    assert owner.post(base + "/companions", dict(data, save_contact_handle="@someoneelse")).status_code == 409
    assert not any(c["handle"] == "@someoneelse" for c in connections(owner)["external_contacts"])
    assert owner.get(base + "/hub").json()["coop"] == before


def test_ledger_link_is_read_only_on_reopen_and_rejects_stale_tabs(owner):
    book = next(b for b in owner.get("/api/state").json()["ledgers"] if b["is_owner"] and not b["project_id"])
    path = f"/api/ledgers/{book['id']}"
    first = owner.patch(path, {"share_enabled": True, "share_allow_write": True}).json()
    assert first["share_allow_write"]
    first_url = "/api/public/ledger/" + first["share_token"]
    assert owner.get(first_url).status_code == 200
    stopped = owner.patch(path, {"share_enabled": False}).json()
    assert not stopped["share_allow_write"] and owner.get(first_url).status_code == 404
    fresh = owner.patch(path, {"share_enabled": True}).json()
    assert owner.get(first_url).status_code == 404
    assert not fresh["share_allow_write"] and fresh["share_token"] != first["share_token"]
    assert owner.patch(path, {"expected_share_token": first["share_token"], "share_allow_write": True}).status_code == 409
    assert not owner.get("/api/public/ledger/" + fresh["share_token"]).json()["share_allow_write"]


def test_trip_disabled_link_never_recovers_access_on_reenable(owner):
    trip = next(p for p in owner.get("/api/state").json()["projects"] if p["domain"] == "trip" and p["role"] == "owner")
    path = f"/api/trips/{trip['id']}/coop"
    first = owner.patch(path, {"enabled": True}).json()["coop"]
    assert first["enabled"] and first["token"]
    assert owner.patch(path, {"enabled": False}).status_code == 200
    second = owner.patch(path, {"enabled": True}).json()["coop"]
    assert second["token"] != first["token"] and second["enabled"]

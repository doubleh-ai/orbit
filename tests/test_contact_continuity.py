"""Contact edits, relinking and ambiguous network replies must not replace someone's private notes."""
from contextlib import closing

from test_orbit_api import app, owner, register


BASE = "/api/connections"
CONTACT = BASE + "/contacts"


def state(client):
    return client.get("/api/state").json()["connections"]


def test_contact_receipt_is_private_and_cannot_recreate_a_deleted_card(app, owner):
    details = {"request_id": "receipt-contact-001", "display_name": "Guest", "notes": "Private"}
    check = CONTACT + "/receipt"
    assert owner.post(check, details).json() is None
    saved = owner.post(CONTACT, details).json()
    assert owner.post(CONTACT, details).json()["id"] == saved["id"]
    result = owner.post(check, details)
    assert result.json()["contact"]["id"] == saved["id"]
    assert "no-store" in result.headers["Cache-Control"]
    assert owner.post(CONTACT, {**details, "notes": "Changed"}).status_code == 409
    assert len([c for c in state(owner)["external_contacts"] if c["display_name"] == "Guest"]) == 1
    with closing(register(app, "elsewhere")) as other:
        assert other.post(check, details).json() is None
        assert other.delete(f"{CONTACT}/{saved['id']}").status_code == 404
    assert owner.delete(f"{CONTACT}/{saved['id']}?expected_version={saved['contact']['version']}").status_code == 200
    assert owner.post(check, details).status_code == 409
    assert owner.post(CONTACT, details).status_code == 409


def test_contact_stale_mutations_rejected_in_same_second(app, owner, monkeypatch):
    from server import connections
    instant = connections._now()
    monkeypatch.setattr(connections, "_now", lambda: instant)
    card = owner.post(CONTACT, {"display_name": "First"}).json()["contact"]
    path = f"{CONTACT}/{card['id']}"
    version = card["version"]
    expected = {"expected_version": version}
    newer = owner.patch(path, {**expected, "notes": "Remote"}).json()["contact"]
    assert newer["updated_at"] == card["updated_at"] and newer["version"] != version
    assert owner.patch(path, {**expected, "display_name": "Stale"}).status_code == 409
    assert owner.delete(path + "?expected_version=" + version).status_code == 409
    with closing(register(app, "guest")) as other:
        assert owner.post(path + "/bind", {**expected, "username": "guest"}).status_code == 409
        assert not state(other)["incoming_requests"]
        assert other.patch(path, {**expected, "display_name": "Not mine"}).status_code == 404
        assert owner.post(BASE + "/friend-link/invite-bundle",
                          {**expected, "contact_id": card["id"], "include_signup_code": True}).status_code == 409
        current = next(c for c in state(owner)["external_contacts"] if c["id"] == card["id"])
        assert (current["notes"], current["display_name"]) == ("Remote", "First")


def test_bound_card_cannot_be_recreated_and_old_friend_editor_cannot_write(app, owner):
    with closing(register(app, "guest")) as guest:
        details = {"request_id": "receipt-contact-002", "display_name": "Guest"}
        card = owner.post(CONTACT, details).json()["contact"]
        path = f"{CONTACT}/{card['id']}"
        assert owner.post(path + "/bind", {"username": "guest", "expected_version": card["version"]}).status_code == 200
        request = state(guest)["incoming_requests"][0]["id"]
        assert guest.post(f"{BASE}/requests/{request}/decide", {"action": "accept"}).status_code == 200
        assert owner.post(CONTACT, details).status_code == 409
        assert owner.post(CONTACT + "/receipt", details).status_code == 409
        assert owner.patch(path, {"notes": "No", "expected_version": card["version"]}).status_code == 404
        friend = next(f for f in state(owner)["friends"] if f["username"] == "guest")
        meta = f"{BASE}/friends/{friend['user_id']}/meta"
        old = {"expected_version": friend["version"]}
        assert owner.patch(meta, {**old, "notes": "Remote"}).status_code == 200
        assert owner.patch(meta, {**old, "notes": "Lost"}).status_code == 409
        assert guest.delete(f"{BASE}/friends/{request}").status_code == 200
        assert owner.patch(meta, {**old, "notes": "Stale"}).status_code == 404
        assert owner.delete(path + "?expected_version=" + card["version"]).status_code == 409
        assert next(c for c in state(owner)["external_contacts"] if c["id"] == card["id"])["notes"] == "Remote"


def test_pending_direct_binding_cannot_be_claimed_by_another_account(app, owner):
    card = owner.post(CONTACT, {"display_name": "Guest", "notes": "Private"}).json()["contact"]
    bind = f"{CONTACT}/{card['id']}/bind"
    expected = {"expected_version": card["version"]}
    with closing(register(app, "first")) as first, closing(register(app, "other")) as other:
        assert owner.post(bind, {**expected, "username": "first"}).status_code == 200
        assert owner.post(bind, {**expected, "username": "other"}).status_code == 422
        token = state(owner)["friend_link"]["token"]
        link = "/api/public/friend/" + token + "/connect"
        assert other.post(link, {"bind_token": card["bind_token"]}).status_code == 422
        assert not state(other)["incoming_requests"]
        request_id = state(first)["incoming_requests"][0]["id"]
        assert owner.post(f"{BASE}/requests/{request_id}/decide", {"action": "decline"}).status_code == 200
        assert owner.post(bind, {**expected, "username": "other"}).status_code == 200

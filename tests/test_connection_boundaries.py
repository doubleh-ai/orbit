"""An invitation belongs to the contact and access settings the owner reviewed."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from urllib.parse import parse_qs, urlsplit

import pytest

from test_contact_lifecycle import BASE, BUNDLE, CONTACT, LINK, connections, contact, expired, friend, grant
from test_orbit_api import app, owner, register


def pending_card(client):
    return next(t for t in client.get("/api/state").json()["triage"] if t["kind"] == "friend_request")


@pytest.mark.parametrize("field,value", [("display_name", "New person"), ("handle", "@newperson")])
def test_identity_edit_cancels_its_invites_and_pending_actions_only(app, owner, field, value):
    with closing(register(app, "visitor")) as guest:
        card = contact(owner)
        base = f"{CONTACT}/{card['id']}"
        invite = owner.post(BUNDLE, {"contact_id": card["id"], "include_signup_code": True}).json()
        other = owner.post(BUNDLE, {"include_signup_code": True}).json()
        params = parse_qs(urlsplit(invite["path"]).query)
        url = "/api/public/friend/" + params["friend"][0]
        token = params["bind"][0]
        fid = owner.post(base + "/bind", {"username": "visitor"}).json()["friendship_id"]
        tid = pending_card(guest)["id"]
        changed = owner.patch(base, {field: value, "expected_version": card["version"]}).json()["contact"]
        assert changed["bind_token"] != token
        assert expired(invite["signup_code"]) and not expired(other["signup_code"])
        assert guest.get(url + "?bind=" + token).status_code == 404
        assert guest.post(url + "/connect", {"bind_token": token}).status_code == 404
        assert guest.post(f"{BASE}/requests/{fid}/decide", {"action": "accept"}).status_code == 404
        assert guest.post(f"/api/triage/{tid}/decide", {"action": "approve"}).status_code == 404
        assert not connections(guest)["incoming_requests"] and not connections(guest)["friends"]
        assert not connections(owner)["outgoing_requests"]
        assert owner.post(BUNDLE, {"contact_id": card["id"], "expected_version": card["version"]}).status_code == 409
        assert owner.post(BUNDLE, {"contact_id": card["id"], "expected_version": changed["version"]}).status_code == 200


def test_private_edit_retains_a_reviewed_binding_but_deletion_retires_it(app, owner):
    with closing(register(app, "visitor")) as guest:
        card = contact(owner)
        base = f"{CONTACT}/{card['id']}"
        owner.post(base + "/bind", {"username": "visitor"})
        changed = owner.patch(base, {"display_name": " Travel ", "handle": "@other", "notes": "Seat 5"}).json()["contact"]
        assert changed["bind_token"] == card["bind_token"]
        assert guest.post(f"/api/triage/{pending_card(guest)['id']}/decide", {"action": "approve"}).status_code == 200
        assert friend(owner)["notes"] == "Seat 5" and "Seat 5" not in guest.get("/api/state").text
        assert owner.delete(f"{BASE}/friends/{friend(owner)['friendship_id']}").status_code == 200
        fid = owner.post(base + "/bind", {"username": "visitor"}).json()["friendship_id"]
        assert owner.delete(base).status_code == 200
        assert guest.post(f"{BASE}/requests/{fid}/decide", {"action": "accept"}).status_code == 404
        assert not connections(guest)["friends"]


def test_disconnected_pair_cannot_replay_either_link_others_can_still_join(app, owner):
    with closing(register(app, "visitor")) as guest, closing(register(app, "other")) as other:
        def path(actor):
            return "/api/public/friend/" + connections(actor)["friend_link"]["token"] + "/connect"

        host_link, guest_link = path(owner), path(guest)
        fid = guest.post(host_link, {}).json()["friendship_id"]
        barrier = Barrier(2)

        def disconnect():
            barrier.wait()
            return owner.delete(f"{BASE}/friends/{fid}")

        with ThreadPoolExecutor(max_workers=2) as pool:
            removed = pool.submit(disconnect)
            barrier.wait()
            assert guest.post(host_link, {}).status_code in (200, 404)
            assert removed.result().status_code == 200
        assert guest.post(host_link, {}).status_code == owner.post(guest_link, {}).status_code == 404
        assert not connections(guest)["friends"]
        assert other.post(host_link, {}).status_code == 200
        request = guest.post(BASE + "/requests", {"username": "avery"}).json()
        assert request["status"] == "pending"
        assert guest.post(host_link, {}).status_code == 404
        fid = request["friendship_id"]
        assert owner.post(f"{BASE}/requests/{fid}/decide", {"action": "accept"}).status_code == 200
        assert owner.delete(f"{BASE}/friends/{fid}").status_code == 200
        assert owner.patch(LINK, {"rotate_token": True}).status_code == 200
        assert guest.post(host_link, {}).status_code == 404
        assert guest.post(path(owner), {}).status_code == 200


def test_former_friend_needs_a_fresh_personal_invite_and_cannot_replay_it(app, owner):
    with closing(register(app, "visitor")) as guest:
        url = "/api/public/friend/" + connections(owner)["friend_link"]["token"]
        card = contact(owner)

        def copy():
            invite = owner.post(BUNDLE, {"contact_id": card["id"], "expected_version": card["version"]})
            assert invite.status_code == 200
            return parse_qs(urlsplit(invite.json()["path"]).query)["bind"][0]

        def connect(token):
            return guest.post(url + "/connect", {"bind_token": token})

        stale = copy()
        fid = connect("").json()["friendship_id"]
        assert owner.delete(f"{BASE}/friends/{fid}").status_code == 200
        fresh = copy()
        assert fresh == copy() and stale != fresh
        assert connect(stale).status_code == 404
        assert guest.get(url + "?bind=" + fresh).json()["bind_contact_name"] == "Travel"
        assert connect(fresh).status_code == 200
        assert friend(owner)["contact_id"] == card["id"]
        assert owner.delete(f"{BASE}/friends/{friend(owner)['friendship_id']}").status_code == 200
        assert guest.get(url + "?bind=" + fresh).status_code == connect(fresh).status_code == 404


def test_dismissed_request_cannot_be_approved_by_restoring_an_old_card(app, owner):
    from server import db, trash

    with closing(register(app, "visitor")) as guest:
        owner.post(BASE + "/requests", {"username": "visitor"})
        tid = pending_card(guest)["id"]
        path = f"/api/triage/{tid}/decide"
        with db.get_db() as conn:
            old = dict(conn.execute("SELECT * FROM triage_items WHERE id=?", (tid,)).fetchone())
            old_trash = trash.archive_item(conn, user_id=old["user_id"], cabin="triage", entity_kind="triage_item",
                                           original_id=tid, title_zh="连接", title_en="Add", payload={"triage_item": old})
        result = guest.post(path, {"action": "dismiss"})
        assert result.status_code == 200 and "trash_id" not in result.json()
        assert guest.post(f"/api/trash/{old_trash}/restore", {}).status_code == 409
        # Existing data may already have been restored by a previous client.
        with db.get_db() as conn:
            conn.execute("UPDATE triage_items SET status='pending' WHERE id=?", (tid,))
        assert guest.post(path, {"action": "approve"}).status_code == 409
        assert guest.post(path, {"action": "dismiss"}).status_code == 200
        assert not connections(guest)["friends"] and not connections(guest)["incoming_requests"]


def test_disconnect_reviews_permission_changes_even_if_a_grant_still_exists(app, owner):
    with closing(register(app, "visitor")) as guest:
        guest.post(BASE + "/requests", {"username": "avery"})
        owner.post(BASE + "/requests", {"username": "visitor"})
        grant(owner, "visitor")

        def version():
            return next(g["version"] for g in owner.get("/api/state").json()["delegation"]["grants"]
                        if g["username"] == "visitor")

        old = version()
        path = (f"{BASE}/friends/{friend(owner)['friendship_id']}?expected_calendar=true"
                "&revoke_calendar=false&expected_calendar_version=")
        update = owner.c.put("/api/delegation/grants/visitor", headers=owner.h(), json={
            "schedule_detail_tier": "full", "include_trips": True, "base_version": old})
        assert update.status_code == 200 and old != version()
        assert owner.delete(path + old).status_code == 409
        assert connections(guest)["friends"]
        assert owner.delete(path + version()).status_code == 200
        assert guest.get("/api/delegation/peers/avery/schedule").status_code == 200

"""Tests for v0.15.0 Connections Cabin (联络舱): Bidirectional Friends, Triage Approval, External Contacts, Auto-Merge & Trash."""

from test_orbit_api import app, owner, register


def test_bidirectional_friend_requests_triage_approval_and_at_prefix(app, owner):
    bob = register(app, "bob")

    # 1. Owner sends a friend request to "@bob" (leading @ stripped cleanly)
    r_req = owner.post("/api/connections/requests", {
        "username": "@bob",
        "note": "一起同步下个月的北海道行程",
        "circle": "travel",
    })
    assert r_req.status_code == 201, r_req.text
    assert r_req.json()["status"] == "pending"

    owner_conn = owner.get("/api/state").json()["connections"]
    assert any(o["username"] == "bob" for o in owner_conn["outgoing_requests"])

    # 2. Bob sees BOTH an incoming friend request AND a pending Triage action card!
    bob_state = bob.get("/api/state").json()
    assert any(inc["username"] == "avery" for inc in bob_state["connections"]["incoming_requests"])
    friend_triage = next(t for t in bob_state["triage"] if t["kind"] == "friend_request")

    # 3. Bob approves the friend request directly from Triage!
    r_dec = bob.post(f"/api/triage/{friend_triage['id']}/decide", {"action": "approve"})
    assert r_dec.status_code == 200

    # 4. Both users now have each other in connections.friends, and owner's circle preset ("travel") is preserved
    owner_friends = owner.get("/api/state").json()["connections"]["friends"]
    bob_friends = bob.get("/api/state").json()["connections"]["friends"]
    bob_entry = next(f for f in owner_friends if f["username"] == "bob")
    assert bob_entry["circle"] == "travel"
    assert any(f["username"] == "avery" for f in bob_friends)

    # 5. Leading @ also works on Project / Trip member invite!
    trip_id = owner.post("/api/projects", {
        "name": "京都同行", "domain": "trip", "destination": "Kyoto", "timezone": "Asia/Tokyo",
    }).json()["id"]
    assert owner.post(f"/api/projects/{trip_id}/members", {"username": "@bob", "role": "editor"}).status_code == 201
    bob.close()


def test_external_contacts_crud_30d_trash_restore_and_friend_link_upgrade(app, owner):
    # 1. Owner adds an external non-Orbit person ("Briedgy" / "@briedgy") to Connections network
    r_ext = owner.post("/api/connections/contacts", {
        "display_name": "Briedgy",
        "handle": "@briedgy",
        "circle": "travel",
        "role_title": "摄影旅伴",
        "timezone": "Asia/Tokyo",
        "contact_hint": "WeChat: briedgy_jp",
        "preferences": "靠窗座位 · 不吃香菜",
        "notes": "12 月札幌同行",
    })
    assert r_ext.status_code == 201, r_ext.text
    contact = r_ext.json()["contact"]
    cid = contact["id"]
    assert contact["timezone"]["tz"] == "Asia/Tokyo"
    assert contact["bind_token"].startswith("bnd_")

    # 2. Patch external contact
    r_patch = owner.patch(f"/api/connections/contacts/{cid}", {"role_title": "北海道摄影旅伴"})
    assert r_patch.status_code == 200
    assert r_patch.json()["contact"]["role_title"] == "北海道摄影旅伴"

    # 3. Delete external contact -> moves to 30-day Trash (cabin='connections') -> restore brings it right back!
    r_del = owner.delete(f"/api/connections/contacts/{cid}")
    assert r_del.status_code == 200
    trash_id = r_del.json()["trash_id"]
    assert all(c["id"] != cid for c in owner.get("/api/state").json()["connections"]["external_contacts"])

    r_res = owner.post(f"/api/trash/{trash_id}/restore", {})
    assert r_res.status_code == 200
    restored_ext = next(c for c in owner.get("/api/state").json()["connections"]["external_contacts"] if c["display_name"] == "Briedgy")

    # 4. Owner generates a dedicated Friend Invite Bundle link for Briedgy
    r_bundle = owner.post("/api/connections/friend-link/invite-bundle", {
        "contact_id": restored_ext["id"],
        "include_signup_code": True,
    })
    assert r_bundle.status_code == 200
    bundle_path = r_bundle.json()["path"]
    assert "friend=" in bundle_path and "bind=" in bundle_path and r_bundle.json()["signup_code"].startswith("ORB-")

    friend_tok = owner.get("/api/state").json()["connections"]["friend_link"]["token"]
    pub_info = owner.c.get(f"/api/public/friend/{friend_tok}?bind={restored_ext['bind_token']}").json()
    assert pub_info["host"]["username"] == "avery"
    assert pub_info["bind_contact_name"] == "Briedgy"

    # 5. Later Briedgy registers on Orbit and connects via the friend link + bind_token!
    briedgy = register(app, "briedgy")
    r_conn = briedgy.post(f"/api/public/friend/{friend_tok}/connect", {"bind_token": restored_ext["bind_token"]})
    assert r_conn.status_code == 200
    assert r_conn.json()["status"] == "accepted"

    # 6. Verify Briedgy's external contact profile automatically merged & upgraded into Owner's Platform Friends!
    after_conn = owner.get("/api/state").json()["connections"]
    assert all(c["display_name"] != "Briedgy" for c in after_conn["external_contacts"])
    upgraded = next(f for f in after_conn["friends"] if f["username"] == "briedgy")
    assert upgraded["circle"] == "travel"
    assert upgraded["role_title"] == "北海道摄影旅伴"
    assert "不吃香菜" in upgraded["preferences"]
    briedgy.close()

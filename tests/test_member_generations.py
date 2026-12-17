"""Collaboration changes from stale workspaces must not affect a later invitation."""

import json

import pytest

from server import agent_brain, app, db, heartbeat
from test_debt_ledger import A, B, book, create, delete, entry, ok
from test_ledger_stages import accounts  # noqa: F401
from test_v0171_coop_fixes import _Actor


def project(actor, pid):
    return next(p for p in ok(actor.get("/api/state"))["projects"] if p["id"] == pid)


def changed(response, *, ledger=False):
    assert response.status_code == 409, response.text
    detail = "ledger participants changed" if ledger else "project members changed"
    assert response.json()["detail"] == detail


@pytest.mark.parametrize("domain", ["work", "trip"])
def test_previous_membership_cannot_remove_or_reinvite_same_account(accounts, domain):
    owner, editor, pid, lid = accounts
    if domain == "work":
        pid = ok(owner.post("/api/projects", {"domain": domain, "name": "Plan"}))["id"]
        ok(owner.post(f"/api/projects/{pid}/members", {"username": B}))
    path = f"/api/projects/{pid}/members"
    initial = project(owner, pid)["members_version"]
    assert initial and initial == project(editor, pid)["members_version"]
    linked = book(owner, lid)["members_version"]
    ok(delete(owner, f"{path}/{B}?members_version={initial}"))
    removed = project(owner, pid)["members_version"]
    assert removed != initial
    changed(owner.post(path, {"username": B, "members_version": initial}))
    assert all(p["id"] != pid for p in ok(editor.get("/api/state"))["projects"])
    ok(owner.post(path, {"username": B, "members_version": removed}))
    # Same account and role can be restored in the very same clock second.
    changed(delete(owner, f"{path}/{B}?members_version={initial}"))
    assert project(editor, pid)["role"] == "editor"
    assert (book(owner, lid)["members_version"] != linked) == (domain == "trip")
    ok(delete(owner, path + "/" + B))
    changed(owner.post(path, {"username": B, "members_version": removed}))
    ok(owner.post(path, {"username": B, "role": "viewer"}))
    changed(delete(owner, f"{path}/{B}?members_version={initial}"))
    assert project(editor, pid)["role"] == "viewer"
    if domain == "trip":
        assert entry(editor, lid, 50).status_code == 403
        changed(owner.post(f"/api/ledgers/{lid}/participants", {"username": B}), ledger=True)


def test_ledger_only_owner_can_grant_access_and_editor_can_enter_virtual_guests(accounts):
    owner, editor, _, _ = accounts
    outsider = _Actor(app.app, "outside", "J")
    lid = create(owner, "shared")
    path = f"/api/ledgers/{lid}/participants"
    first = book(owner, lid)["members_version"]
    saved = ok(entry(owner, lid, 33, note="Private note"))["id"]
    assert first and book(editor, lid)["members_version"] == first
    changed(owner.post(path, {"username": B, "role": "viewer"}), ledger=True)
    assert entry(editor, lid, 10).status_code == 201
    grant = {"username": "outside", "role": "viewer", "members_version": first}
    ok(owner.post(path, grant))
    detail = f"/api/ledgers/{lid}/entries/{saved}"
    assert ok(outsider.get(detail))["note"] == "Private note"
    assert outsider.post(path, {"display_name": "Guest"}).status_code == 403
    current = book(owner, lid)["members_version"]
    ok(delete(owner, f"{path}/outside?members_version={current}"))
    changed(owner.post(path, grant), ledger=True)
    assert editor.post(path, {"username": "outside", "role": "editor"}).status_code == 403
    assert outsider.get(detail).status_code == 404
    assert ok(editor.post(path, {"display_name": "Guest"}))["is_virtual"]
    ok(owner.post(path, {"username": "outside", "role": "viewer"}))
    changed(delete(owner, f"{path}/outside?members_version={current}"), ledger=True)
    assert ok(outsider.get(detail))["note"] == "Private note"
    assert entry(outsider, lid, 11).status_code == 403


def test_traveler_handles_must_never_change_a_login_or_merge_two_people(accounts):
    owner, _, pid, _ = accounts
    alias = "jodemo--"
    other = _Actor(app.app, alias, "J")
    separate = ok(owner.post("/api/projects", {"domain": "trip", "name": "Separate"}))["id"]
    for trip, expected in ((pid, {A, B, alias}), (separate, {A, alias})):
        ok(owner.post(f"/api/projects/{trip}/members", {"username": alias}))
        assert {t["username"] for t in project(other, trip)["travelers"]} == expected
    # An exact collision with a guest still blocks silent adoption.
    ok(owner.post(f"/api/trips/{separate}/companions", {"display_name": B}))
    response = owner.post(f"/api/projects/{separate}/members", {"username": B})
    assert response.status_code == 409 and response.json()["detail"] == "traveler key conflict"
    work = ok(owner.post("/api/projects", {"domain": "work", "name": "Work"}))["id"]
    ok(owner.post(f"/api/projects/{work}/members", {"username": alias}))
    assert project(other, work)["role"] == "editor"
    lid = create(owner, "shared")
    ok(owner.post(f"/api/ledgers/{lid}/participants", {"username": alias}))
    assert {p["member_key"] for p in book(other, lid)["participants"]} == {A, B, alias}
    _Actor(app.app, "other-jo", "J")
    ok(owner.post(f"/api/projects/{pid}/members", {"username": "@Other-Jo"}))
    assert {t["username"] for t in project(owner, pid)["travelers"]} == {A, B, alias, "other-jo"}


def test_roster_sync_and_unrelated_edits_do_not_invalidate_fresh_member_lists(accounts):
    owner, editor, pid, lid = accounts
    people = f"/api/trips/{pid}/companions"
    key = ok(owner.post(people, {"display_name": "Guest"}))["companion"]["username"]
    before = project(owner, pid)["members_version"], book(owner, lid)["members_version"]
    ok(entry(editor, lid, 33))
    ok(owner.post(f"/api/trips/{pid}/items", {"title": "Welcome"}))
    for actor in (editor, owner, editor, owner):
        state = ok(actor.get("/api/state"))
        trip = next(p for p in state["projects"] if p["id"] == pid)
        linked = next(b for b in state["ledgers"] if b["id"] == lid)
        assert before == (trip["members_version"], linked["members_version"])
    ok(delete(editor, f"{people}/{key}?members_version={before[0]}"))


def test_guest_draft_identity_stays_private_and_is_never_reused_or_guessed(accounts):
    owner, editor, pid, lid = accounts
    trip = f"/api/trips/{pid}"
    path = trip + "/companions"
    with db.get_db() as conn:
        conn.execute("UPDATE projects SET companions_json=? WHERE id=?",
                     (json.dumps([{"username": "old", "display_name": "Old"}]), pid))
    guest = {"display_name": "Sky", "require_new": True}
    first = ok(owner.post(path, guest))
    guest_id = first["companion"]["guest_id"]
    assert len(guest_id) == 32 and guest_id == first["travelers"][-1]["guest_id"]
    assert "guest_id" not in first["companions"][0]
    ok(editor.post(path, {"display_name": "Extra"}))
    result = ok(delete(editor, path + "/extra"))
    assert result["travelers"][-1]["guest_id"] == guest_id
    for actor in (editor, owner):
        roster = project(actor, pid)
        assert roster["companions"][-1]["guest_id"] == guest_id
        assert roster["travelers"][-1]["guest_id"] == guest_id
        assert all("guest_id" not in t for t in roster["travelers"][:-1])

    token = ok(owner.post(trip + "/share", {"include_details": True}))["token"]
    coop = ok(owner.patch(trip + "/coop", {"enabled": True}))["coop"]["token"]
    ledger = ok(owner.patch(f"/api/ledgers/{lid}", {"share_enabled": True}))["share_token"]
    expenses = ok(owner.post(trip + "/expense-summary-share"))["share_path"].split("=", 1)[1]
    for url in (f"trip/{token}", f"trip-coop/{coop}", f"ledger/{ledger}", f"trip-expense-summary/{expenses}"):
        payload = json.dumps(ok(owner.get("/api/public/" + url)))
        assert "guest_id" not in payload and guest_id not in payload and "members_version" not in payload
    ok(delete(owner, path + "/sky"))
    replacement = ok(owner.post(path, guest))["companion"]
    assert replacement["username"] == "sky" and replacement["guest_id"] != guest_id


def test_linked_rosters_check_both_directions_and_preserve_accounting(accounts):
    owner, editor, pid, lid = accounts
    people = f"/api/ledgers/{lid}/participants"
    companions = f"/api/trips/{pid}/companions"
    first = project(owner, pid)["members_version"]
    guest = {"display_name": "Mary Lee", "require_new": True}
    key = ok(editor.post(people, guest))["member_key"]
    ok(entry(owner, lid, 39, beneficiaries=[key]))
    changed(owner.post(companions, {"display_name": "Sam", "members_version": first}))
    conflict = owner.post(companions, {"display_name": "ＭＡＲＹ    Lee", "require_new": True})
    assert conflict.status_code == 409 and not project(owner, pid)["companions"]
    assert [p["member_key"] for p in book(owner, lid)["participants"] if p["display_name"] == "Mary Lee"] == [key]
    previous = book(owner, lid)["members_version"]
    latest = project(owner, pid)["members_version"]
    buddy = {"display_name": "Sam", "require_new": True}
    name = ok(editor.post(companions, {**buddy, "members_version": latest}))["companion"]["username"]
    changed(delete(owner, f"{people}/{key}?members_version={previous}"), ledger=True)
    assert owner.post(people, buddy).status_code == 409
    old = project(owner, pid)["members_version"]
    ok(delete(owner, f"{companions}/{name}?members_version={old}"))
    ok(owner.post(companions, buddy))
    changed(delete(owner, f"{companions}/{name}?members_version={old}"))
    assert project(owner, pid)["companions"][0]["username"] == name
    assert book(owner, lid)["entries"][0]["beneficiaries"] == [key]


def test_departed_companions_never_become_an_account_or_everyone_even_on_restore(accounts):
    owner, _, pid, _ = accounts
    new = _Actor(app.app, "taylor", "Taylor")
    companions = f"/api/trips/{pid}/companions"
    for name in ("Taylor", "Sam"):
        ok(owner.post(companions, {"display_name": name, "require_new": True}))
    path = f"/api/projects/{pid}/members"
    assert owner.post(path, {"username": "taylor"}).status_code == 409
    items = f"/api/trips/{pid}/items"
    ok(owner.post(items, {"kind": "transit", "title": "PVG → CTS", "badge": "ZX205", "date": "2031-04-10",
                          "origin_tz": "Asia/Shanghai", "dest_tz": "Asia/Tokyo", "start_time": "11:30",
                          "end_time": "15:35", "travelers": ["taylor"]}))
    shared = ok(owner.post(items, {"title": "Shared", "travelers": []}))["id"]
    personal = ok(owner.post(items, {"title": "Selected", "travelers": [A, "taylor", "sam"]}))["id"]
    archived = ok(owner.post(items, {"title": "Old", "travelers": ["sam"]}))["id"]
    trash = ok(delete(owner, f"/api/trips/items/{archived}"))["trash_id"]
    for key in ("taylor", "sam"):
        ok(delete(owner, f"{companions}/{key}"))
    ok(owner.post(path, {"username": "taylor", "role": "viewer"}))
    ok(owner.post(companions, {"display_name": "Sam", "require_new": True}))
    ok(owner.post(f"/api/trash/{trash}/restore"))
    tracks = {i["id"]: i["travelers"] for i in ok(owner.get("/api/state"))["trip_items"] if i["project_id"] == pid}
    assert tracks[shared] == []
    assert len(tracks[personal]) == 3 and tracks[personal][0] == A
    old_first, old_second = tracks[personal][1:]
    assert old_first != old_second and not {"taylor", "sam"}.intersection(tracks[personal])
    assert tracks[archived] == [old_second]
    assert [old_first] in tracks.values()
    snapshot = ok(new.get("/api/state?schedule_date=2031-04-10"))
    assert "ZX205" not in [s.get("badge") for s in snapshot["schedule"]]


def test_existing_rosters_receive_a_stable_version_without_rewriting_activity(accounts):
    owner, _, pid, lid = accounts
    saved = ok(entry(owner, lid, 17))["id"]
    with db.get_db() as conn:
        triggers = conn.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND sql LIKE '%members_version%'")
        for row in triggers.fetchall():
            conn.execute(f"DROP TRIGGER {row['name']}")
        for table in ("projects", "ledgers"):
            conn.execute(f"ALTER TABLE {table} DROP COLUMN members_version")
    db.init_db()
    before = project(owner, pid)["members_version"], book(owner, lid)["members_version"]
    assert all(before)
    db.init_db()
    assert before == (project(owner, pid)["members_version"], book(owner, lid)["members_version"])
    assert book(owner, lid)["entries"][0]["id"] == saved


@pytest.mark.parametrize("mode", ["autopilot", "review"])
def test_navi_undo_after_replacement_does_not_assign_previous_companions_trip(accounts, mode):
    owner, _, pid, _ = accounts
    companions = f"/api/trips/{pid}/companions"
    guest = {"display_name": "Taylor", "require_new": True}
    key = ok(owner.post(companions, guest))["companion"]["username"]
    iid = ok(owner.post(f"/api/trips/{pid}/items", {"title": "Personal outing", "travelers": [key]}))["id"]
    uid = ok(owner.get("/api/me"))["user"]["id"]
    with db.get_db() as conn:
        action = {"type": "delete_trip_item", "item_id": iid, "title": "Remove"}
        _, reverse = agent_brain.apply_action(conn, uid, "navi", action, pid)
        if mode == "autopilot":
            run = heartbeat.record_autopilot_run(conn, uid, "navi", "autopilot", "auto_delete_trip_item",
                                                 "Remove", "Remove", undo_payload=reverse)
            path, body = f"/api/agents/runs/{run['id']}/undo", {}
        else:
            plan = {"kind": "structured_plan", "queued": [{"index": 0, "action": action}],
                    "results": [{**action, "status": "applied", "id": iid}]}
            mid = conn.execute(
                "INSERT INTO agent_messages(user_id,project_id,mode,sender_kind,speaker_slug,content_zh,content_en,"
                "action_json,action_state,applied_refs_json,created_at) "
                "VALUES(?,?,'router','agent','navi','已移除','Removed',?,'applied',?,unixepoch())",
                (uid, pid, json.dumps(plan), json.dumps([{"index": 0, "undo": reverse}])),
            ).lastrowid
            path, body = f"/api/chat/messages/{mid}/action", {"action": "dismiss"}
    ok(delete(owner, f"{companions}/{key}"))
    new = ok(owner.post(companions, guest))["companion"]["username"]
    ok(owner.post(path, body))
    restored = next(i for i in ok(owner.get("/api/state"))["trip_items"] if i["id"] == iid)
    assert restored["travelers"] and new not in restored["travelers"]

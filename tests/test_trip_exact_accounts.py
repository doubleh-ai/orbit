"""One real login, one passenger, from entry through receipts, reminders and recovery."""

import json

import pytest
from fastapi.testclient import TestClient

from server import agent_brain, app, db, travel, workspace_tools
from test_chat_voucher_archive import archive, gateway, proposals, send, upload
from test_debt_ledger import A, B, delete, ok
from test_ledger_stages import accounts  # noqa: F401
from test_member_generations import project
from test_trip_document_visibility import visible
from test_trip_radar_clocks import PROJECT, leg
from test_v0171_coop_fixes import _Actor
from test_voucher_multileg_api import LEGS, commit, model_leg
from test_voucher_multileg_api import upload as flight_pdf


def tracks(actor, pid):
    return {i["id"]: i["travelers"] for i in ok(actor.get("/api/state"))["trip_items"] if i["project_id"] == pid}


def add(owner, pid, username):
    other = _Actor(app.app, username, "J")
    ok(owner.post(f"/api/projects/{pid}/members", {"username": username}))
    return other


@pytest.mark.parametrize("key", [".jodemo", "jodemo--", "_jodemo_", "...", "123", "all", "__proto__"])
def test_exact_selection_reaches_only_that_accounts_calendar_and_agent(accounts, key):
    owner, jo, pid, _ = accounts
    peer = add(owner, pid, key)
    iid = ok(commit(owner, pid, LEGS[0], travelers=["@" + key.upper()]))["id"]
    badge, day, _ = LEGS[0]
    assert tracks(owner, pid)[iid] == [key]
    for actor in (peer, jo, owner):
        schedule = ok(actor.get("/api/state?schedule_date=" + day))["schedule"]
        assert any(s.get("badge") == badge for s in schedule) == (actor is peer)
    other = ok(commit(jo, pid, LEGS[0]))["id"]
    assert other != iid
    uid = ok(owner.get("/api/me"))["user"]["id"]
    with db.get_db() as conn:
        page = {"project_id": pid, "traveler": key}
        result, _ = workspace_tools.run_read(conn, uid, "en", page, {"tool": "trip_items"})
        assert [r["id"] for r in result["records"]] == [iid]


def test_unknown_passengers_never_become_everyone_or_a_partial_booking(accounts):
    owner, _, pid, _ = accounts
    uid = ok(owner.get("/api/me"))["user"]["id"]
    path = f"/api/trips/{pid}/items"
    iid = ok(owner.post(path, {"title": "Original", "travelers": [A]}))["id"]
    for choices in ([""], [B + "!"], ["@" + B + "."], [B, "unknown"]):
        data = {"title": "Another", "travelers": choices}
        assert owner.post(path, data).status_code == 422
        assert owner.patch(f"/api/trips/items/{iid}", data).status_code == 422
        assert commit(owner, pid, LEGS[0], travelers=choices).status_code == 422
        with db.get_db() as conn:
            create = {**data, "type": "create_trip_item", "kind": "activity", "trip_id": pid}
            update = {"type": "update_trip_item", "item_id": iid, "travelers": choices}
            assert agent_brain.guard_action(conn, uid, create, pid) is None
            assert agent_brain.guard_action(conn, uid, update, pid) is None
    assert tracks(owner, pid) == {iid: [A]}
    with db.get_db() as conn:
        action = {"type": "create_trip_item", "kind": "activity", "trip_id": pid, "title": "Together"}
        assert agent_brain.guard_action(conn, uid, {**action, "travelers": [A, B]}, pid)["travelers"] == [A, B]


@pytest.mark.parametrize("endpoint", ["items", "documents"])
@pytest.mark.parametrize(("nickname", "selection", "expected"), [
    ("Companion", {}, []),
    (B, {}, []),
    (B, {"travelers": [A]}, [A]),
])
def test_guest_nickname_never_selects_a_passenger(accounts, endpoint, nickname, selection, expected):
    owner, _, pid, _ = accounts
    # A personal track already exists, so authenticated imports could default to their actor.
    first = ok(commit(owner, pid, LEGS[0], travelers=[B]))["id"]
    token = ok(owner.patch(f"/api/trips/{pid}/coop", {
        "enabled": True, "allow_write": True, "include_vault": True,
    }))["coop"]["token"]
    public = f"/api/public/trip-coop/{token}"
    guest = TestClient(app.app)
    stamp = ok(guest.get(public))["trip"]["roster_token"]
    if endpoint == "items":
        row = {"kind": "transit", "title": "Airport transfer"}
    else:
        row = flight_pdf(LEGS[1:3], auto_parse=True, auto_commit=True)
    payload = {**row, "guest_name": nickname, "members_version": stamp, **selection}
    result = ok(guest.post(f"{public}/{endpoint}", json=payload))
    ids = [result["id"]] if endpoint == "items" else result["committed_ids"]
    assert len(set(ids)) == (1 if endpoint == "items" else 2)
    assert tracks(owner, pid) == {first: [B], **{iid: expected for iid in ids}}
    invalid = {**payload, "travelers": [A, "unknown"]}
    assert guest.post(f"{public}/{endpoint}", json=invalid).status_code == 422


def test_roster_change_invalidates_old_confirmations_not_completed_receipts(accounts):
    owner, _, pid, _ = accounts
    uid = ok(owner.get("/api/me"))["user"]["id"]
    path = f"/api/trips/{pid}"
    token = ok(owner.patch(path + "/coop", {"enabled": True, "allow_write": True}))["coop"]["token"]
    public = "/api/public/trip-coop/" + token
    guest = {"display_name": "Sky", "require_new": True}
    ok(owner.post(path + "/companions", guest))
    stamp = project(owner, pid)["members_version"]
    public_stamp = ok(owner.get(public))["trip"]["roster_token"]
    assert stamp != public_stamp
    fields = {"title": "Ticket", "travelers": ["sky"], "members_version": stamp}
    data = {**fields, "request_id": "ticket-assignment-r1"}
    iid = ok(owner.post(path + "/items", data))["id"]
    with db.get_db() as conn:
        plan = {"type": "create_trip_item", "kind": "activity", "trip_id": pid, **fields}
        action = agent_brain.guard_action(conn, uid, plan, pid)
        assert action and agent_brain.guard_action(conn, uid, action, pid, approving=True)
    ok(delete(owner, path + "/companions/sky"))
    ok(owner.post(path + "/companions", guest))
    assert ok(owner.post(path + "/items", data))["id"] == iid
    assert owner.post(path + "/items", fields).status_code == 409
    assert owner.patch(f"/api/trips/items/{iid}", fields).status_code == 409
    assert owner.post(public + "/items", {**fields, "members_version": public_stamp}).status_code == 409
    with db.get_db() as conn:
        assert agent_brain.guard_action(conn, uid, action, pid, approving=True) is None
    assert tracks(owner, pid)[iid][0].startswith("已移除_")


def test_chat_attachment_does_not_follow_a_reassigned_leg(accounts, monkeypatch):
    owner, jo, pid, _ = accounts
    iid = ok(commit(jo, pid, LEGS[0]))["id"]
    gateway(monkeypatch, images={1: "flight"}, flights={1: [model_leg(LEGS[0])]})
    ticket = upload(jo, "ticket.png")
    reply = send(jo, "What time do I fly?", [ticket], cabin="trips", project_id=pid)
    assert proposals(reply)[0]["item_ids"] == [iid]
    ok(owner.patch(f"/api/trips/items/{iid}", {"travelers": [A]}))
    assert archive(jo, reply, ticket, pid, visibility="shared").status_code == 409
    assert not visible(owner, pid) and not visible(jo, pid)


def upgrade():
    with db.get_db() as conn:
        conn.execute("DELETE FROM system_settings WHERE key='exact_traveler_logins_v1'")
    db.init_db()


@pytest.mark.parametrize("ambiguous", [True, False])
def test_legacy_keys_repair_only_unambiguous_owners_including_restorable_tracks(accounts, ambiguous):
    owner, jo, pid, _ = accounts
    key = B + "--" if ambiguous else "pilot-"
    other = add(owner, pid, key)
    path = f"/api/trips/{pid}/items"
    def saved():
        return ok(owner.post(path, {"title": "Ride", "travelers": [A, key]}))["id"]
    live, archived, shared = saved(), saved(), ok(owner.post(path, {"title": "Lunch"}))["id"]
    with db.get_db() as conn:
        conn.execute("UPDATE trip_items SET travelers_json=? WHERE id IN (?,?)",
                     (json.dumps([A, key.rstrip("-")]), live, archived))
    trash_id = ok(delete(owner, f"/api/trips/items/{archived}"))["trash_id"]
    upgrade()
    ok(owner.post(f"/api/trash/{trash_id}/restore"))
    current = tracks(owner, pid)
    assert current[shared] == [] and current[live] == current[archived] and current[live][0] == A
    passenger = current[live][1]
    if ambiguous:
        assert passenger.startswith("待确认_")
        ok(jo.patch(f"/api/trips/items/{live}", {"title": "Rechecked"}))
        assert tracks(other, pid)[live] == current[live]
        ok(owner.patch(f"/api/trips/items/{live}", {"travelers": [key]}))
        assert tracks(owner, pid)[live] == [key]
    else:
        assert passenger == key
    ok(owner.post(path, {"title": "Follow-up", "travelers": [B]}))
    before = tracks(owner, pid)
    db.init_db()
    assert tracks(owner, pid) == before


def test_whole_trip_restored_after_upgrade_does_not_assign_legacy_collision(accounts):
    owner, _, pid, _ = accounts
    add(owner, pid, B + "-")
    iid = ok(commit(owner, pid, LEGS[0]))["id"]
    tid = ok(delete(owner, f"/api/projects/{pid}"))["trash_id"]
    upgrade()
    ok(owner.post(f"/api/trash/{tid}/restore"))
    assert tracks(owner, pid)[iid][0].startswith("待确认_")


def test_unresolved_or_retired_passengers_never_trigger_transfer_alerts():
    for user in ("已移除_123", "待确认_abc", "previous"):
        legs = [leg(1, "HGH → NRT", "21:10", "02:10", user, offset=1, code_badge="AB100"),
                leg(2, "NRT → CTS", "02:40", "04:00", user, day=2, code_badge="CD200")]
        assert not travel.detect_transfer_alerts(PROJECT, legs, [{"username": A}])

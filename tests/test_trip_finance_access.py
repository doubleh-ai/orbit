"""Trip-linked finances and vault stats use the viewer's current project access."""

import pytest

from server import agent_brain, db as db_mod, heartbeat, workspace_tools
from test_trip_document_visibility import pdf
from test_v0171_coop_fixes import _setup


def delete(actor, path):
    return actor.client.delete(path, headers={"X-Orbit-CSRF": actor.csrf})


def test_removal_and_viewer_reinvite_apply_to_every_trip_ledger_path(tmp_path, monkeypatch):
    owner, member, pid = _setup(tmp_path, monkeypatch)
    uid = member.get("/api/me").json()["user"]["id"]
    lid = next(b["id"] for b in member.get("/api/state").json()["ledgers"] if b["project_id"] == pid)
    base = f"/api/ledgers/{lid}"
    entry = {"title": "Train fare", "amount": 30, "currency": "CNY"}
    first = member.post(base + "/entries", entry).json()["id"]
    second = member.post(base + "/entries", entry).json()["id"]
    trash_id = delete(member, base + f"/entries/{second}").json()["trash_id"]
    trip_expenses = f"/api/trips/{pid}/expenses"
    direct = member.post(trip_expenses, {**entry, "payer": "jodemo"}).json()["id"]
    trip_trash_id = delete(member, trip_expenses + f"/{direct}").json()["trash_id"]
    raw = {"type": "add_ledger_expense", "ledger_id": lid, **entry}
    with db_mod.get_db() as db:
        guarded = agent_brain.guard_action(db, uid, raw, None)
        assert guarded is not None
        prior, _ = workspace_tools.run_read(db, uid, "en", {"ledger_id": lid}, {"tool": "ledger_entries"})
        assert [r["id"] for r in prior["records"]] == [first]

    assert delete(owner, f"/api/projects/{pid}/members/jodemo").status_code == 200
    assert owner.post(base + "/participants", {"username": "jodemo"}).status_code == 409
    assert member.get(base + "/export.csv").status_code == 404
    assert lid not in {b["id"] for b in member.get("/api/state").json()["ledgers"]}
    with db_mod.get_db() as db:
        visible, _ = workspace_tools.run_read(db, uid, "en", {"ledger_id": lid}, {"tool": "ledger_entries"})
        assert visible["records"] == []
    for phase in ("revoked", "viewer"):
        if phase == "viewer":
            assert owner.post(f"/api/projects/{pid}/members", {"username": "jodemo", "role": "viewer"}).status_code == 201
            book = next(b for b in member.get("/api/state").json()["ledgers"] if b["id"] == lid)
            assert next(p for p in book["participants"] if p["user_id"] == uid)["role"] == "viewer"
            assert member.get(base + "/export.csv").status_code == 200
        assert member.post(base + "/entries", entry).status_code == (404 if phase == "revoked" else 403)
        for deleted in (trash_id, trip_trash_id):
            assert member.post(f"/api/trash/{deleted}/restore").status_code == 409
        with db_mod.get_db() as db:
            assert agent_brain.guard_action(db, uid, raw, None) is None
            with pytest.raises(ValueError, match="no longer writable"):
                agent_brain.apply_action(db, uid, "roam", guarded, None)
            with pytest.raises(ValueError, match="no longer available"):
                heartbeat.reverse_run_action(db, uid, {"kind": "delete_ledger_entry", "entry_id": first})
            assert db.execute("SELECT id FROM ledger_entries WHERE id=?", (first,)).fetchone()


def test_vault_counts_only_visible_bytes_and_limits_account_metadata(tmp_path, monkeypatch):
    owner, member, pid = _setup(tmp_path, monkeypatch)
    uid = owner.get("/api/me").json()["user"]["id"]
    with db_mod.get_db() as db:
        db.execute("INSERT INTO user_gdrive_configs(user_id,auth_mode,credentials_json,folder_id,folder_name,last_error,updated_at) "
                   "VALUES(?,'access_token',?, 'folder-for-owner','Owner folder','Owner diagnostics',0)", (uid, '{"access_token":"test"}'))

    def storage(actor):
        return actor.get(f"/api/trips/{pid}/hub").json()["storage"]

    def upload(actor, name, visibility):
        response = actor.post(f"/api/trips/{pid}/documents", {
            "filename": name, "visibility": visibility, "auto_parse": False, "mime_type": "application/pdf",
            "data_url": "data:application/pdf;base64," + pdf(name),
        })
        assert response.status_code == 201
        return response.json()["document"]

    owner_before = storage(owner)["account_used_bytes"]
    personal = upload(owner, "own.pdf", "private")
    shared = upload(member, "group.pdf", "shared")
    private = upload(member, "mine.pdf", "private")
    owner_stats, member_stats = storage(owner), storage(member)
    assert owner_stats["trip_used_bytes"] == personal["byte_size"] + shared["byte_size"]
    assert member_stats["trip_used_bytes"] == private["byte_size"] + shared["byte_size"]
    assert owner_stats["trip_doc_count"] == member_stats["trip_doc_count"] == 2
    assert owner_stats["account_used_bytes"] == owner_before + owner_stats["trip_used_bytes"]
    assert owner_stats["gdrive"]["folder_id"] == "folder-for-owner"
    assert member_stats["gdrive"] == {"configured": True}
    assert "account_used_bytes" not in member_stats
    assert member.patch(f"/api/trips/{pid}/documents/{shared['id']}", {"visibility": "private"}).status_code == 200
    owner_after = storage(owner)
    assert owner_after["trip_doc_count"] == 1 and owner_after["trip_used_bytes"] == personal["byte_size"]
    assert owner_after["account_used_bytes"] == owner_before + personal["byte_size"]

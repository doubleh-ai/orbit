"""A cache hit must agree with the current SQLite snapshot, even after restore."""

import sqlite3
from collections import OrderedDict
from contextlib import closing

import pytest

from server import app, config, db, ledger, ledger_history
from test_debt_ledger import B, book, ok
from test_ledger_history import add, fill
from test_v0171_coop_fixes import _setup


@pytest.fixture
def shared(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger_history, "_rollups", OrderedDict())
    monkeypatch.setattr(ledger, "_fetch_live_fx_to_cny", lambda: None)
    monkeypatch.setattr(app, "_today", lambda _: "2024-02-29")
    owner, peer, pid = _setup(tmp_path, monkeypatch)
    state = ok(owner.get("/api/state"))
    lid = next(b["id"] for b in state["ledgers"] if b["project_id"] == pid)
    with db.get_db() as conn:
        uid = conn.execute("SELECT id FROM users WHERE username=?", (B,)).fetchone()[0]
        oldest = add(conn, lid, spent_date="2024-01-31")
        fill(conn, lid, 200)
        add(conn, lid, payer_key=B, created_by_user_id=uid, title_en="private-title", note="private-note")

    # Count full history scans for this one book. A warm read still hydrates
    # its visible entries and independently checks the caller's access.
    scans = []
    summarize = app._summarize_book

    def count(conn, row, viewer, *args):
        if row["id"] == lid:
            scans.append(viewer)
        return summarize(conn, row, viewer, *args)

    monkeypatch.setattr(app, "_summarize_book", count)
    return owner, peer, lid, oldest, scans


def change(conn, eid, amount):
    conn.execute("UPDATE ledger_entries SET amount=?,amount_base=? WHERE id=?", (amount, amount, eid))
    return conn.execute("SELECT history_revision FROM ledgers WHERE id="
                        "(SELECT ledger_id FROM ledger_entries WHERE id=?)", (eid,)).fetchone()[0]


@pytest.mark.parametrize("restore", [True, False], ids=["restore-in-place", "another-database"])
def test_same_revision_different_history(shared, tmp_path, monkeypatch, restore):
    owner, _, lid, oldest, scans = shared
    # Start from the same file so IDs, members and even timestamps coincide.
    other = tmp_path / "fork"
    other.mkdir()
    copy = other / config.db_path().name
    with db.get_db() as conn, closing(sqlite3.connect(copy)) as snapshot:
        conn.backup(snapshot)
        revision = change(conn, oldest, 3)
    first = book(owner, lid)
    path = f"/api/ledgers/{lid}/history"
    end = first["entries"][-1]
    cursor = {"version": first["history_version"], "before": {"id": end["id"], "spent_date": end["spent_date"]}}
    tail = ok(owner.post(path, cursor))["entries"][-1]
    assert tail["id"] == oldest and tail["amount"] == 3

    if restore:
        with closing(sqlite3.connect(copy)) as snapshot, db.get_db() as conn:
            snapshot.backup(conn)
    else:
        monkeypatch.setenv("ORBIT_DATA_DIR", str(other))
    with db.get_db() as conn:
        assert change(conn, oldest, 8) == revision
    assert owner.post(path, cursor).status_code == 409
    second = book(owner, lid)
    assert first["entries"] == second["entries"]
    assert first["total_base"] == 204 and second["total_base"] == 209
    assert second == book(owner, lid) and len(scans) == 2


def test_rolled_back_refresh_cannot_poison_next_commit(shared):
    owner, _, lid, oldest, _ = shared
    with db.get_db() as conn:
        uid = conn.execute("SELECT owner_id FROM ledgers WHERE id=?", (lid,)).fetchone()[0]
        revision = change(conn, oldest, 7)
        books = app._user_ledgers_state(conn, uid, "2024-02-29")
        uncommitted = next(b for b in books if b["id"] == lid)
        conn.rollback()
        assert change(conn, oldest, 9) == revision
    current = book(owner, lid)
    assert uncommitted["total_base"] == 208 and current["total_base"] == 210
    assert uncommitted["history_version"] != current["history_version"]


def test_upgrade_existing_revision_backfills_once(shared):
    owner, _, lid, oldest, scans = shared
    with db.get_db() as conn:
        conn.execute("DROP TRIGGER stamp_ledger_history")
        conn.execute("ALTER TABLE ledgers DROP COLUMN history_stamp")
    db.init_db()
    first = book(owner, lid)
    db.init_db()
    assert first == book(owner, lid) and len(scans) == 1
    with db.get_db() as conn:
        stamp = conn.execute("SELECT history_stamp FROM ledgers WHERE id=?", (lid,)).fetchone()[0]
        change(conn, oldest, 4)
        assert stamp and conn.execute("SELECT history_stamp FROM ledgers WHERE id=?", (lid,)).fetchone()[0] != stamp
    assert book(owner, lid)["total_base"] == 205


def test_warm_read_rechecks_project_permissions_and_does_not_store_private_text(shared):
    owner, peer, lid, _, scans = shared
    path = f"/api/ledgers/{lid}"
    link = ok(owner.patch(path, {"share_enabled": True, "passcode": "test-passcode"}))
    mine, theirs = book(owner, lid), book(peer, lid)
    assert mine == book(owner, lid) and theirs == book(peer, lid)
    peer_id = next(p["user_id"] for p in theirs["participants"] if p["member_key"] == B)
    assert scans == [mine["owner_id"], peer_id]
    assert mine["share_token"] == link["share_token"] and not theirs["share_token"]
    assert theirs["entries"][0]["can_edit"]
    with db.get_db() as conn:
        digest = conn.execute("SELECT share_passcode_hash FROM ledgers WHERE id=?", (lid,)).fetchone()[0]
        conn.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?",
                     (mine["project_id"], peer_id))
    viewer = book(peer, lid)
    assert viewer == book(peer, lid) and not viewer["entries"][0]["can_edit"]
    with db.get_db() as conn:
        conn.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (mine["project_id"], peer_id))
    assert all(b["id"] != lid for b in ok(peer.get("/api/state"))["ledgers"])
    assert peer.post(path + "/history", {"version": viewer["history_version"]}).status_code == 404
    assert len(scans) == 3
    for private in (digest, link["share_token"], "private-title", "private-note"):
        assert private and private not in repr(ledger_history._rollups)


def test_warm_read_uses_current_link_budget_and_calendar_month(shared, monkeypatch):
    owner, _, lid, _, scans = shared
    path = f"/api/ledgers/{lid}"
    first = book(owner, lid)
    link = ok(owner.patch(path, {"expected_share_token": first["share_token"], "share_enabled": True,
                                 "share_allow_write": True, "passcode": "test-passcode", "monthly_budget": 500}))
    warm = book(owner, lid)
    assert warm["share_token"] == link["share_token"] != first["share_token"]
    assert warm["share_enabled"] and warm["share_allow_write"] and warm["share_has_passcode"]
    assert warm["month_total_base"] == 201 and warm["budget_pct"] == 40.2
    ok(owner.patch(path, {"share_enabled": False, "clear_passcode": True}))
    closed = book(owner, lid)
    assert closed["share_token"] != warm["share_token"]
    assert not closed["share_enabled"] and not closed["share_allow_write"] and not closed["share_has_passcode"]
    assert len(scans) == 1
    monkeypatch.setattr(app, "_today", lambda _: "2024-01-31")
    january = book(owner, lid)
    assert january["month_total_base"] == 1 and january["budget_pct"] == .2
    assert january == book(owner, lid) and len(scans) == 2

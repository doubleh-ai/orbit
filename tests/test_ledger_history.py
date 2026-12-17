"""Member-only ledger history, including records outside the workspace preview."""
import json

import pytest

from server import app, db, ledger, ledger_history
from test_debt_ledger import book, create, entry, ok
from test_v0171_coop_fixes import _setup


def history(actor, lid, **body):
    response = actor.post(f"/api/ledgers/{lid}/history", body)
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["Cache-Control"]
    return response.json()


@pytest.fixture
def trip_book(tmp_path, monkeypatch):
    owner, peer, pid = _setup(tmp_path, monkeypatch)
    state = ok(owner.get("/api/state"))
    lid = next(b["id"] for b in state["ledgers"] if b["project_id"] == pid)
    return owner, peer, pid, lid, state["user"]["id"]


def add(conn, lid, **kw):
    row = dict(ledger_id=lid, payer_key="mayademo", amount=1, amount_base=1, category="other",
               title_zh="餐饮", title_en="Lunch", spent_date="2024-02-01", created_at=1)
    row.update(kw)
    return conn.execute(
        f"INSERT INTO ledger_entries({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
        list(row.values()),
    ).lastrowid


def fill(conn, lid, count=204):
    conn.executemany(
        "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,spent_date,created_at)"
        " VALUES(?,'mayademo',1,1,'餐饮','Lunch','2024-02-01',?)", ((lid, i) for i in range(count)),
    )


def full(conn, lid, uid):
    return app._ledger_summary(conn, ledger.member_book(conn, lid, uid), uid)


def test_page_and_detail_match_all_209_rows_with_refunds_and_itemization(trip_book):
    owner, _, _, lid, uid = trip_book
    with db.get_db() as conn:
        props = dict(currency="USD", fx_rate_to_base=7.3, created_by_user_id=uid,
                     beneficiaries_json='["mayademo","former"]')
        original = add(conn, lid, **props, spent_date="2024-01-01", amount=.03, amount_base=.22,
                       category="shopping", title_zh="旧车票", note="CAFÉ • 50%_off",
                       items_json=json.dumps([{"category": "dining", "amount": .01},
                                              {"category": "transit", "amount": .02}]))
        add(conn, lid, stage="estimate", spent_date="2024-01-02", category="groceries")
        fill(conn, lid)
        for base in (-.07, -.07, -.08):
            add(conn, lid, **props, spent_date="2024-03-01", amount=-.01, amount_base=base,
                category="shopping", refund_of=original)
        all_rows = full(conn, lid, uid)

    preview = book(owner, lid)
    assert len(preview["entries"]) == 201
    assert original not in {e["id"] for e in preview["entries"]}
    version = all_rows["history_version"]
    assert preview["history_version"] == version
    assert preview["entry_count"] == 209
    assert preview["history_window"] == all_rows["history_window"] == 200
    before = None
    visible = []
    for n in (1, 1, 100, 100, 50):
        page = history(owner, lid, limit=n, before=before, version=version)
        visible.extend(page["entries"])
        assert page["version"] == version and page["total"] == 209
        assert page["has_more"] == (len(visible) < 209)
        before = {k: visible[-1][k] for k in ("spent_date", "id")}
    assert visible == all_rows["entries"]
    for row in [*visible[:3], visible[-1]]:
        response = owner.get(f"/api/ledgers/{lid}/entries/{row['id']}")
        assert ok(response) == row
        assert "no-store" in response.headers["Cache-Control"]
    for cat in ("dining", "transit", "shopping", "groceries"):
        expected = [row for row in visible if (
            row["category"] == cat if row["stage"] == "estimate" else cat in row["category_base"])]
        found = history(owner, lid, category=cat)
        assert found["entries"] == expected and found["total"] == len(expected)
    for q in ("旧车票", "  café ", "%_OFF", "2024-01-01", f"#{original}"):
        assert history(owner, lid, query=q)["entries"] == visible[-1:]
    assert history(owner, lid, query="LUNCH", stage="estimate")["entries"] == visible[-2:-1]
    assert history(owner, lid, query="50XXoff")["total"] == 0


def test_filtered_total_and_keyset_include_empty_dates_and_remaining_category(trip_book):
    owner, _, _, lid, uid = trip_book
    with db.get_db() as conn:
        for _ in range(3):
            add(conn, lid, spent_date="", allocation_pending=1, category="transit", stage="itemizing",
                items_json='[{"category":"tickets","amount":0.45}]', note="extras")
        add(conn, lid, entry_type="settlement", beneficiaries_json='["jodemo"]', category="tickets")
        expected = full(conn, lid, uid)["entries"][1:]
    for cat in ("tickets", "transit"):
        assert history(owner, lid, category=cat)["entries"] == expected
    options = dict(query="Extras", category="tickets", stage="pending", limit=2)
    first = history(owner, lid, **options)
    assert first["entries"] == expected[:2] and first["total"] == 3 and first["has_more"]
    before = {"spent_date": "", "id": expected[1]["id"]}
    last = history(owner, lid, **options, before=before)
    assert last["entries"] == expected[2:] and last["total"] == 3 and not last["has_more"]


def test_entry_change_outside_window_invalidates_history_and_roster(trip_book):
    owner, peer, pid, lid, uid = trip_book
    with db.get_db() as conn:
        old = add(conn, lid)
        fill(conn, lid)
    path = f"/api/ledgers/{lid}/history"
    snap = book(owner, lid)
    for sql in ("UPDATE ledger_entries SET title_zh='变更' WHERE id=?",
                "UPDATE ledger_entries SET note='旧记录' WHERE id=?",
                "UPDATE ledger_entries SET amount=2,amount_base=2 WHERE id=?",
                "DELETE FROM ledger_entries WHERE id=?"):
        with db.get_db() as conn:
            conn.execute(sql, (old,))
        assert owner.post(path, {"version": snap["history_version"]}).status_code == 409
        new = book(owner, lid)
        assert new["entries"] == snap["entries"]
        snap = new
    ok(owner.post(f"/api/ledgers/{lid}/participants", {"display_name": "Partner"}))
    assert owner.post(path, {"version": snap["history_version"]}).status_code == 409
    version = history(peer, lid)["version"]
    with db.get_db() as conn:
        conn.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id!=?", (pid, uid))
    assert peer.post(path, {"version": version}).status_code == 409
    assert not any(e["can_edit"] or e["can_delete"] for e in history(peer, lid)["entries"])
    with db.get_db() as conn:
        conn.execute("DELETE FROM project_members WHERE project_id=? AND user_id!=?", (pid, uid))
    assert peer.post(path, {"version": version}).status_code == 404


def test_debt_page_can_start_with_repayment_and_other_books_are_private(trip_book):
    owner, peer, _, _, _ = trip_book
    lid = create(owner)
    ok(entry(owner, lid, 30))
    rid = ok(entry(peer, lid, 20, repay=True))["id"]
    expected = book(peer, lid)["entries"][0]
    assert history(peer, lid, limit=1)["entries"] == [expected]
    assert expected["id"] == rid
    assert ok(peer.get(f"/api/ledgers/{lid}/entries/{rid}")) == expected
    personal = next(b["id"] for b in ok(owner.get("/api/state"))["ledgers"] if b["kind"] == "personal")
    path = f"/api/ledgers/{personal}/history"
    assert peer.post(path, {"query": "secret"}).status_code == 404
    assert owner.client.post(path, json={}).status_code == 403
    for bad in ({"limit": 0}, {"limit": 1000}, {"category": "madeup"}, {"stage": "all1"},
                {"before": {"spent_date": "2024-02-01", "id": -1}}):
        assert owner.post(path, bad).status_code == 422


def test_history_and_detail_do_not_enrich_entire_book(trip_book, monkeypatch):
    owner, _, _, lid, _ = trip_book
    with db.get_db() as conn:
        first = add(conn, lid)
        fill(conn, lid, 1000)
    seen = []
    original = ledger.summarize_ledger

    def inspect(book, people, rows, **kw):
        seen.append(len(rows))
        return original(book, people, rows, **kw)
    monkeypatch.setattr(ledger, "summarize_ledger", inspect)
    ok(owner.get(f"/api/ledgers/{lid}/entries/{first}"))
    assert seen == [1]
    assert history(owner, lid, limit=30)["total"] == 1001
    assert seen == [1, 30]


def test_history_read_is_consistent_while_another_writer_changes_result(trip_book, monkeypatch):
    owner, _, _, lid, _ = trip_book
    with db.get_db() as conn:
        row = add(conn, lid)
    version = book(owner, lid)["history_version"]
    details = ledger_history.details

    def edit_after_selection(*args):
        with db.get_db() as writer:
            writer.execute("PRAGMA busy_timeout=100")
            writer.execute("UPDATE ledger_entries SET note='Changed' WHERE id=?", (row,))
            add(writer, lid)
        return details(*args)

    with monkeypatch.context() as patch:
        patch.setattr(ledger_history, "details", edit_after_selection)
        old = history(owner, lid, version=version)
    assert old["total"] == 1 and old["entries"][0]["note"] == ""
    assert owner.post(f"/api/ledgers/{lid}/history", {"version": version}).status_code == 409
    refreshed = history(owner, lid)
    assert refreshed["total"] == 2 and refreshed["entries"][1]["note"] == "Changed"


def test_existing_db_upgrade_and_cross_book_move_invalidate_both_windows(trip_book):
    owner, _, _, lid, _ = trip_book
    personal = next(b["id"] for b in ok(owner.get("/api/state"))["ledgers"] if b["kind"] == "personal")
    with db.get_db() as conn:
        eid = add(conn, lid, note="before upgrade")
        for action in ["DELETE", "INSERT", "UPDATE"]:
            conn.execute(f"DROP TRIGGER ledger_history_{action}")
        conn.execute("ALTER TABLE ledgers DROP COLUMN history_revision")
    db.init_db()
    before = history(owner, lid)
    assert before["entries"][0]["note"] == "before upgrade"
    other = history(owner, personal)
    db.init_db()
    assert history(owner, lid) == before
    with db.get_db() as conn:
        conn.execute("UPDATE ledger_entries SET ledger_id=? WHERE id=?", (personal, eid))
    for book_id, old in [(lid, before), (personal, other)]:
        assert owner.post(f"/api/ledgers/{book_id}/history", {"version": old["version"]}).status_code == 409
    assert history(owner, lid)["total"] == 0
    assert history(owner, personal)["total"] == 1

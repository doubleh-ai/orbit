"""Only current members may find records omitted from the app's preview."""

import pytest

from server import db
from test_v0171_coop_fixes import _setup

PATH = "/api/ledgers/search"


def fill_history(lid, rows):
    with db.get_db() as conn:
        conn.executemany(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,spent_date,created_at,"
            "title_zh,title_en,note,entry_type,stage,allocation_pending) "
            "VALUES(?,'mayademo',2,2,'2025-05-20',1,?,?,?,?,?,?)",
            ((lid, *record) for record in rows),
        )
        conn.executemany(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,spent_date,created_at,title_zh,title_en)"
            " VALUES(?,'mayademo',1,1,'2026-01-01',?,'跨页 ABC','ABC current')",
            ((lid, i) for i in range(200)),
        )


def test_rank_pages_exclude_preview_and_notes(tmp_path, monkeypatch):
    owner, _, _ = _setup(tmp_path, monkeypatch)
    lid = owner.post("/api/ledgers", {"name": "Field trip", "kind": "personal"}).json()["id"]
    rows = [
        ("早班机", "ABC", "private", "expense", "posted", 0),
        ("还款", "ABC repayment", "", "settlement", "posted", 0),
        ("分账", "My ABC", "", "expense", "posted", 0),
        ("退款", "Cab fare", "my Abc private", "expense", "posted", 0),
        ("待分摊", "ABC", "", "expense", "posted", 1),
        ("预估", "ABC", "", "expense", "estimate", 0),
        ("待拆分", "ABC", "", "expense", "itemizing", 0),
        ("异地", "Été 50%_", "", "expense", "posted", 0),
    ]
    fill_history(lid, rows + [("还款", "ABC loan", "", "settlement", "posted", 0)] * 80)
    before = owner.get("/api/state").json()
    preview = next(book for book in before["ledgers"] if book["id"] == lid)
    assert len(preview["entries"]) == 203
    cursor = None
    matches = []
    while True:
        response = owner.post(PATH, {"query": " aBc ", "before": cursor})
        assert response.status_code == 200, response.text
        assert "no-store" in response.headers["cache-control"]
        assert "private" not in response.text
        result = response.json()
        assert 0 < len(result["items"]) <= 48
        matches.extend(result["items"])
        cursor = result["next"]
        if not cursor:
            break
    assert len(matches) == len({r["id"] for r in matches}) == 84
    assert all(set(r) == {"id", "ledger_id", "title", "spent_date", "rank"} for r in matches)
    assert all(r["ledger_id"] == lid for r in matches)
    assert [r["rank"] for r in matches] == [0] + [1] * 81 + [2, 3]
    assert matches[0]["title"]["zh"] == "早班机"
    assert matches[-1]["title"]["zh"] == "退款"
    assert [r["id"] for r in matches[1:-2]] == sorted((r["id"] for r in matches[1:-2]), reverse=True)
    assert not {r["id"] for r in matches} & {e["id"] for e in preview["entries"]}
    for query in ("ÉTÉ", "%_", "异地", "#" + str(matches[2]["id"])):
        found = owner.post(PATH, {"query": query}).json()["items"]
        assert len(found) == 1
        if query.startswith("#"):
            assert found[0]["id"] == matches[2]["id"]
    assert owner.get("/api/state").json()["revision"] == before["revision"]
    assert owner.client.post(PATH, json={"query": "abc"}).status_code == 403
    for query in ("", "   ", "x" * 601):
        assert owner.post(PATH, {"query": query}).status_code == 422


@pytest.mark.parametrize("kind", ["shared", "trip", "debt"])
def test_hidden_rows_require_current_membership_on_every_search(tmp_path, monkeypatch, kind):
    owner, reader, trip = _setup(tmp_path, monkeypatch)
    state = owner.get("/api/state").json()
    owner_id = state["user"]["id"]
    reader_id = reader.get("/api/state").json()["user"]["id"]
    if kind == "trip":
        lid = next(book["id"] for book in state["ledgers"] if book["project_id"] == trip)
    else:
        lid = owner.post("/api/ledgers", {"name": "Cameras", "kind": kind}).json()["id"]
        assert owner.post(f"/api/ledgers/{lid}/participants", {"username": "jodemo", "role": "viewer"}).is_success
    key = "note-only-key"
    fill_history(lid, [("相机", "Camera", key, "expense", "posted", 0)])
    other = owner.post("/api/ledgers", {"name": "Personal", "kind": "personal"}).json()["id"]
    fill_history(other, [("私密", "Private", key, "expense", "posted", 0)])
    assert owner_id != reader_id
    assert len(owner.post(PATH, {"query": key}).json()["items"]) == 2
    response = reader.post(PATH, {"query": key})
    assert key not in response.text
    assert [r["ledger_id"] for r in response.json()["items"]] == [lid]
    with db.get_db() as conn:
        if kind == "trip":
            conn.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (trip, reader_id))
        else:
            conn.execute("DELETE FROM ledger_participants WHERE ledger_id=? AND user_id=?", (lid, reader_id))
    assert reader.post(PATH, {"query": key}).json() == {"items": [], "next": None}

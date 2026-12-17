"""The web review is read-only. Explicit shortcut gestures are replayable."""
import pytest

from server import db
from test_orbit_api import app, owner


PATH = "/api/pwa/quick-ingest"
TEXT = "海港车站出租车\n2026-12-14\n合计 CNY 28.50\n订单号 89674523"


@pytest.fixture
def trip_id(owner):
    projects = owner.get("/api/state").json()["projects"]
    return next(p["id"] for p in projects if p["domain"] == "trip" and p["role"] == "owner")


def counts():
    with db.get_db() as conn:
        return tuple(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                     for table in ("trip_expenses", "ledger_entries", "tasks", "creation_receipts"))


@pytest.mark.parametrize("target,text", [("auto", TEXT), ("expense", TEXT), ("auto", "出租车 CNY 28.50")])
def test_review_returns_fields_without_persisting(owner, trip_id, target, text):
    before = counts()
    for _ in range(2):
        response = owner.post(PATH, dict(target=target, trip_id=trip_id, text=text, review_expenses=True))
        assert response.status_code == 201, response.text
        result = response.json()
        assert result["review_expense"] and result["trip_id"] == trip_id and "id" not in result
        draft = result["draft"]
        assert (draft["amount"], draft["currency"], draft["category"]) == (28.5, "CNY", "transit")
        assert draft["spent_date"] == ("2026-12-14" if text == TEXT else None)
    assert counts() == before


@pytest.mark.parametrize("text", ["出租车", "出租车\n2026-12-14", "车票 合计 ¥160", "咖啡 $5", "退款 CNY 12.00"])
def test_ambiguous_receipt_requires_human_review(owner, trip_id, text):
    before = counts()
    body = dict(target="expense", trip_id=trip_id, text=text)
    draft = owner.post(PATH, dict(**body, review_expenses=True)).json()["draft"]
    assert draft["amount"] is None and draft["currency"] is None
    assert owner.post(PATH, body).status_code == 422
    assert counts() == before


def test_receipt_replay_maps_to_one_expense_and_one_linked_row(owner, trip_id):
    before = counts()
    body = dict(target="expense", text=TEXT, trip_id=trip_id, request_id="quick-expense-test-0001")
    first = owner.post(PATH, body)
    assert first.status_code == 201, first.text
    expense_id = first.json()["id"]
    assert owner.post(PATH, body).json() == first.json()
    assert owner.post(PATH, {**body, "text": "餐饮 CNY 40"}).status_code == 409
    assert counts() == (before[0]+1, before[1]+1, before[2], before[3]+1)
    with db.get_db() as conn:
        row = conn.execute(
            "SELECT l.project_id,e.amount,e.currency,e.spent_date FROM ledger_entries e "
            "JOIN ledgers l ON e.ledger_id=l.id WHERE e.source_trip_expense_id=?", (expense_id,),
        ).fetchone()
        assert tuple(row) == (trip_id, 28.50, "CNY", "2026-12-14")
    second = owner.post(PATH, {**body, "request_id": "quick-expense-test-0002"})
    assert second.status_code == 201 and second.json()["id"] != expense_id
    with db.get_db() as conn:
        conn.execute("DELETE FROM ledger_entries WHERE source_trip_expense_id=?", (expense_id,))
        conn.execute("DELETE FROM trip_expenses WHERE id=?", (expense_id,))
    assert owner.post(PATH, body).status_code == 409
    assert counts()[:2] == (before[0]+1, before[1]+1)

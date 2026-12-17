"""Manual life entries, the same account in two tabs, and lost save responses."""
from uuid import uuid4

import pytest

from server import db
from test_orbit_api import app, owner, register  # noqa: F401


@pytest.mark.parametrize("path,kind,collection,fields", [
    ("/api/life/vault", "vault", "life_vault", {"expiry_date": "2031-01-31", "note": "Private note"}),
    ("/api/habits", "habit", "habits", {"cadence": "weekdays"}),
    ("/api/journal", "journal", "journal_entries", {"body": "Private reflection"}),
])
def test_same_attempt_is_private_recoverable_and_never_recreates_deleted_record(owner, app, path, kind, collection, fields):
    key = {"request_id": uuid4().hex}
    payload = {**key, **fields, "title": "Lost response"}
    status = "/api/creation-receipts/status"
    receipt = path + "/receipt"
    assert owner.post(receipt, payload).json() == {"id": None}
    assert owner.post(status, key).json() == {"status": "unknown"}
    created = owner.post(path, payload)
    assert created.status_code == 201, created.text
    rid = created.json()["id"]
    assert owner.post(path, payload).json()["id"] == rid
    assert owner.post(receipt, payload).json()["id"] == rid
    assert owner.post(path, {**payload, "title": "New edit"}).status_code == 409
    found = owner.post(status, key)
    assert found.json()["kind"] == kind and found.json()["id"] == rid
    assert "Private" not in found.text
    if kind == "journal":
        assert "Lost response" not in found.text
    with db.get_db() as conn:
        row = conn.execute("SELECT * FROM creation_receipts WHERE request_id=?", (key["request_id"],)).fetchone()
        assert "Private" not in str(dict(row)) and "Lost response" not in str(dict(row))
    other = register(app, "separate-user")
    try:
        assert other.post(status, key).json() == {"status": "unknown"}
        assert other.post(receipt, payload).json() == {"id": None}
    finally:
        other.close()
    again = owner.post(path, {**payload, "request_id": uuid4().hex}).json()["id"]
    assert again != rid  # Identical content is allowed on purpose.
    records = owner.get("/api/state").json()[collection]
    matching = [row for row in records if row["title"] == payload["title"] or
                isinstance(row["title"], dict) and row["title"]["en"] == payload["title"]]
    assert len(matching) == 2
    assert owner.delete(f"{path}/{rid}").status_code == 200
    assert owner.post(status, key).json() == {"status": "removed"}
    assert owner.post(path, payload).status_code == 409
    assert owner.post(receipt, payload).status_code == 409


def test_two_tabs_set_same_checkin_once_and_can_explicitly_clear(owner):
    hid = owner.post("/api/habits", {"title": "Read"}).json()["id"]
    url = f"/api/habits/{hid}/toggle"
    day = {"log_date": owner.get("/api/state").json()["today"]}
    for value in (True, True, False, False):
        response = owner.post(url, {**day, "done": value})
        assert response.status_code == 200
        logs = response.json()["logs"]
        assert len(logs) == 1 and logs[0]["done"] == value
    assert owner.post(url, day).json()["logs"][0]["done"] == 1
    assert owner.post(url, {**day, "done": "false"}).status_code == 422
    assert owner.patch(f"/api/habits/{hid}", {"active": False}).status_code == 200
    assert owner.post(url, {**day, "done": False}).status_code == 422


@pytest.mark.parametrize("path,collection,fields,change", [
    ("/api/life/vault", "life_vault", {"expiry_date": "2032-01-31", "billing_cycle": "monthly"},
     {"renew": {"expiry_date": "2032-01-31", "billing_cycle": "monthly"}}),
    ("/api/journal", "journal_entries", {"body": "First"}, {"body": "Second"}),
    ("/api/habits", "habits", {}, {"active": False}),
])
def test_changed_record_rejects_stale_edit_and_removal(owner, path, collection, fields, change):
    rid = owner.post(path, {"title": "Original", **fields}).json()["id"]
    url = f"{path}/{rid}"

    def headers():
        row = next(v for v in owner.get("/api/state").json()[collection] if v["id"] == rid)
        return {**owner.h(), "If-Match": f'"{row["version"]}"'}

    first = headers()
    assert owner.c.patch(url, headers=first, json=change).status_code == 200
    current = headers()
    assert current != first
    assert owner.c.patch(url, headers=first, json={"title": "stale"}).status_code == 412
    assert owner.c.delete(url, headers=first).status_code == 412
    assert headers() == current
    assert owner.c.delete(url, headers=current).status_code == 200


def test_subscription_estimate_rounds_only_after_annual_sum_and_excludes_unpriced(owner, monkeypatch):
    from server import travel
    uid = owner.get("/api/state").json()["user"]["id"]
    with db.get_db() as conn:
        conn.execute("DELETE FROM life_vault WHERE user_id=?", (uid,))
    for period, amount, currency in [("yearly", 10, "CNY"), ("quarterly", 0.01, "CNY"),
                                     ("monthly", 0.01, "CNY"), ("once", 1000, "CNY"),
                                     ("yearly", 2, "USD"), ("monthly", 6000, "JPY")]:
        assert owner.post("/api/life/vault", {
            "title": "Subscription", "kind": "subscription", "expiry_date": "2030-01-01",
            "billing_cycle": period, "amount": amount, "currency": currency,
        }).status_code == 201
    monkeypatch.setitem(travel.FX_TO_CNY, "USD", 7.22)
    monkeypatch.delitem(travel.FX_TO_CNY, "JPY")
    state = owner.get("/api/state").json()
    assert state["subscription_estimate"] == {
        "annual_cny": 24.6, "monthly_cny": 2.05, "has_fx": True, "missing_rates": ["JPY"],
    }
    assert next(v for v in state["life_vault"] if v["currency"] == "JPY")["monthly_cny"] is None

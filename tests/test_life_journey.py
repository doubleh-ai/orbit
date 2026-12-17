"""A private habit, vault corrections and calendar renewals in an isolated account."""
from datetime import datetime

import pytest

from server import db, heartbeat, seed, travel
from test_orbit_api import app, owner, register  # noqa: F401


def create(owner, expiry, cycle="monthly"):
    response = owner.post("/api/life/vault", {
        "title": "Personal plan", "kind": "subscription", "expiry_date": expiry, "billing_cycle": cycle,
    })
    assert response.status_code == 201, response.text
    return f"/api/life/vault/{response.json()['id']}"


def lookup(owner, path):
    return next(row for row in owner.get("/api/state").json()["life_vault"] if path.endswith(f"/{row['id']}"))


def test_invalid_expiry_is_rejected_and_legacy_item_is_repairable(owner):
    invalid = "2032-02-30"
    assert owner.post("/api/life/vault", {"title": "Invalid", "expiry_date": invalid}).status_code == 422
    path = create(owner, "2032-02-29")
    assert owner.patch(path, {"expiry_date": invalid}).status_code == 422
    assert lookup(owner, path)["expiry_date"] == "2032-02-29"
    with db.get_db() as conn:
        conn.execute("UPDATE life_vault SET expiry_date=? WHERE id=?", (invalid, path.rsplit("/", 1)[1]))
    broken = lookup(owner, path)
    assert broken["expiry_date"] == invalid and broken["days_left"] is None and broken["status"] == "invalid"
    assert owner.patch(path, {"renew_days": 30}).status_code == 422
    assert owner.patch(path, {"expiry_date": "2032-03-02"}).status_code == 200
    assert lookup(owner, path)["days_left"] is not None
    assert owner.patch(path, {"renew_days": 2}).json()["expiry_date"] == "2032-03-04"


def test_invalid_legacy_document_cannot_hide_the_next_valid_reminder(owner):
    uid = owner.get("/api/state").json()["user"]["id"]
    with db.get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        seed.add_vault_item(conn, uid, "document", "无效", "Invalid", "2032-02-30")
        valid = seed.add_vault_item(conn, uid, "document", "有效", "Valid", "2032-03-05")
        assert heartbeat._vault_signal(conn, user, datetime(2032, 2, 12)).key == f"vault:{valid}:2032-03-05"


@pytest.mark.parametrize("status", ["snoozed", "dismissed", "approved"])
def test_handling_one_notice_does_not_suppress_another(owner, status):
    uid = owner.get("/api/state").json()["user"]["id"]
    now = datetime(2032, 2, 2, 19)
    with db.get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        for day in ("2032-02-04", "2032-02-07"):
            seed.add_vault_item(conn, uid, "document", "证照", "License", day)
        for lookup_signal in (heartbeat._vault_signal, heartbeat._rhythm_signal):
            original = lookup_signal(conn, user, now)
            card = seed.add_triage(conn, uid, "action", "navi", "duty_reminder", "提醒", "Check",
                                   payload={"duty_key": original.key})
            conn.execute("UPDATE triage_items SET status=? WHERE id=?", (status, card))
            other = lookup_signal(conn, user, now)
            assert other and other.key != original.key
            assert conn.execute("SELECT status FROM triage_items WHERE id=?", (card,)).fetchone()[0] == status


@pytest.mark.parametrize("cycle,expiry,expected", [
    ("monthly", "2032-01-31", "2032-02-29"),
    ("monthly", "2033-01-31", "2033-02-28"),
    ("quarterly", "2031-11-30", "2032-02-29"),
    ("yearly", "2031-12-15", "2032-12-15"),
    ("yearly", "2032-02-29", "2033-02-28"),
    ("monthly", "2031-12-17", "2032-01-17"),
])
def test_one_renewal_per_displayed_cycle(owner, cycle, expiry, expected):
    path = create(owner, expiry, cycle)
    payload = {"renew": {"billing_cycle": cycle, "expiry_date": expiry}}
    assert owner.patch(path, payload).json()["expiry_date"] == expected
    assert owner.patch(path, payload).status_code == 409
    assert lookup(owner, path)["expiry_date"] == expected


def test_renewal_requires_owner_current_cycle_and_valid_date(owner, app, monkeypatch):
    from server import app as api

    monkeypatch.setattr(api, "_today", lambda user: "2032-01-31")
    path = create(owner, "2030-01-01")
    payload = {"renew": {"billing_cycle": "monthly", "expiry_date": "2030-01-01"}}
    someone = register(app, "another-vault")
    try:
        assert someone.patch(path, payload).status_code == 404
    finally:
        someone.close()
    assert owner.patch(path, {**payload, "renew_days": 4}).status_code == 422
    assert owner.patch(path, payload).json()["expiry_date"] == "2032-02-29"
    payload["renew"]["expiry_date"] = "2032-02-29"
    assert owner.patch(path, {"billing_cycle": "once"}).status_code == 200
    assert owner.patch(path, payload).status_code == 409
    assert lookup(owner, path)["expiry_date"] == "2032-02-29"
    assert owner.patch(create(owner, "9999-12-31"), {"renew_days": 1}).status_code == 422


def test_weekend_does_not_trigger_a_weekday_habit_or_block_daily_one(owner):
    uid = owner.get("/api/state").json()["user"]["id"]
    with db.get_db() as conn:
        conn.execute("UPDATE habits SET active=0 WHERE user_id=?", (uid,))
        user = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    work = owner.post("/api/habits", {"title": "Walk to work", "cadence": "weekdays"}).json()
    sat = datetime(2032, 1, 31, 19)
    with db.get_db() as conn:
        assert heartbeat._rhythm_signal(conn, user, sat) is None
        assert work["id"] in heartbeat._rhythm_signal(conn, user, datetime(2032, 2, 2, 19)).key
    daily = owner.post("/api/habits", {"title": "Stretch"}).json()
    with db.get_db() as conn:
        assert heartbeat._rhythm_signal(conn, user, sat).key == f"habit_evening:{daily['id']}:{sat.date()}"


def test_vault_local_amount_ignores_dates_and_plan_numbers():
    parsed = travel.parse_vault_local("iCloud+ 2TB 订阅 68元/月 下次扣费 2026-08-01")
    assert (parsed["amount"], parsed["currency"], parsed["billing_cycle"]) == (68, "CNY", "monthly")
    plan = travel.parse_vault_local("Annual plan 200 GB USD 9.99 renews 2032-01-13")
    assert (plan["amount"], plan["currency"], plan["billing_cycle"]) == (9.99, "USD", "yearly")
    assert travel.parse_vault_local("Cloud subscription 200 GB 2032-01-13")["amount"] == 0
    assert travel.parse_vault_local("会员 90 元/月")["billing_cycle"] == "monthly"
    assert travel.parse_vault_local("Plan 2032-01-31 USD 12.99, monthly")["amount"] == 12.99
    assert travel.parse_vault_local("会员 ¥20 / ¥30")["amount"] == 0
    bill = travel.parse_vault_local("会员 2032年1月31日到期，68 元/月")
    assert (bill["expiry_date"], bill["billing_cycle"], bill["amount"]) == ("2032-01-31", "monthly", 68)

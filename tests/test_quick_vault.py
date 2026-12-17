"""Vault imports need evidence for dates and charges, and one write per gesture."""
import json

import pytest

from server import db, llm
from test_orbit_api import app, owner

PATH = "/api/pwa/quick-ingest"
SUBSCRIPTION = "Cloud plan AB1234 subscription quarterly USD 28.50\nStart date 2027-01-01\nNext billing date 2027-04-01"
DOCUMENT = "护照号 E37452189\n签发日期 2023-08-12\n有效期至 2033-08-11"
FLAGS = dict(review_expenses=True, review_tasks=True, review_vault=True, review_bookings=True)


@pytest.mark.parametrize("text,name", [
    ("护照号 EA1234567", "护照"), ("海港护照 ZT7890", "海港护照"),
    ("Harbor passport number E37452189", "Harbor passport"), ("ZT7890990 护照", "护照"),
    ("驾驶证号：EA 1234567", "驾驶证"),
])
def test_document_title_keeps_its_name_without_a_placeholder(text, name):
    draft = llm.vault_text_draft(text)
    assert draft["title"] == draft["title_en"] == draft["title_zh"] == name
    assert "[redacted]" in llm._vault_source(text)


def counts():
    with db.get_db() as conn:
        return tuple(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                     for table in ("life_vault", "tasks", "trip_expenses", "creation_receipts"))


@pytest.mark.parametrize("target", ["vault", "auto"])
@pytest.mark.parametrize("text,date", [(SUBSCRIPTION, "2027-04-01"), (DOCUMENT, "2033-08-11"), ("Passport renewal", "")])
def test_import_preview_is_private_and_read_only(owner, text, date, target):
    before = counts()
    result = owner.post(PATH, dict(target=target, text=text, **FLAGS))
    assert result.status_code == 201, result.text
    data = result.json()
    assert data["kind"] == "vault" and data["review_vault"] and "id" not in data
    assert data["draft"]["expiry_date"] == date
    assert "E37452189" not in result.text
    assert counts() == before


@pytest.mark.parametrize("text,key", [
    ("买花", "review_task"),
    ("VISA card · taxi CNY 180.00", "choose_trip"),
    ("酒店入住请携带护照", "review_booking"),
    ("Flight XY1234, bring your passport", "review_booking"),
    ("Visa renewal 2029-04-11", "review_vault"),
])
def test_preview_without_destination_never_writes_to_first_trip(owner, text, key):
    before = counts()
    response = owner.post(PATH, dict(text=text, target="auto", **FLAGS))
    assert response.status_code == 201 and response.json().get(key), response.text
    assert counts() == before


@pytest.mark.parametrize("text", [
    "Passport", "Passport date of issue 2026-12-01", "护照 到期 2031-02-29",
    "Plan subscription next billing date 2032-02-29 USD 20",
    "Monthly subscription next charge 2028-06-30 $20",
])
def test_unattended_shortcut_cannot_commit_guesses(owner, text):
    before = counts()
    write = owner.post(PATH, dict(target="vault", text=text))
    assert write.status_code == 422, write.text
    assert counts() == before


@pytest.mark.parametrize("text", [DOCUMENT, SUBSCRIPTION])
def test_shortcut_retry_does_not_duplicate_replace_or_resurrect(owner, text):
    before = counts()
    body = dict(target="auto", text=text, request_id="quick-vault-retry-001")
    saved = owner.post(PATH, body)
    assert saved.status_code == 201, saved.text
    assert "E37452189" not in saved.text
    saved_id = saved.json()["id"]
    assert owner.post(PATH, body).json()["id"] == saved_id
    assert owner.post(PATH, dict(body, text=text + "\nupdated")).status_code == 409
    assert counts()[0] == before[0] + 1 and counts()[-1] == before[-1] + 1
    item = next(v for v in owner.get("/api/state").json()["life_vault"] if v["id"] == saved_id)
    assert "E37452189" not in str(item)
    if text == SUBSCRIPTION:
        assert (item["amount"], item["currency"], item["billing_cycle"]) == (28.5, "USD", "quarterly")
    assert owner.delete(f"/api/life/vault/{saved_id}").status_code == 200
    assert owner.post(PATH, body).status_code == 409
    assert counts()[0] == before[0]


@pytest.mark.parametrize("text,date,cycle,amount", [
    (SUBSCRIPTION, "2027-04-01", "quarterly", 28.5),
    (DOCUMENT, "2033-08-11", "once", 0),
    ("Passport number E37452189 issued 2027-01-01", "", "once", 0),
    ("Monthly subscription", "", "monthly", 0),
])
def test_check_model_against_source(monkeypatch, owner, text, date, cycle, amount):
    sent = []

    def completion(*args):
        sent.append(args[3])
        wrong = dict(kind="subscription", title_zh="护照号 E37452189", title_en="Passport number E37452189",
                     expiry_date="2027-01-01", billing_cycle="yearly", amount=123, currency="CNY")
        return json.dumps(wrong), dict(model="fixture", prompt_tokens=2, completion_tokens=2)

    monkeypatch.setattr(llm, "feature_config", lambda *args: ({}, "fixture"))
    monkeypatch.setattr(llm, "_chat_completion", completion)
    monkeypatch.setattr(llm, "record_usage", lambda *args, **kwargs: None)
    before = counts()
    response = owner.post("/api/life/vault/parse", dict(text=text))
    assert response.status_code == 200, response.text
    draft = response.json()["draft"]
    assert draft["engine"] == "fixture"
    assert len(sent) == 1 and "E37452189" not in sent[0] and "E37452189" not in response.text
    assert (draft["expiry_date"], draft["billing_cycle"], draft["amount"]) == (date, cycle, amount)
    assert counts() == before

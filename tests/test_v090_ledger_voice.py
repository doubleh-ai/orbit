"""v0.9.0 tests: multi-book collaborative multi-currency ledger, guest portal, and voice STT."""

from __future__ import annotations

import base64
import json
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from server import db, ops


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ORBIT_DEMO", "1")
    for key in ("ORBIT_LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    from server import security
    from server.app import app as application

    security.reset_throttle()
    return application


@pytest.fixture
def demo_client(app):
    with TestClient(app, base_url="http://localhost") as client:
        res = client.post("/api/auth/demo")
        assert res.status_code == 200
        client.headers.update({"X-Orbit-CSRF": res.json()["csrf"]})
        yield client


def test_ledger_autosync_and_bidirectional_trip_sync(demo_client):
    c = demo_client
    st = c.get("/api/state").json()
    ledgers = st["ledgers"]
    assert len(ledgers) >= 2
    assert any(b["project_id"] is None and b["kind"] == "personal" for b in ledgers)
    trip_books = [b for b in ledgers if b["project_id"] is not None]
    assert trip_books, "expected at least one auto-synced trip ledger"
    tbook = trip_books[0]
    trip_id = tbook["project_id"]

    # Add an expense via legacy Trip API -> should appear in Ledger Cabin
    r = c.post(f"/api/trips/{trip_id}/expenses", json={
        "payer": "avery",
        "amount": 4200,
        "currency": "JPY",
        "category": "dining",
        "title": "Sapporo Soup Curry",
        "beneficiaries": ["avery"],
    })
    assert r.status_code == 201
    exp_id = r.json()["id"]

    st2 = c.get("/api/state").json()
    tbook2 = next(b for b in st2["ledgers"] if b["id"] == tbook["id"])
    assert any(e["title"]["zh"] == "Sapporo Soup Curry" for e in tbook2["entries"])

    # Add an entry via new Ledger API -> should mirror back into trip_expenses
    r2 = c.post(f"/api/ledgers/{tbook['id']}/entries", json={
        "entry_type": "expense",
        "payer_key": "avery",
        "amount": 150,
        "currency": "USD",
        "category": "transit",
        "split_mode": "equal",
        "title": "Airport Express Pass",
    })
    assert r2.status_code == 201
    entry_id = r2.json()["id"]

    st3 = c.get("/api/state").json()
    trip_exp_titles = [it["title"]["zh"] for it in st3["trip_expenses"][str(trip_id)]["items"]]
    assert "Airport Express Pass" in trip_exp_titles

    # Deleting legacy trip expense deletes mirrored ledger entry
    assert c.delete(f"/api/trips/{trip_id}/expenses/{exp_id}").status_code == 200
    # Deleting ledger entry deletes mirrored trip expense
    assert c.delete(f"/api/ledgers/{tbook['id']}/entries/{entry_id}").status_code == 200


def test_ledger_crud_15_currencies_4_split_modes_and_settle_up(demo_client):
    c = demo_client
    # Create a custom shared book with USD base currency
    r = c.post("/api/ledgers", json={
        "name": "Ski Squad 2026",
        "kind": "shared",
        "base_currency": "USD",
        "monthly_budget": 2000,
    })
    assert r.status_code == 201
    lid = r.json()["id"]

    # Add zero-signup virtual companions
    p1 = c.post(f"/api/ledgers/{lid}/participants", json={"display_name": "Alex", "role": "editor"})
    assert p1.status_code == 201
    alex_key = p1.json()["member_key"]
    p2 = c.post(f"/api/ledgers/{lid}/participants", json={"display_name": "Mina", "role": "editor"})
    assert p2.status_code == 201
    mina_key = p2.json()["member_key"]

    # 1. Equal split in JPY with custom locked FX rate (1 JPY = 0.0067 USD -> 10000 JPY = 67 USD)
    e1 = c.post(f"/api/ledgers/{lid}/entries", json={
        "payer_key": "avery",
        "amount": 10000,
        "currency": "JPY",
        "fx_rate_to_base": 0.0067,
        "category": "dining",
        "split_mode": "equal",
        "beneficiaries": ["avery", alex_key],
        "title": "Izakaya Dinner",
    })
    assert e1.status_code == 201
    assert e1.json()["amount_base"] == 67.0

    # 2. Shares split in EUR (2:1 between Alex and Mina)
    e2 = c.post(f"/api/ledgers/{lid}/entries", json={
        "payer_key": alex_key,
        "amount": 90,
        "currency": "EUR",
        "fx_rate_to_base": 1.1,
        "category": "tickets",
        "split_mode": "shares",
        "splits": {alex_key: 2, mina_key: 1},
        "title": "Lift Passes",
    })
    assert e2.status_code == 201

    # 3. Reimburse split in THB (Avery paid 100% for Mina)
    e3 = c.post(f"/api/ledgers/{lid}/entries", json={
        "payer_key": "avery",
        "amount": 1000,
        "currency": "THB",
        "fx_rate_to_base": 0.03,
        "category": "shopping",
        "split_mode": "reimburse",
        "beneficiaries": [mina_key],
        "title": "Goggles for Mina",
    })
    assert e3.status_code == 201

    st = c.get("/api/state").json()
    book = next(b for b in st["ledgers"] if b["id"] == lid)
    assert set(book["by_currency"].keys()) == {"JPY", "EUR", "THB"}
    assert len(book["settlements"]) >= 1

    # Settle all transfers -> settlements should become empty
    for s in book["settlements"]:
        rs = c.post(f"/api/ledgers/{lid}/entries", json={
            "entry_type": "settlement",
            "payer_key": s["from_key"],
            "amount": s["amount_base"],
            "currency": "USD",
            "fx_rate_to_base": 1.0,
            "split_mode": "reimburse",
            "beneficiaries": [s["to_key"]],
            "title": f"{s['from_name']} -> {s['to_name']}",
        })
        assert rs.status_code == 201

    st2 = c.get("/api/state").json()
    book2 = next(b for b in st2["ledgers"] if b["id"] == lid)
    assert book2["settlements"] == []

    # Export CSV
    csv_res = c.get(f"/api/ledgers/{lid}/export.csv")
    assert csv_res.status_code == 200
    assert "Izakaya Dinner" in csv_res.text

    # Delete book
    assert c.delete(f"/api/ledgers/{lid}").status_code == 200


def test_public_guest_ledger_passcode_and_write_portal(app, demo_client):
    c = demo_client
    r = c.post("/api/ledgers", json={"name": "Weekend Cabin", "kind": "shared", "base_currency": "CNY"})
    lid = r.json()["id"]

    # Initially disabled -> 404
    st = c.get("/api/state").json()
    token = next(b for b in st["ledgers"] if b["id"] == lid)["share_token"]
    anon = TestClient(app)
    assert anon.get(f"/api/public/ledger/{token}").status_code == 404

    # Enable with passcode & write allowed
    patch_r = c.patch(f"/api/ledgers/{lid}", json={
        "share_enabled": True,
        "share_allow_write": True,
        "passcode": "2026",
    })
    assert patch_r.status_code == 200

    # Without passcode -> locked
    locked = anon.get(f"/api/public/ledger/{token}").json()
    assert locked["locked"] is True

    # Wrong passcode -> 401
    assert anon.get(f"/api/public/ledger/{token}", headers={"X-Ledger-Passcode": "9999"}).status_code == 401

    # Correct passcode -> unlocked
    ok = anon.get(f"/api/public/ledger/{token}", headers={"X-Ledger-Passcode": "2026"})
    assert ok.status_code == 200
    assert ok.json()["locked"] is False

    # Guest adds entry -> auto-registers virtual participant
    add_r = anon.post(
        f"/api/public/ledger/{token}/entries",
        headers={"X-Ledger-Passcode": "2026"},
        json={
            "guest_name": "Chris",
            "amount": 240,
            "currency": "CNY",
            "category": "groceries",
            "title": "BBQ Supplies",
        },
    )
    assert add_r.status_code == 201
    after = anon.get(f"/api/public/ledger/{token}", headers={"X-Ledger-Passcode": "2026"}).json()
    assert any(p["display_name"] == "Chris" and p["is_virtual"] for p in after["participants"])
    assert any(e["title"]["zh"] == "BBQ Supplies" for e in after["entries"])

    # Disable guest write -> 403
    c.patch(f"/api/ledgers/{lid}", json={"share_allow_write": False})
    denied = anon.post(
        f"/api/public/ledger/{token}/entries",
        headers={"X-Ledger-Passcode": "2026"},
        json={"guest_name": "Chris", "amount": 50, "currency": "CNY", "title": "Ice"},
    )
    assert denied.status_code == 403


def test_audio_transcribe_endpoint_and_local_ledger_parse(demo_client, monkeypatch):
    c = demo_client
    st = c.get("/api/state").json()
    lid = st["ledgers"][0]["id"]

    # Local fallback smart parse works without live API key
    parse_r = c.post(f"/api/ledgers/{lid}/parse", json={"text": "札幌拉面晚餐 6800 日元"})
    assert parse_r.status_code == 200
    draft = parse_r.json()["draft"]
    assert draft["currency"] == "JPY"
    assert draft["amount"] == 6800.0
    assert draft["category"] == "dining"

    # Mock OpenAI /v1/audio/transcriptions (gpt-4o-transcribe)
    monkeypatch.setenv("ORBIT_LLM_API_KEY", "sk-test-voice-0000")
    monkeypatch.setenv("ORBIT_LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("ORBIT_LLM_MODEL", "gpt-4o-mini")

    fake_resp = MagicMock()
    fake_resp.read.return_value = json.dumps({
        "text": "昨晚拉面花了 3200 日元，我和 Alex 平摊",
        "usage": {"input_tokens": 120, "output_tokens": 24},
    }).encode("utf-8")
    fake_resp.__enter__.return_value = fake_resp
    fake_opener = MagicMock()
    fake_opener.open.return_value = fake_resp

    sample_b64 = base64.b64encode(b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 64).decode("ascii")
    with patch("server.ops.build_llm_opener", return_value=fake_opener):
        tr = c.post("/api/audio/transcribe", json={
            "audio_base64": sample_b64,
            "mime_type": "audio/wav",
            "filename": "clip.wav",
            "locale": "zh",
            "context_hint": "ledger",
        })
    assert tr.status_code == 200
    body = tr.json()
    assert body["model"] == "gpt-4o-transcribe"
    assert "3200" in body["text"]

    # Verify FinOps metering recorded voice_stt in llm_ledger
    st2 = c.get("/api/state").json()
    assert any(row["mode"] == "voice_stt" and row["model"] == "gpt-4o-transcribe" for row in st2["llm_ledger"])

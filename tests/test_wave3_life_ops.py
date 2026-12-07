import csv
import io
import json
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from server import config, db, ops
from test_orbit_api import app, owner, register
from test_wave1_brain import _mock_live_gateway


@pytest.fixture
def member(app):
    session = register(app, "wave3-member")
    try:
        yield session
    finally:
        session.close()


def result(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def make_trip(session, **fields):
    return result(session.post("/api/projects", {
        "name": "A weekend away", "domain": "trip", "destination": "Kyoto",
        "start_date": "2026-09-18", "end_date": "2026-09-21", **fields,
    }), 201)["id"]


def test_public_trip_pass_is_sanitized_revocable_and_expirable(app, owner, member):
    trip = make_trip(owner, description="Two days of sightseeing · internal@example.test · Budget: USD 19991")
    path = f"/api/trips/{trip}"
    result(owner.post(f"/api/projects/{trip}/members", {"username": "wave3-member"}), 201)
    assert member.post(f"{path}/share").status_code == 403
    result(owner.post(f"{path}/ingest/commit", {
        "kind": "activity", "day_index": 2, "title_zh": "Museum", "start_time": "10:30",
        "meta_en": "Meet at the north entrance · Account number: 98765432",
    }), 201)
    result(owner.post(f"{path}/items", {"kind": "checklist", "title": "Private checklist"}), 201)
    result(owner.post(f"{path}/expenses", {
        "payer": "avery", "title": "Private receipt", "amount": 9977.23, "currency": "USD",
    }), 201)
    link = result(owner.post(f"{path}/share"))
    assert result(owner.post(f"{path}/share")) == link
    assert link["share_path"] == f'/?trip={link["token"]}'
    public = f'/api/public/trip/{link["token"]}'
    with TestClient(app) as guest:
        assert guest.post(f"{path}/share").status_code == 401
        response = guest.get(public)
        payload = result(response)
        assert response.headers["cache-control"] == "no-store"
        assert set(payload) == {"trip", "items"}
        assert set(payload["trip"]) == {"title", "destination", "start_date", "end_date", "status", "summary"}
        item, = payload["items"]
        assert set(item) == {"title", "kind", "date", "time", "location", "notes"}
        assert (item["title"]["en"], item["date"], item["time"]) == ("Museum", "2026-09-19", "10:30")
        assert item["notes"]["en"] == "Meet at the north entrance"
        for sensitive in (
            "internal@example.test", "19991", "9977.23", "Private receipt", "Private checklist", "98765432",
        ):
            assert sensitive not in response.text
        assert member.delete(f"{path}/share").status_code == 403
        result(owner.delete(f"{path}/share"))
        assert guest.get(public).status_code == 404
        fresh = result(owner.post(f"{path}/share"))
        assert fresh["token"] != link["token"]
        with db.get_db() as conn:
            conn.execute("UPDATE trip_shares SET expires_at='2000-01-01T00:00:00+00:00' WHERE token=?", (fresh["token"],))
        assert guest.get(f'/api/public/trip/{fresh["token"]}').status_code == 404


def test_smart_packing_deduplication_and_expense_csv(owner, member):
    trip_id = make_trip(owner)
    trip = f"/api/trips/{trip_id}"
    generate = f"{trip}/packing/generate"
    assert member.post(generate).status_code == 404
    existing = result(owner.post(f"{trip}/items", {"kind": "checklist", "title": "  SOCKS  "}), 201)
    result(owner.patch(f'/api/trips/items/{existing["id"]}', {"checked": True}))
    first = result(owner.post(generate))
    assert first["added"] >= 8
    assert {row["packing_category"] for row in first["items"]} >= {"essentials", "clothing", "tech", "weather"}
    socks = [row for row in first["items"] if row["title"]["en"].casefold() == "socks"]
    assert len(socks) == 1 and socks[0]["checked"]
    assert next(row for row in first["items"] if row["title"]["en"] == "Underwear")["meta"]["en"] == "×4"
    assert result(owner.post(generate)) == {"items": first["items"], "added": 0}

    result(owner.post(f"/api/projects/{trip_id}/members", {"username": "wave3-member"}), 201)
    expense = result(owner.post(f"{trip}/expenses", {
        "title": 'Dinner, "north room"', "payer": "wave3-member", "amount": 12.75, "category": "dining", "currency": "EUR",
    }), 201)
    row_path = f'{trip}/expenses/{expense["id"]}'
    assert member.delete(row_path).status_code == 404
    response = owner.get(f"{trip}/expenses.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    header, row = csv.reader(io.StringIO(response.text))
    assert header == ["Date", "Category", "Title", "Amount", "Currency"]
    assert date.fromisoformat(row[0])
    assert row[1:] == ["dining", 'Dinner, "north room"', "12.75", "EUR"]
    result(owner.delete(row_path))
    assert owner.delete(row_path).status_code == 404
    assert list(csv.reader(io.StringIO(owner.get(f"{trip}/expenses.csv").text))) == [header]


@pytest.mark.parametrize("budget_available", [True, False])
def test_smart_packing_gateway_and_budget(owner, monkeypatch, budget_available):
    trip = make_trip(owner)
    mock = _mock_live_gateway(monkeypatch, json.dumps(
        [{"title_zh": "晾衣绳", "title_en": "Travel clothesline", "category": "clothing", "quantity": 2}],
    ))
    if not budget_available:
        uid = result(owner.get("/api/me"))["user"]["id"]
        with db.get_db() as conn:
            conn.execute("UPDATE personal_agents SET monthly_budget_cny=1 WHERE user_id=? AND slug='roam'", (uid,))
            conn.execute(
                "INSERT INTO llm_ledger(user_id,agent_slug,model,cost_cny,created_at) VALUES(?, 'roam', 'fixture', 1, unixepoch())",
                (uid,),
            )
    packed = result(owner.post(f"/api/trips/{trip}/packing/generate"))
    assert bool(mock.requests) == budget_available
    assert any(row["title"]["en"] == "Travel clothesline" for row in packed["items"]) == budget_available
    assert packed["added"] > 0


def test_habits_crud_window_and_streaks(app, owner, member, monkeypatch):
    from server import app as orbit_app

    today = date(2026, 9, 21)  # Monday, so weekdays can cross a weekend at the edge of the matrix.
    monkeypatch.setattr(orbit_app, "_today", lambda _user: today.isoformat())
    habit = result(member.post("/api/habits", {"title": "Morning walk"}), 201)
    url = f'/api/habits/{habit["id"]}'
    assert (habit["cadence"], habit["target_per_week"], habit["logs"]) == ("daily", 7, [])
    assert owner.patch(url, {"active": False}).status_code == 404
    assert owner.post(f"{url}/toggle", {"log_date": today.isoformat()}).status_code == 404
    for days_ago in range(18, -1, -1):
        updated = result(member.post(f"{url}/toggle", {"log_date": (today - timedelta(days=days_ago)).isoformat()}))
    assert len(updated["logs"]) == 14
    assert (updated["current_streak"], updated["longest_streak"]) == (19, 19)
    updated = result(member.post(f"{url}/toggle", {"log_date": (today - timedelta(days=1)).isoformat()}))
    assert (updated["current_streak"], updated["longest_streak"]) == (1, 17)
    updated = result(member.patch(url, {"title": "Walk before work", "cadence": "weekdays", "target_per_week": 4}))
    assert (updated["current_streak"], updated["longest_streak"]) == (13, 13)
    assert member.post(f"{url}/toggle", {"log_date": "2026-02-30"}).status_code == 422
    assert member.post(f"{url}/toggle", {"log_date": "2026-09-22"}).status_code == 422
    assert result(member.patch(url, {"active": False}))["active"] == 0
    assert member.post(f"{url}/toggle", {"log_date": today.isoformat()}).status_code == 422
    assert result(member.patch(url, {"active": True}))["active"] == 1
    assert result(member.get("/api/state"))["habits"] == result(member.get("/api/habits"))["habits"]
    result(member.delete(url))
    assert result(member.get("/api/habits")) == {"habits": []}
    with db.get_db() as conn:
        assert conn.execute("SELECT 1 FROM habit_logs WHERE habit_id=?", (habit["id"],)).fetchone() is None


def test_journal_crud_shutdown_upsert_and_demo_backfill(owner, member):
    seeded = result(owner.get("/api/state"))
    assert len(seeded["habits"]) == 3
    assert all(10 <= len(habit["logs"]) <= 14 for habit in seeded["habits"])
    assert {entry["source"] for entry in seeded["journal_entries"]} == {"manual", "shutdown"}
    owner.start(owner.c.post("/api/auth/demo"))
    backfilled = result(owner.get("/api/state"))
    assert backfilled["habits"] == seeded["habits"]
    assert backfilled["journal_entries"] == seeded["journal_entries"]

    entry = result(member.post("/api/journal", {"title": "Quiet morning", "body": "Cleared my desk", "mood": "focused"}), 201)
    entry_path = f'/api/journal/{entry["id"]}'
    assert entry["source"] == "manual"
    assert owner.delete(entry_path).status_code == 404
    assert result(member.patch(entry_path, {"body": "Cleared my inbox", "mood": "energized"}))["mood"] == "energized"
    result(member.post("/api/rituals/shutdown", {"note": "   ", "roll_unfinished": False, "enable_dnd": False}))
    assert result(member.get("/api/journal"))["journal_entries"][0]["id"] == entry["id"]
    result(member.post("/api/rituals/shutdown", {"note": "Finished the outline"}))
    first = next(row for row in result(member.get("/api/journal"))["journal_entries"] if row["source"] == "shutdown")
    result(member.post("/api/rituals/shutdown", {"note": "Sent the outline for review"}))
    state = result(member.get("/api/state"))
    shutdown, = [row for row in state["journal_entries"] if row["source"] == "shutdown"]
    assert (shutdown["id"], shutdown["entry_date"], shutdown["body"]) == (first["id"], state["today"], "Sent the outline for review")
    result(member.delete(entry_path))
    assert result(member.get("/api/journal"))["journal_entries"] == [shutdown]


def test_export_is_complete_and_user_scoped(app, owner, member):
    shared = make_trip(owner, name="Shared owner's itinerary")
    result(owner.post(f"/api/projects/{shared}/members", {"username": "wave3-member"}), 201)
    result(member.post(f"/api/trips/{shared}/items", {"kind": "checklist", "title": "Personal travel plug"}), 201)
    result(member.post(f"/api/trips/{shared}/expenses", {"title": "Personal train seat", "payer": "avery", "amount": 23}), 201)
    result(owner.post(f"/api/trips/{shared}/expenses", {"title": "Other owner's seat", "payer": "wave3-member", "amount": 51}), 201)
    result(member.post("/api/journal", {"body": "Private entry from export owner"}), 201)
    result(owner.post("/api/journal", {"body": "Other user's private entry"}), 201)
    habit = result(member.post("/api/habits", {"title": "Read a chapter"}), 201)
    today = result(member.get("/api/state"))["today"]
    result(member.post(f'/api/habits/{habit["id"]}/toggle', {"log_date": today}))
    response = member.get("/api/me/export.json")
    payload = result(response)
    assert response.headers["content-disposition"] == f'attachment; filename="orbit-export-{today}.json"'
    assert set(payload) >= {
        "profile", "projects", "tasks", "task_subtasks", "task_comments", "schedule_blocks", "focus_sessions", "trips",
        "trip_items", "trip_expenses", "trip_packing", "vault_items", "habits", "habit_logs", "journal_entries",
        "memories", "autopilot_runs", "exported_at",
    }
    assert payload["profile"]["username"] == "wave3-member"
    assert "password_hash" not in payload["profile"] and "ics_token" not in payload["profile"]
    assert all(row["owner_id"] == payload["profile"]["id"] for row in payload["projects"] + payload["tasks"])
    assert [row["title_en"] for row in payload["trip_packing"]] == ["Personal travel plug"]
    assert [row["title_en"] for row in payload["trip_expenses"]] == ["Personal train seat"]
    assert [row["habit_id"] for row in payload["habit_logs"]] == [habit["id"]]
    assert [row["body"] for row in payload["journal_entries"]] == ["Private entry from export owner"]
    for foreign_value in ("Shared owner's itinerary", "Other user's private entry", "Other owner's seat"):
        assert foreign_value not in response.text
    with TestClient(app) as guest:
        assert guest.get("/api/me/export.json").status_code == 401


def test_ops_audit_and_snapshot_rolling_vault(owner, member, tmp_path, monkeypatch):
    token = "fixture-ops-token"
    monkeypatch.setenv("ORBIT_OPS_TOKEN", token)
    ops_headers = {"X-Orbit-Ops-Token": token, "X-Orbit-Ops-Principal": "fixture-operator"}
    action_headers = {**ops_headers, "X-Orbit-Ops-Action": "1"}
    client = owner.c
    assert client.get("/api/ops/audit").status_code == 403
    assert client.post("/api/ops/snapshots", headers=ops_headers).status_code == 403
    result(client.post("/api/ops/registration", headers=action_headers, json={"registration_mode": "invite_only"}))
    result(client.post("/api/ops/test-llm", headers=action_headers))
    key = "fixture-private-model-key"
    result(client.post("/api/ops/llm", headers=action_headers, json={"llm_model": "fixture-model", "llm_api_key": key}))
    invite = result(client.post("/api/ops/invites", headers=action_headers, json={"label": "Guest"}), 201)
    result(client.delete(f'/api/ops/invites/{invite["code"]}', headers=action_headers))
    member_id = result(member.get("/api/me"))["user"]["id"]
    result(client.patch(f"/api/ops/users/{member_id}", headers=action_headers, json={"is_owner": True}))
    result(client.patch(f"/api/ops/users/{member_id}", headers=action_headers, json={"is_active": False}))

    created = []
    vault = "/api/ops/snapshots"
    for i in range(9):
        snapshots = result(client.post(vault, headers=action_headers), 201)["snapshots"]
        assert len(snapshots) == min(i + 1, 7)
        created.append(snapshots[0]["name"])
    assert len(set(created)) == 9
    snapshots = result(client.get(vault, headers=ops_headers))["snapshots"]
    assert [row["name"] for row in snapshots] == created[-7:][::-1]
    assert all(re.fullmatch(r"orbit-snapshot-\d{8}-\d{6}\.db", row["name"]) for row in snapshots)
    assert len(list((config.db_path().parent / "snapshots").glob("*.db"))) == 7
    assert client.get(f"{vault}/{created[0]}", headers=ops_headers).status_code == 404
    symlink = "orbit-snapshot-20000101-000000.db"
    (config.db_path().parent / "snapshots" / symlink).symlink_to(config.db_path())
    for name in ("%2e%2e%2Forbit.db", symlink):
        assert client.get(f"{vault}/{name}", headers=ops_headers).status_code == 404
        assert client.delete(f"{vault}/{name}", headers=action_headers).status_code == 404
    downloaded = client.get(f"{vault}/{created[-1]}", headers=ops_headers)
    assert downloaded.status_code == 200 and f'filename="{created[-1]}"' in downloaded.headers["content-disposition"]
    assert len(downloaded.content) == snapshots[0]["size_bytes"]
    copy = tmp_path / "downloaded.db"
    copy.write_bytes(downloaded.content)
    with closing(sqlite3.connect(copy)) as restored:
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert restored.execute("SELECT COUNT(*) FROM habits").fetchone() == (3,)
        assert ops.get_setting(restored, "llm_model") == "fixture-model"
    assert len(result(client.delete(f"{vault}/{created[-1]}", headers=action_headers))["snapshots"]) == 6
    assert client.get(f"{vault}/{created[-1]}", headers=ops_headers).status_code == 404
    audit = client.get("/api/ops/audit?limit=50", headers=ops_headers)
    entries = result(audit)["entries"]
    actions = [row["action"] for row in entries]
    assert actions[0] == "snapshot_delete" and actions.count("snapshot_create") == 9
    assert set(actions) >= {
        "llm_config_update", "llm_test", "registration_mode_update", "invite_create", "invite_revoke",
        "user_role_update", "user_disable",
    }
    assert all(row["actor"] == "fixture-operator" for row in entries)
    assert key not in audit.text and invite["code"] not in audit.text
    assert result(client.get("/api/ops/audit?limit=2", headers=ops_headers))["entries"] == entries[:2]

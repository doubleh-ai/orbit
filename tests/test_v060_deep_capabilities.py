"""Regression & capability tests for Orbit v0.6.0 (Waves A, B, C, D)."""

from __future__ import annotations

import json
import time
from datetime import date, timedelta

import pytest
from test_orbit_api import Session, app, morning_calendar, owner, register  # noqa: F401


def test_wave_a_transfer_radar_missing_stay_and_no_kyoto_leak(owner):
    start = (date.today() + timedelta(days=5)).isoformat()
    end = (date.today() + timedelta(days=9)).isoformat()
    trip_id = owner.post("/api/projects", {
        "name": "Hokkaido Winter",
        "domain": "trip",
        "destination": "北海道",
        "timezone": "Asia/Tokyo",
        "start_date": start,
        "end_date": end,
    }).json()["id"]

    # Two same-day flights with cross-airport swap NRT -> HND in 150 min (<240m)
    r1 = owner.post(f"/api/trips/{trip_id}/ingest/commit", {
        "kind": "transit", "day_index": 1, "badge": "CA925",
        "title_zh": "北京首都 PEK → 东京成田 NRT", "title_en": "Beijing PEK → Tokyo Narita NRT",
        "start_time": "08:00", "end_time": "12:00",
        "origin_tz": "Asia/Shanghai", "dest_tz": "Asia/Tokyo",
    })
    assert r1.status_code == 201, r1.text
    r2 = owner.post(f"/api/trips/{trip_id}/ingest/commit", {
        "kind": "transit", "day_index": 1, "badge": "NH65",
        "title_zh": "东京羽田 HND → 札幌新千岁 CTS", "title_en": "Tokyo Haneda HND → Sapporo CTS",
        "start_time": "14:30", "end_time": "16:05",
        "origin_tz": "Asia/Tokyo", "dest_tz": "Asia/Tokyo",
    })
    assert r2.status_code == 201, r2.text

    radar = owner.get(f"/api/trips/{trip_id}/radar").json()
    kinds = {al["kind"] for al in radar["alerts"]}
    assert "cross_airport_transfer" in kinds
    assert "missing_stay" in kinds
    assert "锦市场" not in json.dumps(radar, ensure_ascii=False)

    # Export .ics itinerary
    ics_resp = owner.get(f"/api/trips/{trip_id}/itinerary.ics")
    assert ics_resp.status_code == 200
    assert "BEGIN:VCALENDAR" in ics_resp.text
    assert "CA925" in ics_resp.text
    assert "NH65" in ics_resp.text


def test_wave_a_expenses_beneficiaries_and_receipt_parse(app, owner):
    peer = register(app, "peer_split")
    try:
        state = owner.get("/api/state").json()
        trip = next(p for p in state["projects"] if p["domain"] == "trip")
        owner.post(f"/api/projects/{trip['id']}/members", {"username": "peer_split", "role": "editor"})

        # Add expense split only for peer_split (100% owed by peer_split to owner)
        res = owner.post(f"/api/trips/{trip['id']}/expenses", {
            "payer": state["user"]["username"],
            "amount": 200,
            "currency": "CNY",
            "category": "shopping",
            "title": "Souvenir gift",
            "beneficiaries": ["peer_split"],
        })
        assert res.status_code == 201

        st2 = owner.get("/api/state").json()
        summary = st2["trip_expenses"][str(trip["id"])]
        assert any(it["title"]["zh"] == "Souvenir gift" and it["beneficiaries"] == ["peer_split"] for it in summary["items"])

        # Receipt local parse fallback
        parsed = owner.post(f"/api/trips/{trip['id']}/expenses/parse", {
            "text": "一兰拉面 札幌店 JPY 2480 晚餐",
        })
        assert parsed.status_code == 200
        draft = parsed.json()["draft"]
        assert draft["amount"] == 2480
        assert draft["currency"] == "JPY"
    finally:
        peer.close()


def test_wave_b_copilot_crud_actions_and_undo(owner):
    from server import agent_brain, db as db_mod, heartbeat

    st = owner.get("/api/state").json()
    uid = st["user"]["id"]
    trip = next(p for p in st["projects"] if p["domain"] == "trip")
    task = next(t for t in st["tasks"] if t["status"] != "done")
    vault = st["life_vault"][0]
    habit_id = owner.post("/api/habits", {"title": "Morning stretch", "cadence": "daily", "target_per_week": 7}).json()["id"]
    ti_id = owner.post(f"/api/trips/{trip['id']}/ingest/commit", {
        "kind": "activity", "day_index": 1, "title_zh": "Otaru Canal Walk", "title_en": "Otaru Canal Walk",
        "start_time": "10:00", "end_time": "11:30",
    }).json()["id"]
    blk_id = owner.post("/api/schedule/blocks", {
        "title": "Temp Block", "start": "16:00", "end": "16:45", "date": st["today"],
    }).json()["id"]

    candidates = [
        {"type": "update_task", "task_id": task["id"], "priority": "p1", "estimate_min": 90},
        {"type": "update_trip_item", "item_id": ti_id, "title": "Otaru Canal Evening", "start_time": "17:00"},
        {"type": "add_trip_expense", "trip_id": trip["id"], "title": "LeTAO Cake", "amount": 1800, "currency": "JPY", "category": "dining"},
        {"type": "toggle_habit", "habit_id": habit_id, "done": True},
        {"type": "update_vault_item", "item_id": vault["id"], "amount": 68, "currency": "CNY", "billing_cycle": "monthly"},
        {"type": "delete_trip_item", "item_id": ti_id},
        {"type": "delete_block", "block_id": blk_id},
    ]

    with db_mod.get_db() as conn:
        plan = agent_brain.run_chat_plan(conn, uid, "navi", "autopilot", "zh", task["project_id"], candidates, None)
    assert all(r["status"] == "applied" for r in plan["results"]), plan["results"]

    # Undo all 7 runs in reverse chronological order
    runs = owner.get("/api/state").json()["autopilot_runs"][:7]
    for run_item in runs:
        u = owner.post(f"/api/agents/runs/{run_item['id']}/undo")
        assert u.status_code == 200, u.text

    # Verify deleted block & trip item were restored
    st_after = owner.get("/api/state").json()
    assert any(b["title"]["zh"] == "Temp Block" for b in st_after["schedule"])
    assert any(it["title"]["zh"] == "Otaru Canal Walk" for it in st_after["trip_items"])


def test_wave_b_vault_subscriptions_and_seat_model_override(owner):
    st = owner.get("/api/state").json()
    # Add subscription with monthly cost
    r = owner.post("/api/life/vault", {
        "kind": "subscription", "title": "iCloud+ 2TB",
        "expiry_date": st["today"], "amount": 68, "currency": "CNY", "billing_cycle": "monthly",
    })
    assert r.status_code == 201
    vid = r.json()["id"]

    parsed = owner.post("/api/life/vault/parse", {"text": "iCloud+ 2TB 订阅 68元/月 下次扣费 2026-08-01"})
    assert parsed.status_code == 200
    assert parsed.json()["draft"]["kind"] == "subscription"

    st2 = owner.get("/api/state").json()
    item = next(v for v in st2["life_vault"] if v["id"] == vid)
    assert item["monthly_cny"] == 68.0
    assert item["billing_cycle"] == "monthly"

    # Per-seat model override + budget
    agent = st2["agents"][0]
    p = owner.patch(f"/api/agents/{agent['id']}", {"primary_model": "gpt-5.4", "monthly_budget_cny": 25})
    assert p.status_code == 200
    st3 = owner.get("/api/state").json()
    updated_agent = next(a for a in st3["agents"] if a["id"] == agent["id"])
    assert updated_agent["primary_model"] == "gpt-5.4"
    assert updated_agent["monthly_budget_cny"] == 25.0


def test_wave_c_reflow_dry_run_persistent_ics_and_weekly_report(owner, morning_calendar):
    st = owner.get("/api/state").json()
    today = st["today"]
    # Create an overlapping meeting + focus block
    b1 = owner.post("/api/schedule/blocks", {"title": "Deep Work A", "start": "10:00", "end": "11:00", "date": today})
    assert b1.status_code == 201, b1.text
    b2 = owner.post("/api/schedule/blocks", {"title": "Client Call", "start": "10:15", "end": "10:45", "date": today})
    assert b2.status_code == 201, b2.text
    from server import db as db_mod
    with db_mod.get_db() as conn:
        conn.execute("UPDATE schedule_blocks SET kind='meeting' WHERE id=?", (b2.json()["id"],))
        conn.execute("UPDATE schedule_blocks SET conflict=1 WHERE id=?", (b1.json()["id"],))

    dry = owner.post("/api/schedule/reflow?dry_run=true").json()
    assert dry["dry_run"] is True
    assert len(dry["changes"]) >= 1
    # Verify block did NOT move during dry_run
    st_mid = owner.get("/api/state").json()
    dw = next(b for b in st_mid["schedule"] if b["title"]["zh"] == "Deep Work A")
    assert dw["start"] == "10:00"

    # Persistent ICS UID upsert + CANCELLED deletion + SSRF rejection
    ymd = today.replace("-", "")
    ics_v1 = (
        "BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:evt-v060-1@example.com\n"
        f"DTSTART:{ymd}T150000Z\nDTEND:{ymd}T153000Z\nSUMMARY:Board Sync v1\nEND:VEVENT\nEND:VCALENDAR"
    )
    s1 = owner.post("/api/schedule/ics-sync", {"label": "WorkCal", "raw_ics": ics_v1})
    assert s1.status_code == 200
    sub_id = s1.json()["subscription_id"]
    assert s1.json()["imported"] == 1

    ics_v2 = (
        "BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:evt-v060-1@example.com\n"
        f"DTSTART:{ymd}T150000Z\nDTEND:{ymd}T153000Z\nSUMMARY:Board Sync v2\nSTATUS:CANCELLED\nEND:VEVENT\nEND:VCALENDAR"
    )
    s2 = owner.post("/api/schedule/ics-sync", {"label": "WorkCal", "raw_ics": ics_v2})
    assert s2.status_code == 200
    assert s2.json()["removed"] == 1

    # SSRF guard rejects loopback
    ssrf = owner.post("/api/schedule/ics-sync", {"label": "Bad", "url": "http://127.0.0.1:8080/cal.ics"})
    assert ssrf.status_code == 422

    # Delete subscription
    assert owner.delete(f"/api/schedule/ics-subscriptions/{sub_id}").status_code == 200

    # Actual focus rollup + Forge weekly report
    task = st["tasks"][0]
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    f_res = owner.post("/api/schedule/focus-sessions", {
        "title": task["title"]["zh"], "planned_min": 45, "actual_min": 40,
        "status": "completed", "task_id": task["id"], "started_at": now_iso, "ended_at": now_iso,
    })
    assert f_res.status_code == 201
    st_f = owner.get("/api/state").json()
    task_after = next(t for t in st_f["tasks"] if t["id"] == task["id"])
    assert task_after["actual_focus_min"] >= 40

    rep = owner.post("/api/work/weekly-report", {"days": 7})
    assert rep.status_code == 200
    assert rep.json()["stats"]["focus_min"] >= 40
    assert "markdown" in rep.json()["report"]


def test_weekly_report_matches_selected_work_scope(owner):
    from server import seed
    from server.db import get_db

    uid = owner.get("/api/me").json()["user"]["id"]
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with get_db() as db:
        pid = seed.add_project(db, uid, "scope", "Scope", "Scope", "", "", "")
        task = seed.add_task(db, pid, "Scoped", "Scoped", "in_progress")
        personal = seed.add_task(db, pid, "Personal", "Personal", "in_progress")
        db.execute("UPDATE tasks SET project_id=NULL WHERE id=?", (personal,))
        trip = seed.add_project(db, uid, "trip-scope", "Trip", "Trip", "", "", "", domain="trip")
        seed.add_task(db, trip, "Private trip", "Private trip", "in_progress")
    for tid, minutes in [(task, 11), (personal, 24)]:
        owner.post("/api/schedule/focus-sessions", {
            "title": "Focus", "planned_min": 25, "actual_min": minutes, "status": "completed",
            "task_id": tid, "started_at": now, "ended_at": now,
        }).raise_for_status()
    path = "/api/work/weekly-report"
    single = owner.post(path, {"project_id": pid}).json()["stats"]
    assert single["focus_min"] == 11 and single["active_count"] == 1
    private = owner.post(path, {"unassigned_only": True}).json()["stats"]
    assert private["focus_min"] == 24
    assert any("Personal" in title for title in private["active_titles"])
    assert all("Scoped" not in title for title in private["active_titles"])
    combined = owner.post(path, {}).json()["stats"]
    assert combined["focus_min"] >= 35
    assert all("Private trip" not in title for title in combined["active_titles"])
    assert owner.post(path, {"project_id": pid, "unassigned_only": True}).status_code == 422
    assert owner.post(path, {"project_id": trip}).status_code == 404


def test_wave_d_proactive_signals_and_live_prism_sync(owner, monkeypatch):
    # Production mode (ORBIT_DEMO=0) prism sync must NOT inject fake CPI/cotton cards
    monkeypatch.setenv("ORBIT_DEMO", "0")
    res = owner.post("/api/bridge/prism/sync")
    assert res.status_code == 200
    body = res.json()
    assert body["mode"] == "live_webhook"
    assert body["created"] == []

    # Trigger Forge duty on a stalled in-progress task
    from server import db as db_mod
    st = owner.get("/api/state").json()
    task = next(t for t in st["tasks"] if t["status"] != "done")
    with db_mod.get_db() as conn:
        conn.execute(
            "UPDATE tasks SET status='in_progress', updated_at=? WHERE id=?",
            (int(time.time()) - 5 * 86400, task["id"]),
        )
    duty = owner.post("/api/agents/run-duty", {"agent_key": "forge"})
    assert duty.status_code == 200
    assert len(duty.json()["runs"]) >= 1

"""Tests for v0.10.0: Flagship Work Cabin, Milestones, Health Updates, Public Project Portal, and Universal 30-day Trash."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient


def _client_and_csrf(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ORBIT_DEMO", "1")
    for key in ("ORBIT_LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    from server import security
    from server.app import app as application

    security.reset_throttle()
    client = TestClient(application, base_url="http://localhost")
    client.__enter__()
    r = client.post("/api/auth/demo")
    assert r.status_code == 200, r.text
    csrf = r.json()["csrf"]
    return client, {"X-Orbit-CSRF": csrf}


def test_work_milestones_health_and_public_portal(tmp_path, monkeypatch):
    client, hdr = _client_and_csrf(tmp_path, monkeypatch)
    try:
        # Create a work project
        pr = client.post("/api/projects", json={"name": "Q4 Platform Launch", "summary": "Flagship rollout", "domain": "work"}, headers=hdr)
        assert pr.status_code in (200, 201), pr.text
        pid = pr.json()["id"]

        # Create a milestone (including description to verify full UI payload)
        ms = client.post(
            f"/api/projects/{pid}/milestones",
            json={"title": "Beta Cut", "description": "Core API + E2E ready", "target_date": "2026-12-20"},
            headers=hdr,
        )
        assert ms.status_code in (200, 201), ms.text
        ms_id = ms.json()["id"]

        # Create 2 tasks linked to the milestone (1 done, 1 backlog)
        t1 = client.post("/api/tasks", json={"project_id": pid, "title": "API Freeze", "milestone_id": ms_id}, headers=hdr)
        assert t1.status_code in (200, 201), t1.text
        t1_patch = client.patch(f"/api/tasks/{t1.json()['id']}", json={"status": "done"}, headers=hdr)
        assert t1_patch.status_code == 200, t1_patch.text
        t2 = client.post("/api/tasks", json={"project_id": pid, "title": "Backlog Polish", "milestone_id": ms_id}, headers=hdr)
        assert t2.status_code in (200, 201), t2.text

        # Post a health update
        up = client.post(f"/api/projects/{pid}/updates", json={"health": "at_risk", "body": "Waiting on perf benchmark"}, headers=hdr)
        assert up.status_code in (200, 201), up.text

        # Verify /api/state reflects enriched milestones, health, and updates
        st = client.get("/api/state").json()
        proj = next(p for p in st["projects"] if p["id"] == pid)
        assert proj["health"] == "at_risk"
        assert len(proj["milestones"]) == 1
        assert proj["milestones"][0]["pct"] == 50
        assert len(proj["updates"]) >= 1

        # Enable public share portal with passcode and hide backlog
        sh = client.put(
            f"/api/projects/{pid}/share",
            json={"enabled": True, "passcode": "orbit2026", "show_backlog": False, "show_metrics": True},
            headers=hdr,
        )
        assert sh.status_code == 200, sh.text
        token = sh.json()["token"]
        assert token

        # Unauthenticated fetch without passcode -> locked=True
        pub1 = client.get(f"/api/public/project/{token}")
        assert pub1.status_code == 200
        assert pub1.json()["locked"] is True

        # Wrong passcode -> 401
        pub_bad = client.get(f"/api/public/project/{token}", headers={"X-Orbit-Project-Code": "wrong"})
        assert pub_bad.status_code == 401

        # Correct passcode -> full payload with backlog hidden
        pub_ok = client.get(f"/api/public/project/{token}", headers={"X-Orbit-Project-Code": "orbit2026"})
        assert pub_ok.status_code == 200
        body = pub_ok.json()
        assert not body.get("locked")
        assert body["project"]["health"] == "at_risk"
        assert body["metrics"]["completion_pct"] == 50
        assert len(body["tasks"]) == 1
        assert body["tasks"][0]["status"] == "done"
    finally:
        client.__exit__(None, None, None)


def test_universal_trash_archive_restore_and_retention(tmp_path, monkeypatch):
    client, hdr = _client_and_csrf(tmp_path, monkeypatch)
    try:
        # Create project + task, then delete task -> archived in trash
        pr = client.post("/api/projects", json={"name": "Trash Test Proj", "domain": "work"}, headers=hdr)
        pid = pr.json()["id"]
        tk = client.post("/api/tasks", json={"project_id": pid, "title": "Recoverable Task"}, headers=hdr)
        tid = tk.json()["id"]

        del_tk = client.delete(f"/api/tasks/{tid}", headers=hdr)
        assert del_tk.status_code == 200, del_tk.text
        trash_id = del_tk.json()["trash_id"]
        assert trash_id > 0

        # List trash -> contains the task
        tr = client.get("/api/trash?cabin=work")
        assert tr.status_code == 200
        assert any(item["id"] == trash_id and item["entity_kind"] == "task" for item in tr.json()["items"])

        # Restore task from trash -> back in state
        res = client.post(f"/api/trash/{trash_id}/restore", headers=hdr)
        assert res.status_code == 200, res.text
        st = client.get("/api/state").json()
        assert any(t["title"]["zh"] == "Recoverable Task" for t in st["tasks"])

        # Delete project -> archived in trash, then restore project
        del_pr = client.delete(f"/api/projects/{pid}", headers=hdr)
        assert del_pr.status_code == 200, del_pr.text
        pr_trash_id = del_pr.json()["trash_id"]
        res_pr = client.post(f"/api/trash/{pr_trash_id}/restore", headers=hdr)
        assert res_pr.status_code == 200, res_pr.text
        st2 = client.get("/api/state").json()
        assert any(p["name"]["zh"] == "Trash Test Proj" for p in st2["projects"])

        # Retention setting update (7, 14, 30, 90)
        ret = client.patch("/api/trash/settings", json={"retention_days": 14}, headers=hdr)
        assert ret.status_code == 200
        assert ret.json()["retention_days"] == 14

        # Test auto-expiry purge on expired trash rows
        tk2 = client.post("/api/tasks", json={"project_id": pid, "title": "Expiring Task"}, headers=hdr).json()["id"]
        del_tk2 = client.delete(f"/api/tasks/{tk2}", headers=hdr).json()["trash_id"]
        past = int((datetime.now(timezone.utc) - timedelta(days=1)).timestamp())
        con = sqlite3.connect(tmp_path / "orbit.db")
        con.execute("UPDATE trash_items SET purge_after=? WHERE id=?", (past, del_tk2))
        con.commit()
        con.close()
        tr_after = client.get("/api/trash").json()
        assert not any(item["id"] == del_tk2 for item in tr_after["items"])

        # Preferences: minimal_tone
        pref = client.patch("/api/me/preferences", json={"minimal_tone": "stone"}, headers=hdr)
        assert pref.status_code == 200
        assert client.get("/api/state").json()["user"]["minimal_tone"] == "stone"
    finally:
        client.__exit__(None, None, None)

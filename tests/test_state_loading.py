"""Initial workspace snapshot, scoped reads and bounded ledger details."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from fastapi.encoders import jsonable_encoder

from server import app, db, followups, ledger, seed
from test_v0171_coop_fixes import _setup


def test_state_uses_current_memberships_and_preserves_private_scope_checks(tmp_path, monkeypatch):
    owner, guest, trip = _setup(tmp_path, monkeypatch)
    owner_book = next(b["id"] for b in owner.get("/api/state").json()["ledgers"] if not b["project_id"])
    with db.get_db() as conn:
        maya, jo = [conn.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()[0]
                    for name in ("mayademo", "jodemo")]
        secret = seed.add_project(conn, maya, "private", "个人任务", "Private", "", "", "")
        work = seed.add_project(conn, maya, "review", "评审", "Review", "", "", "", [(jo, "editor")])
        private_leg = seed.add_trip_item(conn, trip, "transit", "航班", "Flight", travelers_json='["mayademo"]')
        seed.add_triage(conn, jo, "pulse", "navi", "notice", "shared", "shared", pid=work)
        seed.add_triage(conn, jo, "pulse", "navi", "notice", "private", "private", pid=secret)
        for text, scope in [
            ("visible", {}), ("different-project", {"scope_project": secret}),
            ("private-book", {"ledger_id": owner_book}),
            ("different-passenger", {"flight_lookup": {"trip_id": trip, "item_id": private_leg}}),
        ]:
            app._say(conn, jo, work, "router", "navi", text, text, meta=scope)
    data = guest.get(f"/api/state?project_id={trip}").json()
    assert secret not in {p["id"] for p in data["projects"]}
    assert [p["username"] for p in next(p for p in data["projects"] if p["id"] == work)["members"]] == [
        "mayademo", "jodemo"]
    assert [m["content"]["zh"] for m in data["messages"]] == ["visible"]
    assert [t["title"]["zh"] for t in data["triage"] if t["project_id"] in (work, secret)] == ["shared"]
    with db.get_db() as conn:
        conn.execute("DELETE FROM project_members WHERE user_id=? AND project_id=?", (jo, work))
    refreshed = guest.get("/api/state").json()
    assert not refreshed["messages"]
    assert not any(row["project_id"] == work for row in refreshed["triage"])
    assert guest.get(f"/api/state?project_id={work}").status_code == 404


def test_open_proposal_before_chat_preview_still_obeys_membership_and_status(tmp_path, monkeypatch):
    owner, guest, trip = _setup(tmp_path, monkeypatch)
    uid = guest.get("/api/state").json()["user"]["id"]
    with db.get_db() as conn:
        app._say(conn, uid, trip, "router", "navi", "待处理", "Open",
                 {"kind": "structured_plan", "queued": [{"action": {"type": "create_task", "title": "Task"}}]})
        message = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        for _ in range(62):
            app._say(conn, uid, trip, "router", "navi", "已读", "Read")

    def plans(client):
        data = client.get("/api/state").json()
        assert message not in {m["id"] for m in data["messages"]}
        return {p["message_id"] for p in data["followups"] if p["kind"] == "plan"}

    assert plans(guest) == {message}
    assert not plans(owner)
    with db.get_db() as conn:
        conn.execute("UPDATE agent_messages SET action_state='applied' WHERE id=?", (message,))
    assert not plans(guest)
    with db.get_db() as conn:
        conn.execute("UPDATE agent_messages SET action_state='' WHERE id=?", (message,))
        conn.execute("DELETE FROM project_members WHERE user_id=? AND project_id=?", (uid, trip))
    assert not plans(guest)


def test_preview_matches_full_ledger_across_refunds_and_preserves_edit_versions(tmp_path, monkeypatch):
    owner, _, trip = _setup(tmp_path, monkeypatch)
    state = owner.get("/api/state").json()
    uid = state["user"]["id"]
    lid = next(b["id"] for b in state["ledgers"] if b["project_id"] == trip)
    with db.get_db() as conn:
        original = conn.execute(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,currency,fx_rate_to_base,"
            "title_zh,title_en,spent_date,created_at) VALUES(?,'mayademo',.03,.22,'USD',7.3,'原单','Original','2024-01-01',1)",
            (lid,),
        ).lastrowid
        conn.execute(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,spent_date,created_at,stage)"
            " VALUES(?,'mayademo',3,3,'预估','Estimate','2024-01-02',2,'estimate')", (lid,),
        )
        conn.executemany(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,spent_date,created_at)"
            " VALUES(?,'mayademo',1,1,'餐饮','Lunch','2024-02-01',?)", ((lid, i) for i in range(204)),
        )
        conn.executemany(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,currency,fx_rate_to_base,"
            "title_zh,title_en,spent_date,created_at,refund_of) VALUES(?,'mayademo',-.01,?,'USD',7.3,'退款','Refund','2024-03-01',1,?)",
            ((lid, amount, original) for amount in (-.07, -.07, -.08)),
        )
        full = app._ledger_summary(conn, ledger.member_book(conn, lid, uid), uid, state["today"])
    assert len(full["entries"]) == 209
    full["entries"] = [e for i, e in enumerate(full["entries"])
                       if i < 200 or e["stage"] != "posted" or e["allocation_pending"]]
    current = next(b for b in owner.get("/api/state").json()["ledgers"] if b["id"] == lid)
    assert current == full
    assert len(current["entries"]) == 201
    assert owner.get(f"/api/ledgers/{lid}/entries/{original}").json()["version"]


def test_state_json_keeps_previous_encoding_and_counts_only_own_completed_focus(tmp_path, monkeypatch):
    owner, guest, trip = _setup(tmp_path, monkeypatch)
    with db.get_db() as conn:
        users = {row["username"]: dict(row) for row in conn.execute("SELECT * FROM users")}
        task = seed.add_task(conn, trip, "核对", "Review")
        for i, (actor, status, minutes) in enumerate([
            ("mayademo", "completed", 11), ("mayademo", "cancelled", 29), ("jodemo", "completed", 17)
        ]):
            conn.execute("INSERT INTO focus_sessions(id,user_id,task_id,title,status,actual_min,started_at,ended_at,created_at)"
                         " VALUES(?,?,?,'Review',?,?,'2025-01-01T08:00:00Z','2025-01-01T08:25:00Z','2025-01-01T08:00:00Z')",
                         (f"session-{i}", users[actor]["id"], task, status, minutes))
    for actor, minutes in [(owner, 11), (guest, 17)]:
        data = actor.get("/api/state").json()
        assert next(row for row in data["tasks"] if row["id"] == task)["actual_focus_min"] == minutes
    snapshot = app._state_snapshot(None, None, {"user": users["mayademo"]})
    monkeypatch.setattr(app, "_state_snapshot", lambda *args: snapshot)
    assert owner.get("/api/state").json() == json.loads(json.dumps(jsonable_encoder(snapshot)))


def test_warm_snapshot_releases_writer_but_not_its_consistent_view(tmp_path, monkeypatch):
    _, guest, trip = _setup(tmp_path, monkeypatch)
    before = guest.get("/api/state").json()
    uid = before["user"]["id"]
    original = app._user_ledgers_state
    revision = before["revision"]

    def edit_during_read(reader, actor, day):
        with db.get_db() as writer:
            writer.execute("PRAGMA busy_timeout=0")
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("UPDATE users SET display_name='Updated' WHERE id=?", (uid,))
            writer.execute("DELETE FROM project_members WHERE user_id=? AND project_id=?", (uid, trip))
        app.bump()
        return original(reader, actor, day)

    with monkeypatch.context() as patch:
        patch.setattr(app, "_user_ledgers_state", edit_during_read)
        snapshot = guest.get("/api/state").json()
    assert snapshot["revision"] == revision
    assert snapshot["user"]["display_name"] == before["user"]["display_name"]
    assert trip in {p["id"] for p in snapshot["projects"]}
    assert trip in {b["project_id"] for b in snapshot["ledgers"]}

    latest = guest.get("/api/state").json()
    assert latest["revision"] > revision
    assert latest["user"]["display_name"] == "Updated"
    assert trip not in {p["id"] for p in latest["projects"]}
    assert trip not in {b["project_id"] for b in latest["ledgers"]}


def test_state_rechecks_session_if_revoked_while_waiting(tmp_path, monkeypatch):
    owner, guest, _ = _setup(tmp_path, monkeypatch)
    uid = owner.get("/api/me").json()["user"]["id"]
    snapshot = app._state_snapshot

    def sign_out(*args):
        with db.get_db() as writer:
            writer.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        return snapshot(*args)

    monkeypatch.setattr(app, "_state_snapshot", sign_out)
    assert owner.get("/api/state").status_code == 401
    assert guest.get("/api/state").is_success


def test_state_retires_stale_followups_and_their_notifications_atomically(tmp_path, monkeypatch):
    owner, _, trip = _setup(tmp_path, monkeypatch)
    uid = owner.get("/api/state").json()["user"]["id"]
    with db.get_db() as conn:
        task = seed.add_task(conn, trip, "已完成", "Finished", status="done")
        notice = seed.add_triage(conn, uid, "action", "navi", "followup", "已完成", "Finished", pid=trip)
        label = {"zh": "核对", "en": "Check"}
        payload = {"title": label, "detail": label}
        check = followups.create(conn, uid, None, "", "check", "navi", {**payload, "project": trip, "task": task})
        conn.execute("UPDATE assistant_followups SET notified=? WHERE id=?", (notice, check))
        expired = followups.create(conn, uid, None, "", "relief", "navi", {**payload, "day": "2000-01-01"})

    def statuses():
        with db.get_db() as conn:
            return (conn.execute("SELECT status FROM triage_items WHERE id=?", (notice,)).fetchone()[0],
                    [tuple(r) for r in conn.execute(
                        "SELECT id,status,version FROM assistant_followups WHERE id IN (?,?) ORDER BY id", (check, expired)
                    )])

    assert owner.get("/api/state?project_id=999999").status_code == 404
    assert statuses() == ("pending", [(check, "waiting", 1), (expired, "waiting", 1)])
    for _ in range(2):
        state = owner.get("/api/state").json()
        assert not any(t["id"] == notice for t in state["triage"])
        assert not any(f["id"] in (check, expired) and f["status"] == "waiting" for f in state["followups"])
        assert statuses() == ("dismissed", [(check, "done", 2), (expired, "cancelled", 2)])


def test_state_backfills_missing_work_tokens_only_for_owners(tmp_path, monkeypatch):
    owner, guest, _ = _setup(tmp_path, monkeypatch)
    uid = owner.get("/api/state").json()["user"]["id"]
    other = guest.get("/api/state").json()["user"]["id"]
    with db.get_db() as conn:
        visible = seed.add_project(conn, uid, "shared", "评审", "Review", "", "", "", [(other, "viewer")])
        private = seed.add_project(conn, uid, "internal", "内部", "Internal", "", "", "")
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(guest.get, ["/api/state"] * 2))
    for reply in replies:
        assert "share" not in next(p for p in reply.json()["projects"] if p["id"] == visible)
    with db.get_db() as conn:
        assert not conn.execute("SELECT share_token FROM projects WHERE id=?", (visible,)).fetchone()[0]
        assert not conn.execute("SELECT share_token FROM projects WHERE id=?", (private,)).fetchone()[0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        shares = [next(p["share"] for p in r.json()["projects"] if p["id"] == visible)
                  for r in pool.map(owner.get, ["/api/state"] * 2)]
    assert shares[0] == shares[1] and shares[0]["token"] and not shares[0]["enabled"]


def test_other_account_can_refresh_while_a_large_summary_is_running(tmp_path, monkeypatch):
    owner, guest, _ = _setup(tmp_path, monkeypatch)
    before = owner.get("/api/state").json()
    other = guest.get("/api/state").json()
    lid = next(b["id"] for b in before["ledgers"] if b["project_id"] is None)
    with db.get_db() as conn:
        conn.executemany(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,spent_date,created_at)"
            " VALUES(?,'mayademo',1,1,'餐饮','Lunch','2024-02-01',?)", ((lid, i) for i in range(400)),
        )
    entered, resume = Event(), Event()
    original = ledger.summarize_ledger

    def pause_summary(row, *args, **kwargs):
        if row["id"] == lid:
            entered.set()
            assert resume.wait(10)
        return original(row, *args, **kwargs)

    monkeypatch.setattr(ledger, "summarize_ledger", pause_summary)
    with ThreadPoolExecutor(max_workers=2) as workers:
        slow = workers.submit(owner.get, "/api/state")
        try:
            assert entered.wait(5)
            response = workers.submit(guest.get, "/api/state").result(timeout=4)
            assert response.json()["user"]["id"] == other["user"]["id"]
            assert lid not in {book["id"] for book in response.json()["ledgers"]}
        finally:
            resume.set()
        assert slow.result(timeout=5).is_success


def test_concurrent_first_refresh_repairs_legacy_data_once_and_rolls_back_on_failure(tmp_path, monkeypatch):
    owner, _, trip = _setup(tmp_path, monkeypatch)
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        conn.execute("DELETE FROM ledgers WHERE owner_id=?", (uid,))
        conn.execute("DELETE FROM user_delegation_settings WHERE user_id=?", (uid,))
        conn.execute("DELETE FROM user_friend_links WHERE user_id=?", (uid,))
        expense = seed.add_trip_expense(conn, trip, "mayademo", 10, "CNY", "other", "门票", "Entry")
        notice = seed.add_triage(conn, uid, "pulse", "navi", "notice", "提醒", "Reminder", pid=trip)
        conn.execute("UPDATE triage_items SET status='snoozed',wake_at=1 WHERE id=?", (notice,))

    assert owner.get("/api/state?project_id=999999").status_code == 404
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM ledgers WHERE owner_id=?", (uid,)).fetchone()
        assert conn.execute("SELECT status FROM triage_items WHERE id=?", (notice,)).fetchone()[0] == "snoozed"

    with ThreadPoolExecutor(max_workers=3) as pool:
        replies = list(pool.map(owner.get, ["/api/state"] * 3))
    assert all(response.is_success for response in replies)
    states = [response.json() for response in replies]
    for state in states:
        assert [t["id"] for t in state["triage"]].count(notice) == 1
        assert len([b for b in state["ledgers"] if b["project_id"] is None]) == 1
        project_books = [b for b in state["ledgers"] if b["project_id"] == trip]
        assert len(project_books) == 1 and len(project_books[0]["entries"]) == 1
        assert state["connections"]["friend_link"] == states[0]["connections"]["friend_link"]
        assert state["delegation"]["settings"] == states[0]["delegation"]["settings"]
    with db.get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM ledger_entries WHERE source_trip_expense_id=?", (expense,)).fetchone()[0] == 1


def test_ledger_window_keeps_exact_balances_and_all_editable_exceptions(tmp_path, monkeypatch):
    owner, guest, trip = _setup(tmp_path, monkeypatch)
    state = owner.get("/api/state").json()
    lid = next(b["id"] for b in state["ledgers"] if b["project_id"] == trip)
    with db.get_db() as conn:
        def add(title, *, amount=3.01, category="dining", party="jodemo", **extra):
            values = dict(ledger_id=lid, payer_key="mayademo", amount=amount, amount_base=amount,
                          category=category, title_zh=title, title_en=title, spent_date="2025-02-01",
                          beneficiaries_json=json.dumps([party]), created_at=1, note=title + " note")
            values.update(extra)
            columns = ",".join(values)
            placeholders = ",".join("?" * len(values))
            conn.execute(f"INSERT INTO ledger_entries ({columns}) VALUES ({placeholders})", list(values.values()))

        add("Historical", party="former", amount=2.05, split_mode="shares",
            splits_json='{"mayademo":1,"former":2}', currency="USD", fx_rate_to_base=7, amount_base=14.35)
        add("Itemized", items_json='[{"category":"transport","amount":1.00}]')
        add("Paid", amount=1.25, entry_type="settlement")
        add("Pending", allocation_pending=1, category="other")
        add("Open", amount=4.75, stage="itemizing", items_json='[{"category":"transport","amount":1.50}]')
        add("Estimate", stage="estimate")
        add("Recent", amount=1.23)
    for actor in owner, guest:
        uid = actor.get("/api/me").json()["user"]["id"]
        with db.get_db() as conn:
            row = ledger.member_book(conn, lid, uid)
            full = app._ledger_summary(conn, row, uid, "2025-02-03")
            preview = app._ledger_summary(conn, row, uid, "2025-02-03", preview_limit=1)
        assert preview["by_category"] == {"dining": 20.84, "transport": 2.5, "other": 3.01}
        assert preview["month_total_base"] == preview["total_base"] == 26.35
        assert preview["pending_base"] == preview["estimated_base"] == 3.01
        assert preview["posted_count"] == 6  # Includes settlement and pending, never the estimate.
        former = next(p for p in preview["participants"] if p["member_key"] == "former")
        assert former["historical"] and former["owed_base"] == 9.57
        assert [e["title"]["en"] for e in preview["entries"]] == ["Recent", "Estimate", "Open", "Pending"]
        assert preview == {**full, "entries": full["entries"][:4]}


def test_contact_timezones_reused_per_response_and_refreshed_across_dst(tmp_path, monkeypatch):
    from datetime import UTC, datetime
    from server import connections, timezones

    owner, _, _ = _setup(tmp_path, monkeypatch)
    uid = owner.get("/api/state").json()["user"]["id"]
    eastern = "America/New_York"
    called = []
    original = timezones.tz_snapshot

    def snapshot(zone, now):
        called.append(zone)
        return original(zone, now)

    monkeypatch.setattr(timezones, "tz_snapshot", snapshot)
    with db.get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        conn.executemany("INSERT INTO network_contacts(owner_id,display_name,timezone,created_at,updated_at) "
                         "VALUES(?,?,?,1,1)", [(uid, "A", eastern), (uid, "B", eastern), (uid, "C", "obsolete")])
        for hour, expected in ((6, "01:00"), (7, "03:00")):
            now = datetime(2026, 3, 8, hour, tzinfo=UTC)
            data = connections.build_connections_state(conn, user, now)
            zones = {row["display_name"]: row["timezone"] for row in data["external_contacts"]}
            assert zones["A"] == zones["B"] == original(eastern, now)
            assert zones["A"]["local_time"] == expected
            assert zones["C"]["tz"] == "Asia/Shanghai"
    assert called.count(eastern) == 2

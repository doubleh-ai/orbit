"""Reminder lifecycle before opening Today. All accounts and delivery targets are local."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from server import db as db_mod, followups, heartbeat, notify, seed
from test_trip_notifications import add_user, database as database, instant


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("Unexpected outbound delivery")

    monkeypatch.setattr("server.notification_http.post", reject)
    monkeypatch.setattr(notify.webpush, "deliver_subscription_push", reject)


def check(db, uid, at=1, **source):
    title = {"zh": "私有交接", "en": "Private handover"}
    payload = dict(title=title, detail=title, choices=[], **source)
    return followups.create(db, uid, None, "", "check", "navi", payload, at)


def row(db, fid):
    return db.execute("SELECT * FROM assistant_followups WHERE id=?", (fid,)).fetchone()


def test_quiet_digest_materializes_due_once_and_rechecks_before_summary_without_opening_today():
    with db_mod.get_db() as db:
        uid = add_user(db, "amy")
        db.execute("UPDATE users SET quiet_hours='07:00-09:00' WHERE id=?", (uid,))
        user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
        pid = seed.add_project(db, uid, "work", "工作", "Work", "", "", "")
        task = seed.add_task(db, pid, "交接", "Hand over")
        at = int(instant("08:10").timestamp())
        check(db, uid, at, summary_only=True)
        fid = check(db, uid, at, project=pid, task=task)
        assert not notify._pending_count(db, uid, instant("08:09"))
        for _ in range(2):
            report = notify.build_morning_briefing(db, user, force=False, now=instant("08:10"))
            assert report["held"] and "1 pending" in report["title"]["en"]
        assert db.execute("SELECT count(*) FROM triage_items WHERE kind='followup'").fetchone()[0] == 1
        db.execute("UPDATE tasks SET status='done' WHERE id=?", (task,))
        notify.flush_holds(db, user, instant("09:05"))
        assert row(db, fid)["status"] == "done"
        assert not notify._pending_count(db, uid, instant("09:10"))
        assert not db.execute("SELECT 1 FROM triage_items WHERE status='pending'").fetchone()
        assert not db.execute("SELECT 1 FROM direct_notification_queue").fetchone()


@pytest.mark.parametrize("reason", ["done", "lost-access", "deleted", "cancelled", "paused", "rescheduled"])
def test_stale_snoozes_are_retired_before_wake_and_restored_copies_do_not_return(reason):
    with db_mod.get_db() as db:
        uid, peer = add_user(db, "amy"), add_user(db, "ben")
        pid = seed.add_project(db, peer, "work", "工作", "Work", "", "", "", members=[(uid, "editor")])
        task = seed.add_task(db, pid, "交接", "Hand over")
        fid = check(db, uid, project=pid, task=task)
        check(db, peer)
        assert followups.due(db)
        old = row(db, fid)
        notice = old["notified"]
        db.execute("UPDATE triage_items SET status='snoozed',wake_at=1,focus_after=1,missed=1 WHERE id=?", (notice,))
        if reason == "done":
            db.execute("UPDATE tasks SET status='done' WHERE id=?", (task,))
        elif reason == "lost-access":
            db.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (pid, uid))
        elif reason == "deleted":
            db.execute("DELETE FROM assistant_followups WHERE id=?", (fid,))
        else:
            if reason == "rescheduled":
                followups.postpone(db, old, json.loads(old["payload"]), 1)
                assert followups.due(db, uid)
                assert row(db, fid)["notified"] != notice
            else:
                followups.update(db, old, json.loads(old["payload"]), status=reason)
            # A trash restore may revive a card belonging to an older version.
            db.execute("UPDATE triage_items SET status='pending' WHERE id=?", (notice,))
        heartbeat.wake_due_items(db, uid)
        assert tuple(db.execute("SELECT status,wake_at,focus_after,missed FROM triage_items WHERE id=?",
                                (notice,)).fetchone()) == ("dismissed", None, None, 0)
        assert notify._pending_count(db, uid) == int(reason == "rescheduled")
        assert notify._pending_count(db, peer) == 1


def test_badge_rechecks_private_task_ownership_and_changed_vault_before_today():
    with db_mod.get_db() as db:
        uid, peer = add_user(db, "amy"), add_user(db, "ben")
        task = db.execute(
            "INSERT INTO tasks(owner_id,title_zh,title_en,created_at,updated_at) VALUES(?,'交接','Task',1,1)",
            (peer,),
        ).lastrowid
        private = check(db, uid, task=task, project=None)
        check(db, peer, task=task, project=None)
        vault = seed.add_vault_item(db, uid, "document", "证件", "Document", "2030-12-31")
        document = check(db, uid, vault_id=vault, expiry="2030-12-31")
        assert notify._pending_count(db, uid) == 1
        assert row(db, private)["status"] == "cancelled"
        assert row(db, document)["notified"]

    with db_mod.get_db() as db:
        db.execute("UPDATE life_vault SET expiry_date='2040-12-31' WHERE id=?", (vault,))
    with db_mod.get_db() as db:
        assert notify._pending_count(db, uid) == 0
        assert row(db, document)["status"] == "cancelled"
        assert notify._pending_count(db, peer) == 1


def test_parallel_delivery_and_badge_preserve_independent_checks_and_explicit_snooze():
    with db_mod.get_db() as db:
        uid = add_user(db, "amy")
        first = check(db, uid)
        check(db, uid)

    def deliver(i):
        with db_mod.get_db() as db:
            return followups.due(db) if i % 2 else notify._pending_count(db, uid)

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(deliver, range(6)))[::2] == [2, 2, 2]
    with db_mod.get_db() as db:
        assert not followups.due(db, uid)
        assert not db.in_transaction
        assert db.execute("SELECT count(*) FROM triage_items").fetchone()[0] == 2
        db.execute("UPDATE triage_items SET status='snoozed',wake_at=unixepoch()+600 WHERE id=?",
                   (row(db, first)["notified"],))
        seed.add_triage(db, uid, "action", "navi", "followup", "副本", "Replay", payload={"followup_id": first})
        assert notify._pending_count(db, uid) == 1
        assert [r[0] for r in db.execute("SELECT status FROM triage_items ORDER BY id")] == [
            "snoozed", "pending", "dismissed",
        ]

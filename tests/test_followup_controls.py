"""Today, inbox and chat must agree on a single versioned follow-up."""
import time

import pytest

from server import db, followups
from test_assistant_journeys import send, state
from test_orbit_api import app, owner, register  # noqa: F401
from test_private_followups import work_page


def change(owner, row, choice, code=200, **fields):
    reply = owner.post(f"/api/followups/{row['id']}", {"version": row["version"], "choice": choice, **fields})
    assert reply.status_code == code, reply.text
    return reply.json()


def pending(owner):
    send(owner, "帮我跟进酒店退款")
    with db.get_db() as conn:
        conn.execute("UPDATE assistant_followups SET check_at=1")
        assert followups.due(conn)
        notice = conn.execute("SELECT notified FROM assistant_followups").fetchone()[0]
    return state(owner)["followups"][0], f"/api/triage/{notice}/decide"


def test_pause_requires_explicit_time_to_resume_and_cannot_restart_after_stop(owner, app):
    item, notice = pending(owner)
    saved = change(owner, item, "edit", note="核对凭证")
    paused = change(owner, saved, "pause")
    assert paused["status"] == "paused" and not paused["choices"] and not paused["check_at"]
    assert paused["note"] == "核对凭证" and "暂停" in paused["description"]["zh"]
    assert owner.post(notice, {"action": "approve"}).status_code == 404
    send(owner, "帮我跟进酒店退款")
    assert state(owner)["followups"] == [paused]
    later = int(time.time()) + 7200
    change(owner, saved, "cancel", 409)
    change(owner, paused, "tomorrow", 409)
    change(owner, paused, "edit", 409, check_at=later)
    change(owner, paused, "resume", 422)
    change(owner, paused, "resume", 422, check_at=1)
    change(owner, paused, "resume", 422, check_at=later + 366 * 86400)
    change(owner, paused, "resume", 409, timezone="Europe/Paris", check_at=later)
    peer = register(app, "elsewhere")
    try:
        change(peer, paused, "cancel", 404)
    finally:
        peer.close()
    resumed = change(owner, paused, "resume", check_at=later, timezone=state(owner)["user"]["home_timezone"])
    assert resumed["status"] == "waiting" and resumed["check_at"] == later and resumed["note"] == saved["note"]
    assert "下次核对" in resumed["detail"]["zh"] and "下次核对" not in resumed["description"]["zh"]
    stopped = change(owner, change(owner, resumed, "pause"), "cancel")
    assert stopped["status"] == "cancelled" and not stopped["check_at"]
    change(owner, stopped, "resume", 409, check_at=later)
    assert state(owner)["followups"] == [stopped]


@pytest.mark.parametrize("snooze", [True, False])
def test_note_changes_do_not_topple_due_or_deferred_notice(owner, snooze):
    initial, notice = pending(owner)
    if snooze:
        assert owner.post(notice, {"action": "snooze", "snooze_minutes": 60}).status_code == 200
        change(owner, initial, "pause", 409)
    item, = state(owner)["followups"]
    edited = change(owner, item, "edit", note="  核对附件  ")
    assert edited["note"] == "核对附件"
    cleared = change(owner, edited, "edit", note="")
    assert not cleared["note"] and "核对附件" not in cleared["detail"]["zh"]
    with db.get_db() as conn:
        row = conn.execute("SELECT t.* FROM assistant_followups f JOIN triage_items t ON t.id=f.notified").fetchone()
        assert row["status"] == ("snoozed" if snooze else "pending")
        assert bool(row["wake_at"]) == snooze
    if snooze:
        next_check = int(time.time()) + 7200
        result = change(owner, cleared, "edit", check_at=next_check)
        assert result["check_at"] == next_check
        assert owner.post(notice, {"action": "approve"}).status_code == 404
    else:
        assert owner.post(notice, {"action": "approve"}).status_code == 200
        # Do not open Today in between. Immediate stale edits must also fail.
        change(owner, cleared, "tomorrow", 409)
        done, = state(owner)["followups"]
        assert done["status"] == "done" and not done["choices"]


def test_chat_reports_pause_and_snooze_without_rescheduling(owner):
    initial, notice = pending(owner)
    wake_at = int(time.time()) + 3600
    assert owner.post(notice, {"action": "snooze", "wake_at": wake_at}).status_code == 200
    deferred, = state(owner)["followups"]
    assert deferred["id"] == initial["id"]
    reply = send(owner, "你在跟进什么？")["content"]["zh"]
    assert "酒店退款" in reply and "稍后提醒" in reply
    assert state(owner)["followups"] == [deferred]
    paused = change(owner, deferred, "pause")
    reply = send(owner, "你在跟进什么？")["content"]["zh"]
    assert "酒店退款" in reply and "暂停" in reply and "稍后提醒" not in reply
    assert state(owner)["followups"] == [paused]


def test_closed_task_invalidates_pause_without_intermediate_page_load(owner):
    page = work_page(owner)
    send(owner, "帮我跟进这个任务", **page)
    item, = state(owner)["followups"]
    paused = change(owner, item, "pause")
    with db.get_db() as conn:
        conn.execute("UPDATE tasks SET status='done' WHERE id=?", (page["page_context"]["task_id"],))
    change(owner, paused, "resume", 409, check_at=int(time.time()) + 60)
    completed, = state(owner)["followups"]
    assert completed["status"] == "done" and not completed["check_at"]
    assert state(owner)["followups"] == [completed]

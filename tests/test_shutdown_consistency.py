"""Evening shutdown must use one local date, setting and journal snapshot."""
from datetime import date, timedelta

import pytest

from server import db, seed
from test_orbit_api import app as app, owner as owner


URL = "/api/rituals/shutdown"


def reflection(owner, day):
    return next(row for row in owner.get("/api/journal").json()["journal_entries"]
                if row["source"] == "shutdown" and row["entry_date"] == day)


def test_daily_record_stays_editable_beyond_recent_journal_window(owner):
    assert owner.post(URL, {"note": "Keep this", "roll_unfinished": False}).status_code == 200
    state = owner.get("/api/state").json()
    uid = state["user"]["id"]
    entry = reflection(owner, state["today"])
    with db.get_db() as conn:
        conn.executemany(
            "INSERT INTO journal_entries(id,user_id,entry_date,body,created_at,updated_at) VALUES (?,?,?,?,'z','z')",
            [(f"more{i}", uid, state["today"], "Another note") for i in range(32)],
        )
    records = owner.get("/api/state").json()["journal_entries"]
    assert len(records) == 31 and records[-1] == entry


def test_shutdown_keeps_current_settings_and_edits_the_life_entry_in_place(owner):
    day = owner.get("/api/state").json()["today"]
    settings = {"focus_dnd": False, "quiet_hours": "22:15-08:30"}
    assert owner.patch("/api/me/preferences", settings).status_code == 200
    draft = {"roll_unfinished": False, "expected_date": day, "expected_note_version": None, "note": "Draft"}
    assert owner.post(URL, draft).json()["focus_dnd"] is False
    entry = reflection(owner, day)
    assert owner.patch(f"/api/journal/{entry['id']}", {"title": "Review", "mood": "calm"}).status_code == 200
    edited = reflection(owner, day)
    draft.update(expected_note_version=edited["version"], note="Long reflection " * 20, enable_dnd=True)
    assert owner.post(URL, draft).json()["focus_dnd"] is True
    updated = reflection(owner, day)
    assert (updated["id"], updated["title"], updated["mood"]) == (entry["id"], "Review", "calm")
    assert updated["body"] == draft["note"].strip()
    state = owner.get("/api/state").json()
    assert state["user"]["quiet_hours"] == settings["quiet_hours"]
    assert all("Long reflection" not in str(item["title"]) for item in state["triage"] if item["kind"] == "shutdown")


@pytest.mark.parametrize("change", ["create", "edit", "delete", "midnight"])
def test_stale_shutdown_changes_nothing(owner, change):
    state = owner.get("/api/state").json()
    day, uid = state["today"], state["user"]["id"]
    draft = {"enable_dnd": False, "expected_date": day, "expected_note_version": None, "note": "Older draft"}
    assert owner.post(URL, {"note": "First version", "roll_unfinished": False, "enable_dnd": True}).status_code == 200
    entry = reflection(owner, day)
    if change != "create":
        draft["expected_note_version"] = entry["version"]
    if change == "edit":
        assert owner.patch(f"/api/journal/{entry['id']}", {"body": "Edited in Life"}).status_code == 200
    if change == "delete":
        assert owner.delete(f"/api/journal/{entry['id']}").status_code == 200
    if change == "midnight":
        draft["expected_date"] = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    before = owner.get("/api/journal").json()
    with db.get_db() as conn:
        block = seed.add_block(conn, uid, day, "14:00", "14:30", "专注", "Focus", "human", "focus")
        conn.execute("UPDATE schedule_blocks SET conflict=1 WHERE id=?", (block,))
        query = "SELECT count(*) FROM triage_items WHERE user_id=? AND kind='shutdown'"
        count = conn.execute(query, (uid,)).fetchone()[0]
    assert owner.post(URL, draft).status_code == 412
    assert owner.get("/api/journal").json() == before
    with db.get_db() as conn:
        assert conn.execute(query, (uid,)).fetchone()[0] == count
        assert conn.execute("SELECT focus_dnd FROM users WHERE id=?", (uid,)).fetchone()[0] == 1
        assert conn.execute("SELECT date FROM schedule_blocks WHERE id=?", (block,)).fetchone()[0] == day

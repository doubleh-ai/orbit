"""Recheck the principal and destination after parsing, before writing a quick import."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from server import app, config, db as db_mod
from test_trip_notifications import add_trip, add_user, database as database


@pytest.fixture
def desk(monkeypatch):
    with db_mod.get_db() as db:
        uid = add_user(db, "traveler", push=False)
        host = add_user(db, "host", push=False)
        trip = add_trip(db, host, uid)
        token = app._get_or_create_ingest_token(db, uid)
        db.execute("INSERT INTO sessions VALUES(?,?,?,unixepoch()+3600,1)",
                   (app.token_hash("session"), uid, "csrf"))
    shortcut = SimpleNamespace(headers={"authorization": f"Bearer {token}"})
    browser = SimpleNamespace(method="POST", cookies={config.SESSION_COOKIE: "session"},
                              headers={config.CSRF_HEADER: "csrf"})
    monkeypatch.setattr(app, "_parse_trip_file_or_text", lambda *a, **kw: (
        [{"kind": "activity", "day_index": 1, "title_zh": "Visit"}], None, "",
    ))
    return uid, trip, shortcut, browser


def untouched():
    with db_mod.get_db() as db:
        for table in ("tasks", "trip_expenses", "ledger_entries", "life_vault", "trip_items", "trip_documents",
                      "notification_holds", "notification_logs"):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone(), table


def test_session_must_still_belong_to_original_writer(desk, monkeypatch):
    uid, _, _, browser = desk

    def classify(*args):
        with db_mod.get_db() as db:
            db.execute("UPDATE sessions SET user_id=(SELECT id FROM users WHERE username='host') WHERE user_id=?", (uid,))
        return "task"

    monkeypatch.setattr(app, "_detect_quick_ingest_target", classify)
    with pytest.raises(HTTPException) as error:
        app.pwa_quick_ingest(app.QuickIngestReq(text="Call back"), browser)
    assert error.value.status_code == 409
    untouched()


def test_authenticated_browser_task_remains_private(desk):
    uid, _, _, browser = desk
    result = app.pwa_quick_ingest(app.QuickIngestReq(target="task", text="Call back"), browser)
    with db_mod.get_db() as db:
        row = db.execute("SELECT owner_id, project_id, title_zh FROM tasks WHERE id=?", (result["id"],)).fetchone()
        assert tuple(row) == (uid, None, "Call back")


@pytest.mark.parametrize("target", ["booking", "expense", "vault", "task"])
@pytest.mark.parametrize("change", ["token", "session", "disabled"])
def test_writer_can_be_revoked_after_initial_authentication(desk, monkeypatch, target, change):
    uid, trip, shortcut, browser = desk

    def classify(*args):
        # Another tab or administrator makes a change while the import is open.
        with db_mod.get_db() as db:
            if change == "token":
                app._get_or_create_ingest_token(db, uid, rotate=True)
            elif change == "session":
                db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
            else:
                db.execute("UPDATE users SET is_active=0 WHERE id=?", (uid,))
        return target

    monkeypatch.setattr(app, "_detect_quick_ingest_target", classify)
    body = app.QuickIngestReq(text="Dinner JPY 2400", trip_id=trip if target in ("expense", "booking") else None)
    with pytest.raises(HTTPException) as error:
        app.pwa_quick_ingest(body, browser if change == "session" else shortcut)
    assert error.value.status_code == 401
    untouched()


@pytest.mark.parametrize("target", ["booking", "expense"])
@pytest.mark.parametrize("change,status", [
    ("removed", 404), ("viewer", 403), ("timezone", 412), ("start_date", 412), ("end_date", 412),
])
def test_stale_trip_must_not_write_or_reroute(desk, monkeypatch, target, change, status):
    uid, trip, shortcut, _ = desk
    with db_mod.get_db() as db:
        add_trip(db, uid)  # Another writable trip must not become a fallback.

    def classify(*args):
        with db_mod.get_db() as db:
            if change == "removed":
                db.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (trip, uid))
            elif change == "viewer":
                db.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?", (trip, uid))
            else:
                value = "UTC" if change == "timezone" else "2026-12-12"
                db.execute(f"UPDATE projects SET {change}=? WHERE id=?", (value, trip))
        return target

    monkeypatch.setattr(app, "_detect_quick_ingest_target", classify)
    with pytest.raises(HTTPException) as error:
        app.pwa_quick_ingest(app.QuickIngestReq(text="Dinner JPY 2400", trip_id=trip), shortcut)
    assert error.value.status_code == status
    untouched()


@pytest.mark.parametrize("change", ["midnight", "timezone", "token"])
def test_private_booking_creation_guards_snapshot_before_creating_trip(desk, monkeypatch, change):
    uid, trip, shortcut, _ = desk
    with db_mod.get_db() as db:
        db.execute("DELETE FROM projects WHERE id=?", (trip,))
    monkeypatch.setattr(app, "_today", lambda _: "2026-12-11")

    def parse(*args, **kwargs):
        with db_mod.get_db() as db:
            if change == "midnight":
                monkeypatch.setattr(app, "_today", lambda _: "2026-12-12")
            elif change == "token":
                app._get_or_create_ingest_token(db, uid, rotate=True)
            else:
                db.execute("UPDATE users SET home_timezone='Asia/Tokyo' WHERE id=?", (uid,))
        return [{"kind": "activity", "title_zh": "Visit"}], None, ""

    monkeypatch.setattr(app, "_parse_trip_file_or_text", parse)
    with pytest.raises(HTTPException) as error:
        app.pwa_quick_ingest(app.QuickIngestReq(target="booking", text="Visit"), shortcut)
    assert error.value.status_code == (401 if change == "token" else 412)
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM projects").fetchone()
    untouched()


def test_explicit_expense_requires_writable_trip(desk):
    uid, _, shortcut, _ = desk
    with db_mod.get_db() as db:
        db.execute("UPDATE project_members SET role='viewer' WHERE user_id=?", (uid,))
    with pytest.raises(HTTPException) as error:
        app.pwa_quick_ingest(app.QuickIngestReq(target="expense", text="Dinner JPY 2400"), shortcut)
    assert error.value.status_code == 422
    untouched()


@pytest.mark.parametrize("invalid", [0, -1, False, True, "1", 2**63])
def test_invalid_trip_identifier_is_not_a_default_selection(invalid):
    with pytest.raises(ValidationError):
        app.QuickIngestReq(text="Dinner JPY 2400", target="expense", trip_id=invalid)

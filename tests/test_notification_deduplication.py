"""The same outbound receiver or restored reminder should appear only once."""

import json

import pytest

from server import app, db as db_mod, notify, seed, trip_notifications
from test_notification_policy_changes import member
from test_notification_recovery import no_external_requests as no_external_requests
from test_trip_notifications import add_leg, add_trip, add_user, database as database, instant


def test_restart_never_replays_alias_of_attempted_receiver(monkeypatch):
    first = "https://Synthetic.invalid:443/Hook?key=Case"
    others = ["https://synthetic.invalid/Hook?key=case", "https://synthetic.invalid/hook?key=Case",
              "https://synthetic.invalid:8443/Hook?key=Case"]
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver", push=False)
        db.executemany(
            "INSERT INTO notification_channels(user_id,provider,label,enabled,webhook_url) VALUES(?,'wecom','test',1,?)",
            [(uid, url) for url in [first, "https://synthetic.invalid/Hook?key=Case#copy", *others]],
        )
        user = member(db, uid)
    sent = []

    def post(provider, url, *args):
        sent.append(url)
        if len(sent) == 1:
            raise SystemExit("interrupted after submission")
        return True, "HTTP 200"

    monkeypatch.setattr(notify, "_post_webhook", post)
    with pytest.raises(SystemExit):
        notify.scheduled_briefing(user, instant("08:01"))
    db_mod.init_db()
    assert notify.scheduled_briefing(user, instant("08:02"))
    assert not notify.scheduled_briefing(user, instant("08:03"))
    assert sent == [first, *others]


@pytest.mark.parametrize("windows", [("ordinary", "ordinary"), ("trip", "trip"), ("ordinary", "trip"), ("trip", "ordinary")])
def test_restoring_earlier_digest_keeps_one_live_bilingual_summary(monkeypatch, windows):
    now = instant("09:00")
    monkeypatch.setattr(notify.time, "time", lambda: now.timestamp())
    periods = [("09:00", "09:02", windows[0]), ("09:05", "09:08", windows[1])]
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver")
        pid = add_trip(db, uid)
        notify.set_policy(db, uid, urgent="none")
        user = member(db, uid)
        seed.add_block(db, uid, "2026-12-11", "11:00", "11:30", "会", "Meeting", "human", "meeting")
        for start, end, kind in periods:
            seed.add_block(db, uid, "2026-12-11", start, end, "专注", "Focus", "human", "focus")
            if kind == "trip":
                add_leg(db, pid, "Flight CA123", start, "11:00", zones=("UTC", "UTC"))
    live = "SELECT * FROM triage_items WHERE kind='notification_digest' AND status='pending'"
    for start, end, kind in periods:
        now = instant(start)
        if kind == "trip":
            assert not trip_notifications.deliver_due(uid, now)
        else:
            with db_mod.get_db() as db:
                assert notify.dispatch_notification(db, user, "Secret", "Private", now=now)["held"]
        now = instant(end)
        with db_mod.get_db() as db:
            assert notify.flush_holds(db, user, now)
            row, = db.execute(live)
        if start == "09:00":
            archived = app.decide(row["id"], app.TriageDecision(action="dismiss"), ctx={"user": user})
    app.restore_trash_api(archived["trash_id"], ctx={"user": user})
    with db_mod.get_db() as db:
        assert notify.flush_holds(db, user, now)
        row, = db.execute(live)
        data, lines = json.loads(row["payload_json"]), json.loads(row["bullets_json"])
        assert len(data.get("trip_topics", [])) == windows.count("trip")
        assert len(lines["zh"]) == len(lines["en"]) == len(set(windows))
        if "ordinary" in windows:
            assert "1 upcoming" in lines["en"][-1]
        if "trip" in windows:
            assert "1 trip." in lines["en"][0]
        assert not notify.flush_holds(db, user, now)
        assert not db.execute("SELECT 1 FROM direct_notification_queue").fetchone()

"""A local-only plan can look identical to one reviewed against a private calendar."""
import pytest

from server import db
from test_calendar_coverage import check, connect
from test_orbit_api import app, owner  # noqa: F401
from test_ritual_review import CLOSE, START, TODAY, TOMORROW, block, desk, review, snapshot  # noqa: F401


@pytest.mark.parametrize("flow", ["kickoff", "shutdown", "reflow"])
@pytest.mark.parametrize("change", ["unchanged", "pause", "remove", "resume"])
def test_plan_keeps_its_reviewed_calendar(owner, desk, flow, change):
    uid, tid = desk
    connect(owner)
    check(owner, TODAY)
    check(owner, TOMORROW)
    if flow != "kickoff":
        with db.get_db() as conn:
            bid = block(conn, uid, tid)
            block(conn, uid, kind="meeting")

    if flow == "reflow":
        url = f"/api/schedule/reflow?date={TODAY}"
        plan = owner.post(url + "&dry_run=true").raise_for_status().json()
        move, = plan["changes"]
        assert move["id"] == bid
        expected = (TODAY, move["new_start"], move["new_end"])
        path, body = url + "&expected_version=" + plan["version"], None
    else:
        if flow == "kickoff":
            path = START
            items, body = review(owner, path, {"task_ids": [tid], "capacity_hours": 2})
            item = items[tid]
        else:
            path = CLOSE
            items, body = review(owner, path)
            item = items[bid]
        assert item["reason"] == "scheduled"
        expected = (TODAY if flow == "kickoff" else TOMORROW, item["start"], item["end"])

    if change != "unchanged":
        for action in (("pause", "resume") if change == "resume" else (change,)):
            owner.post("/api/google/manage", {"kind": "busy", "action": action}).raise_for_status()
        if change == "resume":
            # The same free slots under a replacement grant still need a fresh review.
            check(owner, TODAY)
            check(owner, TOMORROW)
    before = snapshot()
    result = owner.post(path, body)
    if change != "unchanged":
        assert result.status_code == (409 if flow == "reflow" else 412), result.text
        assert snapshot() == before
        return

    result.raise_for_status()
    with db.get_db() as conn:
        rows = conn.execute("SELECT date,start_time,end_time FROM schedule_blocks WHERE user_id=? AND task_id=?",
                            (uid, tid))
        assert list(map(tuple, rows)) == [expected]

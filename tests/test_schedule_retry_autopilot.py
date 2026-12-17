"""Follow a missed scheduling attempt and undo an automatic retry across sessions."""

from uuid import uuid4

import pytest

from test_chat_delegation import gear, send
from test_orbit_api import app, owner  # noqa: F401
from test_schedule_continuation import partial, phone, preview, retry  # noqa: F401
from test_schedule_receipt import act, read, scope  # noqa: F401
from test_schedule_retry_receipt import alter_access, check_source
from test_task_chain import blocks, tasks
from test_workspace_tools import gateway


@pytest.mark.parametrize("change,code", [(None, 200), ("viewer", 403), ("moved", 409)])
def test_run_undo_rechecks_project_and_role_before_removing_time(owner, phone, scope, partial, change, code):
    original, tid, _ = partial
    gear(owner, "autopilot")
    child = retry(phone, scope, original)
    slot, = child["action_results"]
    assert (slot["type"], slot["status"]) == ("create_block", "applied")
    assert blocks(tid) == [("10:40", "11:00")]
    check_source(owner, original, scope[1], 1, True)
    run, = [r for r in owner.get("/api/state").json()["autopilot_runs"]
            if r["undo_payload"].get("block_id") == slot["id"]]
    url = f"/api/agents/runs/{run['id']}/undo"
    if change:
        alter_access(owner, scope, tid, change)
    result = phone.post(url)
    assert result.status_code == code, result.text
    current = read(owner, child)["action_results"]
    if change:
        assert current == [slot] and blocks(tid) == [("10:40", "11:00")]
        check_source(owner, original, scope[1], 1, True)
        saved = next(r for r in owner.get("/api/state").json()["autopilot_runs"] if r["id"] == run["id"])
        assert saved["status"] == "completed"
    else:
        assert [r["status"] for r in current] == ["undone"]
        assert owner.post(url).status_code == 409
        assert tasks(owner, "复核合同") == [tid] and not blocks(tid)
        check_source(owner, original, scope[1], 2, False)


@pytest.fixture
def missed(owner, scope, partial, monkeypatch):
    original, tid, _ = partial
    args, day = scope
    # Change the window so a follow-up cannot accidentally pass by going back
    # to the morning. Only twenty of the requested thirty minutes are free.
    owner.post("/api/schedule/blocks", {
        "date": day, "start": "13:00", "end": "13:10", "title": "午会",
    }).raise_for_status()
    gateway(monkeypatch, lambda _, n: {
        "kind": "schedule_retry", "date": day, "earliest": "13:00", "latest": "13:30",
        "flexible": True, "shift": True,
    } if n == 1 else {"kind": "schedule_edit", "duration": 20})
    failed = send(owner, "改到明天下午一点到一点半之间补排，冲突就顺延。", **{
        **args, "request_id": uuid4().hex, "reply_to_id": original["id"],
    })
    assert [(r["type"], r["status"]) for r in failed["action_results"]] == [("create_block", "skipped")]
    assert not blocks(tid)
    return failed


@pytest.mark.parametrize("quoted", [False, True])
def test_follow_up_on_missed_retry_keeps_its_window(owner, phone, scope, partial, missed, quoted):
    original, tid, _ = partial
    args, day = scope
    if quoted:
        # A different valid proposal is now adjacent. The explicit reference wins.
        preview(retry(owner, scope, original), day, "10:40", "11:00")
        proposal = retry(phone, scope, missed)
    else:
        proposal = send(phone, "那就改成20分钟。", **{**args, "request_id": uuid4().hex})
    preview(proposal, day, "13:10", "13:30")
    assert not blocks(tid)
    assert act(owner, proposal).raise_for_status().json()["action_state"] == "applied"
    assert tasks(phone, "复核合同") == [tid] and blocks(tid) == [("13:10", "13:30")]
    check_source(phone, original, day, 1, True)


def test_quoted_miss_cannot_reuse_a_consumed_version(owner, phone, scope, partial, missed):
    original, tid, _ = partial
    other = retry(owner, scope, original)
    assert act(owner, other).raise_for_status().json()["action_state"] == "applied"
    assert act(owner, other, "dismiss").raise_for_status().json()["action_state"] == "undone"
    check_source(phone, original, scope[1], 2, False)
    stale = retry(phone, scope, missed)
    assert not any(r["status"] in ("queued", "applied") for r in stale["action_results"])
    assert tasks(owner, "复核合同") == [tid] and not blocks(tid)

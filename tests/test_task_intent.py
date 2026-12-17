"""Schedule intents take typed fields and get a receipt checked in the write transaction."""
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from server import agent_brain, db, seed, task_chain
from test_chat_delegation import gear, send
from test_orbit_api import app, owner


def intent(day="2032-02-29"):
    return {"kind": "schedule", "title": "复核交付清单", "date": day, "duration": 30,
            "earliest": "09:00", "latest": "11:00", "flexible": True, "shift": True}


@pytest.mark.parametrize("change", [
    {"kind": "create_block"}, {"task_id": 2}, {"_bind_created": True}, {"project_id": 1},
    {"date": "2031-02-29"}, {"date": "2030-03-03"}, {"date": "20320229"}, {"date": []},
    {"duration": True}, {"duration": 30.5}, {"duration": 0}, {"duration": 121},
    {"earliest": "9:00"}, {"earliest": "09:60"}, {"latest": "24:00"}, {"latest": "08:30"},
    {"earliest": 9}, {"flexible": 1}, {"shift": "false"}, {"flexible": False, "shift": True},
    {"title": "  "}, {"title": "a\nb"}, {"title": "a" * 121},
])
def test_untrusted_schedule_values_are_not_actions(change):
    assert task_chain.from_intent({**intent(), **change}, "2031-01-01") == {}


def test_edit_supplies_duration_only_not_the_target():
    edit = {"kind": "schedule_edit", "duration": 45}
    assert task_chain.from_intent(edit, "2031-01-01") == {"correction": 45}
    assert task_chain.from_intent({**edit, "block_id": 912}, "2031-01-01") == {}
    assert task_chain.from_intent({**edit, "duration": 481}, "2031-01-01") == {}
    assert not task_chain.from_intent(None, "2031-01-01")


@pytest.fixture
def scope(owner):
    state = gear(owner, "autopilot")
    uid = state["user"]["id"]
    pid = next(p["id"] for p in state["projects"] if p["domain"] == "work")
    today = state["today"]
    day = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    with db.get_db() as conn:
        conn.execute("DELETE FROM schedule_blocks WHERE user_id=? AND date=?", (uid, day))
        seed.add_block(conn, uid, day, "09:00", "09:30", "已有会议", "Busy", "human", "meeting")
    return uid, pid, day, today


def apply_intent(conn, scope, **fields):
    uid, pid, day, today = scope
    request = task_chain.from_intent({**intent(day), **fields}, today)
    turn = SimpleNamespace(domain="work", project_id=pid)
    candidates, error = task_chain.prepare(conn, uid, None, turn, request, 1, "autopilot", "Asia/Shanghai")
    assert not error
    return agent_brain.run_chat_plan(conn, uid, "navi", "autopilot", "zh", pid, candidates, None, focus_chain=True)


def test_readback_finds_unlinked_block_even_when_two_ids_were_returned(scope):
    uid, pid, day, _ = scope
    with pytest.raises(ValueError, match="focus block"):
        with db.get_db() as conn:
            plan = apply_intent(conn, scope)
            task, block = plan["results"]
            assert (block["start"], block["end"]) == ("09:30", "10:00")
            task_chain.verify(conn, uid, pid, plan)
            conn.execute("UPDATE schedule_blocks SET task_id=NULL WHERE id=?", (block["id"],))
            task_chain.verify(conn, uid, pid, plan)
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM tasks WHERE id=?", (task["id"],)).fetchone()
        assert not conn.execute("SELECT 1 FROM schedule_blocks WHERE id=?", (block["id"],)).fetchone()


def test_skipped_slot_still_requires_a_verified_task(scope):
    uid, pid, _, _ = scope
    with db.get_db() as conn:
        plan = apply_intent(conn, scope, shift=False, flexible=False)
        task, block = plan["results"]
        assert (task["status"], block["status"]) == ("applied", "skipped")
        task_chain.verify(conn, uid, pid, plan)
        conn.execute("UPDATE tasks SET status='done' WHERE id=?", (task["id"],))
        with pytest.raises(ValueError):
            task_chain.verify(conn, uid, pid, plan)


def test_existing_task_must_stay_linked_and_in_scope(scope):
    uid, pid, _, _ = scope
    with db.get_db() as conn:
        task = seed.add_task(conn, pid, intent()["title"], "Review delivery", status="in_progress")
        plan = apply_intent(conn, scope)
        block, = plan["results"]
        assert block["status"] == "applied"
        task_chain.verify(conn, uid, pid, plan)
        for wrong_uid, wrong_pid in ((uid + 100, pid), (uid, pid + 100)):
            with pytest.raises(ValueError):
                task_chain.verify(conn, wrong_uid, wrong_pid, plan)
        conn.execute("UPDATE schedule_blocks SET end_time='10:10' WHERE id=?", (block["id"],))
        with pytest.raises(ValueError):
            task_chain.verify(conn, uid, pid, plan)
        conn.execute("UPDATE schedule_blocks SET end_time='10:00' WHERE id=?", (block["id"],))
        conn.execute("UPDATE tasks SET title_zh='其他事项' WHERE id=?", (task,))
        with pytest.raises(ValueError):
            task_chain.verify(conn, uid, pid, plan)


def test_offline_schedule_and_two_duration_edits_keep_one_task(owner, scope):
    uid, pid, day, _ = scope
    args = {"project_id": pid, "cabin": "work", "single_agent": True}
    first = send(owner, "创建任务：复核合同，明天上午留半小时。", **args)
    task, block = first["action_results"]
    assert task["title"] == "复核合同" and block["status"] == "applied"
    previous = first
    for duration in (45, 15):
        previous = send(owner, f"改成{duration}分钟", **args, reply_to_id=previous["id"])
        edit, = previous["action_results"]
        assert edit["type"] == "move_block" and edit["id"] == block["id"]
    with db.get_db() as conn:
        row, = conn.execute("SELECT * FROM schedule_blocks WHERE user_id=? AND task_id=?", (uid, task["id"])).fetchall()
        assert (row["date"], row["start_time"], row["end_time"]) == (day, "09:30", "09:45")

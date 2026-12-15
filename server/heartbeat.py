"""Run companion duties and track reversible changes in a user-scoped audit log."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from sqlite3 import Row
from uuid import uuid4
from zoneinfo import ZoneInfo

from . import schedule, seed, travel, trip_changes


def _run_row(row) -> dict:
    run = dict(row)
    run.pop("duty_key", None)
    run["undo_payload"] = json.loads(run["undo_payload"])
    run["undo_payload"].pop("_document_links", None)  # Internal restore metadata may include another traveler's private file.
    return run


def list_autopilot_runs(db, user_id: int, limit: int = 30) -> list[dict]:
    return [_run_row(row) for row in db.execute(
        "SELECT * FROM autopilot_runs WHERE user_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?", (user_id, limit),
    )]


def record_autopilot_run(db, user_id: int, agent_key: str, gear: str, action_type: str, title: str, summary: str,
                         *, undo_payload: dict | None = None, status: str = "completed", title_zh: str | None = None,
                         title_en: str | None = None, summary_zh: str | None = None, summary_en: str | None = None,
                         duty_key: str = "") -> dict:
    run_id = uuid4().hex
    db.execute(
        "INSERT INTO autopilot_runs(id,user_id,agent_key,gear,action_type,title,summary,status,undo_payload,created_at,"
        "title_zh,title_en,summary_zh,summary_en,duty_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, user_id, agent_key, gear, action_type, title, summary, status, json.dumps(undo_payload or {}),
         datetime.now(UTC).isoformat(), title_zh, title_en, summary_zh, summary_en, duty_key),
    )
    return _run_row(db.execute("SELECT * FROM autopilot_runs WHERE id=? AND user_id=?", (run_id, user_id)).fetchone())


@dataclass(frozen=True)
class DutySignal:
    key: str
    title: tuple[str, str]
    summary: tuple[str, str]
    task: Row | None = None
    slot: dict[str, str] | None = None


def _task_signal(db, user: Row, local_now: datetime) -> DutySignal | None:
    uid = user["id"]
    day = local_now.date().isoformat()
    # P0/P1 are the top two native priorities. An overdue P2 still needs review.
    task = db.execute(
        "SELECT t.* FROM tasks t LEFT JOIN projects p ON p.id=t.project_id "
        "LEFT JOIN project_members m ON m.project_id=p.id AND m.user_id=? "
        "WHERE ((m.role IN ('owner','editor') AND p.domain='work') OR (t.project_id IS NULL AND t.owner_id=?)) "
        "AND t.status!='done' "
        "AND (t.priority IN ('P0','P1') OR (t.due_date != '' AND t.due_date < ?)) "
        "AND t.assignee_kind!='agent' AND (t.assignee IN ('', ?) OR "
        "(t.assignee_kind='cowork' AND INSTR(' ' || t.assignee || ' ', ' ' || ? || ' ') > 0)) "
        "AND NOT EXISTS (SELECT 1 FROM schedule_blocks s WHERE s.user_id=? AND s.task_id=t.id "
        "AND s.date=? AND s.track='human') "
        "ORDER BY (t.due_date != '' AND t.due_date < ?) DESC, t.priority, NULLIF(t.due_date,'') IS NULL, t.due_date, t.id LIMIT 1",
        (uid, uid, day, user["username"], user["username"], uid, day, day),
    ).fetchone()
    if not task:
        return None
    # Start at the next quarter-hour so a slot never begins in the past.
    slots = schedule.upcoming_slots(db, uid, day, 60, capacity=user["daily_capacity_hours"], local_now=local_now,
                                    project_id=task["project_id"])
    title = (f"为「{task['title_zh']}」安排专注时间", f"Find focus time for “{task['title_en']}”")
    due = task["due_date"]
    if due and due < day:
        detail_zh, detail_en = f"任务已逾期，应于 {due} 完成。", f"This task was due on {due}."
    else:
        detail_zh = f"{task['priority']} 任务尚未排入今日日程。"
        detail_en = f"This {task['priority']} task has no block today."
    if slots:
        slot = slots[0]
        window = f"{day} {slot['start']}–{slot['end']}"
        return DutySignal(f"task:{task['id']}:{day}", title,
                          (f"{detail_zh} 建议安排在 {window}。", f"{detail_en} The next available slot is {window}."), task, slot)
    return DutySignal(f"task:{task['id']}:{day}", title,
                      (f"{detail_zh} 今天没有符合日程规则及容量的 60 分钟空档。",
                       f"{detail_en} No 60-minute slot fits today’s schedule rules and capacity."), task)


def _vault_signal(db, user: Row, local_now: datetime) -> DutySignal | None:
    day = local_now.date().isoformat()
    deadline = (local_now.date() + timedelta(days=30)).isoformat()
    document = db.execute(
        "SELECT * FROM life_vault WHERE user_id=? AND kind='document' AND expiry_date BETWEEN ? AND ? "
        "ORDER BY expiry_date, id LIMIT 1", (user["id"], day, deadline),
    ).fetchone()
    if document:
        expiry = document["expiry_date"]
        return DutySignal(f"vault:{document['id']}:{expiry}",
                          (f"「{document['title_zh']}」即将到期", f"“{document['title_en']}” expires soon"),
                          (f"到期日为 {expiry}。请检查更新手续。", f"Expires on {expiry}. Review the renewal requirements."))
    return None


def _conflict_signal(db, user: Row, local_now: datetime) -> DutySignal | None:
    day = local_now.date().isoformat()
    conflict = db.execute(
        "SELECT f.* FROM schedule_blocks f WHERE f.user_id=? AND f.date=? AND f.track='human' AND f.kind='focus' "
        "AND EXISTS (SELECT 1 FROM schedule_blocks s WHERE s.user_id=f.user_id AND s.date=f.date AND s.track='human' "
        "AND s.kind IN ('meeting','external_cal') AND f.start_time<s.end_time AND s.start_time<f.end_time) "
        "ORDER BY f.start_time, f.id LIMIT 1", (user["id"], day),
    ).fetchone()
    if conflict:
        return DutySignal(f"conflict:{conflict['id']}:{day}",
                          (f"「{conflict['title_zh']}」与其他日程冲突", f"Calendar conflict for “{conflict['title_en']}”"),
                          ("专注时间与会议或外部日历事件重叠。请检查今日日程。",
                           "A focus block overlaps a meeting or external event. Review today’s calendar."))
    return None


def _trip_signal(db, user: Row, local_now: datetime) -> DutySignal | None:
    uid = user["id"]
    today = local_now.date()
    horizon = (today + timedelta(days=14)).isoformat()
    trips = db.execute(
        "SELECT p.* FROM projects p JOIN project_members m ON p.id=m.project_id "
        "WHERE m.user_id=? AND p.domain='trip' AND p.start_date!='' "
        "AND p.start_date<=? AND (p.end_date='' OR p.end_date>=?) "
        "ORDER BY p.start_date, p.id LIMIT 3",
        (uid, horizon, today.isoformat()),
    ).fetchall()
    for trip in trips:
        items = [dict(r) for r in db.execute(
            "SELECT * FROM trip_items WHERE project_id=? ORDER BY day_index, start_time, id",
            (trip["id"],),
        )]
        alerts = travel.detect_transfer_alerts(dict(trip), items)
        if alerts:
            first = alerts[0]
            return DutySignal(
                f"trip_alert:{trip['id']}:{first['kind']}",
                (f"「{trip['name_zh']}」{first['title']['zh']}", f"“{trip['name_en']}”: {first['title']['en']}"),
                (first["detail"]["zh"], first["detail"]["en"]),
            )
        if trip["start_date"] and trip["end_date"] and trip["end_date"] > trip["start_date"]:
            has_stay = any(it.get("kind") == "stay" for it in items)
            if items and not has_stay:
                return DutySignal(
                    f"trip_stay:{trip['id']}:{trip['start_date']}",
                    (f"「{trip['name_zh']}」尚未录入住宿", f"“{trip['name_en']}” has no hotel stay"),
                    ("该多日行程已有交通或活动，但尚未录入酒店入住信息，建议核对。",
                     "This multi-day trip has transit/activities logged but no hotel stay yet."),
                )
    return None


_STALL_SECONDS = 3 * 86400


def _stalled_tasks(db, uid: int, now: int):
    return db.execute(
        "SELECT t.id,t.project_id,t.updated_at,t.title_zh,t.title_en FROM tasks t "
        "LEFT JOIN projects p ON p.id=t.project_id "
        "LEFT JOIN project_members m ON m.project_id=p.id AND m.user_id=? "
        "WHERE ((m.role IN ('owner','editor') AND p.domain='work') OR (t.project_id IS NULL AND t.owner_id=?)) "
        "AND t.status='in_progress' AND t.updated_at>0 AND t.updated_at<=? "
        "ORDER BY t.updated_at, t.id", (uid, uid, now - _STALL_SECONDS),
    )


def _stall_key(task: Row) -> str:
    # An edit ends a stall. Midnight and time zone changes do not.
    return f"stalled_task:{task['id']}:v{task['updated_at']}"


def _stall_title(task: Row, now: int) -> tuple[str, str]:
    days = (now - task["updated_at"]) // 86400
    return f"「{task['title_zh']}」已停滞 {days} 天", f"“{task['title_en']}” stalled for {days}d"


def reconcile_stalled(db, user_id: int) -> int:
    """Repair old date-keyed reminders under the same write lock as wake/decide/inspection."""
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    rows = db.execute("""
        SELECT id,project_id,status,title_zh,title_en,created_at,snooze_count,payload_json,
               CASE WHEN json_valid(payload_json) THEN json_extract(payload_json,'$.duty_key') END AS signal
        FROM triage_items WHERE user_id=? AND kind='duty_reminder' AND signal GLOB 'stalled_task:*'
        ORDER BY status IN ('approved','dismissed') DESC, status='snoozed' DESC, snooze_count DESC, id
    """, (user_id,)).fetchall()
    if not rows:
        return 0
    now = int(datetime.now(UTC).timestamp())
    tasks = {task["id"]: task for task in _stalled_tasks(db, user_id, now)}
    before = db.total_changes
    retained = set()
    for row in rows:
        match = re.fullmatch(r"stalled_task:([0-9]+):(?:v([0-9]+)|[0-9]{4}-[0-9]{2}-[0-9]{2})", row["signal"])
        if not match:
            continue
        task = tasks.get(int(match[1]))
        active = row["status"] in ("pending", "snoozed")
        # An old date key belongs to this episode only if the task was already
        # stalled when the card was created. Never carry a decision past an edit.
        current = task and task["project_id"] == row["project_id"] and (
            int(match[2]) == task["updated_at"] if match[2]
            else row["created_at"] >= task["updated_at"] + _STALL_SECONDS
        )
        if not current or task["id"] in retained:
            if active:
                # Match expiration semantics, leaving prior runs and explicit decisions intact.
                db.execute("""UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL,missed=0,
                              payload_json=json_remove(payload_json,'$.duty_key') WHERE id=? AND user_id=?""",
                           (row["id"], user_id))
            continue
        retained.add(task["id"])
        key = _stall_key(task)
        payload = json.loads(row["payload_json"])
        title = (row["title_zh"], row["title_en"])
        updated = _stall_title(task, now) if active else title
        if row["signal"] != key or payload.get("task_id") != task["id"] or updated != title:
            db.execute("""UPDATE triage_items SET title_zh=?,title_en=?,
                          payload_json=json_set(payload_json,'$.duty_key',?,'$.task_id',?) WHERE id=? AND user_id=?""",
                       (*updated, key, task["id"], row["id"], user_id))
    return db.total_changes - before


def _stalled_work_signal(db, user: Row, local_now: datetime) -> DutySignal | None:
    uid, now = user["id"], int(local_now.timestamp())
    # A handled oldest task must not starve the next independent task.
    known = {row[0] for row in db.execute(
        "SELECT CASE WHEN json_valid(payload_json) THEN json_extract(payload_json,'$.duty_key') END AS signal "
        "FROM triage_items WHERE user_id=? AND kind='duty_reminder' AND signal GLOB 'stalled_task:*'", (uid,),
    )}
    for stalled in _stalled_tasks(db, uid, now):
        if _stall_key(stalled) in known:
            continue
        return DutySignal(
            _stall_key(stalled), _stall_title(stalled, now),
            ("该进行中任务连续多日无更新，建议拆分子任务或调整排期。",
             "This in-progress task has had no update for days. Consider breaking it down or re-scoping."),
            stalled,
        )
    return None


def _rhythm_signal(db, user: Row, local_now: datetime) -> DutySignal | None:
    uid = user["id"]
    day = local_now.date().isoformat()
    since_iso = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    focus_min = int(db.execute(
        "SELECT COALESCE(SUM(actual_min),0) FROM focus_sessions "
        "WHERE user_id=? AND status='completed' AND started_at>=?",
        (str(uid), since_iso),
    ).fetchone()[0] or 0)
    if focus_min >= 600:
        return DutySignal(
            f"rhythm_fatigue:{uid}:{day}",
            ("近 3 日高强度专注，建议安排恢复留白", "Heavy 3-day focus load — schedule recovery"),
            (f"近 3 天累计完成 {focus_min} 分钟专注，建议今天适当放缓节奏并留出休息块。",
             f"You logged {focus_min} min of focus in the last 3 days. Consider lighter blocks and recovery time today."),
        )
    if local_now.hour >= 18:
        if db.execute("SELECT 1 FROM assistant_pauses WHERE user_id=? AND day=?", (uid, day)).fetchone():
            return None
        unchecked = db.execute(
            "SELECT h.id, h.title FROM habits h WHERE h.user_id=? AND h.active=1 "
            "AND NOT EXISTS (SELECT 1 FROM habit_logs l WHERE l.habit_id=h.id AND l.user_id=h.user_id "
            "AND l.log_date=? AND l.done=1) ORDER BY h.created_at, h.id LIMIT 1",
            (uid, day),
        ).fetchone()
        if unchecked:
            return DutySignal(
                f"habit_evening:{unchecked['id']}:{day}",
                (f"晚间提醒：今日「{unchecked['title']}」尚未打卡", f"Evening check-in: “{unchecked['title']}” still open"),
                ("距离今日结束已近，顺手完成习惯打卡保持连续记录。",
                 "The day is winding down — log your habit check-in to keep your streak alive."),
            )
    return None


_DEFAULT_SIGNALS = (_task_signal, _vault_signal, _conflict_signal)
_SIGNALS_BY_AGENT = {
    "tempo": (_conflict_signal, _task_signal, _vault_signal),
    "forge": (_stalled_work_signal, _task_signal, _conflict_signal),
    "roam": (_vault_signal, _trip_signal, _task_signal, _conflict_signal),
    "iggy": (_rhythm_signal, _vault_signal, _task_signal, _conflict_signal),
    "scout": (_trip_signal, _vault_signal, _conflict_signal, _task_signal),
}


def duty_slot_available(db, user, day: str, start: str, end: str, *, local_now: datetime | None = None, project_id=None) -> bool:
    local_now = local_now or datetime.now(ZoneInfo(user["home_timezone"]))
    if day != local_now.date().isoformat() or start <= local_now.strftime("%H:%M"):
        return False
    return not schedule.placement_error(db, user["id"], day, start, end, local_now=local_now, project_id=project_id)


def retire_stale_snoozes(db, user_id: int) -> int:
    return db.execute("""
        UPDATE triage_items AS i SET status='dismissed',wake_at=NULL,focus_after=NULL
        WHERE user_id=? AND status='snoozed' AND (
          (project_id IS NOT NULL AND NOT EXISTS(
            SELECT 1 FROM project_members m WHERE m.user_id=i.user_id AND m.project_id=i.project_id))
          OR (json_valid(payload_json) AND json_extract(payload_json,'$.task_id') IS NOT NULL AND NOT EXISTS(
            SELECT 1 FROM tasks t WHERE t.id=json_extract(i.payload_json,'$.task_id') AND t.status!='done'
            AND (t.owner_id=i.user_id OR EXISTS(
              SELECT 1 FROM project_members m WHERE m.user_id=i.user_id AND m.project_id=t.project_id))
            AND (i.kind!='milestone_approval' OR t.due_date=json_extract(i.payload_json,'$.old_due'))))
          OR (kind='friend_request' AND json_valid(payload_json) AND NOT EXISTS(
            SELECT 1 FROM friendships f WHERE f.id=json_extract(i.payload_json,'$.friendship_id') AND f.status='pending'))
        )""", (user_id,)).rowcount


def wake_due_items(db, user_id: int, focus_end: int | None = None) -> int:
    # Do not wake an old or withdrawn request. Keep its triggering instant for overdue receipts.
    retired = reconcile_stalled(db, user_id) + retire_stale_snoozes(db, user_id)
    return retired + db.execute(
        "UPDATE triage_items SET status='pending',missed=coalesce(wake_at<unixepoch()-60,0),focus_after=NULL "
        "WHERE user_id=? AND status='snoozed' AND (wake_at<=unixepoch() OR focus_after<=?)",
        (user_id, focus_end),
    ).rowcount


def expire_pending_duties(db, user_id: int, day: str) -> None:
    """Retire superseded focus and lodging cards without recording a user decision."""
    db.execute(
        """
        UPDATE triage_items
        SET status='dismissed', payload_json=json_remove(payload_json, '$.duty_key')
        WHERE id IN (
            SELECT id FROM (
                SELECT id, CASE WHEN json_valid(payload_json)
                    THEN json_extract(payload_json, '$.duty_key') END AS duty_key
                FROM triage_items
                WHERE user_id=? AND status IN ('pending','snoozed') AND kind IN ('schedule_proposal','duty_reminder')
            ) AS pending
            WHERE (duty_key GLOB 'task:*:????-??-??' AND substr(duty_key, -10) != ?)
               OR (duty_key GLOB 'trip_stay:*:????-??-??' AND NOT EXISTS (
                   SELECT 1 FROM projects p JOIN project_members m ON m.project_id=p.id
                   WHERE m.user_id=? AND p.domain='trip'
                     AND 'trip_stay:' || p.id || ':' || p.start_date = pending.duty_key
                     AND p.end_date > p.start_date AND p.end_date >= ?
                     AND NOT EXISTS (
                         SELECT 1 FROM trip_items i WHERE i.project_id=p.id AND i.kind='stay'
                     )
               ))
        )
        """,
        (user_id, day, user_id, day),
    )


def _has_current_proposal(db, user: Row, local_now: datetime, signal: DutySignal) -> bool:
    uid = user["id"]
    item = db.execute(
        "SELECT id,kind,status,payload_json,project_id FROM triage_items WHERE user_id=? "
        "AND kind IN ('schedule_proposal','duty_reminder') "
        "AND CASE WHEN json_valid(payload_json) THEN json_extract(payload_json, '$.duty_key') END=? "
        "ORDER BY id DESC LIMIT 1", (uid, signal.key),
    ).fetchone()
    if not item:
        return False
    # Explicit decisions suppress the same signal for the lifetime of its key.
    if item["status"] != "pending":
        return True
    if item["kind"] == "duty_reminder":
        is_current = signal.slot is None
    else:
        payload = json.loads(item["payload_json"])
        is_current = signal.slot is not None and duty_slot_available(
            db, user, payload["date"], payload["start"], payload["end"], local_now=local_now, project_id=item["project_id"],
        )
    if is_current:
        return True
    db.execute("UPDATE triage_items SET status='dismissed',payload_json=json_remove(payload_json, '$.duty_key') "
               "WHERE id=? AND user_id=?", (item["id"], uid))
    return False


def _run_agent(db, user: Row, agent: Row, day: str, local_now: datetime, signal: DutySignal, lang: str) -> dict | None:
    uid = user["id"]
    gear, slug = agent["autonomy_gear"], agent["slug"]
    title_zh, title_en = signal.title
    summary_zh, summary_en = signal.summary
    undo = None
    if gear == "shadow":
        if db.execute(
            "SELECT 1 FROM autopilot_runs WHERE user_id=? AND duty_key=? AND gear='shadow' AND agent_key=?",
            (uid, signal.key, slug),
        ).fetchone():
            return None
        action_type = "observe"
    elif gear == "autopilot" and db.execute(
        "SELECT 1 FROM autopilot_runs WHERE user_id=? AND duty_key=? AND action_type='auto_schedule_block'",
        (uid, signal.key),
    ).fetchone():
        # Preserve an undo even if another companion handles the next scheduled pass.
        return None
    elif gear == "autopilot" and signal.slot is not None:
        task, slot = signal.task, signal.slot
        block_id = seed.add_block(db, uid, day, slot["start"], slot["end"], task["title_zh"], task["title_en"],
                                  "human", "focus", source="autopilot", agent=slug, task_id=task["id"])
        title_zh = f"已为「{task['title_zh']}」安排专注时间"
        title_en = f"Scheduled focus time for “{task['title_en']}”"
        summary_zh = f"已添加 {day} {slot['start']}–{slot['end']} 的专注块。"
        summary_en = f"Added a focus block on {day} from {slot['start']} to {slot['end']}."
        action_type = "auto_schedule_block"
        undo = {"kind": "delete_block", "block_id": block_id,
                "new_date": day, "new_start": slot["start"], "new_end": slot["end"]}
    else:
        if _has_current_proposal(db, user, local_now, signal):
            return None
        payload = {"duty_key": signal.key}
        if signal.key.startswith("stalled_task:"):
            payload["task_id"] = signal.task["id"]
        if signal.slot is not None:
            task, slot = signal.task, signal.slot
            payload.update(date=day, start=slot["start"], end=slot["end"], block_kind="focus", task_id=task["id"],
                           title_zh=task["title_zh"], title_en=task["title_en"])
        item_id = seed.add_triage(
            db, uid, "action" if gear == "copilot" else "briefing", slug,
            "schedule_proposal" if signal.slot is not None else "duty_reminder", title_zh, title_en,
            (summary_zh,), (summary_en,), payload=payload, pid=signal.task["project_id"] if signal.task else None,
        )
        action_type = "propose_triage" if gear == "copilot" else "auto_reminder"
        undo = {"kind": "delete_triage", "item_id": item_id}
    return record_autopilot_run(
        db, uid, slug, gear, action_type, title_en if lang == "en" else title_zh,
        summary_en if lang == "en" else summary_zh, undo_payload=undo,
        title_zh=title_zh, title_en=title_en, summary_zh=summary_zh, summary_en=summary_en, duty_key=signal.key,
    )


def run_user_duties(db, user_id: int, lang: str = "zh", agent_key: str | None = None) -> list[dict]:
    from .agent_brain import AGENT_ALIASES

    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    user = db.execute("SELECT * FROM users WHERE id=? AND is_active=1", (user_id,)).fetchone()
    if not user:
        return []
    agents = db.execute("SELECT * FROM personal_agents WHERE user_id=? ORDER BY id", (user_id,)).fetchall()
    if agent_key:
        by_slug = {agent["slug"]: agent for agent in agents}
        alternate = AGENT_ALIASES.get(agent_key) or next((key for key, slug in AGENT_ALIASES.items() if slug == agent_key), None)
        agent = by_slug.get(agent_key) or by_slug.get(alternate)
        if not agent:
            raise LookupError("agent not found")
        agents = [agent]
    local_now = datetime.now(ZoneInfo(user["home_timezone"]))
    day = local_now.date().isoformat()
    wake_due_items(db, user_id)
    expire_pending_duties(db, user_id, day)
    runs = []
    for agent in agents:
        slug = AGENT_ALIASES.get(agent["slug"], agent["slug"])
        for inspect in _SIGNALS_BY_AGENT.get(slug, _DEFAULT_SIGNALS):
            signal = inspect(db, user, local_now)
            if signal and (run := _run_agent(db, user, agent, day, local_now, signal, lang)):
                runs.append(run)
                break
    return runs


_MEMBER_SCOPE = ("project_id IN (SELECT project_id FROM project_members WHERE user_id=? "
                 "AND role IN ('owner','editor'))")
_TASK_SCOPE = f"((project_id IS NULL AND owner_id=?) OR {_MEMBER_SCOPE})"
_DELETE_TARGETS = {
    "delete_block": ("schedule_blocks", "block_id", "user_id=?"),
    "delete_triage": ("triage_items", "item_id", "user_id=? AND status!='approved'"),
    "delete_memory": ("companion_memories", "memory_id", "user_id=?"),
    "delete_task": ("tasks", "task_id", _TASK_SCOPE),
    "delete_trip_item": ("trip_items", "item_id", _MEMBER_SCOPE),
    "delete_trip_todo": ("trip_todos", "todo_id", _MEMBER_SCOPE),
    "delete_trip_project": ("projects", "project_id", "owner_id=? AND domain='trip'"),
    "delete_vault_item": ("life_vault", "item_id", "user_id=?"),
}


def _check_block_version(row, payload) -> None:
    if row is None or any(payload.get(key, row[column]) != row[column] for key, column in (
        ("new_date", "date"), ("new_start", "start_time"), ("new_end", "end_time"),
    )):
        raise ValueError("schedule block changed after the run")


def _restore_trip_address(db, uid, payload):
    return db.execute(
        f"UPDATE trip_items SET address=? WHERE id=? AND project_id=? AND address=? AND {_MEMBER_SCOPE}",
        (payload["address"], payload["item_id"], payload["project_id"], payload["applied_address"], uid),
    ).rowcount == 1


def task_fingerprint(db, task_id: int) -> str:
    # A second-resolution timestamp alone misses an edit made just after creation.
    row = db.execute(
        "SELECT t.*,EXISTS(SELECT 1 FROM task_comments WHERE task_id=t.id) AS has_comments,"
        "EXISTS(SELECT 1 FROM task_subtasks WHERE task_id=t.id) AS has_subtasks,"
        "EXISTS(SELECT 1 FROM schedule_blocks WHERE task_id=t.id) AS scheduled FROM tasks t WHERE t.id=?",
        (task_id,),
    ).fetchone()
    return hashlib.sha256(json.dumps(dict(row), sort_keys=True).encode()).hexdigest() if row else ""


def reverse_run_action(db, user_id: int, payload: dict) -> None:
    """Reverse one recorded change with the same access checks as its forward action."""
    kind = payload.get("kind")
    if kind in ("delete_ledger_entry", "delete_trip_expense"):
        from . import ledger
        if kind == "delete_trip_expense":
            expense_id = payload["expense_id"]
            expense = db.execute(
                f"SELECT * FROM trip_expenses WHERE id=? AND user_id=? AND {_MEMBER_SCOPE}",
                (expense_id, user_id, user_id),
            ).fetchone()
            if not expense:
                raise ValueError("trip expense is no longer available")
            entry = db.execute(
                "SELECT e.* FROM ledger_entries e JOIN ledgers b ON b.id=e.ledger_id "
                "WHERE e.source_trip_expense_id=? AND b.project_id=?", (expense_id, expense["project_id"]),
            ).fetchone()
            if not entry:  # A new agent expense may not yet have been mirrored by /state.
                db.execute("DELETE FROM trip_expenses WHERE id=?", (expense_id,))
                return
        else:
            entry = db.execute("SELECT * FROM ledger_entries WHERE id=? AND created_by_user_id=?",
                               (payload["entry_id"], user_id)).fetchone()
        row = ledger.member_book(db, entry["ledger_id"], user_id) if entry else None
        if not ledger.can_write(row):
            raise ValueError("ledger entry is no longer available")
        if (entry["edit_revision"] or entry["refund_of"] or entry["created_by_user_id"] != user_id
                or db.execute("SELECT 1 FROM ledger_entries WHERE refund_of=?", (entry["id"],)).fetchone()):
            raise ValueError("expense changed after the run")
        if ledger.debt.is_debt(row):
            ledger.debt.check_change(db, entry["ledger_id"], excluding=entry["id"])
        ledger.delete_ledger_entry_from_trip_expense(db, entry)
        db.execute("DELETE FROM ledger_entries WHERE id=?", (entry["id"],))
        return
    if kind in _DELETE_TARGETS:
        table, id_key, scope = _DELETE_TARGETS[kind]
        args = (payload.get(id_key), user_id, user_id) if kind == "delete_task" else (payload.get(id_key), user_id)
        if kind == "delete_task" and "version" in payload and task_fingerprint(db, args[0]) != payload["version"]:
            raise ValueError("task changed after the run")
        block = None
        if kind == "delete_block":
            block = db.execute("SELECT * FROM schedule_blocks WHERE id=? AND user_id=?", args).fetchone()
            _check_block_version(block, payload)
        if db.execute(f"DELETE FROM {table} WHERE id=? AND {scope}", args).rowcount != 1:
            raise ValueError("run target is no longer available to undo")
        if block:
            schedule.recompute_conflicts(db, user_id, block["date"])
    elif kind == "restore_task_status":
        scope = f"id=? AND {_TASK_SCOPE}"
        args = (payload.get("task_id"), user_id, user_id)
        task = db.execute(f"SELECT status FROM tasks WHERE {scope}", args).fetchone()
        if not task or task["status"] != payload.get("new_status", task["status"]):
            raise ValueError("task status changed after the run")
        db.execute(f"UPDATE tasks SET status=?, updated_at=? WHERE {scope}",
                   (payload["prev_status"], int(datetime.now(UTC).timestamp()), *args))
    elif kind == "restore_block":
        args = (payload.get("block_id"), user_id)
        block = db.execute("SELECT * FROM schedule_blocks WHERE id=? AND user_id=?", args).fetchone()
        _check_block_version(block, payload)
        previous_slot = (payload["prev_date"], payload["prev_start"], payload["prev_end"])
        if not schedule.is_slot_free(db, user_id, *previous_slot, exclude_block_id=block["id"]):
            raise ValueError("original schedule slot is no longer available")
        db.execute("UPDATE schedule_blocks SET date=?,start_time=?,end_time=? WHERE id=? AND user_id=?",
                   (*previous_slot, *args))
        for day in {block["date"], payload["prev_date"]}:
            schedule.recompute_conflicts(db, user_id, day)
    elif kind == "restore_task_project":
        tid, src, dest = payload["task_id"], payload["from_project"], payload["to_project"]
        task = db.execute(f"SELECT project_id,milestone_id FROM tasks WHERE id=? AND {_TASK_SCOPE}",
                          (tid, user_id, user_id)).fetchone()
        if not task or task["project_id"] != dest or task["milestone_id"] is not None:
            raise ValueError("task project changed after the move")
        if src is not None and not db.execute(
            "SELECT 1 FROM project_members m JOIN projects p ON p.id=m.project_id WHERE p.id=? "
            "AND p.owner_id=? AND m.user_id=? AND m.role IN ('owner','editor')", (src, user_id, user_id)
        ).fetchone():
            raise ValueError("original project is no longer writable")
        milestone = payload.get("from_milestone")
        if milestone is not None and not db.execute(
            "SELECT 1 FROM project_milestones WHERE id=? AND project_id=?", (milestone, src)
        ).fetchone():
            raise ValueError("original milestone is no longer available")
        db.execute("UPDATE tasks SET project_id=?,owner_id=?,milestone_id=?,updated_at=? WHERE id=?",
                   (src, user_id, milestone, int(datetime.now(UTC).timestamp()), tid))
    elif kind == "restore_task_fields":
        scope = f"id=? AND {_TASK_SCOPE}"
        args = (payload.get("task_id"), user_id, user_id)
        task = db.execute(f"SELECT id FROM tasks WHERE {scope}", args).fetchone()
        if not task:
            raise ValueError("task is no longer available to undo")
        prev = payload.get("prev") or {}
        db.execute(
            f"UPDATE tasks SET status=?, priority=?, due_date=?, estimate_min=?, updated_at=? WHERE {scope}",
            (prev["status"], prev["priority"], prev["due_date"], prev["estimate_min"],
             int(datetime.now(UTC).timestamp()), *args),
        )
    elif kind == "restore_trip_address":
        if not _restore_trip_address(db, user_id, payload):
            raise ValueError("address or trip access changed; refresh before undoing")
    elif kind == "restore_trip_item":
        item_id = payload.get("item_id")
        prev = payload.get("prev") or {}
        if transit_version := payload.get("applied_transit_version"):
            prior_leg = db.execute(f"SELECT * FROM trip_items WHERE id=? AND {_MEMBER_SCOPE}", (item_id, user_id)).fetchone()
            if not prior_leg:
                raise ValueError("trip item is no longer available to undo")
            prior_trip = db.execute("SELECT * FROM projects WHERE id=?", (prior_leg["project_id"],)).fetchone()
            if trip_changes.transit_version(prior_leg, prior_trip) != transit_version:
                raise ValueError("itinerary changed; compare before undoing")
        if "applied_address" in payload and not _restore_trip_address(db, user_id, payload):
            raise ValueError("address or trip access changed; refresh before undoing")
        old_day = prev["day_index"]
        if prev.get("date"):
            project = db.execute(f"SELECT project_id FROM trip_items WHERE id=? AND {_MEMBER_SCOPE}",
                                 (item_id, user_id)).fetchone()
            if not project:
                raise ValueError("trip item is no longer available to undo")
            old_day = travel.ensure_trip_date(db, project["project_id"], prev["date"],
                                              duration_days=max(0, prev.get("end_day", 0) - prev["day_index"])
                                              if prev.get("kind") == "stay" else prev.get("day_offset", 0))
        if db.execute(
            f"UPDATE trip_items SET day_index=?, start_time=?, end_time=?, title_zh=?, title_en=?, "
            f"meta_zh=?, meta_en=?, code_badge=? WHERE id=? AND {_MEMBER_SCOPE}",
            (old_day, prev["start_time"], prev["end_time"], prev["title_zh"], prev["title_en"],
             prev["meta_zh"], prev["meta_en"], prev.get("code_badge", ""), item_id, user_id),
        ).rowcount != 1:
            raise ValueError("trip item is no longer available to undo")
        if prev.get("end_day"):
            db.execute("UPDATE trip_items SET end_day=? WHERE id=?",
                       (old_day + prev["end_day"] - prev["day_index"], item_id))
        if "travelers_json" in prev:
            db.execute("UPDATE trip_items SET travelers_json=? WHERE id=?", (prev["travelers_json"] or "[]", item_id))
        if transit_version:
            trip_changes.after_edit(db, prior_leg, prior_trip)
    elif kind == "restore_deleted_trip_item":
        from . import trash

        trash.restore_trip_item(db, user_id, payload["snapshot"], original_date=payload.get("departure_date"),
                                document_links=payload.get("_document_links", []))
    elif kind == "restore_deleted_block":
        snap = payload.get("snapshot") or {}
        if snap.get("user_id") != user_id:
            raise ValueError("block snapshot does not belong to user")
        db.execute(
            "INSERT INTO schedule_blocks(user_id,date,start_time,end_time,title_zh,title_en,track,kind,"
            "source,agent_slug,task_id,conflict,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,0,?)",
            (user_id, snap["date"], snap["start_time"], snap["end_time"], snap["title_zh"], snap["title_en"],
             snap.get("track", "human"), snap.get("kind", "focus"), snap.get("source", "manual"),
             snap.get("agent_slug", ""), snap.get("task_id"),
             snap.get("created_at") or int(datetime.now(UTC).timestamp())),
        )
        schedule.recompute_conflicts(db, user_id, snap["date"])
    elif kind == "restore_habit_log":
        hid = payload.get("habit_id")
        log_date = payload.get("log_date")
        if payload.get("prev_exists"):
            db.execute(
                "UPDATE habit_logs SET done=? WHERE habit_id=? AND user_id=? AND log_date=?",
                (1 if payload.get("prev_done") else 0, hid, str(user_id), log_date),
            )
        else:
            db.execute(
                "DELETE FROM habit_logs WHERE habit_id=? AND user_id=? AND log_date=?",
                (hid, str(user_id), log_date),
            )
    elif kind == "restore_vault_item":
        item_id = payload.get("item_id")
        prev = payload.get("prev") or {}
        if db.execute(
            "UPDATE life_vault SET title_zh=?, title_en=?, kind=?, expiry_date=?, amount=?, currency=?, "
            "billing_cycle=?, cadence_days=? WHERE id=? AND user_id=?",
            (prev["title_zh"], prev["title_en"], prev["kind"], prev["expiry_date"],
             prev.get("amount", 0), prev.get("currency", "CNY"),
             prev.get("billing_cycle", "once"), prev.get("cadence_days", 365), item_id, user_id),
        ).rowcount != 1:
            raise ValueError("vault item is no longer available to undo")
    elif kind == "restore_trip_memo":
        pid = payload.get("project_id")
        allowed = db.execute(
            "SELECT 1 FROM project_members WHERE project_id=? AND user_id=? AND role IN ('owner','editor')",
            (pid, user_id),
        ).fetchone()
        if not allowed:
            raise ValueError("trip is no longer writable to undo")
        db.execute(
            "UPDATE projects SET trip_memo_md=?, trip_memo_updated_by=?, trip_memo_updated_at=? WHERE id=?",
            (payload.get("prev_md", ""), payload.get("prev_by", ""), int(payload.get("prev_at") or 0), pid),
        )
    elif kind == "delete_contact":
        cid = payload.get("contact_id")
        if db.execute("DELETE FROM network_contacts WHERE id=? AND owner_id=? AND linked_user_id IS NULL", (cid, user_id)).rowcount != 1:
            raise ValueError("contact is no longer available to undo")
    else:
        raise ValueError("run has no reversible action")


def undo_autopilot_run(db, user_id: int, run_id: str) -> dict:
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT * FROM autopilot_runs WHERE id=? AND user_id=?", (run_id, user_id)).fetchone()
    if not row:
        raise LookupError("run not found")
    if row["status"] != "completed":
        raise ValueError("run has already been undone or skipped")
    reverse_run_action(db, user_id, json.loads(row["undo_payload"]))
    db.execute("UPDATE autopilot_runs SET status='undone', undone_at=? WHERE id=? AND user_id=?",
               (datetime.now(UTC).isoformat(), run_id, user_id))
    return _run_row(db.execute("SELECT * FROM autopilot_runs WHERE id=? AND user_id=?", (run_id, user_id)).fetchone())

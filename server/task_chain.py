"""Validate, schedule and verify one work task and its linked focus block."""

import json
import re
from datetime import date, time

from . import action_receipts, agent_brain, followups, google_link, heartbeat, personal_requests, schedule

_DURATION = r"(?:半(?:个)?小时|(?:\d{1,3}|[一二两三四五六七八九十]{1,3})(?:个?小时|分钟)|\d{1,3} ?min(?:ute)?s?)"
_CLOCK = r"(?:\d{1,2}[:：]\d{2}|(?:\d{1,2}|[一二两三四五六七八九十]{1,3})点(?:半|整|\d{1,2}分?)?)"
_DAY = r"(?:明早|明晚|今天|明天|后天|\d{4}-\d{2}-\d{2}|today|tomorrow)"
_CREATE = re.compile(
    r"^(?:请)?(?:帮我)?(?:先)?(?:新建|创建|添加|建)(?:一个|个|一条)?(?:任务)?[：: ]*"
    r"|^(?:please )?(?:create|add) (?:a )?task\b[：: ]*", re.I,
)
# Separate the literal title before parsing any time expression. Quoted examples are never instructions.
_SEPARATOR = re.compile(r"[，,。；;\n]+\s*|(?=(?:然后|并且|并)(?:把|给|排|安|预留))|\s+and (?:then )?", re.I)
_WHEN = re.compile(
    rf"(?:然后|并且|并|再|顺便)?(?:把它|将它|给它|帮我)?(?:排到|排在|安排到|安排在|安排|排进|排入)?"
    rf"(?P<day>{_DAY})(?P<period>上午|下午|晚上|早上)?(?:的?(?:日程|日历))?"
    rf"(?P<start>{_CLOCK})?(?:(?:到|至|[-~–])(?P<end>{_CLOCK})(?:之间|内)?)?(?:[，,])?"
    rf"(?:给它|帮我|为它)?(?:找个空档|预留|留出|安排|排|留|找|先留)?(?P<duration>{_DURATION})(?:的?专注时间|专注)?"
    rf"(?:[,，](?P<preferred>{_CLOCK})优先)?"
    rf"(?:[,，](?P<shift>(?:遇到)?(?:冲突|撞会)(?:就|可以)?(?:往后挪|往后找|顺延)|可以顺延))?"
    rf"(?:[,，](?:最晚(?P<until>{_CLOCK})结束|(?P<free>{_CLOCK})前我都有空))?"
    r"(?:[,，]但?(?P<fixed>不要自己换时间|不要顺延|不能改时间|不顺延))?"
    r"(?:[,，]空不出来就保留任务)?",
)
_MISSING = re.compile(
    rf"(?P<head>{_DAY}(?:上午|下午|晚上)?{_CLOCK}(?:先留|留出|预留){_DURATION})"
    r"(?P<title>[^,，。；;]+)(?P<tail>.*?)。缺任务就新建"
)
_ENGLISH = re.compile(rf"schedule it (?P<day>today|tomorrow) for (?P<duration>{_DURATION})", re.I)
_CORRECTION = re.compile(
    rf"(?:(?:更正|纠正)[,，]?|改成|改为|时长改成|时长改为)(?P<duration>{_DURATION})(?:就行)?(?:[,，]其[他它]不变)?"
)


def _duration(value):
    if value.startswith("半"):
        return 30
    count = personal_requests.parse_number(re.split(r"个|小时|分钟| ?min", value.lower())[0])
    return count * (60 if "小时" in value else 1)


def _clock(value, afternoon):
    hour, minute = re.split(r"[:：点]", value)
    hour = personal_requests.parse_number(hour)
    minute = 30 if minute == "半" else int(minute.rstrip("分整") or 0)
    if not 0 <= hour < 24 or minute >= 60:
        return None
    if afternoon and hour < 12:
        hour += 12
    return f"{hour:02}:{minute:02}"


def from_intent(spec, today):
    """Accept semantic fields only. IDs, authority and slot choice belong to the server."""
    if not isinstance(spec, dict):
        return {}
    duration = spec.get("duration")
    if spec.get("kind") == "schedule_retry":
        if "duration" in spec and (type(duration) is not int or not 5 <= duration <= 480):
            return {}
        fields = set(spec) - {"kind", "duration"}
        if not fields:
            return {"retry": True, "correction": duration}
        if fields != {"date", "earliest", "latest", "flexible", "shift"}:
            return {}
        valid = from_intent({**spec, "kind": "schedule", "title": "retry", "duration": duration or 5}, today)
        if not valid:
            return {}
        return {"retry": True, "correction": duration, "window": {k: valid[k] for k in fields}}
    if type(duration) is not int or not 5 <= duration <= 480:
        return {}
    if spec.get("kind") == "schedule_edit" and spec.keys() == {"kind", "duration"}:
        return {"correction": duration}
    fields = {"kind", "title", "date", "duration", "earliest", "latest", "flexible", "shift"}
    if spec.keys() != fields or spec["kind"] != "schedule":
        return {}
    title = spec["title"]
    if not isinstance(title, str) or not title.isprintable() or not 1 <= len(title.strip()) <= 120:
        return {}
    flexible, shift = spec["flexible"], spec["shift"]
    if type(flexible) is not bool or type(shift) is not bool or (shift and not flexible):
        return {}
    day, start, end = spec["date"], spec["earliest"], spec["latest"]
    try:
        if date.fromisoformat(day).isoformat() != day or day < today:
            return {}
        if any(time.fromisoformat(t).isoformat(timespec="minutes") != t or len(t) != 5 for t in (start, end)):
            return {}
    except (ValueError, TypeError):
        return {}
    if schedule.minutes(end) - schedule.minutes(start) < duration:
        return {}
    return {"title": title.strip(), "date": day, "duration": duration, "earliest": start, "latest": end,
            "flexible": flexible, "shift": shift}


def parse(text, today):
    """Offline compatibility only. Never treat a trailing time request as part of a title."""
    if not _CREATE.match(text) and not re.search(r"缺任务就新建|更正|纠正|改成|改为", text):
        return None
    if agent_brain.is_read_only_question(text) or agent_brain.instruction_on_hold(text) or personal_requests.read_only(text):
        # A shorthand such as “先建…” may not match the generic task-command detector.
        # Never send its vetoed compound to a planner that could return a write.
        return {} if re.search(_DAY, text, re.I) and re.search(r"排|预留|留出|找|缺任务|schedule", text, re.I) else None
    text = text.strip().rstrip("。！!.")
    compact = re.sub(r"\s+", "", text)
    if correction := _CORRECTION.fullmatch(compact):
        duration = _duration(correction["duration"])
        return {"correction": duration} if 5 <= duration <= 480 else {}
    if missing := _MISSING.fullmatch(compact):
        title, when = missing["title"], missing["head"] + missing["tail"]
    elif create := _CREATE.match(text):
        parts = _SEPARATOR.split(text[create.end():], maxsplit=1)
        if len(parts) < 2 or not re.search(_DAY, parts[1], re.I):
            return None
        if not (re.search(_DURATION, parts[1], re.I) or re.search(r"排|预留|留出|找\d|schedule", parts[1], re.I)):
            return None
        title, when = parts[0].removesuffix("的任务"), parts[1]
    else:
        return None
    title = title.strip()
    match = _ENGLISH.fullmatch(when) or _WHEN.fullmatch(re.sub(r"\s+", "", when))
    if not match or not title or len(title) > 120 or re.search(r"[「」『』“”\"‘’`]|比如|例如|不要|先别|禁止", title):
        return {}
    spec = match.groupdict()
    duration = _duration(spec["duration"])
    try:
        day = (date.fromisoformat(spec["day"]) if "-" in spec["day"] else
               agent_brain.requested_day(spec["day"], date.fromisoformat(today)))
    except ValueError:
        return {}
    if not 5 <= duration <= 480 or day.isoformat() < today:
        return {}
    pm = spec.get("period") in ("下午", "晚上") or spec["day"] == "明晚"
    defaults = ("09:00", "20:30")
    if spec.get("period") in ("上午", "早上") or spec["day"] == "明早":
        defaults = ("09:00", "12:00")
    elif spec.get("period") == "下午":
        defaults = ("13:00", "18:00")
    elif pm:
        defaults = ("18:00", "20:30")
    times = {k: _clock(spec[k], pm) for k in ("start", "end", "preferred", "until", "free") if spec.get(k)}
    if None in times.values():
        return {}
    start = times.get("start", defaults[0])
    end = min((times[k] for k in ("end", "until", "free") if k in times), default=defaults[1])
    preferred = times.get("preferred", start)
    if not start <= preferred < end or (spec.get("fixed") and spec.get("shift")):
        return {}
    flexible = not spec.get("fixed") and bool(spec.get("shift") or spec.get("end") or not spec.get("start"))
    shift = bool(spec.get("shift") or (spec.get("end") and flexible and "找" in when))
    return {"title": title, "date": day.isoformat(), "duration": duration, "earliest": preferred, "latest": end,
            "flexible": flexible, "shift": shift}


def _matches(db, uid, pid, title):
    return db.execute(
        "SELECT t.id FROM tasks t JOIN project_members m ON m.project_id=t.project_id "
        "WHERE t.project_id=? AND m.user_id=? AND m.role IN ('owner','editor') AND t.status!='done' "
        "AND (t.title_zh=? COLLATE NOCASE OR t.title_en=? COLLATE NOCASE) LIMIT 2", (pid, uid, title, title),
    ).fetchall()


def bind_selection(plan, pid):
    """A selected task already has a vetted ID and slot. Reuse them for this single-step proposal."""
    if len(plan["queued"]) != 1 or len(plan["results"]) != 1:
        return
    action = plan["queued"][0]["action"]
    if (not pid or action.get("_task_project") != pid or action["type"] != "create_block"
            or not action.get("find_slot") or not action.get("task_id") or not action.get("_task_version")):
        return
    action.pop("find_slot")
    start, end = action["start_time"], action["end_time"]
    action.update(_selected_task=True, earliest=start, latest=end, duration=schedule.minutes(end) - schedule.minutes(start),
                  flexible=False, shift=False)
    plan["focus_chain"] = {k: action[k] for k in ("task_id", "date", "earliest", "latest", "duration")}
    plan["focus_chain"]["timezone"] = action["_timezone"]
    plan["results"][0]["task_focus"] = True


def prepare(db, uid, body, turn, request, user_message_id, gear, home_timezone):
    """Resolve only inside the write transaction. Never infer a dependency from model fields."""
    if not request or turn.domain != "work":
        return [], ("请明确工作任务名、日期和时长。我还没有改动任务或日程。",
                    "Please specify the work task, day and duration. No tasks or events changed.")
    if "correction" in request:
        return _correct(db, uid, body, turn, request, user_message_id, gear)
    title = request["title"]
    matches = _matches(db, uid, turn.project_id, title)
    if len(matches) > 1:
        return [], ("有多个同名任务，请打开要安排的那一项再交给我。", "Open the intended task first. More than one has that name.")
    focus = {"type": "create_block", "kind": "deep", "_timezone": home_timezone, **request}
    if matches:
        return [{**focus, "task_id": matches[0]["id"]}], None
    create = {"type": "create_task", "title": title, "priority": "p3", "due_date": ""}
    return [create, {**focus, "_bind_created": True}], None


def _partial(plan):
    """Only an actual, newly created task with a missed slot has a retry target."""
    results = plan.get("results", [])
    return (plan.get("kind") == "structured_plan" and plan.get("focus_chain") and len(results) == 2
            and results[0]["type"] == "create_task" and results[0]["status"] == "applied"
            and results[0].get("id") and results[1]["type"] == "create_block" and results[1]["status"] == "skipped")


def retry_info(message, plan):
    """Public view of the original window. Never send task proofs or executable actions."""
    if not _partial(plan) or not json.loads(message["meta_json"]).get("single_agent"):
        return None
    window = plan["focus_chain"]
    if not all(window.get(k) for k in ("date", "earliest", "latest", "duration", "timezone")):
        return None
    return {"date": window["date"], "start": window["earliest"], "until": window["latest"],
            "duration": window["duration"], "timezone": window["timezone"],
            "version": plan.get("retry_version", 0), "scheduled": bool(plan.get("scheduled_by"))}


def _retry_task(db, uid, message, plan):
    info = retry_info(message, plan)
    if not info or info["scheduled"] or not followups.readable_chat(db, uid, message):
        return None
    tid = plan["results"][0]["id"]
    version = plan.get("focus_version")
    if not version:
        # Older approved proposals keep the creation proof only in the undo record.
        refs = json.loads(message["applied_refs_json"] or "[]")
        version = next((r["undo"]["version"] for r in refs if r["undo"].get("kind") == "delete_task"
                        and r["undo"].get("task_id") == tid and r["undo"].get("version")), None)
    if not version:
        # Older automatic actions store the same proof on their individual run.
        for run_id, index in plan.get("_runs", {}).items():
            if index != 0:
                continue
            run = db.execute("SELECT undo_payload FROM autopilot_runs WHERE user_id=? AND id=? "
                             "AND status='completed'", (uid, run_id)).fetchone()
            undo = json.loads(run["undo_payload"]) if run else {}
            if undo.get("kind") == "delete_task" and undo.get("task_id") == tid:
                version = undo.get("version")
                break
    if (not version or heartbeat.task_fingerprint(db, tid) != version
            or info["timezone"] != schedule._user_home_tz(db, uid)):
        return None
    task = db.execute(
        "SELECT t.id,t.title_zh FROM tasks t JOIN project_members m ON m.project_id=t.project_id "
        "JOIN projects p ON p.id=t.project_id WHERE t.id=? AND t.project_id=? AND p.domain='work' "
        "AND t.status!='done' AND m.user_id=? AND m.role IN ('owner','editor')",
        (tid, message["project_id"], uid),
    ).fetchone()
    if not task:
        return None
    return {"type": "create_block", "kind": "deep", "title": task["title_zh"], "task_id": tid,
            "_selected_task": True, "_task_version": version, "_timezone": info["timezone"],
            "_retry": {"message": message["id"], "version": info["version"]}}


def retry_action(db, uid, message, plan, *, duration=None, window=None):
    target = _retry_task(db, uid, message, plan)
    if not target:
        return None
    old = plan["focus_chain"]
    if window is None:
        # Slots skipped before proposal have no queued block. For old receipts only
        # accept the exact requested start unless a saved proposal allowed movement.
        queued = next((q["action"] for q in plan["queued"] if q["index"] == 1), {})
        window = {k: old[k] for k in ("date", "earliest", "latest")}
        window.update({k: old.get(k, queued.get(k, False)) for k in ("flexible", "shift")})
    duration = duration if duration is not None else old["duration"]
    if schedule.minutes(window["latest"]) - schedule.minutes(window["earliest"]) < duration:
        return None
    return {**target, **window, "duration": duration}


def _current_retry(db, uid, pid, raw):
    link = raw["_retry"]
    row = db.execute("SELECT * FROM agent_messages WHERE user_id=? AND id=? AND project_id=? AND sender_kind='agent'",
                     (uid, link["message"], pid)).fetchone()
    target = row and _retry_task(db, uid, row, json.loads(row["action_json"] or "{}"))
    return target and all(raw.get(k) == target[k] for k in ("task_id", "_task_version", "_retry"))


def sync_retry(db, uid, child_id, plan):
    """Consume a source generation on success, and again on undo, in the same write transaction."""
    link = plan.get("retry_source")
    if not link:
        return
    status = plan["results"][-1]["status"]
    if status not in ("applied", "undone"):
        return
    row = db.execute("SELECT action_json FROM agent_messages WHERE user_id=? AND id=?", (uid, link["message"])).fetchone()
    if not row:
        if status == "undone":  # A removed historical receipt need not prevent undoing the new block.
            return
        raise ValueError("schedule stale")
    original = json.loads(row["action_json"] or "{}")
    if status == "applied":
        if not _partial(original) or original.get("scheduled_by") or original.get("retry_version", 0) != link["version"]:
            raise ValueError("schedule stale")
        original["scheduled_by"] = child_id
    elif original.get("scheduled_by") == child_id:
        del original["scheduled_by"]
    else:
        return
    original["retry_version"] = original.get("retry_version", 0) + 1
    db.execute("UPDATE agent_messages SET action_json=? WHERE id=? AND user_id=?",
               (json.dumps(original, ensure_ascii=False), link["message"], uid))


def _schedule_reference(db, uid, body, turn, before=None):
    """An explicit reply or the immediate predecessor, never a title or a history search."""
    if turn.domain != "work":
        return None
    if body.reply_to_id is not None:
        row = db.execute("SELECT * FROM agent_messages WHERE user_id=? AND id=?", (uid, body.reply_to_id)).fetchone()
    elif "reply_to_id" in body.model_fields_set:
        # The sending tab explicitly had no previous answer to correct.
        return None
    elif before is not None:
        row = db.execute("SELECT * FROM agent_messages WHERE user_id=? AND id<? ORDER BY id DESC LIMIT 1",
                         (uid, before)).fetchone()
    else:
        row = db.execute("SELECT * FROM agent_messages WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
    if (not row or row["sender_kind"] != "agent" or row["mode"] != body.mode or row["project_id"] != turn.project_id
            or row["action_state"] == "undone" or not followups.readable_chat(db, uid, row)):
        return None
    meta = json.loads(row["meta_json"])
    if (meta.get("single_agent", False) != body.single_agent or meta.get("cabin") != body.cabin
            or meta.get("ledger_id") != turn.page.get("ledger_id")
            or meta.get("direct_target") != (turn.lead if body.mode == "direct" else None)):
        return None
    # A read-only availability answer points back to its exact receipt, including
    # the generation. Never jump past an unrelated answer or follow arbitrary IDs.
    source = meta.get("schedule_check_source")
    if source:
        row = db.execute("SELECT * FROM agent_messages WHERE user_id=? AND id=? AND project_id=? "
                         "AND mode=? AND sender_kind='agent'", (uid, source["id"], turn.project_id, body.mode)).fetchone()
        if not row or not followups.readable_chat(db, uid, row):
            return None
    plan = json.loads(row["action_json"] or "{}")
    if source and plan.get("retry_version", 0) != source["version"]:
        return None
    if plan.get("kind") != "structured_plan" or not plan.get("focus_chain") or plan.get("superseded_by"):
        return None
    return row, plan


def _missed_retry(plan):
    return plan.get("retry_source") and plan["results"][-1]["status"] == "skipped"


def reference_key(db, uid, body, turn):
    ref = _schedule_reference(db, uid, body, turn)
    if not ref:
        return None, False
    row, plan = ref
    missed = (_partial(plan) and not plan.get("scheduled_by")) or _missed_retry(plan)
    return (row["id"], row["action_json"]), bool(missed)


def check_window(db, uid, body, turn, before, reference):
    """Report how much of the requested duration fits. Never reserve time."""
    stale = ("原任务或时段有变化，请重新核对。没有改动日程。",
             "Check the task and window again. No changes made.", None)
    ref = _schedule_reference(db, uid, body, turn, before)
    if not ref or reference != (ref[0]["id"], ref[0]["action_json"]):
        return stale
    row, plan = ref
    source = {"id": row["id"], "version": plan.get("retry_version", 0)}
    window = plan["focus_chain"]
    if _missed_retry(plan):
        link = plan["retry_source"]
        row = db.execute("SELECT * FROM agent_messages WHERE id=? AND user_id=? AND project_id=?",
                         (link["message"], uid, turn.project_id)).fetchone()
        plan = json.loads(row["action_json"] or "{}") if row else {}
        if not row or plan.get("retry_version", 0) != link["version"]:
            return stale
    action = retry_action(db, uid, row, plan, duration=window["duration"], window=window)
    if not action:
        return stale
    day, start, end = window["date"], window["earliest"], window["latest"]
    if db.execute("SELECT 1 FROM schedule_blocks WHERE user_id=? AND task_id=? AND date=? AND track='human'",
                  (uid, action["task_id"], day)).fetchone():
        return stale
    label = f"{day} {start}–{end} ({window['timezone']})"
    if schedule.unchecked_window(db, uid, day, start, end, window["timezone"]):
        return (f"{label} 的 Google 日历忙闲还未核实。没有改动日程。",
                f"Google Calendar availability for {label} is unverified. No changes made.", source)
    capacity = db.execute("SELECT daily_capacity_hours FROM users WHERE id=?", (uid,)).fetchone()[0]
    needed = window["duration"]
    # Respect the original start constraint and daily limit. Cap at the requested
    # duration, even when the calendar has a much larger gap.
    low, high, best = 1, needed, None
    while low <= high:
        size = (low + high) // 2
        slots = schedule.upcoming_slots(db, uid, day, size, capacity=capacity, day_start=start,
                                        day_end=end, project_id=turn.project_id, private_calendar=True)
        slot = min(slots, key=lambda s: s["start"], default=None)
        if slot and (window.get("flexible") or slot["start"] == start):
            best, low = slot, size + 1
        else:
            high = size - 1
    gap = needed - high
    when = f" ({best['start']}–{best['end']})" if best else ""
    if not gap:
        return (f"{label} 可排下 {needed} 分钟{when}。没有改动日程。",
                f"{label} fits {needed} minutes{when}. No changes made.", source)
    return (f"{label} 需要 {needed} 分钟，最多可排 {high} 分钟{when}，还差 {gap} 分钟。没有改动日程。",
            f"{label} fits {high} of {needed} minutes{when}, {gap} minutes short. No changes made.", source)


def _correct(db, uid, body, turn, request, user_message_id, gear):
    """Check the selected receipt again after inference, inside the write transaction."""
    refuse = [], ("请指定要调整的任务和时间，我没有修改日程。", "Which task and time should I adjust? Nothing has changed.")
    ref = _schedule_reference(db, uid, body, turn, user_message_id)
    if not ref:
        return refuse
    row, plan = ref
    if "reference" in request and request["reference"] != (row["id"], row["action_json"]):
        return refuse
    duration = request["correction"]
    if _partial(plan) or _missed_retry(plan):
        window = request.get("window")
        if _missed_retry(plan):
            # A failed attempt changes the preferred hours, never the original task.
            last, link = plan["focus_chain"], plan["retry_source"]
            row = db.execute("SELECT * FROM agent_messages WHERE id=? AND user_id=? AND project_id=?",
                             (link["message"], uid, turn.project_id)).fetchone()
            plan = json.loads(row["action_json"] or "{}") if row else {}
            if not _partial(plan) or plan.get("retry_version", 0) != link["version"]:
                return refuse
            duration = duration or last["duration"]
            window = window or {k: last[k] for k in ("date", "earliest", "latest", "flexible", "shift")}
        retry = retry_action(db, uid, row, plan, duration=duration, window=window)
        if retry:
            return [retry], None
        return [], ("原任务或可用时间已变化。请打开任务核对后再排，没有新建任务或日程。",
                    "Check the original task and its available hours. No new task or time was added.")
    if request.get("retry"):
        return refuse
    if not row["action_state"] and plan["queued"]:
        steps = [dict(step["action"]) for step in plan["queued"]]
        if steps[-1]["type"] != "create_block" or gear != "copilot":
            return refuse
        steps[-1].update(duration=duration, start_time="", end_time="")
        followups.retire_plan_replays(db, uid, row, plan)
        plan["superseded_by"], plan["queued"] = user_message_id, []
        for outcome in plan["results"]:
            if outcome["status"] == "queued":
                outcome["status"] = "skipped"
        db.execute("UPDATE agent_messages SET action_json=?,content_zh=?,content_en=? WHERE id=? AND user_id=?",
                   (json.dumps(plan, ensure_ascii=False), "已按更正重新安排，原提案失效。",
                    "Superseded by your correction.", row["id"], uid))
        return steps, None
    last = plan["results"][-1]
    if (last["status"] != "applied" or last["type"] not in ("create_block", "move_block")
            or not plan.get("focus_version") or not plan["focus_chain"].get("latest")):
        return refuse
    start = last["start"]
    end = schedule.minutes(start) + duration
    if end > schedule.minutes(plan["focus_chain"]["latest"]):
        return refuse
    task_id = plan["focus_chain"].get("task_id")
    if plan["results"][0]["type"] == "create_task":
        task_id = plan["results"][0].get("id")
    return [{"type": "move_block", "block_id": last["id"], "date": last["focus_date"], "start_time": start,
             "end_time": schedule.clock(end), "_original_end": last["end"], "_task_version": plan["focus_version"],
             "_timezone": plan["focus_chain"].get("timezone"), "title": last["title"], "task_id": task_id,
             "earliest": start, "latest": plan["focus_chain"]["latest"], "duration": duration}], None


def validate(db, uid, pid, raw, outcomes, *, approving=False):
    """Recheck both on preview and on approval. An unbound preview can never be applied."""
    kind = raw["type"]
    if pid is not None and not db.execute(
        "SELECT 1 FROM project_members WHERE user_id=? AND project_id=? AND role IN ('owner','editor')", (uid, pid),
    ).fetchone():
        return None
    if kind == "create_task":
        if _matches(db, uid, pid, raw["title"]):
            return None  # An intervening creation is not the task the user approved.
        return agent_brain.guard_action(db, uid, raw, pid)
    if raw.get("_timezone") != schedule._user_home_tz(db, uid):
        return None
    if kind == "move_block":
        block = db.execute(
            "SELECT task_id FROM schedule_blocks WHERE id=? AND user_id=? AND track='human' AND kind='focus' "
            "AND date=? AND start_time=? AND end_time=? AND title_zh=?",
            (raw["block_id"], uid, raw["date"], raw.get("_original_start", raw["start_time"]),
             raw["_original_end"], raw["title"]),
        ).fetchone()
        if (not block or (raw.get("task_id") is not None and block["task_id"] != raw["task_id"])
                or heartbeat.task_fingerprint(db, block["task_id"]) != raw["_task_version"]):
            return None
        action = agent_brain.guard_action(db, uid, raw, pid)
        return action and {**action, "_original_start": raw.get("_original_start", raw["start_time"]),
                           "_original_end": raw["_original_end"], "_task_version": raw["_task_version"],
                           "_timezone": raw["_timezone"]}
    if kind != "create_block":
        return None
    if raw.get("_retry") and not _current_retry(db, uid, pid, raw):
        return None
    task_id = raw.get("task_id")
    if raw.get("_bind_created"):
        if (len(outcomes) != 1 or outcomes[0]["type"] != "create_task" or outcomes[0].get("title") != raw["title"]
                or outcomes[0]["status"] not in ("queued", "observed", "applied")):
            return None
        task_id = outcomes[0].get("id")
        if approving and (not task_id or outcomes[0]["status"] != "applied"):
            return None
    elif not task_id:
        return None
    link = {}
    if task_id:
        version = heartbeat.task_fingerprint(db, task_id)
        if not version or raw.get("_task_version", version) != version:
            return None
        if raw.get("_selected_task"):
            if not db.execute("SELECT 1 FROM tasks WHERE id=? AND project_id=? AND status!='done'",
                              (task_id, pid)).fetchone():
                return None
        elif not raw.get("_bind_created"):
            matched = _matches(db, uid, pid, raw["title"])
            if len(matched) != 1 or matched[0]["id"] != task_id:
                return None
        if db.execute("SELECT 1 FROM schedule_blocks WHERE user_id=? AND task_id=? AND date=? AND track='human'",
                      (uid, task_id, raw["date"])).fetchone():
            return None
        link = {"task_id": task_id, "_task_version": version}
    start, end = raw.get("start_time"), raw.get("end_time")
    preview = bool(start)
    if preview and schedule.placement_error(db, uid, raw["date"], start, end, project_id=pid, private_calendar=True):
        if not raw["shift"]:
            return None
        start, end = None, None
    if not start:
        earliest = raw["start_time"] if preview else raw["earliest"]
        slots = schedule.upcoming_slots(db, uid, raw["date"], raw["duration"], project_id=pid,
                                        day_start=earliest, day_end=raw["latest"], private_calendar=True)
        if not slots:
            return None
        slot = slots[0] if raw["flexible"] and not raw["shift"] else min(slots, key=lambda item: item["start"])
        start, end = slot["start"], slot["end"]
        if not raw["flexible"] and start != earliest:
            return None
    action = agent_brain.guard_action(db, uid, {**raw, **link, "start_time": start, "end_time": end}, pid)
    if not action:
        return None
    return {**action, **link, **{k: raw[k] for k in ("_bind_created", "_selected_task", "_timezone", "_retry", "duration", "earliest", "latest", "flexible", "shift")
                                 if k in raw}}


def remember_version(db, uid, plan):
    """Keep the task fingerprint private. A correction may only resize the block actually written."""
    if not plan.get("focus_chain"):
        return
    last = plan["results"][-1]
    if _partial(plan):
        plan["focus_version"] = heartbeat.task_fingerprint(db, plan["results"][0]["id"])
    elif last["status"] == "applied" and last["type"] in ("create_block", "move_block"):
        task = db.execute("SELECT task_id FROM schedule_blocks WHERE id=? AND user_id=?", (last["id"], uid)).fetchone()
        if task and task["task_id"]:
            plan["focus_version"] = heartbeat.task_fingerprint(db, task["task_id"])


def revise_receipt(db, uid, message, plan, *, state, version, start, duration):
    """Replace one explicit time on the same day. The caller holds the SQLite write lock."""
    pid = message["project_id"]
    window = plan.get("focus_chain")
    queue, results = plan.get("queued"), plan.get("results")
    applied = state == "applied"
    if (not window or plan.get("kind") != "structured_plan" or not queue or not results
            or not json.loads(message["meta_json"]).get("single_agent")
            or message["action_state"] != ("applied" if applied else "")
            or len(queue) != len(results) or len(results) not in (1, 2)
            or (len(results) == 2 and results[0]["type"] != "create_task")
            or any(q["index"] != i or q["action"]["type"] != results[i]["type"]
                   or results[i]["status"] != ("applied" if applied else "queued")
                   for i, q in enumerate(queue))
            or results[-1]["type"] not in ("create_block", "move_block")
            or results[-1].get("schedule_version", 0) != version
            or window.get("timezone") != schedule._user_home_tz(db, uid)):
        raise ValueError("schedule stale")
    slot = results[-1]
    raw = queue[-1]["action"]
    day = slot["focus_date"]
    if day != raw["date"] or day != window.get("date") or not slot.get("task_focus"):
        raise ValueError("schedule stale")
    end_minutes = schedule.minutes(start) + duration
    if end_minutes >= 24 * 60:
        raise ValueError("schedule midnight")
    end = schedule.clock(end_minutes)
    if (start, end) == (slot["start"], slot["end"]):
        raise ValueError("schedule unchanged")
    block_id = slot["id"] if applied else raw.get("block_id")
    if reason := schedule.placement_error(db, uid, day, start, end, project_id=pid, exclude_block_id=block_id,
                                         private_calendar=True):
        raise ValueError(f"schedule {reason}")
    # The user's explicit time replaces the suggested window. Never silently shift this edit.
    revised = {**raw, "start_time": start, "end_time": end, "duration": duration,
               "earliest": start, "latest": end, "flexible": False, "shift": False}
    # A new explicit choice is a new preview. Validate the replacement against
    # today's access and bind it again instead of reviving the stale suggestion.
    revised.pop("_busy_revision", None)
    refs = json.loads(message["applied_refs_json"] or "[]")
    if applied:
        verify(db, uid, pid, plan, before_move=True)
        task_id = results[0]["id"] if len(results) == 2 else window.get("task_id")
        if not task_id or heartbeat.task_fingerprint(db, task_id) != plan.get("focus_version"):
            raise ValueError("schedule stale")
        # Preserve the original undo baseline, even across several edits to an approved move.
        undo = next((r["undo"] for r in refs if r["index"] == len(results) - 1), {})
        expected = "delete_block" if slot["type"] == "create_block" else "restore_block"
        if (undo.get("kind") != expected or undo.get("block_id") != block_id
                or (undo.get("new_date"), undo.get("new_start"), undo.get("new_end"))
                != (day, slot["start"], slot["end"])):
            raise ValueError("schedule stale")
        change = agent_brain.guard_action(db, uid, {**revised, "type": "move_block", "block_id": block_id}, pid)
        if not change:
            raise ValueError("schedule stale")
        action_receipts.check_undo(db, uid, undo)
        _, changed = agent_brain.apply_action(db, uid, message["speaker_slug"], change, pid)
        undo.update(new_start=start, new_end=end, _after=changed["_after"])
    else:
        if len(queue) == 2 and not validate(db, uid, pid, queue[0]["action"], []):
            raise ValueError("schedule stale")
        if raw["type"] == "move_block":
            revised.setdefault("_original_start", raw["start_time"])
        checked = validate(db, uid, pid, revised, results[:-1])
        if not checked:
            raise ValueError("schedule stale")
        if "_busy_revision" in checked:
            revised["_busy_revision"] = checked["_busy_revision"]
        followups.retire_plan_replays(db, uid, message, plan)
    queue[-1]["action"] = revised
    slot.pop("shift_until", None)
    slot.update(start=start, end=end, schedule_version=version + 1)
    window.update(earliest=start, latest=end, duration=duration, flexible=False, shift=False)
    verify(db, uid, pid, plan)
    return refs


def verify(db, uid, pid, plan, *, before_undo=False, before_move=False):
    """Read back applied effects in the write transaction before reporting completion."""
    window = plan.get("focus_chain")
    if not window:
        return
    results = plan["results"]
    created = results[0] if results[0]["type"] == "create_task" else None
    slot = results[-1]
    if not any(item["status"] == "applied" for item in results):
        return
    if created and created["status"] != "applied":
        raise ValueError("focus block missing its requested task")
    expected_id = created.get("id") if created else window.get("task_id")
    if slot["status"] == "applied":
        block = db.execute(
            "SELECT task_id, date, start_time, end_time, title_zh FROM schedule_blocks "
            "WHERE id=? AND user_id=? AND track='human' AND kind='focus'", (slot.get("id"), uid),
        ).fetchone()
        if (not block or not block["task_id"] or (expected_id is not None and block["task_id"] != expected_id)
                or block["title_zh"] != slot["title"] or block["date"] != slot.get("focus_date")
                or block["start_time"] != slot.get("start") or block["end_time"] != slot.get("end")):
            raise ValueError("focus block does not match the applied action")
        expected_id = block["task_id"]
        day, start, end = block["date"], block["start_time"], block["end_time"]
        # Older proposals may carry only the upper bound and home time zone.
        if ((window.get("date") and window["date"] != day)
                or (window.get("earliest") and start < window["earliest"])
                or (window.get("latest") and end > window["latest"])
                or (window.get("duration") and schedule.minutes(end) - schedule.minutes(start) != window["duration"])
                # A late conflict must not prevent removing or moving this exact
                # block. The destination is checked before and after the write.
                or (not (before_undo or before_move) and not schedule.is_slot_free(
                    db, uid, day, start, end, slot["id"], project_id=pid, private_calendar=True))):
            raise ValueError("focus block outside the requested availability")

    # Also verify a task retained when no valid slot was available.
    task = db.execute(
        "SELECT t.title_zh,t.status,t.project_id FROM tasks t JOIN projects p ON p.id=t.project_id "
        "JOIN project_members m ON m.project_id=p.id WHERE t.id=? AND p.domain='work' "
        "AND m.user_id=? AND m.role IN ('owner','editor')", (expected_id, uid),
    ).fetchone()
    if (not task or (pid is not None and task["project_id"] != pid) or (task["status"] == "done" and not before_undo)
            or (created and (task["status"] != "backlog" or task["title_zh"] != created["title"]))
            or (slot["status"] == "applied" and task["title_zh"] != slot["title"])):
        raise ValueError("work task does not match the applied action")

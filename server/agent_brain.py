"""Grounded companion plans and recurring scheduling preferences."""

import json
import re
import time
import unicodedata
from datetime import date, datetime, timezone
from uuid import uuid4

from . import timezones

AGENT_ALIASES = {
    "orbit": "navi", "atlas": "tempo", "forge": "forge",
    "voyager": "roam", "pace": "iggy", "iggy": "iggy", "hearth": "scout",
}
AGENT_KEYS = frozenset((*AGENT_ALIASES, *AGENT_ALIASES.values()))
MEMORY_CATEGORIES = ("preference", "schedule_rule", "fact", "style")
MAX_PLAN_ACTIONS = 8

_ZH_WEEKDAYS = {ch: idx for idx, ch in enumerate("一二三四五六日")}
_ZH_WEEKDAYS["天"] = 6
_EN_WEEKDAYS = {day: idx for idx, day in enumerate(("mon", "tue", "wed", "thu", "fri", "sat", "sun"))}
_WEEKDAY_RE = re.compile(
    r"(?:周|星期|礼拜)(?P<zh>[一二三四五六日天])|"
    r"\b(?P<en>mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:rs?(?:day)?)?|"
    r"fri(?:day)?|sat(?:urday)?|sun(?:day)?)s?\b"
)
_CLOCK = r"(?:\d{1,2}:\d{2}(?:\s*[ap]m)?|\d{1,2}\s*(?:[ap]m|点(?:半|\d{1,2}分?)?))"
_RANGE = re.compile(rf"(?P<start>{_CLOCK})\s*(?:[-~–—]|到|至|\bto\b)\s*(?P<end>{_CLOCK})")
_AFTER = re.compile(rf"\bafter\s+(?P<en>{_CLOCK})|(?P<zh>{_CLOCK})\s*(?:以后|之后|后)")
_BEFORE = re.compile(rf"\bbefore\s+(?P<en>{_CLOCK})|(?P<zh>{_CLOCK})\s*(?:以前|之前|前)")
_DAY_PARTS = (
    (re.compile(r"上午|早上|清晨|\bmornings?\b"), (0, 720)),
    (re.compile(r"下午|\bafternoons?\b"), (720, 1440)),
    (re.compile(r"晚上|夜间|夜晚|\b(?:evenings?|nights?)\b"), (1080, 1440)),
    (re.compile(r"午休|午餐|中午|\b(?:lunch(?:time)?|noon)\b"), (720, 840)),
)
_BLOCK = re.compile(r"不(?:要|能|可以)?\s*(?:排|约|安排|开|接受)|勿|避免|谢绝|保留|不可用|\b(?:no\s+(?:more\s+)?meetings?|do not|don't|avoid|block(?:ed)?|unavailable|keep\s+free)\b")
_AFFIRMATIVE = re.compile(r"优先|适合|可以|有空|(?:排|安排|约|开)(?:会|会议)|\b(?:prefer|available|schedule|book)\b")


def _clock_minutes(token: str, period: str | None) -> int | None:
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2})|\s*点(?:(半|\d{1,2})分?)?)?\s*([ap]m)?", token)
    if not match:
        return None
    hour = int(match[1])
    minute = 30 if match[3] == "半" else int(match[2] or match[3] or 0)
    if match[4]:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if match[4] == "pm" else 0)
    elif "点" in token and period in ("下午", "晚上", "夜间", "夜晚") and hour < 12:
        hour += 12
    return hour * 60 + minute if minute < 60 and (hour < 24 or hour == 24 and minute == 0) else None


def parse_memory_rule(content: str) -> dict:
    """Parse one recurring local-time window, using Monday as weekday zero."""
    text = unicodedata.normalize("NFKC", content).casefold()
    days = set()
    previous_day = previous_end = None
    for match in _WEEKDAY_RE.finditer(text):
        day = _ZH_WEEKDAYS[match["zh"]] if match["zh"] else _EN_WEEKDAYS[match["en"][:3]]
        if previous_day is not None and re.fullmatch(r"\s*(?:[-~–—]|至|到|to|through)\s*", text[previous_end:match.start()]):
            days.update(i % 7 for i in range(previous_day, previous_day + (day - previous_day) % 7 + 1))
        days.add(day)
        previous_day, previous_end = day, match.end()
    if re.search(r"工作日|\bweekdays?\b", text):
        days.update(range(5))
    if re.search(r"周末|\bweekends?\b", text):
        days.update((5, 6))
    day_part = next(((m[0], window) for pattern, window in _DAY_PARTS if (m := pattern.search(text))), None)
    period = day_part[0] if day_part else None
    daily = bool(re.search(r"每天|每日|\b(?:daily|every\s+day)\b", text))
    lunch = bool(re.search(r"午休|午餐|\blunch(?:time)?\b", text))
    blocking = bool(_BLOCK.search(text))
    if not blocking and _AFFIRMATIVE.search(text):
        return {}
    if not (days or daily or lunch or blocking):
        return {}
    if match := _RANGE.search(text):
        start, end = _clock_minutes(match["start"], period), _clock_minutes(match["end"], period)
    elif match := _AFTER.search(text):
        start, end = _clock_minutes(match["en"] or match["zh"], period), 1440
    elif match := _BEFORE.search(text):
        start, end = 0, _clock_minutes(match["en"] or match["zh"], period)
    elif day_part:
        start, end = day_part[1]
    else:
        return {}
    if start is None or end is None or not 0 <= start < end <= 1440:
        return {}
    return {"blocked_weekdays": sorted(days) if days and not daily else list(range(7)), "start_min": start, "end_min": end}


def memory_row(row) -> dict:
    memory = dict(row)
    memory["rule_json"] = json.loads(memory["rule_json"])
    memory["active"] = bool(memory["active"])
    return memory


def create_memory(db, user_id: int, agent_key: str, category: str, content: str, importance: int = 3, source: str = "user") -> dict:
    memory_id = uuid4().hex
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        "INSERT INTO companion_memories(id,user_id,agent_key,category,content,rule_json,importance,source,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (memory_id, user_id, agent_key, category, content, memory_rule_json(category, content), importance, source, now, now),
    )
    return memory_row(db.execute("SELECT * FROM companion_memories WHERE id=? AND user_id=?", (memory_id, user_id)).fetchone())


def memory_rule_json(category: str, content: str) -> str:
    return json.dumps(parse_memory_rule(content)) if category in ("preference", "schedule_rule") else "{}"


def build_user_context(db, user_id: int, lang: str) -> dict:
    """Limit both row count and user-controlled field sizes sent to the gateway."""
    user = db.execute("SELECT home_timezone FROM users WHERE id=?", (user_id,)).fetchone()
    tz = user["home_timezone"] if user else "UTC"
    today = timezones.today_in(tz)
    suffix = "en" if lang == "en" else "zh"

    def rows(query, params):
        return [dict(row) for row in db.execute(query, params)]

    return {
        "today": today,
        "timezone": tz,
        "memories": rows(
            "SELECT agent_key,category,substr(content,1,120) AS content,substr(rule_json,1,160) AS rule_json "
            "FROM companion_memories WHERE user_id=? AND active=1 ORDER BY importance DESC,updated_at DESC LIMIT 8", (user_id,),
        ),
        "schedule": rows(
            f"SELECT id,substr(title_{suffix},1,80) AS title,start_time,end_time,kind,task_id FROM schedule_blocks "
            "WHERE user_id=? AND date=? ORDER BY track DESC,start_time LIMIT 8", (user_id, today),
        ),
        "tasks": rows(
            f"SELECT t.id,t.project_id,substr(t.title_{suffix},1,80) AS title,"
            "CASE t.status WHEN 'backlog' THEN 'todo' ELSE t.status END AS status,"
            "CASE t.priority WHEN 'P0' THEN 'p1' WHEN 'P1' THEN 'p2' ELSE 'p3' END AS priority,t.due_date,"
            "COALESCE(m.role,'owner') AS role FROM tasks t "
            "LEFT JOIN project_members m ON m.project_id=t.project_id AND m.user_id=? "
            "WHERE (m.user_id IS NOT NULL OR (t.project_id IS NULL AND t.owner_id=?)) AND t.status!='done' "
            "ORDER BY t.priority,t.due_date='',t.due_date,t.id LIMIT 8", (user_id, user_id),
        ),
        "trips": rows(
            f"SELECT p.id,substr(p.name_{suffix},1,70) AS title,p.start_date,p.end_date,m.role "
            "FROM projects p JOIN project_members m ON m.project_id=p.id WHERE m.user_id=? AND p.domain='trip' "
            "AND (p.end_date='' OR p.end_date>=?) ORDER BY p.start_date='',p.start_date,p.id LIMIT 4", (user_id, today),
        ),
        "vault": rows(
            f"SELECT id,substr(title_{suffix},1,70) AS title,kind,expiry_date FROM life_vault "
            "WHERE user_id=? ORDER BY expiry_date,id LIMIT 5", (user_id,),
        ),
    }


_REMEMBER = re.compile(r"^(?:(?:请\s*)?记住\s*|(?:please\s+)?remember\b\s*(?:that\b\s*)?)[：:,，\s]*", re.I)
_CREATE_TASK = re.compile(
    r"^(?:(?:请\s*)?(?:帮我\s*)?(?:创建|新建|建|添加|加)(?:一个|一条|个)?\s*任务\s*|"
    r"(?:(?:please|help me)\s+)?(?:create|add|make)\s+(?:(?:me\s+)?(?:a|one|new|a new)\s+)?task\b\s*)[：:,，\s]*", re.I,
)


def explicit_chat_action(text: str, agent_key: str) -> dict | None:
    """Recognize direct instructions independently of the model's interpretation."""
    if (match := _REMEMBER.match(text)) and (content := text[match.end():].strip()):
        category = "schedule_rule" if parse_memory_rule(content) else "preference"
        return {"type": "save_memory", "agent_key": agent_key, "category": category, "content": content}
    if (match := _CREATE_TASK.match(text)) and (title := text[match.end():].strip()):
        return {"type": "create_task", "title": title[:120], "priority": "p3", "due_date": ""}
    return None


_ACTION_TYPES = frozenset(("create_task", "update_task", "create_block", "move_block", "create_trip_item", "create_vault_item", "save_memory"))
# Gateway categories are normalized to the existing Work, Schedule, Trip and Life Vault schemas.
_PRIORITIES = {"p1": "P0", "p2": "P1", "p3": "P2"}
_TASK_STATES = {"todo": "backlog", "in_progress": "in_progress", "review": "review", "done": "done"}
_BLOCK_KINDS = {"deep": "focus", "meeting": "meeting", "life": "focus"}
_TRIP_KINDS = {"flight": "transit", "hotel": "stay", "activity": "activity"}
_VAULT_KINDS = {"document": "document", "warranty": "document", "subscription": "subscription"}


def plan_actions(actions: list) -> list:
    """Flatten a one-level manifest into individually guarded actions."""
    flat = []
    for action in actions[:MAX_PLAN_ACTIONS]:
        if isinstance(action, dict) and action.get("type") == "manifest":
            cards = action.get("cards")
            flat.extend(cards[:MAX_PLAN_ACTIONS] if isinstance(cards, list) and cards else [action])
        else:
            flat.append(action)
        if len(flat) >= MAX_PLAN_ACTIONS:
            break
    return flat[:MAX_PLAN_ACTIONS]


def _text(action, field: str, max_length: int = 120) -> str:
    value = action.get(field)
    if not isinstance(value, str):
        return ""
    value = value.strip()
    return value if len(value) <= max_length else ""


def _iso_day(value: str) -> str:
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    return ""


def _ref(action, field: str) -> int | None:
    value = action.get(field)
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value):
        value = int(value)
    return value if type(value) is int and 0 < value < 2**63 else None


def guard_action(db, user_id: int, action, project_id: int | None) -> dict | None:
    """Validate type, values and writable ownership, then rebuild from allowed fields."""
    if not isinstance(action, dict) or (kind := _text(action, "type")) not in _ACTION_TYPES:
        return None
    clean = {"type": kind}
    if kind == "save_memory":
        key, category, content = _text(action, "agent_key"), _text(action, "category"), _text(action, "content", 2000)
        if key in AGENT_KEYS and category in MEMORY_CATEGORIES and content:
            return {**clean, "agent_key": key, "category": category, "content": content, "title": content[:120]}
        return None
    if kind == "update_task":
        task_id, status = _ref(action, "task_id"), _text(action, "status")
        task = db.execute(
            "SELECT t.title_zh,t.title_en FROM tasks t "
            "LEFT JOIN project_members m ON m.project_id=t.project_id AND m.user_id=? "
            "WHERE t.id=? AND (m.role IN ('owner','editor') OR (t.project_id IS NULL AND t.owner_id=?))",
            (user_id, task_id, user_id),
        ).fetchone()
        if task and status in _TASK_STATES:
            return {**clean, "task_id": task_id, "status": status, "title": task["title_zh"], "title_en": task["title_en"]}
        return None
    if kind in ("create_block", "move_block"):
        from . import schedule

        day = _iso_day(_text(action, "date"))
        start, end = _text(action, "start_time"), _text(action, "end_time")
        time_pattern = r"(?:[01]\d|2[0-3]):[0-5]\d"
        if not day or not re.fullmatch(time_pattern, start) or not re.fullmatch(time_pattern, end) or end <= start:
            return None
        timing = {"date": day, "start_time": start, "end_time": end}
        if kind == "move_block":
            block_id = _ref(action, "block_id")
            block = db.execute(
                "SELECT title_zh,title_en FROM schedule_blocks WHERE id=? AND user_id=? AND track='human'",
                (block_id, user_id),
            ).fetchone()
            if block and schedule.is_slot_free(db, user_id, day, start, end, exclude_block_id=block_id):
                return {**clean, **timing, "block_id": block_id, "title": block["title_zh"], "title_en": block["title_en"]}
            return None
        title, block_kind = _text(action, "title"), _text(action, "kind")
        if title and block_kind in _BLOCK_KINDS and schedule.is_slot_free(db, user_id, day, start, end):
            return {**clean, **timing, "title": title, "kind": block_kind}
        return None
    title = _text(action, "title", 100 if kind == "create_vault_item" else 120)
    if not title:
        return None
    if kind == "create_vault_item":
        category, expires_on = _text(action, "category"), _iso_day(_text(action, "expires_on"))
        return {**clean, "title": title, "category": category, "expires_on": expires_on} if category in _VAULT_KINDS and expires_on else None
    if kind == "create_trip_item":
        trip_id, item_kind = _ref(action, "trip_id"), _text(action, "kind")
        trip = db.execute(
            "SELECT 1 FROM projects p JOIN project_members m ON p.id=m.project_id WHERE p.id=? "
            "AND p.domain='trip' AND m.user_id=? AND m.role IN ('owner','editor')", (trip_id, user_id),
        ).fetchone()
        return {**clean, "trip_id": trip_id, "kind": item_kind, "title": title} if trip and item_kind in _TRIP_KINDS else None

    project = db.execute(
        "SELECT 1 FROM project_members WHERE project_id=? AND user_id=? AND role IN ('owner','editor')", (project_id, user_id),
    ).fetchone()
    priority, due = _text(action, "priority"), action.get("due_date")
    due_date = _iso_day(due) if isinstance(due, str) and len(due) == 10 else ""
    if project and priority in _PRIORITIES and (due in (None, "") or due_date):
        return {**clean, "title": title, "priority": priority, "due_date": due_date}
    return None


def apply_action(db, user_id: int, agent_key: str, action: dict, project_id: int | None) -> tuple[str | int, dict]:
    """Apply one guarded action and return an ownership-checkable reversal."""
    from . import schedule, seed

    kind = action["type"]
    title = action["title"]
    if kind == "save_memory":
        memory = create_memory(db, user_id, action["agent_key"], action["category"], action["content"], source="chat")
        return memory["id"], {"kind": "delete_memory", "memory_id": memory["id"]}
    if kind == "create_task":
        ref = seed.add_task(db, project_id, title, title, prio=_PRIORITIES[action["priority"]], due=action["due_date"])
        return ref, {"kind": "delete_task", "task_id": ref}
    if kind == "update_task":
        ref = action["task_id"]
        previous = db.execute("SELECT status FROM tasks WHERE id=?", (ref,)).fetchone()["status"]
        status = _TASK_STATES[action["status"]]
        db.execute("UPDATE tasks SET status=?,updated_at=? WHERE id=?", (status, int(time.time()), ref))
        return ref, {"kind": "restore_task_status", "task_id": ref, "prev_status": previous, "new_status": status}
    if kind == "create_block":
        day = action["date"]
        ref = seed.add_block(db, user_id, day, action["start_time"], action["end_time"], title, title,
                             "human", _BLOCK_KINDS[action["kind"]], source=agent_key)
        schedule.recompute_conflicts(db, user_id, day)
        return ref, {"kind": "delete_block", "block_id": ref, "new_date": day,
                     "new_start": action["start_time"], "new_end": action["end_time"]}
    if kind == "move_block":
        ref, day, start, end = action["block_id"], action["date"], action["start_time"], action["end_time"]
        previous = db.execute("SELECT date,start_time,end_time FROM schedule_blocks WHERE id=? AND user_id=?", (ref, user_id)).fetchone()
        db.execute("UPDATE schedule_blocks SET date=?,start_time=?,end_time=? WHERE id=? AND user_id=?", (day, start, end, ref, user_id))
        for touched_day in {previous["date"], day}:
            schedule.recompute_conflicts(db, user_id, touched_day)
        return ref, {"kind": "restore_block", "block_id": ref, "prev_date": previous["date"], "prev_start": previous["start_time"],
                     "prev_end": previous["end_time"], "new_date": day, "new_start": start, "new_end": end}
    if kind == "create_trip_item":
        ref = seed.add_trip_item(db, action["trip_id"], _TRIP_KINDS[action["kind"]], title, title, who=agent_key)
        return ref, {"kind": "delete_trip_item", "item_id": ref}
    if kind == "create_vault_item":
        ref = seed.add_vault_item(db, user_id, _VAULT_KINDS[action["category"]], title, title, action["expires_on"])
        return ref, {"kind": "delete_vault_item", "item_id": ref}
    raise ValueError("unknown companion action")


def record_chat_observations(db, user_id: int, agent_key: str, lang: str, actions: list[dict]) -> None:
    from .heartbeat import record_autopilot_run

    title_zh, title_en = "记录了对话中的建议", "Observed chat proposals"
    zh_names = "、".join(str(action["title"])[:80] for action in actions)
    en_names = ", ".join(str(action.get("title_en", action["title"]))[:80] for action in actions)
    summary_zh = f"已观察 {len(actions)} 项建议：{zh_names}。"
    summary_en = f"Observed {len(actions)} proposed changes: {en_names}."
    record_autopilot_run(
        db, user_id, agent_key, "shadow", "observe", title_en if lang == "en" else title_zh,
        summary_en if lang == "en" else summary_zh,
        title_zh=title_zh, title_en=title_en, summary_zh=summary_zh, summary_en=summary_en,
    )


def run_chat_plan(db, user_id: int, agent_key: str, gear: str, lang: str, project_id: int | None,
                  candidates: list, explicit: dict | None) -> dict:
    from .heartbeat import record_autopilot_run

    outcomes, queued, observed = [], [], []
    if explicit:
        same_type = [action for action in candidates if isinstance(action, dict) and action.get("type") == explicit["type"]]
        if explicit["type"] == "create_task" and same_type:
            # Only enrich the user-supplied title's task, even when the model proposes another title.
            proposed = guard_action(db, user_id, same_type[0], project_id)
            if proposed and proposed["title"].casefold() == explicit["title"].casefold():
                explicit = {**explicit, "priority": proposed["priority"], "due_date": proposed["due_date"]}
        candidates = [explicit]
    for idx, raw in enumerate(candidates[:MAX_PLAN_ACTIONS]):
        action = guard_action(db, user_id, raw, project_id)
        if not action:
            kind = _text(raw, "type") if isinstance(raw, dict) else ""
            outcomes.append({"type": kind if kind in _ACTION_TYPES else "unknown", "status": "skipped"})
            continue
        result = {"type": action["type"], "title": action["title"]}
        if gear == "shadow":
            result["status"] = "observed"
            observed.append(action)
        elif gear == "autopilot" or (idx == 0 and explicit):
            ref, reverse = apply_action(db, user_id, agent_key, action, project_id)
            result.update(status="applied", id=ref)
            memory = action["type"] == "save_memory"
            action_type = "auto_memory_note" if gear == "autopilot" and memory else f"{'auto' if gear == 'autopilot' else 'chat'}_{action['type']}"
            title_zh, title_en = ("已保存记忆", "Saved memory") if memory else ("已执行对话操作", "Applied chat action")
            summary_zh, summary_en = action["title"], action.get("title_en", action["title"])
            record_autopilot_run(
                db, user_id, agent_key, gear, action_type, title_en if lang == "en" else title_zh,
                summary_en if lang == "en" else summary_zh, undo_payload=reverse,
                title_zh=title_zh, title_en=title_en, summary_zh=summary_zh, summary_en=summary_en,
            )
        else:
            result["status"] = "queued"
            queued.append({"index": idx, "action": action})
        outcomes.append(result)
    if observed:
        record_chat_observations(db, user_id, agent_key, lang, observed)
    return {"kind": "structured_plan", "queued": queued, "results": outcomes}

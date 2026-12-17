"""Read-only, account-scoped answers shared by Today and the chat router."""

import json
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import agent_brain, google_link, ledger, life_calendar, personal_requests, schedule, timezones, trip_status


def both(zh, en):
    return {"zh": zh, "en": en}


def current_approval(db, uid, details, project_id):
    return (
        db.execute(
            "SELECT 1 FROM tasks t LEFT JOIN project_members m ON m.project_id=t.project_id AND m.user_id=? "
            "WHERE t.id=? AND t.project_id IS ? AND t.status!='done' AND t.due_date=? AND "
            "(m.role IN ('owner','editor') OR (t.project_id IS NULL AND t.owner_id=?))",
            (uid, details.get("task_id"), project_id, details.get("old_due"), uid),
        ).fetchone()
        is not None
    )


def recommendation(db, user, minutes=None, now=None, *, ignore_preference=False, low_energy=False):
    uid = user["id"]
    now = now or datetime.now(ZoneInfo(user["home_timezone"]))
    day, clock = now.date().isoformat(), now.strftime("%H:%M")
    current = schedule.minutes(clock)
    first_full_minute = current + int(bool(now.second or now.microsecond))
    available = min(120, minutes if minutes is not None else 60, 1440 - first_full_minute)
    for start, end in life_calendar.excluded_windows(db, user, day):
        if start <= current < end:
            return None
        if current < start:
            available = min(available, start - first_full_minute)
    tired = low_energy or db.execute(
        "SELECT 1 FROM assistant_followups WHERE user_id=? AND kind='relief' AND status IN ('waiting','done') "
        "AND json_extract(payload,'$.day')=? AND json_extract(payload,'$.energy')=1 LIMIT 1", (uid, day),
    ).fetchone() is not None
    baseline = next_action(db, user, day, clock, available, tired)
    if not baseline or ignore_preference:
        return baseline
    preference = applied_preference(db, uid, day, current, baseline['minutes'])
    if not preference:
        return baseline
    before, content = preference
    revised = next_action(db, user, day, clock, min(available, before), tired)
    if revised:
        revised['preference'] = content
        revised['reason']['zh'] += f" 依据偏好「{content}」。"
        revised['reason']['en'] += f" Based on your preference “{content}”."
        return revised
    # Keep an urgent reply actionable if a soft preference would suppress it entirely.
    return baseline if baseline.get('triage_id') else None


def applied_preference(db, uid, day, start, duration):
    limits = [max(start, a) for a, b in schedule.memory_blocked_windows(db, uid, day, soft=True)
              if schedule.overlaps(start, start + duration, a, b)]
    if not limits:
        return None
    first = min(limits)
    for row in agent_brain.scoped_memories(db, uid, None, day):
        if row['category'] not in ('preference', 'schedule_rule') or row['exception']:
            continue
        try:
            rule = json.loads(row['rule_json'])
        except (TypeError, ValueError):
            continue
        if not isinstance(rule, dict) or not rule.get('soft'):
            continue
        a = rule.get('start_min')
        if a is None and type(rule.get('after_hour')) is int:
            a = rule['after_hour'] * 60
        b = rule.get('end_min', 1440)
        if row['expires_at']:
            zone = ZoneInfo(agent_brain._memory_timezone(db, uid))
            expiry = datetime.fromtimestamp(row['expires_at'], zone)
            if day > expiry.date().isoformat():
                continue
            if day == expiry.date().isoformat() and type(b) is int:
                b = min(b, expiry.hour * 60 + expiry.minute)
        days = rule.get('blocked_weekdays')
        if (str(rule.get('valid_from', '')) <= day <= str(rule.get('valid_until', '9999-12-31'))
                and isinstance(days, list) and date.fromisoformat(day).weekday() in days
                and type(a) is int and type(b) is int and a <= first < b):
            return first - start, row['content'][:100]
    return None


def next_action(db, user, day, clock, available, tired):
    uid = user['id']
    if available >= 2:
        for item in db.execute(
            "SELECT * FROM triage_items WHERE user_id=? AND status='pending' AND tier='action' "
            "AND kind IN ('milestone_approval','delegation_proposal','friend_request') "
            "ORDER BY is_sample,CASE WHEN kind='milestone_approval' THEN 0 ELSE 1 END,id",
            (uid,),
        ):
            if (
                item["project_id"]
                and not db.execute(
                    "SELECT 1 FROM project_members WHERE user_id=? AND project_id=?", (uid, item["project_id"])
                ).fetchone()
            ):
                continue
            details = json.loads(item["payload_json"])
            if item["kind"] == "milestone_approval" and not current_approval(db, uid, details, item["project_id"]):
                continue
            task = details.get("task_id")
            if (
                task
                and not db.execute(
                    "SELECT 1 FROM tasks WHERE id=? AND project_id=? AND status!='done'",
                    (task, item["project_id"]),
                ).fetchone()
            ):
                continue
            review = details.get('review_minutes', 2)
            review = review if type(review) is int and 2 <= review <= 120 else 2
            draft = tired or review > available
            title = both(item['title_zh'], item['title_en'])
            reason = both("对方在等你答复，先核对影响再决定。", "Someone is waiting. Check the impact before deciding.")
            if draft:
                title = both("起草简短回复 · " + title['zh'], "Draft a short reply · " + title['en'])
                reason = both("对方在等回复。先写一句你何时能确认。", "Someone is waiting. Say when you can review it.")
            elif details.get('old_due') and details.get('new_due'):
                change = f"{details['old_due']} → {details['new_due']}"
                reason = both(f"对方在等你核对截止日变更 {change}。", f"Someone is waiting for you to review {change}.")
            return dict(
                title=title,
                triage_id=item["id"],
                is_sample=bool(item["is_sample"]),
                minutes=2 if draft else review,
                reason=reason,
            )
    if tired:
        return None
    available = min(
        available, round((user["daily_capacity_hours"] - schedule.planned_hours(db, uid, day)) * 60)
    )
    if available < 5:
        return None
    tasks = db.execute(
        "SELECT t.*,p.slug FROM tasks t JOIN projects p ON p.id=t.project_id JOIN project_members m ON m.project_id=p.id "
        "WHERE m.user_id=? AND m.role!='viewer' AND p.domain='work' AND t.status IN ('backlog','in_progress') "
        "AND t.assignee_kind!='agent' AND (lower(t.assignee)=lower(?) OR (t.assignee='' AND p.owner_id=?)) "
        "AND t.id NOT IN (SELECT task_id FROM schedule_blocks WHERE user_id=? AND track='human' "
        "AND task_id IS NOT NULL AND (date,end_time)>(?,?)) "
        "ORDER BY t.is_sample,CASE WHEN t.due_date!='' AND t.due_date<=? THEN 0 ELSE 1 END,t.priority, t.status='in_progress' DESC,"
        "NULLIF(t.due_date,'') IS NULL,t.due_date,t.id",
        (uid, user["username"], uid, uid, day, clock, day),
    ).fetchall()
    eligible = []
    for t in tasks:
        duration = t["estimate_min"] or max(1, t["appetite_blocks"]) * 30
        sub = db.execute(
            "SELECT title FROM task_subtasks WHERE task_id=? AND user_id=? AND done=0 ORDER BY sort_order,id LIMIT 1",
            (str(t["id"]), str(uid)),
        ).fetchone()
        if any(
            schedule.overlaps(schedule.minutes(clock), schedule.minutes(clock) + min(available, duration), a, b)
            for a, b in schedule.memory_blocked_windows(db, uid, day, project_id=t["project_id"])
        ):
            continue
        eligible.append(t)
        if duration > available and not sub:
            continue
        target = both(sub[0], sub[0]) if sub else both(t["title_zh"], t["title_en"])
        due = f" · {t['due_date']}" if t["due_date"] else ""
        urgent = bool(t["due_date"] and t["due_date"] <= day)
        return dict(
            title=target,
            task_id=t["id"],
            is_sample=bool(t["is_sample"]),
            minutes=min(available, 15 if sub else duration),
            reason=both(
                f"{t['priority']}{due} · "
                + ("已到期，延后可能影响交付。" if urgent else "由你负责，预计能在当前空档内推进。"),
                f"{t['priority']}{due} · "
                + (
                    "Due now. Postponing may delay delivery."
                    if urgent
                    else "Yours to advance within the available time."
                ),
            ),
        )
    # Short, concrete first step rather than claiming a 90-minute task fits.
    if eligible:
        t = eligible[0]
        return dict(
            title=both("写下「" + t["title_zh"] + "」的下一步", "Outline the next step for " + t["title_en"]),
            task_id=t["id"],
            is_sample=bool(t["is_sample"]),
            minutes=min(available, 10),
            reason=both(
                "完整任务超出时间，先列出所需资料和一个交付目标。",
                "The full task won't fit. List inputs and one deliverable.",
            ),
        )
    return None


def book_answer(db, user, turn, today):
    uid, key = user["id"], turn.page.get("ledger_id")
    if not key and turn.domain == "trip" and turn.page.get("project_id"):
        r = db.execute("SELECT id FROM ledgers WHERE project_id=?", (turn.project_id,)).fetchone()
        key = r and r[0]
    if not key:
        rows = db.execute(
            f"SELECT l.id FROM ledgers l WHERE ({ledger.MEMBER_ROLE_SQL}) IS NOT NULL", {"uid": uid}
        ).fetchall()
        if len(rows) != 1:
            return both(
                "请先在账本舱选中要核对的账本，再问我谁还没结清。",
                "Select the book in Ledger first, then ask about balances.",
            )
        key = rows[0][0]
    row = ledger.member_book(db, key, uid)
    if not row:
        return both("当前没有查看此账本的权限。", "Access to this book is unavailable.")
    members = ledger.active_participants(db, key)
    entries = [dict(x) for x in db.execute("SELECT * FROM ledger_entries WHERE ledger_id=?", (key,))]
    book = ledger.summarize_ledger(row, members, entries, viewer_uid=uid, today_str=today)

    def render(lang):
        zh = lang == "zh"
        lines = [book["name"][lang] + " · " + book["base_currency"]]
        lines.extend(f"{s['from_name']} → {s['to_name']} {s['amount_base']:.2f}" for s in book["settlements"])
        if book.get("pending_base"):
            amount = book["pending_base"]
            lines.append(f"另有 {amount:.2f} 尚未确定分摊，暂未计入结算。" if zh
                         else f"{amount:.2f} is awaiting allocation and excluded from settlements.")
        if len(lines) == 1:
            lines.append("已结清" if zh else "Settled")
        if not book.get("debt_summary"):
            lines.extend(
                f"{m['display_name']} · {'实付' if zh else 'paid'} {m['paid_base']:.2f} · "
                f"{'应摊' if zh else 'share'} {m['owed_base']:.2f}"
                for m in book["participants"]
            )
        return "\n".join(lines)

    return both(render("zh"), render("en"))


class MeetingAnswer(dict):
    """Keep structured choices attached only to the bilingual reply that produced them."""

    def __init__(self, reply, offer):
        super().__init__(reply)
        self.offer = offer


def contact_time(db, user, text, now):
    uid = user["id"]
    handle_pattern = re.compile(r"(?<![\w@])@([a-z0-9_-]+(?:\.[a-z0-9_-]+)*)", re.I)
    requested_handles = {m.casefold() for m in handle_pattern.findall(text)}
    bare_text = handle_pattern.sub('', text)
    matches, found_handles = {}, set()
    people = db.execute(
        """
        SELECT id,display_name,username,home_timezone FROM users WHERE is_active=1 AND id!=:uid AND
         (id IN (SELECT m.user_id FROM project_members m JOIN project_members me ON me.project_id=m.project_id
                 WHERE me.user_id=:uid)
          OR id IN (SELECT CASE WHEN requester_id=:uid THEN addressee_id ELSE requester_id END
                     FROM friendships WHERE :uid IN (requester_id,addressee_id) AND status='accepted')
          OR id IN (SELECT host_user_id FROM user_delegation_grants WHERE grantee_user_id=:uid))
        UNION ALL SELECT COALESCE(linked_user_id,-id),display_name,handle,timezone FROM network_contacts WHERE owner_id=:uid
    """,
        {"uid": uid},
    )
    for key, name, handle, zone in people:
        handle = (handle or "").lstrip("@")
        if handle.casefold() in requested_handles:
            found_handles.add(handle.casefold())
            matches.setdefault(key, (name, zone, handle))
        elif any(alias and re.search(r"(?<![a-z0-9_])" + re.escape(alias) + r"(?![a-z0-9_])", bare_text, re.I)
                 for alias in (name, handle)):
            matches.setdefault(key, (name, zone, handle))
    if requested_handles - found_handles:
        matches = {}
    if len(matches) > 1:
        opts = " / ".join(f"{n} · @{h} · {z}" if h else f"{n} · {z}" for n, z, h in matches.values())
        return both(
            "有多个符合的联系人，请用唯一的账号指定一位。" + opts,
            "Please specify one contact by handle. " + opts,
        )
    if not matches:
        # Never answer a named person's availability query with the user's calendar.
        if requested_handles or unmatched_calendar_subject(text):
            return both(
                "没有匹配到联系人。请提供对方的账号，或说明要查自己的日历。",
                "No matching contact. Which account should I check, or did you mean your calendar?",
            )
        return None
    key, (name, zone, _) = next(iter(matches.items()))
    if not timezones.valid_tz(zone):
        return both("还没有此联系人的时区，请提供城市。", "Which city is this contact in?")
    local = now.astimezone(ZoneInfo(zone))
    answer = f"{name} · {zone} · {local:%Y-%m-%d %H:%M} ({local:%Z})"
    if not re.search(r"有空|可约|日历|空档|空闲|约会|见面|开会|available|free|meet", text, re.I):
        return both(answer, answer)
    grant = db.execute(
        "SELECT * FROM user_delegation_grants WHERE host_user_id=? AND grantee_user_id=? AND allow_view_schedule=1",
        (key, uid),
    ).fetchone()
    home = user['home_timezone']
    named_zones = personal_requests.named_timezones(text, home)
    if len(named_zones) > 1:
        return both("请指定用哪个时区来理解日期和时间。", "Which time zone should I use for the date and time?")
    search_zone = next(iter(named_zones), zone if grant else home)
    search_now = now.astimezone(ZoneInfo(search_zone))
    day = requested_calendar_day(text, search_now.date())
    if day is None:
        return both("请确认唯一的约会日期。", "Which date should I check?")
    start, end, length = window(text)
    if length <= 0:
        return both("请核对起止时间和时长。", "Please confirm the time range and length.")
    clocks = _UTC_OFFSET.findall(text)
    if len(clocks) > 1:
        return both("请指定唯一的 UTC 偏移。", "Specify one UTC offset.")
    offset = None
    if clocks:
        sign, hours, minutes = clocks[0]
        offset = timedelta(minutes=(int(hours) * 60 + int(minutes or 0)) * (-1 if sign == '-' else 1))
    preferred = proposed_clock(_UTC_OFFSET.sub('', text))
    if preferred is not None and not life_calendar.wall_time(day, preferred, search_zone, offset):
        return both("该当地时刻不明确，请确认时间和 UTC 偏移。",
                    "This local time is invalid or ambiguous. Confirm the time and UTC offset.")
    host = db.execute("SELECT * FROM users WHERE id=? AND is_active=1", (key,)).fetchone() if grant else None
    if grant and (not host or zone != host["home_timezone"]):
        return both(answer + "。日历时区待核对。", answer + ". Verify the calendar time zone.")
    unchecked_days = set()
    slots = life_calendar.candidates(db, user, host, grant, day, search_zone, start, end, length, now,
                                     schedule.minutes(preferred) if preferred else None, offset,
                                     unchecked_days=unchecked_days)
    if slots is None:
        return both("日历授权或时区已变化，请重新查询。", "Calendar access or time zone changed. Check again.")
    scope = (both("双方 Orbit 日历的共同空档，仅按已共享范围核对",
                  "Openings on both Orbit calendars, limited to shared availability") if grant else
             both("没有对方的日历权限，以下仅为我的 Orbit 日历空档",
                  "No calendar permission. These are openings on my Orbit calendar only"))
    lines = {"zh": [f"{name} · {day} {search_zone} · {length} 分钟 · {scope['zh']}。"],
             "en": [f"{name} · {day} {search_zone} · {length} min · {scope['en']}."]}
    if unchecked_days:
        dates = " / ".join(map(str, sorted(unchecked_days)))
        for lang in lines:
            lines[lang].append(f"{dates} {home} · {life_calendar.UNCHECKED[lang]}")
    unavailable = preferred and (not slots or slots[0][0].astimezone(ZoneInfo(search_zone)).strftime('%H:%M') != preferred)
    if unavailable and not unchecked_days:
        lines['zh'].append(f"{preferred} 无法列为建议时段。")
        lines['en'].append(f"{preferred} is unavailable for this proposal.")
    for i, slot in enumerate(slots):
        when = " / ".join(life_calendar.label(slot, z) for z in dict.fromkeys((home, zone)))
        lines['zh'].append(("建议 " if i == 0 else "备选 ") + when)
        lines['en'].append(("Suggested " if i == 0 else "Alternative ") + when)
    if slots:
        proposed = slots[0][0].astimezone(ZoneInfo(zone))
        stamp = proposed.strftime("%Y-%m-%d %H:%M") + " " + zone
        if google_link.busy_window(db, uid):
            checked = google_link.cached_busy(db, uid, *(int(x.timestamp()) for x in slots[0]))
            lines["zh"].append("已核对我的 Google 忙闲。" if checked is False else "此时段的 Google 忙闲未核实。")
            lines["en"].append("Checked my Google free/busy." if checked is False else "Google availability unknown for this slot.")
        lines["zh"].append("回复草稿「" + ("换到 " if unavailable else "") + stamp + " 可以吗？」")
        lines["en"].append("Draft reply “Would " + stamp + (" work instead?”" if unavailable else " work?”"))
    if not slots and not unchecked_days:
        lines['zh'].append("此范围没有符合条件的空档。")
        lines['en'].append("No matching window in this range.")
    lines['zh'].append("未发邀请，对方尚未确认。")
    lines['en'].append("No invitation sent. The other person has yet to confirm.")
    reply = {lang: "\n".join(values) for lang, values in lines.items()}
    if slots and host and grant["allow_propose"]:
        return MeetingAnswer(reply, {
            "username": host["username"], "display_name": host["display_name"],
            "home_zone": home, "peer_zone": zone, "search_zone": search_zone,
            "unavailable": preferred if unavailable and not unchecked_days else None,
            "grant_version": life_calendar.delegation_version(grant),
            "calendar_revision": google_link.busy_revision(db, uid),
            "slots": [life_calendar.proposal_slot(slot, home, zone) for slot in slots],
        })
    return reply


def unmatched_calendar_subject(text):
    english = re.search(r"\bis\s+(@?[\w.-]+)\s+(?:free|available)\b", text, re.I)
    if english:
        return english[1].casefold() not in {"there", "it", "my", "time"}
    if re.search(r"\b(?:meet|call)\s+(?!me\b|at\b|tomorrow\b|today\b)[\w@.-]+", text, re.I):
        return True
    match = re.search(r"有空|空闲|可约|空档", text)
    if not match:
        return bool(re.search(r"(?:跟|和|与)\s*@?[\w.-]+.*(?:开会|见面|约会)", text))
    prefix = re.sub(r"^(?:请问|请|能否|帮我|查查|查一下|看看|看一下|查询|查看|一下|\s)+", "", text[:match.start()])
    prefix = _RANGE.sub("", _DURATION.sub("", prefix))
    prefix = re.sub(
        r"今天|明天|大?后天|今早|明早|上午|下午|晚上|中午|明晚|今晚上?|下周[一二三四五六日]?|\s", "", prefix
    )
    prefix = re.sub(r"(?:有没有|是否|还有|有|的|什么时间|什么时候|哪些|几点|多久|个)+$", "", prefix)
    return bool(re.fullmatch(r"@?[a-zA-Z_\u4e00-\u9fff][\w.-]{0,39}", prefix)
                and prefix not in {"我", "我自己", "本人", "我本人", "自己", "现在", "何时", "哪天", "可用"})


_QUANTITY = r"(?:\d{1,3}|[一二两三四五六七八九十]{1,3})"
_DURATION = re.compile(rf"({_QUANTITY})\s*(?:个\s*)?(小时|分钟|hours?\b|min(?:utes?)?\b)", re.I)
_RANGE = re.compile(
    rf"({_QUANTITY})\s*(?:点(?:钟)?|[:：]([0-5]\d))\s*(?:到|至|[-–~])\s*"
    rf"({_QUANTITY})\s*(?:点(?:钟)?|[:：]([0-5]\d))(?!半|\d)"
)
_CALENDAR_DATE = re.compile(
    r"\d{4}-\d{2}-\d{2}|大后天|后天|明天|明早|明晚|今天|今晚|"
    r"(?:[上下本这]一?)?(?:周|星期)[一二三四五六日天]|"
    r"\b(?:day after tomorrow|today|tonight|tomorrow|(?:next |this )?"
    r"(?:mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?))\b",
    re.I,
)
_UTC_OFFSET = re.compile(r"\bUTC\s*([+-])(\d{1,2})(?::?([0-5]\d))?(?!\d)", re.I)


def requested_calendar_day(text, today):
    tokens = _CALENDAR_DATE.findall(text)
    try:
        days = {date.fromisoformat(t) if t[0].isdigit() else agent_brain.requested_day(t, today) for t in tokens}
    except ValueError:
        return None
    return next(iter(days), agent_brain.requested_day(text, today)) if len(days) <= 1 else None


def proposed_clock(text):
    if _RANGE.search(text):
        return None
    values = list(re.finditer(rf"({_QUANTITY})(?:[:：]([0-5]\d)(?!\d)|点(半|[0-5]?\d分)?|(?=\s*[ap]m\b))\s*([ap]m)?", text, re.I))
    if len(values) != 1:
        return "invalid" if values else None
    match = values[0]
    hour = personal_requests.parse_number(match[1])
    minute = 30 if match[3] == "半" else int(match[2] or (match[3] or "0").removesuffix("分"))
    if match[4]:
        if not 1 <= hour <= 12:
            return "invalid"
        hour = hour % 12 + (12 if match[4].lower() == "pm" else 0)
    elif 1 <= hour < 12 and re.search(r"下午|明晚|今晚|晚上|傍晚|afternoon|evening|tonight", text, re.I):
        hour += 12
    return f"{hour:02d}:{minute:02d}" if 0 <= hour < 24 else "invalid"


def window(text):
    afternoon = bool(re.search("下午|afternoon", text, re.I))
    start, end = "09:00", "20:30"
    if afternoon:
        start, end = "12:00", "18:00"
    elif re.search(r"明早|上午|早上|morning", text, re.I):
        start, end = "08:00", "12:00"
    elif re.search(r"明晚|今晚|晚上|evening|tonight", text, re.I):
        start, end = "18:00", "22:00"
    if span := _RANGE.search(text):
        def parse_clock(hour, minute):
            h = personal_requests.parse_number(hour)
            if afternoon and 1 <= h < 12:
                h += 12
            return f"{h:02d}:{minute or '00'}"
        start = parse_clock(span[1], span[2])
        end = parse_clock(span[3], span[4])
        if not ("00:00" <= start < end <= "23:59"):
            return "00:00", "00:00", 0
    length = 30
    if duration := _DURATION.search(text):
        length = personal_requests.parse_number(duration[1])
        if duration[2].lower() in ("小时", "hour", "hours"):
            length *= 60
            if extra := re.match(rf"\s*({_QUANTITY})\s*(?:分钟|min)", text[duration.end():], re.I):
                length += personal_requests.parse_number(extra[1])
    return start, end, length


def google_day_request(text, user, intent=None):
    """Offer a session-scoped reader. Do not load provider data into chat or model history."""
    if not re.search(r"google|谷歌", text, re.I):
        return None
    if intent is None and (agent_brain.has_write_verb(text) or not re.search(
            r"日历|忙闲|空闲|有空|空档|会议|有什么会|有哪些会|有会吗|\b(?:calendar|meetings?|free|availability|busy)\b", text, re.I)):
        return None
    home = user["home_timezone"]
    today = datetime.now(ZoneInfo(home)).date()
    day = requested_calendar_day(text, today)
    zones = personal_requests.named_timezones(text, home) - {home}
    if (not day or zones or not 1970 <= day.year < 9999
            or (intent is None and not _CALENDAR_DATE.search(text))):
        return {"kind": "clarify", "missing": "time"}
    if intent is not None:
        try:
            model_day = date.fromisoformat(intent.get("date", ""))
        except (ValueError, TypeError):
            return {"kind": "clarify", "missing": "time"}
        if (not 1970 <= model_day.year < 9999 or (_CALENDAR_DATE.search(text) and day != model_day)
                or type(intent.get("details")) is not bool):
            return {"kind": "clarify", "missing": "time"}
        day = model_day
    busy_only = bool(re.search(r"忙闲|空闲|有空|空档|\b(?:free|availability|busy)\b", text, re.I))
    return {"kind": "google_day", "day": day.isoformat(), "zone": home,
            "details": not busy_only and (intent is None or intent["details"])}


def google_day_prompt(request):
    date_label = f"{request['day']} · {request['zone']}"
    zh, en = ("Google 日程", "Google Calendar events") if request["details"] else ("Google 忙闲", "Google availability")
    return (f"{date_label}\n点下方查看当天的{zh}。查询结果仅在当前窗口显示，不写入对话。",
            f"{date_label}\nOpen {en} below. Results stay in this window and aren’t saved in chat.")


def time_answer(db, user, text, now):
    uid = user["id"]
    selected = requested_calendar_day(text, now.date())
    if selected is None:
        return both("请确认唯一的日期。", "Which date should I check?")
    day = selected.isoformat()
    start, end, length = window(text)
    if re.search(r"空档|有空|空闲|空余|available|free time|\bam i free\b", text, re.I):
        if length <= 0:
            return both("请核对起止时间和时长。", "Please confirm the time range and length.")
        def openings(d):
            return schedule.upcoming_slots(db, uid, d, length, day_start=start, day_end=end, local_now=now,
                                           private_calendar=True)
        slots = openings(day)
        label = f"{day} · {user['home_timezone']} · {length} min"
        unchecked = schedule.unchecked_window(db, uid, day, start, end, user["home_timezone"])
        times = [s['start'] + "–" + s['end'] for s in slots[:3]]
        result = both(label, label)
        if times:
            alternatives = " / ".join(times[1:])
            result["zh"] += " · 建议 " + times[0] + (" · 备选 " + alternatives if alternatives else "")
            result["en"] += " · Suggested " + times[0] + (" · Alternatives " + alternatives if alternatives else "")
        elif not unchecked:
            result["zh"] += " · 没有连续空档。"
            result["en"] += " · No continuous window fits."
        if unchecked:
            for lang in result:
                result[lang] += " · " + life_calendar.UNCHECKED[lang]
        if times:
            return result
        if halves := split_window(db, user, day, now, start, end, length):
            result['zh'] += " 可分两段 " + halves + "。"
            result['en'] += " Split across " + halves + "."
        following = (selected + timedelta(days=1)).isoformat()
        later = openings(following)
        if later:
            at = following + " " + later[0]['start'] + "–" + later[0]['end']
            result['zh'] += " 也可改到 " + at + "。" if halves else " 可改到 " + at + "。"
            result['en'] += " Or use " + at + "." if halves else " Try " + at + "."
        return result
    if not re.search(r"上午|下午|morning|afternoon", text, re.I):
        start, end = "00:00", "24:00"
    events = [
        b
        for b in schedule.blocks_for_day(db, uid, day, user["home_timezone"])
        if b["kind"] in ("meeting", "external_cal") and b["start"] < end and b["end"] > start
    ]
    label = f"{day} · {user['home_timezone']}\n"
    return {
        lang: label
        + (
            "\n".join(b["start"] + "–" + b["end"] + " " + b["title"][lang] for b in events)
            or ("Orbit 日历中没有会议。" if lang == "zh" else "No meetings in Orbit.")
        )
        for lang in ("zh", "en")
    }


def split_window(db, user, day, now, start, end, duration):
    if duration < 2 or day < now.date().isoformat():
        return ""
    cursor = max(schedule.minutes(start), schedule._first_minute(day, now))
    limit = schedule.minutes(end)
    gaps = []
    for a, b in sorted(life_calendar.excluded_windows(db, user, day)) + [(limit, limit)]:
        if cursor >= limit:
            break
        if cursor < min(a, limit):
            gaps.append((cursor, min(a, limit)))
        cursor = max(cursor, b)
    for i, (a, b) in enumerate(gaps):
        for c, d in gaps[i + 1:]:
            remainder = duration - (b - a)
            if 0 < remainder <= d - c:
                return f"{schedule.clock(a)}–{schedule.clock(b)} + {schedule.clock(c)}–{schedule.clock(c + remainder)}"
    return ""


def needs_departure(text):
    return bool(
        re.search("明早|明天早上|tomorrow morning", text, re.I)
        and re.search("飞机|航班|赶机|flight", text, re.I)
    )


def departure_times(db, events, zone, flights_only=False):
    from .trip_notifications import _flight_leg

    result = []
    for b in events:
        if b["kind"] != "trip" or not b.get("trip_item_id"):
            continue
        row = db.execute(
            "SELECT t.*,p.start_date FROM trip_items t JOIN projects p ON t.project_id=p.id WHERE t.id=? AND t.kind='transit'",
            (b["trip_item_id"],),
        ).fetchone()
        if row and (not flights_only or _flight_leg(row)):
            _, arrival = trip_status.scheduled_transit(row, row)
            result.append((b, arrival.astimezone(zone) if arrival else None))
    return result


def after_arrival(slots, departures, day):
    if any(arrival is None for _, arrival in departures):
        return []
    earliest = max(arrival for _, arrival in departures) + timedelta(hours=1)
    return [s for s in slots if day + "T" + s["start"] >= earliest.strftime("%Y-%m-%dT%H:%M")]


def briefing(db, user, turn, now, low_energy=False):
    """Each section consumes only its own data and states what hasn't been verified."""
    uid = user["id"]
    today = now.date()
    tomorrow = (today + timedelta(days=1)).isoformat()
    events = schedule.blocks_for_day(db, uid, tomorrow, user["home_timezone"])
    flight_needed = needs_departure(turn.text)
    departures = departure_times(db, events, now.tzinfo, flight_needed)
    trip = departures[0][0] if departures else None
    if flight_needed and trip and trip["start"] >= "12:00":
        trip, departures = None, []
    if not trip and not flight_needed:
        row = db.execute(
            "SELECT p.start_date FROM projects p JOIN project_members m ON p.id=m.project_id "
            "WHERE m.user_id=? AND p.domain='trip' AND p.start_date>=? ORDER BY p.start_date LIMIT 1",
            (uid, tomorrow),
        ).fetchone()
        if row:
            trip = next(
                (
                    b
                    for b in schedule.blocks_for_day(db, uid, row[0], user["home_timezone"])
                    if b["kind"] == "trip"
                ),
                None,
            )
    slots = schedule.upcoming_slots(db, uid, tomorrow, 30, capacity=user["daily_capacity_hours"], private_calendar=True)
    if departures:
        slots = after_arrival(slots, departures, tomorrow)
    elif flight_needed:
        slots = []
    if low_energy:
        slots = []
    openings = " / ".join(s["start"] + "–" + s["end"] for s in slots[:2])
    work = None if low_energy else recommendation(db, user, 20, now)
    travel_time = f"{trip['date']} {trip['start']} · {trip['badge']}" if trip else ""
    travel_zh = travel_time or (
        "没有查到明早的本人航段，请补充出发和落地时间。"
        if flight_needed
        else "没有查到可用的出发时刻，先确认交通。"
    )
    travel_en = travel_time or (
        "I need tomorrow’s departure and arrival times."
        if flight_needed
        else "Confirm transport. No departure time found."
    )
    if departures:
        travel_zh += " · 按计划落地后另留一小时换乘，实际路程待核对。"
        travel_en += " · Allowing an hour after scheduled arrival. Verify transfer time."
    plan = both(openings or "先不排新工作，已有约会保留。", openings or "Keep appointments and hold off on new work.")
    if not low_energy and schedule.unchecked_window(db, uid, tomorrow, "09:00", "20:30", user["home_timezone"]):
        for lang in plan:
            plan[lang] += " " + life_calendar.UNCHECKED[lang]
    lines = [
        both(
            "Navi · 先核对下面的限制。尚未改动日程或联系他人。",
            "Navi · Check these constraints first. No changes or messages sent.",
        ),
        both("Roam · " + travel_zh, "Roam · " + travel_en),
        {lang: f"Tempo · {tomorrow} {user['home_timezone']} {line}" for lang, line in plan.items()},
        both(
            "Forge · " + (work["title"]["zh"] if work else "暂时不增加工作。"),
            "Forge · " + (work["title"]["en"] if work else "No additional work for now."),
        ),
        both(
            "Iggy · " + ("今天先休息，保留必要约会。" if low_energy else "为休息、换乘留出余量。"),
            "Iggy · "
            + (
                "Rest today and keep essential appointments."
                if low_energy
                else "Leave time for rest and transfers."
            ),
        ),
        both(
            f"Scout · {now:%m-%d %H:%M} 核对本机日历和行程。路程、天气与实时航班状态尚未核实。",
            f"Scout · Calendar and itinerary checked {now:%m-%d %H:%M}. Travel time, weather and live flights unverified.",
        ),
    ]
    return {k: "\n".join(l[k] for l in lines) for k in ("zh", "en")}


_DAY_AGENDA = re.compile(
    r"(?:请|麻烦)?(?:帮我|给我)?(?:梳理|整理|列出|看看|看|查|总结|回顾)?(?:一下|下)?"
    r"(?:我(?:的)?)?(?:今天|今日|明天|后天)(?:我)?(?:的|有哪些|有什么)?(?:行程|日程|安排)(?:安排|有哪些|是什么)?"
    r"|(?:please )?(?:(?:show|tell|give) me |what(?:['’]s| is) (?:on )?|summari[sz]e )?"
    r"(?:my |the )?(?:(?:today|tomorrow)(?:['’]s)? (?:itinerary|schedule|agenda|plans)"
    r"|(?:itinerary|schedule|agenda|plans) (?:for )?(?:today|tomorrow))",
    re.I,
)


def day_agenda(db, user, day, trip_id):
    """Use the calendar's personal timeline, never substitute the next trip for an empty day."""
    zone = user["home_timezone"]
    blocks = schedule.blocks_for_day(db, user["id"], day, zone)
    inactive = {row["id"] for row in db.execute(
        "SELECT p.id,p.status FROM projects p JOIN project_members m ON m.project_id=p.id "
        "WHERE m.user_id=? AND p.domain='trip'", (user["id"],)
    ) if row["status"] in trip_status.INACTIVE_STATUSES}
    events = [b for b in blocks if b["track"] == "human" and b.get("trip_id") not in inactive
              and (trip_id is None or b.get("trip_id") == trip_id)]
    label = f"{day} · {zone}\n"
    if not events:
        return both(label + "这一天没有查到已排定时间的行程。", label + "No timed events found for this day.")
    def line(b, lang):
        # Calendar blocks use a display-only end for overnight and untimed arrivals.
        when = b["start"] if b["kind"] == "trip" else f"{b['start']}–{b['end']}"
        return f"{when}  {b['title'][lang]}"

    return {
        lang: label + "\n".join(
            line(b, lang) for b in events
        ) for lang in ("zh", "en")
    }


def answer(db, user, turn, *, trip_id=None):
    text = turn.text
    now = datetime.now(ZoneInfo(user["home_timezone"]))
    if _DAY_AGENDA.fullmatch(text.strip().rstrip("？?！!。. ")):
        day = agent_brain.requested_day(text, now.date()).isoformat()
        return "navi", day_agenda(db, user, day, trip_id), ["Calendar", "Trips"]
    if (re.search(r"到期|有效期|过期|换领|换发|续签|续办|续费|怎么更新|怎么办理|expir|\brenew(?:al|ing)?\b", text, re.I)
            and (not agent_brain.has_write_verb(text) or agent_brain.is_read_only_question(text))
            and (docs := personal_requests.vault_matches(db, user['id'], text)) is not None):
        actions = [personal_requests.vault_action(doc, now.date()) for doc in docs]
        if not actions:
            term = re.search(r"护照|签证|驾照|驾驶证|居留证|证照|证件|订阅|续费|passport|\bvisa\b|document|subscription", text, re.I)
            subject = term[0] if term else ""
            return "iggy", both(f"生活金库没有匹配的{subject}记录。先添加记录或核对名称。",
                                f"No matching record in Life Vault ({subject or 'renewal'}). Check the name or add the record."), ["Life Vault"]
        return "iggy", both(
            "\n".join(a['zh'] for a in actions[:5]), "\n".join(a['en'] for a in actions[:5]),
        ), ["Life Vault"]
    if re.search(
        r"记住了我|记得我哪些|记住了哪些|关于我的记忆|what do you remember about me|为什么.*(安排|排会|没排)",
        text,
        re.I,
    ):
        rules = agent_brain.active_memories(db, user["id"], turn.lead, turn.page.get("project_id"))
        items = "\n".join(
            f"· {r['content']} ({r['scope']}, {r['source']}, "
            + (
                datetime.fromtimestamp(r["expires_at"], now.tzinfo).strftime("%Y-%m-%d %H:%M %Z")
                if r.get("expires_at")
                else "—"
            )
            + ")"
            for r in rules
        )
        return (
            "navi",
            both(
                "本次可用记忆，可在伙伴设置更正或删除。\n" + (items or "没有适用记忆。"),
                "Applicable memories, editable in companion settings.\n" + (items or "No applicable memory."),
            ),
            ["Memories"],
        )
    if re.search(
        r"谁.*(结清|应还|垫付|欠|付了多少)|账本.*(结|欠|分摊)|谁还钱|who (?:still )?owes|unsettled|outstanding balance",
        text,
        re.I,
    ):
        return "navi", book_answer(db, user, turn, now.date().isoformat()), ["Ledger"]
    if re.search(r"现在几点|当地时间|那边几点|有空|空闲|可约|空档|what time|available|\b(?:is|are)\s+.*\bfree\b|"
                 r"(?:见面|开会|约会).*(?:可以|行吗)|\b(?:meet|call)\b.*\b(?:at|tomorrow)\b", text, re.I):
        result = contact_time(db, user, text, now)
        if result:
            return "tempo", result, ["Contacts"]
        if re.search(r"现在几点|当地时间|那边几点", text) and not agent_brain.chat_peer_time(text):
            for tz in timezones.COMMON_TIMEZONES:
                city = timezones.city_name(tz)
                if any(city[lang] and city[lang].casefold() in text.casefold() for lang in ("zh", "en")):
                    local = now.astimezone(ZoneInfo(tz))
                    label = f"{tz} · {local:%Y-%m-%d %H:%M %Z}"
                    return "tempo", both(label, label), ["Time zones"]
            return (
                "tempo",
                both(
                    "没有匹配的联系人时区。请提供城市或账号。",
                    "No matching contact time zone. Which city or account?",
                ),
                ["Contacts"],
            )
    if (peer := agent_brain.chat_peer_time(text)) and agent_brain.is_read_only_question(text):
        zone, clock = peer
        day = agent_brain.requested_day(text, now.astimezone(ZoneInfo(zone)).date())
        at = trip_status.scheduled_local(day, clock, zone)
        if not at:
            return (
                "tempo",
                both(
                    "该时刻处于夏令时切换，时间不明确，请指定 UTC 偏移。",
                    "Ambiguous or missing clock time. Specify the UTC offset.",
                ),
                ["Time zones"],
            )
        label = f"{day} {clock} {zone} → {at.astimezone(now.tzinfo):%Y-%m-%d %H:%M} {now.tzinfo}"
        return "tempo", both(label, label), ["Time zones"]
    if re.search(
        r"有什么会|有哪些会|有会吗|几点开会|会议列表|空档|什么时候有空|有空吗|空闲时间|free time|\bam i (?:free|available)\b|"
        r"what meetings|(?:今天|明天|后天).*会议[？?]?$",
        text,
        re.I,
    ):
        return "tempo", time_answer(db, user, text, now), ["Calendar"]
    if personal_requests.fatigued(text) or re.search(r"就做到这里|收工了|\b(?:done for today|wrap up)\b", text, re.I):
        if re.search(r"出差|出行|旅行|飞机|航班|\b(?:trip|flight)\b", text, re.I):
            return "iggy", briefing(db, user, turn, now, True), ["Calendar", "Tasks", "Trips"]
        tomorrow = (now.date() + timedelta(days=1)).isoformat()
        if re.search(r"明天|\btomorrow\b", text, re.I):
            first = next((b for b in schedule.blocks_for_day(db, user['id'], tomorrow, user['home_timezone'])
                          if b['track'] == 'human'), None)
            if first:
                return "iggy", both(f"今天可以收工。明天第一项是 {first['start']} 的「{first['title']['zh']}」。",
                                    f"You can wrap up today. Tomorrow starts at {first['start']} with {first['title']['en']}."), ["Calendar"]
        if re.search(r"先做什么|先处理什么|what (?:can|should) I do", text, re.I):
            rec = recommendation(db, user, window(text)[2] if _DURATION.search(text) else None, now, low_energy=True)
            if rec:
                return "iggy", both(rec['title']['zh'] + "。" + rec['reason']['zh'],
                                    rec['title']['en'] + ". " + rec['reason']['en']), ["Today", "Calendar"]
        return "iggy", both("今天先休息，已有约会照常。若要减负，可先顺延一段私人专注时间。",
                            "Rest for now and keep existing appointments. To lighten today, move a private focus block if one fits."), ["Calendar"]
    if re.search(r"(出差|出行|旅行|赶飞机|改签|航班取消|trip|flight)", text, re.I) and re.search(
        r"工作|调整|耽误|改计划|安排一下|项目|影响|affect.*work|reschedule|replan", text, re.I
    ):
        return "navi", briefing(db, user, turn, now), ["Trips", "Calendar", "Tasks"]
    ignore = bool(re.fullmatch(
        rf"(?:请\s*)?(?:仅|就|只)?(?:这|本)次(?:先)?忽略(?:该|这条|这项|日程)?偏好(?:[，, ]+({_QUANTITY})\s*分钟)?[。！.! ]*|"
        rf"(?:please )?ignore (?:this|the|my) (?:schedule )?preference (?:once|this time)(?:[, ]+({_QUANTITY})\s*minutes?)?[.! ]*",
        text.strip(), re.I,
    ))
    budget = _DURATION.search(text)
    if ignore or re.search(
        r"先做什么|先干什么|该做什么|从哪里开始|先处理什么|只有.*分钟|只剩.*分钟|what (?:can|should) I do|where to start",
        text,
        re.I,
    ):
        limit = window(text)[2] if budget else None
        rec = recommendation(db, user, limit, now, ignore_preference=ignore)
        if not rec:
            clock = now.strftime("%H:%M")
            end = schedule.clock(min(1440, schedule.minutes(clock) + min(120, limit or 60)))
            if schedule.unchecked_window(db, user["id"], now.date().isoformat(), clock, end, user["home_timezone"]):
                return "forge", life_calendar.UNCHECKED.copy(), ["Today", "Calendar"]
            return (
                "forge",
                both(
                    "当前没有合适的任务。可以休息，或发一句话、上传文件开始。",
                    "Nothing fits right now. Take a break or send text or a file to start.",
                ),
                ["Today"],
            )
        zh = f"建议先用 {rec['minutes']} 分钟处理「{rec['title']['zh']}」。{rec['reason']['zh']}"
        en = f"Spend {rec['minutes']} min on {rec['title']['en']}. {rec['reason']['en']}"
        if rec.get('preference'):
            command_zh = f"仅本次忽略偏好，{limit} 分钟" if limit else "仅本次忽略偏好"
            command_en = f"Ignore this preference once, {limit} minutes" if limit else "Ignore this preference once"
            zh += f" 可回复「{command_zh}」。"
            en += f' Reply “{command_en}” to recalculate.'
        return (
            "forge",
            both(zh, en),
            ["Today", "Tasks"],
        )
    return None

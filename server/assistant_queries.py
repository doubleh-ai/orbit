"""Read-only, account-scoped answers shared by Today and the chat router."""

import json
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import agent_brain, ledger, schedule, timezones, trip_status


def both(zh, en):
    return {"zh": zh, "en": en}


def current_approval(db, uid, details):
    return (
        db.execute(
            "SELECT 1 FROM tasks t LEFT JOIN project_members m ON m.project_id=t.project_id AND m.user_id=? "
            "WHERE t.id=? AND t.status!='done' AND t.due_date=? AND "
            "(m.role IN ('owner','editor') OR (t.project_id IS NULL AND t.owner_id=?))",
            (uid, details.get("task_id"), details.get("old_due"), uid),
        ).fetchone()
        is not None
    )


def recommendation(db, user, minutes=None, now=None):
    uid = user["id"]
    now = now or datetime.now(ZoneInfo(user["home_timezone"]))
    day, clock = now.date().isoformat(), now.strftime("%H:%M")
    available = min(120, minutes if minutes is not None else 60)
    for block in schedule.blocks_for_day(db, uid, day, user["home_timezone"]):
        if block["track"] == "human" and block["end"] > clock:
            if block["start"] <= clock:
                return None
            available = min(available, schedule.minutes(block["start"]) - schedule.minutes(clock))
    for start, end in schedule.memory_blocked_windows(db, uid, day):
        if start <= schedule.minutes(clock) < end:
            return None
        if schedule.minutes(clock) < start:
            available = min(available, start - schedule.minutes(clock))
    if available >= 2:
        for item in db.execute(
            "SELECT * FROM triage_items WHERE user_id=? AND status='pending' AND tier='action' "
            "AND kind IN ('milestone_approval','delegation_proposal','friend_request') "
            "ORDER BY CASE WHEN kind='milestone_approval' THEN 0 ELSE 1 END,id",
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
            if item["kind"] == "milestone_approval" and not current_approval(db, uid, details):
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
            return dict(
                title=both(item["title_zh"], item["title_en"]),
                triage_id=item["id"],
                is_sample=bool(item["is_sample"]),
                minutes=2,
                reason=both(
                    "对方在等你答复，先核对影响再决定。",
                    "Someone is waiting. Check the impact before deciding.",
                ),
            )
    available = min(
        available, round((user["daily_capacity_hours"] - schedule.planned_hours(db, uid, day)) * 60)
    )
    if available < 5:
        return None
    if db.execute("SELECT 1 FROM assistant_pauses WHERE user_id=? AND day=?", (uid, day)).fetchone():
        return None
    tasks = db.execute(
        "SELECT t.*,p.slug FROM tasks t JOIN projects p ON p.id=t.project_id JOIN project_members m ON m.project_id=p.id "
        "WHERE m.user_id=? AND m.role!='viewer' AND p.domain='work' AND t.status IN ('backlog','in_progress') "
        "AND t.assignee_kind!='agent' AND (lower(t.assignee)=lower(?) OR (t.assignee='' AND p.owner_id=?)) "
        "ORDER BY t.is_sample,CASE WHEN t.due_date!='' AND t.due_date<=? THEN 0 ELSE 1 END,t.priority, t.status='in_progress' DESC,"
        "NULLIF(t.due_date,'') IS NULL,t.due_date,t.id",
        (uid, user["username"], uid, day),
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
    members = [dict(x) for x in db.execute("SELECT * FROM ledger_participants WHERE ledger_id=?", (key,))]
    entries = [dict(x) for x in db.execute("SELECT * FROM ledger_entries WHERE ledger_id=?", (key,))]
    book = ledger.summarize_ledger(row, members, entries, viewer_uid=uid, today_str=today)

    def render(lang):
        zh = lang == "zh"
        lines = [book["name"][lang] + " · " + book["base_currency"]]
        lines.extend(f"{s['from_name']} → {s['to_name']} {s['amount_base']:.2f}" for s in book["settlements"])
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


def contact_time(db, user, text, now):
    uid = user["id"]
    matches = {}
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
        for alias in [name, (handle or "").lstrip("@")]:
            if alias and re.search(r"(?<![a-z0-9_])" + re.escape(alias) + r"(?![a-z0-9_])", text, re.I):
                matches[key] = (name, zone)
    if len(matches) > 1:
        opts = " / ".join(f"{n} · {z}" for n, z in matches.values())
        return both(
            "有多个符合的联系人，请用唯一的账号指定一位。" + opts,
            "Please specify one contact by handle. " + opts,
        )
    if not matches:
        return None
    key, (name, zone) = next(iter(matches.items()))
    if not timezones.valid_tz(zone):
        return both("还没有此联系人的时区，请提供城市。", "Which city is this contact in?")
    local = now.astimezone(ZoneInfo(zone))
    answer = f"{name} · {zone} · {local:%Y-%m-%d %H:%M} ({local:%Z})"
    if not re.search(r"有空|可约|日历|空档|空闲|available|free", text, re.I):
        return both(answer, answer)
    grant = db.execute(
        "SELECT include_trips FROM user_delegation_grants WHERE host_user_id=? AND grantee_user_id=? AND allow_view_schedule=1",
        (key, uid),
    ).fetchone()
    if not grant:
        return both(
            answer + "。你没有对方的日历权限。可分享选时链接，等待对方确认。",
            answer + ". No calendar permission. Share a booking link and wait for confirmation.",
        )
    day = agent_brain.requested_day(text, local.date()).isoformat()
    start, end, length = window(text)
    host = db.execute("SELECT * FROM users WHERE id=? AND is_active=1", (key,)).fetchone()
    if not host or zone != host["home_timezone"]:
        return both(answer + "。日历时区待核对。", answer + ". Verify the calendar time zone.")
    shared = schedule.shared_schedule_view(
        db,
        host,
        date.fromisoformat(day),
        user["home_timezone"],
        allow_view_schedule=True,
        detail_tier="free_busy",
        include_trips=bool(grant[0]),
        allow_propose=False,
    )
    blocks = shared["days"][0]["blocks"]
    times = []
    cursor = max(schedule.minutes(start), schedule._first_minute(day, local))
    while length > 0 and cursor + length <= schedule.minutes(end) and len(times) < 2:
        hit = next(
            (
                b
                for b in blocks
                if schedule.overlaps(
                    cursor, cursor + length, schedule.minutes(b["start"]), schedule.minutes(b["end"])
                )
            ),
            None,
        )
        if hit:
            cursor = schedule.minutes(hit["end"])
            continue
        at = datetime.fromisoformat(day + "T" + schedule.clock(cursor)).replace(tzinfo=ZoneInfo(zone))
        mine = at.astimezone(now.tzinfo)
        times.append(f"{at:%H:%M}–{schedule.clock(cursor + length)} ({mine:%m-%d %H:%M} {now.tzinfo})")
        cursor += length
    labels = ", ".join(times) or "—"
    return both(
        f"{answer}。对方共享日历 {day} 当地空档 {length} 分钟 {labels}。未发邀请，尚未确认。",
        f"{answer}. Their shared calendar on {day}, {length} min openings {labels}. No invitation or acceptance.",
    )


def window(text):
    afternoon = bool(re.search("下午|afternoon", text, re.I))
    start, end = (
        ("12:00", "18:00")
        if afternoon
        else (("08:00", "12:00") if re.search("明早|上午|morning", text, re.I) else ("09:00", "20:30"))
    )
    duration = re.search(r"(\d{1,3})\s*(分钟|小时|min|hour)", text, re.I)
    length = int(duration[1]) * (60 if duration[2].lower() in ("小时", "hour") else 1) if duration else 30
    return start, end, length


def time_answer(db, user, text, now):
    uid = user["id"]
    day = agent_brain.requested_day(text, now.date()).isoformat()
    start, end, length = window(text)
    if re.search(r"空档|有空|空闲|空余|available|free time", text, re.I):
        slots = schedule.upcoming_slots(db, uid, day, length, day_start=start, day_end=end)
        label = f"{day} · {user['home_timezone']} · {length} min"
        times = " / ".join(s["start"] + "–" + s["end"] for s in slots[:3])
        return both(
            label + " · " + (times or "没有符合条件的空档。"), label + " · " + (times or "No matching slots.")
        )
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
            or ("没有会议。" if lang == "zh" else "No meetings.")
        )
        for lang in ("zh", "en")
    }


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
    slots = schedule.upcoming_slots(db, uid, tomorrow, 30, capacity=user["daily_capacity_hours"])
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
    lines = [
        both(
            "Navi · 先核对下面的限制。尚未改动日程或联系他人。",
            "Navi · Check these constraints first. No changes or messages sent.",
        ),
        both("Roam · " + travel_zh, "Roam · " + travel_en),
        both(
            f"Tempo · {tomorrow} {user['home_timezone']} " + (openings or "先不排新工作，已有约会保留。"),
            f"Tempo · {tomorrow} {user['home_timezone']} "
            + (openings or "Keep appointments and hold off on new work."),
        ),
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


def answer(db, user, turn):
    text = turn.text
    now = datetime.now(ZoneInfo(user["home_timezone"]))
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
    if re.search(r"现在几点|当地时间|那边几点|有空|空闲|可约|空档|what time|available|is .*free", text, re.I):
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
        r"有什么会|有哪些会|有会吗|几点开会|会议列表|空档|什么时候有空|有空吗|空闲时间|free time|what meetings|(?:今天|明天|后天).*会议[？?]?$",
        text,
        re.I,
    ):
        return "tempo", time_answer(db, user, text, now), ["Calendar"]
    if re.search(
        r"有点累|太累|累了|生病|不舒服|暂停打卡|加班了|扛不住|就做到这里|疲劳|tired|exhausted|feeling sick",
        text,
        re.I,
    ):
        return "iggy", briefing(db, user, turn, now, True), ["Calendar", "Tasks", "Trips"]
    if re.search(r"(出差|出行|旅行|赶飞机|改签|航班取消|trip|flight)", text, re.I) and re.search(
        r"工作|调整|耽误|改计划|安排一下|项目|影响|affect.*work|reschedule|replan", text, re.I
    ):
        return "navi", briefing(db, user, turn, now), ["Trips", "Calendar", "Tasks"]
    budget = re.search(r"(\d{1,3})\s*(?:分钟|min)", text, re.I)
    if re.search(
        r"先做什么|先干什么|该做什么|从哪里开始|先处理什么|只有.*分钟|只剩.*分钟|what (?:can|should) I do|where to start",
        text,
        re.I,
    ):
        rec = recommendation(db, user, int(budget[1]) if budget else None, now)
        if not rec:
            return (
                "forge",
                both(
                    "当前没有合适的任务。可以休息，或发一句话、上传文件开始。",
                    "Nothing fits right now. Take a break or send text or a file to start.",
                ),
                ["Today"],
            )
        return (
            "forge",
            both(
                f"建议先用 {rec['minutes']} 分钟处理「{rec['title']['zh']}」。{rec['reason']['zh']}",
                f"Spend {rec['minutes']} min on {rec['title']['en']}. {rec['reason']['en']}",
            ),
            ["Today", "Tasks"],
        )
    return None

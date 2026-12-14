"""Reader-scoped, itinerary-based progress for companion chat."""

import re
from datetime import UTC, date, timedelta
from zoneinfo import ZoneInfo

from . import agent_brain, timezones, travel, trip_status

_PROGRESS = re.compile(
    r"(?:行程|出行|旅行|旅程|差旅)(?:现在|目前|的)?(?:进度|进展|到哪|进行到|下一站|下一步)|"
    r"我的?(?:航班|飞机|航段).{0,20}(?:起飞|落地|抵达|到达|到哪|状态|动态)|"
    r"我.{0,12}(?:到哪(?:儿|里)?了|在哪(?:儿|里)?了|(?:起飞|落地|抵达|到达).{0,20}(?:了吗|了么|[？?])|"
    r"已经(?:落地|抵达|到达))|我(?:现在|目前|今天|已经|到底|是不是|是否){0,3}到"
    r"(?!期|账|底|时候|几点)[^，。！？,?!\n]{0,20}了(?:吗|么|没|[？?])|"
    r"我(?:现在|目前)在(?:哪(?:儿|里)?|什么地方)(?:了|[。？！?!.]|$)|下一站(?:是|在哪)|"
    r"\b(?:(?:trip|travel|itinerary) (?:progress|status)|progress (?:of|on) (?:my|the) (?:trip|itinerary)|"
    r"where am i (?:now|on (?:my|the) (?:trip|itinerary))|(?:have i|did i) (?:already )?(?:land|landed|arrive|arrived)|"
    r"(?:has|did) my (?:flight|plane) .{0,20}(?:take off|depart|land|arrive)|my (?:current )?flight status|"
    r"(?:what(?:'s| is) |where (?:is|am i going) )?next (?:on|in|for) (?:my|the) (?:trip|itinerary))\b",
    re.IGNORECASE,
)
_TRIPS_SHORT = re.compile(
    r"(?:我现在在哪(?:儿|里)?|我到哪(?:儿|里)?了|现在到哪(?:儿|里)?了|我到了吗|"
    r"(?:接下来|下一步|下一站)我?(?:该|要)?去哪(?:儿|里)?|where am i|have i landed)[?？。.! ]*",
    re.I,
)
_REPORT_ZH = re.compile(
    r"^我(?P<recent>已经|已|刚刚|刚)?"
    r"(?P<verb>到达|抵达|落地(?:在|于)?|到了|下飞机|到(?!期|账|底|时候|几点|手|位|货|岗))"
    r"(?P<place>[^，。！？,?!\n]{0,40}?)(?P<ending>[了啦喽]?)\s*(?:[，。！,.!]|$)"
)
_REPORT_EN = re.compile(
    r"^i(?: have|['’]ve)? (?:already |just )?(?:arrived|landed)(?: (?:in|at) ([^,!?\.\n]{1,40}))?(?:[,.!]|$)", re.I,
)


def arrival_report(text: str) -> str | None:
    """Recognize an affirmative first-person report. Empty means no place was stated."""
    match = _REPORT_ZH.match(text.strip())
    if match:
        place = match["place"].strip()
        # A bare 到 can also introduce a future plan (我到札幌再联系你).
        if match["verb"] == "到" and not (match["recent"] or match["ending"]):
            return None
        if not re.search(r"吗|么|没|否|可能|应该|的话|是不是|昨天|前天|上周|上次|去年|哪|什么时候|^时候|"
                         r"再|以后|之后|就|才能|还要|还需", place):
            return place
    match = _REPORT_EN.match(text.strip())
    if match:
        place = (match[1] or "").strip()
        if not re.search(r"\b(?:if|maybe|probably|yesterday|last|ago)\b", place, re.I):
            return place
    return None


def requested(text: str, cabin: str) -> bool:
    return bool(_PROGRESS.search(text) or (cabin == "trips" and _TRIPS_SHORT.fullmatch(text))
                or arrival_report(text) is not None)


def _trip(db, user, project_id, now):
    rows = db.execute(
        "SELECT p.* FROM projects p JOIN project_members m ON m.project_id=p.id "
        "WHERE m.user_id=? AND p.domain='trip' AND (? IS NULL OR p.id=?)",
        (user["id"], project_id, project_id),
    )
    candidates = []
    for row in rows:
        if project_id is None and row["status"] in trip_status.INACTIVE_STATUSES:
            continue
        window = trip_status.personal_window(db, row, user["username"], user["home_timezone"])
        if project_id is not None:
            return row, window
        if window and window.until >= now - timedelta(days=2):
            active = window.departure <= now < window.until
            upcoming = window.departure > now
            # Match the current trip shield for active/upcoming trips, otherwise use the recent return.
            rank = 0 if active else 1 if upcoming else 2
            when = window.departure.timestamp() if rank < 2 else -window.until.timestamp()
            candidates.append((rank, when, row["id"], row, window))
    if candidates:
        return min(candidates)[-2:]
    return None, None


def _planned_time(instant):
    if instant is None:
        return None
    return {"at": instant.isoformat(), "timezone": instant.tzinfo.key}


def _record(item, day, start, end):
    return {
        "id": item["id"], "kind": item["kind"], "date": day.isoformat(),
        "title": {lang: (item[f"title_{lang}"] or item["title_zh"] or item["title_en"])[:120] for lang in ("zh", "en")},
        "badge": item["code_badge"][:24],
        "scope": "assigned" if travel.parse_travelers_json(item["travelers_json"]) else "shared",
        "scheduled_start": _planned_time(start), "scheduled_end": _planned_time(end),
    }


def _timeline(db, project, username, now):
    current, past, upcoming = [], [], []
    unresolved = 0
    if not project["start_date"]:
        return None, None, None, unresolved
    base = date.fromisoformat(project["start_date"])
    for row in db.execute(
        "SELECT * FROM trip_items WHERE project_id=? AND kind IN ('transit','activity','stay') AND day_index>0 ORDER BY id",
        (project["id"],),
    ):
        item = dict(row)
        if not travel.item_applies_to_traveler(item, username):
            continue
        day = base + timedelta(days=item["day_index"] - 1)
        if item["kind"] == "transit":
            start, end = trip_status.scheduled_transit(project, item)
            unresolved += int(start is None or end is None)
        else:
            start = trip_status.scheduled_local(day, item["start_time"], project["timezone"])
            end = None

        record = _record(item, day, start, end)
        start_utc = start.astimezone(UTC) if start is not None else None
        end_utc = end.astimezone(UTC) if end is not None else None
        if start_utc and start_utc > now:
            upcoming.append((start_utc, item["id"], record))
        elif item["kind"] == "transit":
            if start_utc and end_utc and start_utc <= now < end_utc:
                current.append((start_utc, item["id"], record))
            elif end_utc and end_utc <= now:
                past.append((end_utc, item["id"], record))
            elif start_utc and start_utc <= now:
                past.append((start_utc, item["id"], record))
            elif end_utc:
                upcoming.append((end_utc, item["id"], record))
        elif start is None and timezones.valid_tz(project["timezone"]):
            zone = ZoneInfo(project["timezone"])
            if day > now.astimezone(zone).date():
                day_boundary = trip_status.scheduled_local(day, "00:00", project["timezone"])
                if day_boundary is not None:
                    upcoming.append((day_boundary.astimezone(UTC), item["id"], record))

    return (max(current)[-1] if current else None, max(past)[-1] if past else None,
            min(upcoming)[-1] if upcoming else None, unresolved)


def _recent_arrival(db, user, project_id, mode, seat, now):
    if project_id is None:
        return None
    rows = db.execute(
        "SELECT content_zh FROM agent_messages WHERE user_id=? AND project_id=? AND mode=? AND sender_kind='user' "
        "AND (mode!='direct' OR speaker_slug=?) AND created_at BETWEEN ? AND ? ORDER BY id DESC LIMIT 8",
        (user["id"], project_id, mode, seat, int((now - timedelta(hours=12)).timestamp()), int(now.timestamp())),
    )
    for row in rows:
        if (place := arrival_report(agent_brain.chat_instruction(row["content_zh"]))) is not None:
            return place
    return None


def snapshot(db, user, project_id, *, text="", mode="router", seat="", include_report=False):
    now = timezones.datetime.now(UTC)
    project, window = _trip(db, user, project_id, now)
    result = {"as_of": now.isoformat(), "trip_id": None, "flight_status": "unconfirmed", "physical_location": "unknown"}
    if include_report:
        place = arrival_report(text)
        if place is None and project is not None:
            place = _recent_arrival(db, user, project["id"], mode, seat, now)
        if place is not None:
            result["user_reported_arrival"] = {"place": place}
    if project is None:
        return result

    phase = "dates_unknown"
    if project["status"] in trip_status.INACTIVE_STATUSES:
        phase = "inactive"
    elif window:
        phase = "before_trip" if now < window.departure else "after_trip" if now >= window.until else "planned_trip_window"
    elif project["start_date"]:
        phase = "no_applicable_itinerary"
    if phase == "inactive":
        current, previous, upcoming, unresolved = None, None, None, 0
    else:
        current, previous, upcoming, unresolved = _timeline(db, project, user["username"], now)
    result.update({
        "trip_id": project["id"], "title": {lang: project[f"name_{lang}"][:100] for lang in ("zh", "en")},
        "phase": phase, "scope": "reader_assigned_and_shared", "current_scheduled_transit": current,
        "previous_scheduled_transit": previous, "next_scheduled_item": upcoming,
        "transits_with_unresolved_time": unresolved,
    })
    return result


def _time_label(value):
    return f"{value['at'][:16].replace('T', ' ')} ({value['timezone']})"


def _item_label(item, lang):
    return f"{item['badge']} · {item['title'][lang]}".strip(" ·")


def reply(progress):
    zh, en = [], []
    if reported := progress.get("user_reported_arrival"):
        place = reported["place"]
        zh.append(f"你在聊天中报备已抵达{place}。")
        en.append(f"You reported arriving{' at ' + place if place else ''} in this chat.")
    if progress["trip_id"] is None:
        zh.append("当前没有可核对的个人行程。")
        en.append("I found no current personal itinerary to check.")
        return " ".join(zh), " ".join(en), {"zh": [], "en": []}

    trip_id = progress["trip_id"]
    title = progress["title"]
    phases = {
        "inactive": ("这份行程已结束、取消或归档。", "This trip is completed, cancelled or archived."),
        "before_trip": ("按行程计划，出行时段尚未开始。", "Your planned travel window hasn’t started."),
        "planned_trip_window": ("按行程计划，当前处于出行时段。", "You’re within the planned travel window."),
        "after_trip": ("按行程计划，出行时段已结束。", "Your planned travel window has ended."),
        "no_applicable_itinerary": ("没有与你相关的个人或共享行程节点。", "There are no personal or shared itinerary items for you."),
        "dates_unknown": ("行程日期还未确定。", "Trip dates are unavailable."),
    }
    phase_zh, phase_en = phases[progress["phase"]]
    zh.append(f"「{title['zh']}」{phase_zh}")
    en.append(f"{title['en']}. {phase_en}")
    citations = {"zh": [f"行程 #{trip_id}"], "en": [f"Trip #{trip_id}"]}
    if item := progress["current_scheduled_transit"]:
        end = _time_label(item["scheduled_end"])
        zh.append(f"按时刻表，{_item_label(item, 'zh')} 处于计划途中，计划 {end} 抵达。")
        en.append(f"{_item_label(item, 'en')} is within its scheduled transit window, with arrival scheduled for {end}.")
    elif item := progress["previous_scheduled_transit"]:
        if item["scheduled_end"]:
            end = _time_label(item["scheduled_end"])
            zh.append(f"{_item_label(item, 'zh')} 的计划抵达时间 {end} 已过。")
            en.append(f"The scheduled arrival of {_item_label(item, 'en')} at {end} has passed.")
        else:
            start = _time_label(item["scheduled_start"])
            zh.append(f"{_item_label(item, 'zh')} 的计划出发时间 {start} 已过，计划抵达时间无法确定。")
            en.append(f"The scheduled departure of {_item_label(item, 'en')} at {start} has passed. The scheduled arrival time is unresolved.")
    if next_item := progress["next_scheduled_item"]:
        start, end = next_item["scheduled_start"], next_item["scheduled_end"]
        if start is None and end is not None:
            zh.append(f"{_item_label(next_item, 'zh')} 计划在 {_time_label(end)} 抵达，计划出发时间无法确定。")
            en.append(f"{_item_label(next_item, 'en')} is scheduled to arrive at {_time_label(end)}. The scheduled departure time is unresolved.")
        else:
            next_time = _time_label(start) if start else next_item["date"]
            zh.append(f"下一项计划是 {next_time} 的{_item_label(next_item, 'zh')}。")
            en.append(f"Next on your itinerary is {_item_label(next_item, 'en')} on {next_time}.")
    if progress["transits_with_unresolved_time"] and not item:
        zh.append("部分交通节点缺少可确定的时刻或时区。")
        en.append("Some transport times or time zones are unresolved.")
    zh.append("Orbit 没有核实实际起降或当前位置。")
    en.append("Orbit has no verified departure, arrival or current location.")
    return " ".join(zh), " ".join(en), citations

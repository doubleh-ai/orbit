"""Small, explicit private requests that do not require a cloud planner."""

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import agent_brain, ledger, seed, timezones


_ZONES = {timezones.city_name(zone)["zh"] + "时间": zone for zone in timezones.COMMON_TIMEZONES}
_ZONES.update({timezones.city_name(zone)["en"].lower() + " time": zone for zone in timezones.COMMON_TIMEZONES})
_ZONES.update({"日本时间": "Asia/Tokyo", "北京时间": "Asia/Shanghai", "中国时间": "Asia/Shanghai"})


def named_timezones(text, home):
    lower = text.casefold()
    zones = {zone for name, zone in _ZONES.items() if name.casefold() in lower}
    zones.update(zone for zone in re.findall(r"\b[A-Z][A-Za-z_]+/[A-Za-z_/]+\b", text) if timezones.valid_tz(zone))
    if re.search(r"我这边|我的时间|\bmy (?:local )?time\b", text, re.I):
        zones.add(home)
    return zones


@dataclass(frozen=True)
class Reminder:
    title: str
    when: datetime | None


def read_only(text: str, *, protecting_existing: bool = False) -> bool:
    if habit_refusal(text) and not agent_brain.is_read_only_question(text):
        return False
    movement = "" if protecting_existing else "|动"
    return bool(re.search(
        r"只(?:告诉我|查询|看一下|读|看看)|(?:别|不要|不用|不许|无需|禁止|先不|暂不)(?:再|帮我|给我|自动|直接|替我|\s)*"
        rf"(?:加|增|建|新建|创建|提醒|记|写|录|安排|排|提交|保存|导入|更新|修改|删除{movement})|"
        r"(?:别|不要|不用|不许|无需|禁止|先不|暂不)(?:再|帮我|给我|自动|直接|替我|\s)*(?:(?:把|将)[^。；\n]{0,160})?"
        r"(?:设置?为|标记?为|标成|调整为|移到|推迟到|改到|改成|改为)|"
        r"\b(?:do not|don['’]t|never)\s+(?:set|mark|reschedule|add|create|save|schedule|book|edit|change|log|record|delete|remind)\b",
        text, re.I,
    ))


def unsupported_change(text: str) -> bool:
    return bool(re.match(
        r"^(?:请|麻烦|帮我|给我|\s)*(?:取消|删除|撤销|推迟|改期|我(?:今天|现在)?(?:很|太|有点)?累|"
        r"(?:cancel|delete|undo|postpone|reschedule)\b)", text, re.I,
    ))


def parse_number(token: str) -> int:
    if token.isdigit():
        return int(token)
    if token in ("a", "an", "one"):
        return 1
    if token == "两":
        return 2
    digits = "零一二三四五六七八九"
    if token in digits and len(token) == 1:
        return digits.index(token)
    if re.fullmatch("[一二三四五六七八九]?十[一二三四五六七八九]?", token):
        a, b = token.split("十")
        return (digits.index(a) if a else 1) * 10 + (digits.index(b) if b else 0)
    return -1


_FATIGUE = re.compile(r"有点累|太累|累了|生病|不舒服|加班了|扛不住|疲劳|\b(?:tired|exhausted|feeling sick)\b", re.I)
_HABIT_REFUSAL = re.compile(
    r"(?:别|不要|不用|不再)(?:再|给我|\s)*提醒(?:我)?(?:去|做)?\s*(?:习惯(?:打卡)?|打卡)|"
    r"暂停(?:今天的?)?(?:打卡|习惯提醒)|\b(?:don['’]t|do not|stop) (?:remind(?:ing)? me (?:about|to log)|"
    r"(?:sending )?)\s*(?:my )?(?:habit|check-in)|\b(?:don['’]t|do not|stop) remind(?:ing)? me to check in|"
    r"\bpause (?:today's )?habit reminders", re.I,
)


def fatigued(text):
    return bool(_FATIGUE.search(text))


def habit_refusal(text):
    return any(_HABIT_REFUSAL.search(clause) and not re.search(
        r"明天|明早|后天|以后|永远|永久|下周|每天|\b(?:tomorrow|forever|every day|from now on|next week)\b", clause, re.I,
    ) for clause in re.split(r"[，。；;,.!?！？\n]", text))


_VAULT_TERMS = (
    (r"护照|\bpassport\b", "document", ("护照", "passport")),
    (r"签证|\bvisa\b", "document", ("签证", "visa")),
    (r"驾照|驾驶证|\bdriv(?:er['’]?s?|ing) licen[cs]e\b", "document", ("驾照", "驾驶证", "licence", "license")),
    (r"居留许可|居留证|\bresidence permit\b", "document", ("居留许可", "居留证", "residence permit")),
    (r"证照|证件|\bdocument\b", "document", ()),
    (r"续费|订阅|\bsubscription\b", "subscription", ()),
)


def vault_matches(db, uid, text):
    kinds = [(kind, aliases) for pattern, kind, aliases in _VAULT_TERMS if re.search(pattern, text, re.I)]
    items = db.execute("SELECT * FROM life_vault WHERE user_id=? ORDER BY expiry_date='',expiry_date,id", (uid,)).fetchall()
    lower = text.casefold()
    titles = [(r['id'], title.casefold()) for r in items for title in (r['title_zh'], r['title_en'])
              if title and title.casefold() in lower]
    labels = {title for _, title in titles}
    named_ids = {id_ for id_, title in titles if not any(title != other and title in other for other in labels)}
    dates = set(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text))
    if named_ids:
        return [r for r in items if r['id'] in named_ids and (not dates or r['expiry_date'] in dates)]
    if not kinds:
        return None
    specific = [(k, a) for k, a in kinds if a]
    return [r for r in items if (not dates or r['expiry_date'] in dates) and any(
        r['kind'] == kind and (not aliases or any(a in (r['title_zh'] + ' ' + r['title_en']).casefold() for a in aliases))
        for kind, aliases in (specific or kinds)
    )]


def vault_action(row, today):
    try:
        expiry = date.fromisoformat(row['expiry_date'])
    except ValueError:
        expiry = None
    zh, en = row['title_zh'] or row['title_en'], row['title_en'] or row['title_zh']
    if expiry is None:
        return {"zh": f"{zh} · 未登记到期日。先核对原件或账单，再补录日期。",
                "en": f"{en} · No expiry recorded. Check the original or bill, then add the date."}
    days = (expiry - today).days
    if days < 0:
        status = (f"已过期 {abs(days)} 天", f"Expired {abs(days)} days ago")
    elif days == 0:
        status = ("今天到期", "Expires today")
    else:
        status = (f"还有 {days} 天", f"{days} days remaining")
    if row['kind'] == 'document':
        next_step = ("先确认办理地，再向主管机构核对材料、预约入口和当前处理时间。",
                     "Choose where to renew, then check the issuing authority for documents, appointments and current processing times.")
    elif row['kind'] == 'subscription':
        next_step = ("到服务商账单页核对自动续费和扣款日期，再决定是否续费。",
                     "Check auto-renewal and the billing date with the provider, then decide whether to renew.")
    else:
        next_step = ("核对下次办理日期。", "Verify the date of the next action.")
    return {"zh": f"{zh} · {expiry} · {status[0]}。{next_step[0]}",
            "en": f"{en} · {expiry} · {status[1]}. {next_step[1]}"}


_CLOCK = r"(?:\d{1,2}|[零一二三四五六七八九十两]{1,3})(?:点(?:半|\d{1,2}分?)?|[:：]\d{2})"
TIME_CHANGE = re.compile(
    rf"(?:改成|改到|改为|调整到|推迟到)\s*((?:大?后天|今[天晚]|明[天早晚]|(?:下|本|这)?(?:周|星期)[一二三四五六日天])?"
    rf"(?:上午|中午|下午|傍晚|晚上)?\s*{_CLOCK})(?![\d点])"
)


def changed_time(value: str, original: datetime, now: datetime | None = None) -> datetime | None:
    """An hour-only correction preserves the original local day and timezone."""
    if not re.search(r"今天|今晚|明[天早晚]|后天|周|星期", value):
        value = f"{original:%Y-%m-%d} " + value
    parsed = reminder(value + "提醒我核对", str(original.tzinfo), now)
    return parsed.when if parsed else None


def reminder(text: str, zone: str, now: datetime | None = None) -> Reminder | None:
    """An explicit request creates an in-app reminder. Never guess an incomplete or ambiguous time."""
    keyword = re.search(r"提醒我|\bremind me\b", text, re.I)
    if not keyword or habit_refusal(text) or agent_brain.instruction_on_hold(text) or re.search(
        r"[?？]|能不能|可不可以|会不会|可以吗|别提醒|不要提醒|不用提醒|暂停提醒|取消提醒|"
        r"(?:没退|没到账|没有到账).*再提醒|\b(?:can|could|would) you\b", text, re.I
    ):
        return None
    adjustments = list(TIME_CHANGE.finditer(text))
    if adjustments and adjustments[0].start() > keyword.start():
        # Multiple alternatives or a veto cannot be treated as a confirmed time.
        if (len(adjustments) != 1 or len(re.findall(_CLOCK, text)) > 2 or
                re.search(r"不要改|不改|别改|或者|还是|改错", text)):
            return Reminder("", None)
        initial = reminder(text[:adjustments[0].start()].rstrip(" ，,。;；\n"), zone, now)
        if not initial or initial.when is None:
            return Reminder("", None)
        return Reminder(initial.title, changed_time(adjustments[0][1], initial.when, now))
    prefix = re.split(r"[，。！!,;\n；]", text[:keyword.start()])[-1]
    suffix = re.split(r"[，。！!,;\n；]", text[keyword.end():].strip(" ，,。:："))[0]
    # Unpunctuated dictation may continue with a separate instruction to log a charge.
    # Keep amounts in the reminder itself (for example, "提醒我付车费80元").
    clauses = re.split(
        r"(?:然后|接着|顺便|再帮我|并且|同时)\s*(?:帮我)?(?:再)?(?:记(?:一笔|下|个|账)?|暂存)(?=.{0,30}\d)"
        r"|\s+and\s+(?:then\s+)?(?:log|record|draft)\b(?=.{0,30}\d)",
        suffix, maxsplit=1, flags=re.I,
    )
    if len(clauses) == 2 and ledger._ledger_payment(clauses[1], "")[1]["currency"]:
        suffix = clauses[0].rstrip()
    segment = (prefix + " " + suffix).strip().lower()
    # Resolve tomorrow in the named zone, not the device zone. Never infer a zone from
    # a destination or contact in the body of the reminder.
    named = [label for label in _ZONES if label in segment]
    if len(named) > 1:
        return Reminder("", None)
    if named:
        zone = _ZONES[named[0]]
        segment = segment.replace(named[0], "")
    here = ZoneInfo(zone)
    now = (now or datetime.now(UTC)).astimezone(here)
    unclear = Reminder("", None)
    if re.search(r"每天|每周|每月|每隔|时间|当地|日本|伦敦|东京|北京|上海|纽约|[年月日]|[0-9零一二三四五六七八九十几]\s*号|\b(?:utc|gmt|every|daily|weekly)\b", segment):
        return unclear
    n = r"(?:\d{1,4}|[零一二三四五六七八九十两]{1,3}|one|an?)"
    delta = re.search(rf"({n}|半)\s*(?:个)?(分钟|小时)后|\bin\s+({n})\s+(minutes?|hours?)\b", segment)
    absolute = re.search(rf"({n})\s*(?:点(?:(半|\d{{1,2}})分?)?|[:：](\d{{2}}))\s*(am|pm)?", segment)
    if delta:
        if absolute:
            return unclear
        amount, unit = delta[1] or delta[3], delta[2] or delta[4]
        hours = unit.startswith(("小时", "hour"))
        minutes = 30 if amount == "半" and hours else parse_number(amount) * (60 if hours else 1)
        if not 0 < minutes <= 7 * 1440:
            return unclear
        when = (now.astimezone(UTC) + timedelta(minutes=minutes)).astimezone(here)
    elif absolute:
        hour = parse_number(absolute[1])
        minute = 30 if absolute[2] == "半" else int(absolute[2] or absolute[3] or 0)
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return unclear
        if hour < 12 and (absolute[4] == "pm" or re.search("下午|傍晚|晚上|今晚|明晚|中午|tonight", segment)):
            hour += 12
        if hour == 12 and absolute[4] == "am":
            hour = 0
        day = agent_brain.requested_day(segment, now.date())
        when = datetime(day.year, day.month, day.day, hour, minute, tzinfo=here)
        if (when <= now or when.utcoffset() != when.replace(fold=1).utcoffset()
                or when.astimezone(UTC).astimezone(here) != when):
            return unclear
    else:
        return unclear
    # Only the thing to do belongs on the card, not the entire conversation.
    match = delta or absolute
    title = segment[match.end():].strip(" ，。:：,").removeprefix("to ").strip()
    if not title or re.match(r"^(?:后|或者|还是|和|到|再过|[-–~]|\d)", title):
        return unclear
    return Reminder(suffix[-len(title):][:150], when)


def reminder_label(user, when):
    label = f"{when:%Y-%m-%d %H:%M} · {when.tzinfo}"
    if str(when.tzinfo) != user["home_timezone"]:
        home = when.astimezone(ZoneInfo(user["home_timezone"]))
        label += f" / {home:%Y-%m-%d %H:%M} · {home.tzinfo}"
    return label


def set_reminder(db, user, request: Reminder, gear: str, *, channel=None, origin=None) -> tuple[str, str]:
    when = request.when
    if not when or when.timestamp() <= datetime.now(UTC).timestamp():
        return ("还没设提醒。请给我一个明确的未来时间和事项，例如「30 分钟后提醒我打电话」。",
                "No reminder set. Include a future time and an action, like “Remind me in 30 minutes to call home”.")
    if gear == "shadow":
        return "观察模式下未设置提醒。", "No reminder set in observation mode."
    label = reminder_label(user, when)
    if db.execute(
        "SELECT 1 FROM triage_items WHERE user_id=? AND kind='personal_reminder' AND status='snoozed' "
        "AND title_zh=? AND wake_at=? AND json_extract(payload_json,'$.channel') IS ?",
        (user["id"], request.title, int(when.timestamp()), channel),
    ).fetchone():
        return (f"「{request.title}」已有 {label} 的私人提醒，未重复创建。",
                f"Private reminder already set for {label}: {request.title}.")
    item = seed.add_triage(db, user["id"], "action", "navi", "personal_reminder",
                           request.title, request.title, [label], [label],
                           payload={"channel": channel, "origin": origin, "timezone": str(when.tzinfo)})
    db.execute("UPDATE triage_items SET status='snoozed',wake_at=? WHERE id=?", (int(when.timestamp()), item))
    return (f"已设私人提醒「{request.title}」，{label} 在「今天」显示。可在「稍后」取消，仅应用内提醒。",
            f"Private reminder set for {label} in Today: {request.title}. In-app only. Cancel it under Snoozed.")


def move_reminder(db, user, item, when):
    label = reminder_label(user, when)
    changed = db.execute(
        "UPDATE triage_items SET wake_at=?, bullets_json=? WHERE user_id=? AND id=? "
        "AND status='snoozed' AND kind='personal_reminder' AND wake_at=? AND wake_at>unixepoch() AND payload_json=?",
        (int(when.timestamp()), json.dumps({"zh": [label], "en": [label]}), user["id"],
         item["id"], item["wake_at"], item["payload_json"]),
    ).rowcount
    return changed and label

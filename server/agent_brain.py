"""Grounded companion plans and recurring scheduling preferences."""

import base64
import hashlib
import json
import logging
import os
import re
import stat
import time
import unicodedata
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from . import action_receipts, config, ledger as ledger_mod, skill_privacy, timezones, travel, trip_calendar, trip_changes, trip_status

AGENT_ALIASES = {
    "orbit": "navi", "atlas": "tempo", "forge": "forge",
    "voyager": "roam", "pace": "iggy", "iggy": "iggy", "hearth": "scout",
}
AGENT_KEYS = frozenset((*AGENT_ALIASES, *AGENT_ALIASES.values()))
SEAT_PERSONAS = {
    "navi": {"aliases": ("总管秘书", "总管", "德文"), "focus": ("triage", "tasks", "schedule"),
             "zh": "我可以帮你梳理优先级和待确认事项。", "en": "I can help sort priorities and approvals."},
    "tempo": {"aliases": ("日程与时区官", "日程官", "时区官"), "focus": ("schedule", "memories", "trips"),
              "zh": "我可以帮你找空档、对齐日程和时区。", "en": "I can help find open time and coordinate across time zones."},
    "forge": {"aliases": ("项目与研发官", "研发官", "项目官", "研发"), "focus": ("tasks", "schedule", "triage"),
              "zh": "我可以帮你推进项目、核对任务进度。", "en": "I can help move projects forward and check task progress."},
    "roam": {"aliases": ("出行与差旅管家", "差旅管家", "出行管家", "差旅"), "focus": ("trips", "schedule", "vault"),
             "zh": "我可以帮你核对行程和交通衔接。", "en": "I can help check itineraries and travel connections."},
    "iggy": {"aliases": ("节律与习惯陪跑官", "习惯陪跑官", "节律教练", "习惯"), "focus": ("habits", "schedule", "vault"),
             "zh": "我可以陪你安排专注时间和习惯打卡。", "en": "I can help make time for focus and habits."},
    "scout": {"aliases": ("深度调研与攻略官", "调研官", "攻略官", "阿比"), "focus": ("trips", "vault", "tasks"),
              "zh": "我可以帮你核实信息和排查风险。", "en": "I can help check information and flag risks."},
}
_SEAT_MENTIONS = {alias: slug for slug, seat in SEAT_PERSONAS.items() for alias in (slug, *seat["aliases"])}
_MENTION = re.compile(
    r"(?<![A-Za-z0-9_.+-])@(?:" + "|".join(
        f"{re.escape(alias)}(?![A-Za-z0-9_.-])" if alias.isascii() else re.escape(alias)
        for alias in sorted(_SEAT_MENTIONS, key=len, reverse=True)
    ) + ")", re.IGNORECASE,
)
_PEER_ZONES = {
    "alex": "Europe/London", "lin": "Asia/Tokyo", "伦敦": "Europe/London", "london": "Europe/London",
    "东京": "Asia/Tokyo", "tokyo": "Asia/Tokyo", "纽约": "America/New_York", "new york": "America/New_York",
    "美西": "America/Los_Angeles", "旧金山": "America/Los_Angeles", "san francisco": "America/Los_Angeles",
    "柏林": "Europe/Berlin", "悉尼": "Australia/Sydney", "sydney": "Australia/Sydney",
    "新加坡": "Asia/Singapore", "singapore": "Asia/Singapore",
}
_BOOKING = re.compile(r"确认单|确认号|预订确认|booking confirmed", re.IGNORECASE)
_FLIGHT_QUERY = re.compile(r"查.*(航班|机票)|搜.*(航班|机票)|返程航班|flights?\s+from|search.*flights?", re.IGNORECASE)
_TRIP_AUDIT = re.compile(r"天气|动线|排雷|店休|\b(?:weather|radar)\b|audit.*itinerary", re.IGNORECASE)
_MULTISTEP = re.compile(r"拆解|拆成|拆一下|多步|全套|整包|排期并|break\s*down|decompose|manifest|multi[- ]?step|checklist\s+and\s+schedule", re.IGNORECASE)
_GREETING = re.compile(
    r"(?:hi|hello|hey|good (?:morning|afternoon|evening)|thanks?(?: you)?|test(?:ing)?|ping|你好(?:呀|啊)?|您好|"
    r"哈[啰喽]|嗨|在吗|谢谢(?:你)?|多谢|测试(?:一下)?|早上好|早安|晚安)", re.IGNORECASE,
)
_CAPABILITY = re.compile(
    r"你(?:们)?(?:有|都?有|现在有|具备)(?:哪些|什么)权限|你(?:能|可以)(?:直接)?(?:做|操作)哪些|what permissions do you have|"
    r"(?:支持|能看|能识别|能上传|能读|能发|可以看|可以发|会看|能不能看).{0,4}(?:图|照片)|"
    r"(?:支持|什么|哪个|用的|用什么).{0,5}模型|怎么用|你是谁|你能做什么|有什么功能|"
    r"\b(?:who are you|what can you do|how (?:do i|to) use|which model|what model|"
    r"(?:see|read|analy[sz]e|support|upload|send|accept) (?:an? |the |my )?(?:images?|photos?|pictures?))\b",
    re.IGNORECASE,
)
_INQUIRY = re.compile(
    r"吗|哪些|几个|多少|能不能|可不可以|是否|有没有|卡住|待确认|待拍板|到期|习惯|状态|盘点|看看|检查|梳理|"
    r"\b(?:what|how|where|which|when|who|why|can (?:we|you|i)|could (?:we|i)|status|"
    r"pending|blocked|expiry|expir(?:ation|es?)|habits?|streaks?|show me)\b",
    re.IGNORECASE,
)
_ACTION_REQUEST = re.compile(
    r"^(?:(?:请你?|麻烦|你?帮我|给我)\s*)*(?:把|将)[^。！？?；;\n]{1,160}?"
    r"(?:设置?为|标记?为|标成|调整为|移到|推迟到|改到|改成|改为)\s*\S|"
    r"^(?:please\s+)?(?:set|mark|reschedule)\s+(?:my |the |this |that )?(?:task|event|meeting|habit|status)\b|"
    r"^(?:(?:那|那就|好[的呀]?)[，,\s]*)?(?:(?:请|帮我|你帮我|把|请你|麻烦)\s*)?(?:修复|推进|新建|创建|添加|加入|加进|录入|导入|写入|记入|安排|计划|排期|提醒|更新|移动|删|整理成|完成|准备|拟定|继续)|"
    r"^(?:(?:please|help me|can you please)\s+)?(?:fix|plan|schedule|book|create|add|import|record|set up|send|draft|prepare|"
    r"remind|update|move|finish|organize|review|balance|keep up|launch|ship|continue|proceed)\b",
    re.IGNORECASE,
)
_MUTATION_FOLLOWUP_RE = re.compile(
    r"^(?:那|那就|好[的呀]?[，,\s]*)?(?:请|麻烦|可以|能|帮我|你帮我)?\s*"
    r"(?:继续|继续吧|开始吧|录进去|录入|录入吧|导入|导入吧|加进去|建好吧|直接录入|直接创建)\s*[?？!！。.~～吗吧]*$|"
    r"(?:帮我|请把|麻烦把|能帮我|可以帮我).*(?:录入|导入|写入|记入|加进|加入行程|创建行程|新建行程)|"
    r"^(?:go ahead|continue|proceed|yes[, ]+please|import (?:it|them|these)|record (?:it|them|these)|"
    r"can you (?:please )?(?:import|record|add) (?:it|them|these).*)\s*[?!.]*$",
    re.IGNORECASE,
)
MEMORY_CATEGORIES = ("preference", "schedule_rule", "fact", "style")
MAX_PLAN_ACTIONS = 12
ALLOWED_IMAGE_MIMES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
ALLOWED_ATTACHMENT_MIMES = {**ALLOWED_IMAGE_MIMES, "application/pdf": "pdf"}
MAX_ATTACHMENT_BYTES = 4 * 1024 * 1024
MAX_PDF_ATTACHMENT_BYTES = 12 * 1024 * 1024
MAX_TOTAL_ATTACHMENT_BYTES = 16 * 1024 * 1024
MAX_ATTACHMENTS_PER_MESSAGE = 3
MAX_IMAGE_DIMENSION = 8192
MAX_IMAGE_PIXELS = 25_000_000
ATTACHMENT_ID_RE = r"^[a-f0-9]{32}$"
_ATTACHMENT_QUOTA = 100 * 1024 * 1024
_ATTACHMENT_RETENTION = 30 * 86400
_ORPHAN_RETENTION = 3600
logger = logging.getLogger(__name__)


def _png_dimensions(raw: bytes) -> tuple[int, int] | None:
    if (len(raw) >= 33 and raw.startswith(b"\x89PNG\r\n\x1a\n")
            and raw[8:16] == b"\0\0\0\rIHDR"):
        return int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")
    return None


def _jpeg_dimensions(raw: bytes) -> tuple[int, int] | None:
    if not raw.startswith(b"\xff\xd8"):
        return None
    pos = 2
    while pos < len(raw) and raw[pos] == 0xFF:
        while pos < len(raw) and raw[pos] == 0xFF:
            pos += 1
        if pos + 2 >= len(raw):
            break
        marker = raw[pos]
        pos += 1
        if marker in (0, 0xD9, 0xDA):
            break
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        size = int.from_bytes(raw[pos:pos + 2], "big")
        if size < 2 or pos + size > len(raw):
            break
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if size >= 8 and size == 8 + 3 * raw[pos + 7] and raw[pos + 7]:
                return int.from_bytes(raw[pos + 5:pos + 7], "big"), int.from_bytes(raw[pos + 3:pos + 5], "big")
            break
        pos += size
    return None


def _webp_dimensions(raw: bytes) -> tuple[int, int] | None:
    if (len(raw) < 20 or raw[:4] != b"RIFF" or raw[8:12] != b"WEBP"
            or int.from_bytes(raw[4:8], "little") + 8 != len(raw)):
        return None
    kind = raw[12:16]
    size = int.from_bytes(raw[16:20], "little")
    if 20 + size + size % 2 > len(raw):
        return None
    if kind == b"VP8X" and size == 10:
        return 1 + int.from_bytes(raw[24:27], "little"), 1 + int.from_bytes(raw[27:30], "little")
    if kind == b"VP8L" and size >= 5 and raw[20] == 0x2F:
        bits = int.from_bytes(raw[21:25], "little")
        if bits >> 29 == 0:
            return 1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF)
    if kind == b"VP8 " and size >= 10 and not raw[20] & 1 and raw[23:26] == b"\x9d\x01\x2a":
        return int.from_bytes(raw[26:28], "little") & 0x3FFF, int.from_bytes(raw[28:30], "little") & 0x3FFF
    return None


def verify_image_bytes(raw: bytes, declared_mime: str) -> tuple[str, int, int]:
    parsers = {"image/png": _png_dimensions, "image/jpeg": _jpeg_dimensions, "image/webp": _webp_dimensions}
    if declared_mime not in parsers or not 0 < len(raw) <= MAX_ATTACHMENT_BYTES:
        raise ValueError("unsupported image type or file size")
    size = parsers[declared_mime](raw)
    if size is None:
        raise ValueError("image header does not match its declared type")
    width, height = size
    if not (0 < width <= MAX_IMAGE_DIMENSION and 0 < height <= MAX_IMAGE_DIMENSION
            and width * height <= MAX_IMAGE_PIXELS):
        raise ValueError("image dimensions exceed the limit")
    return ALLOWED_IMAGE_MIMES[declared_mime], width, height


def verify_attachment_bytes(raw: bytes, declared_mime: str) -> tuple[str, int, int]:
    if declared_mime == "application/pdf":
        if not (0 < len(raw) <= MAX_PDF_ATTACHMENT_BYTES) or not raw.lstrip()[:5].startswith(b"%PDF-"):
            raise ValueError("invalid or oversized PDF")
        return "pdf", 0, 0
    return verify_image_bytes(raw, declared_mime)


@contextmanager
def _attachment_directory(uid: int, *, create: bool = False):
    root = config.data_dir() / "chat_attachments"
    if create:
        root.mkdir(mode=0o700, exist_ok=True)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root_fd = os.open(root, flags)
    try:
        name = str(uid)
        if create:
            try:
                os.mkdir(name, mode=0o700, dir_fd=root_fd)
            except FileExistsError:
                pass
        directory = os.open(name, flags, dir_fd=root_fd)
        try:
            yield directory
        finally:
            os.close(directory)
    finally:
        os.close(root_fd)


def write_chat_attachment(uid: int, att_id: str, ext: str, raw: bytes) -> None:
    name = f"{att_id}.{ext}"
    with _attachment_directory(uid, create=True) as directory:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as file:
                file.write(raw)
        except OSError:
            os.unlink(name, dir_fd=directory)
            raise


def read_chat_attachment(row) -> bytes:
    name = f"{row['id']}.{row['ext']}"
    max_limit = MAX_PDF_ATTACHMENT_BYTES if row["mime_type"] == "application/pdf" else MAX_ATTACHMENT_BYTES
    with _attachment_directory(row["user_id"]) as directory:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size != row["byte_size"] or info.st_size > max_limit:
                raise OSError("invalid attachment file")
            raw = file.read(info.st_size + 1)
    if len(raw) != info.st_size or hashlib.sha256(raw).hexdigest() != row["sha256"]:
        raise OSError("invalid attachment checksum")
    return raw


def remove_chat_attachment(uid: int, att_id: str, ext: str) -> None:
    try:
        with _attachment_directory(uid) as directory:
            os.unlink(f"{att_id}.{ext}", dir_fd=directory)
    except FileNotFoundError:
        pass


def prune_chat_attachments(db, uid=None) -> int:
    """Retain recent bound images within each account's disk allowance."""
    now = int(time.time())
    expired, orphaned = now - _ATTACHMENT_RETENTION, now - _ORPHAN_RETENTION
    scope, params = (" AND user_id=?", (uid,)) if uid is not None else ("", ())
    rows = db.execute(
        "WITH active AS (SELECT id,user_id,ext,created_at,message_id FROM chat_attachments "
        f"WHERE purged_at IS NULL{scope}), retained AS ("
        "SELECT a.id, SUM(c.byte_size) OVER (PARTITION BY a.user_id ORDER BY a.created_at DESC,a.id DESC) AS bytes "
        "FROM active a JOIN chat_attachments c ON c.id=a.id "
        "WHERE a.created_at>=? AND (a.message_id IS NOT NULL OR a.created_at>=?)) "
        "SELECT a.*, COALESCE(r.bytes,0)>? AS over_quota FROM active a LEFT JOIN retained r ON r.id=a.id "
        "WHERE a.created_at<? OR (a.message_id IS NULL AND a.created_at<?) OR r.bytes>? "
        "ORDER BY a.created_at,a.id LIMIT 128",
        (*params, expired, orphaned, _ATTACHMENT_QUOTA, expired, orphaned, _ATTACHMENT_QUOTA),
    ).fetchall()
    if not rows:
        return 0
    db.execute("BEGIN IMMEDIATE")
    count = 0
    for row in rows:
        changed = db.execute(
            "UPDATE chat_attachments SET purged_at=? WHERE id=? AND purged_at IS NULL "
            "AND (? OR created_at<? OR (message_id IS NULL AND created_at<?))",
            (now, row["id"], row["over_quota"], expired, orphaned),
        ).rowcount
        if changed:
            try:
                remove_chat_attachment(row["user_id"], row["id"], row["ext"])
            except OSError:
                db.execute("UPDATE chat_attachments SET purged_at=NULL WHERE id=?", (row["id"],))
                logger.warning("Could not remove expired chat attachment %s", row["id"])
            else:
                count += 1
    return count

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


def parse_memory_rule(content: str, today: date | None = None) -> dict:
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
    rule = {"blocked_weekdays": sorted(days) if days and not daily else list(range(7)), "start_min": start, "end_min": end}
    if today is not None:
        if re.search(r"(?:本|这|下)(?:一)?(?:周|星期|礼拜)|\b(?:this|next)\s+(?:week|mon|tue|wed|thu|fri|sat|sun)", text):
            offset = 7 if re.search(r"下(?:一)?(?:周|星期|礼拜)|\bnext\b", text) else 0
            start_day = today + timedelta(days=offset - today.weekday())
            rule.update(valid_from=start_day.isoformat(), valid_until=(start_day + timedelta(days=6)).isoformat())
        elif re.search(r"今天|今晚|明天|明早|明晚|后天|\b(?:today|tonight|tomorrow)\b|\d{4}-\d\d-\d\d", text):
            specific = requested_day(text, today).isoformat()
            rule.update(valid_from=specific, valid_until=specific)
    return rule


def memory_row(row) -> dict:
    memory = dict(row)
    memory["rule_json"] = json.loads(memory["rule_json"])
    memory["active"] = bool(memory["active"])
    memory["exception"] = bool(memory["exception"])
    memory["expired"] = bool(memory["expires_at"] and memory["expires_at"] <= time.time())
    return memory


def scoped_memories(db, user_id: int, project_id: int | None, day: str):
    """Check membership at read time, including after role revocation or trip edits."""
    return db.execute(
        """SELECT c.* FROM companion_memories c
           LEFT JOIN projects p ON p.id=c.project_id
           LEFT JOIN project_members m ON m.user_id=c.user_id AND m.project_id=c.project_id
           WHERE c.user_id=? AND c.active=1 AND (c.expires_at IS NULL OR c.expires_at>unixepoch())
             AND (c.scope IN ('global','once') OR
                  (c.project_id=? AND m.role IS NOT NULL AND
                   (c.scope='project' OR (c.scope='trip' AND p.domain='trip' AND p.start_date!=''
                    AND ? BETWEEN p.start_date AND p.end_date AND p.end_date>=?))))
           ORDER BY c.importance DESC,c.updated_at DESC""",
        (user_id, project_id, day, timezones.today_in(_memory_timezone(db, user_id))),
    )


def _memory_timezone(db, uid):
    return db.execute("SELECT home_timezone FROM users WHERE id=?", (uid,)).fetchone()[0]


def active_memories(db, user_id: int, seat: str, project_id=None, day=None) -> list[dict]:
    canonical = AGENT_ALIASES.get(seat, seat) or "navi"
    tz = ZoneInfo(_memory_timezone(db, user_id))
    day = day or datetime.now(tz).date().isoformat()
    if isinstance(day, date):
        day = day.isoformat()
    result = []
    for row in scoped_memories(db, user_id, project_id, day):
        if AGENT_ALIASES.get(row["agent_key"], row["agent_key"]) != canonical:
            continue
        if row["expires_at"] and datetime.fromtimestamp(row["expires_at"]-1, tz).date().isoformat() < day:
            continue
        memory = memory_row(row)
        rule = memory["rule_json"]
        if rule.get("valid_from", "") <= day <= rule.get("valid_until", "9999-12-31"):
            result.append(memory)
    return result


def create_memory(db, user_id: int, agent_key: str, category: str, content: str, importance: int = 3,
                  source: str = "user", *, scope="global", project_id=None, expires_at=None, exception=False) -> dict:
    memory_id = uuid4().hex
    now = datetime.now(timezone.utc).isoformat()
    rule_json = memory_rule_json(category, content, db, user_id, exception)
    db.execute(
        "INSERT INTO companion_memories(id,user_id,agent_key,category,content,rule_json,importance,source,created_at,updated_at,"
        "scope,project_id,expires_at,exception) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (memory_id, user_id, agent_key, category, content, rule_json, importance, source, now, now,
         scope, project_id, expires_at, exception),
    )
    return memory_row(db.execute("SELECT * FROM companion_memories WHERE id=? AND user_id=?", (memory_id, user_id)).fetchone())


def memory_rule_json(category: str, content: str, db, uid: int, exception=False) -> str:
    if category not in ("preference", "schedule_rule"):
        return "{}"
    day = date.fromisoformat(timezones.today_in(_memory_timezone(db, uid)))
    text = content + " 不排会" if exception else content
    rule = parse_memory_rule(text, day)
    if not exception and re.search(r"尽量|偏好|最好|prefer|if possible", content, re.I):
        if not rule and re.search(r"早起|早班|early|morning", content, re.I):
            rule = parse_memory_rule("每天 00:00-10:00 不排会", day)
        if rule:
            rule["soft"] = True
    return json.dumps(rule)


def habit_streak(completed: list[date], today: date, weekdays: bool) -> tuple[int, int]:
    def previous_day(day: date) -> date:
        day -= timedelta(days=1)
        if weekdays:
            day -= timedelta(days=max(0, day.weekday() - 4))
        return day

    previous = None
    current = longest = 0
    for day in completed:
        if weekdays and day.weekday() >= 5:
            continue
        current = current + 1 if previous is not None and previous == previous_day(day) else 1
        longest = max(longest, current)
        previous = day
    if previous is None or previous < previous_day(today):
        current = 0
    return current, longest


def _habit_context(db, user_id: int, today: str) -> dict:
    logs = [dict(row) for row in db.execute(
        "SELECT h.id,substr(h.title,1,65) AS title,l.log_date AS date,l.done "
        "FROM habit_logs l JOIN habits h ON h.id=l.habit_id AND h.user_id=l.user_id "
        "WHERE l.user_id=? AND h.active=1 AND l.log_date<=? ORDER BY l.log_date DESC,l.created_at DESC,l.id LIMIT 5",
        (user_id, today),
    )]
    streaks = []
    for habit in db.execute(
        "SELECT h.id,substr(h.title,1,65) AS title,h.cadence FROM habits h WHERE h.user_id=? AND h.active=1 "
        "ORDER BY EXISTS(SELECT 1 FROM habit_logs l WHERE l.habit_id=h.id AND l.log_date<=?) DESC,h.created_at DESC,h.id LIMIT 5",
        (user_id, today),
    ):
        completed = [date.fromisoformat(row[0]) for row in db.execute(
            "SELECT log_date FROM habit_logs WHERE habit_id=? AND user_id=? AND done=1 AND log_date<=? ORDER BY log_date",
            (habit["id"], user_id, today),
        )]
        current, longest = habit_streak(completed, date.fromisoformat(today), habit["cadence"] == "weekdays")
        streaks.append({"id": habit["id"], "title": habit["title"], "current": current, "longest": longest})
    return {"recent_checkins": logs, "streaks": streaks}


def _json_size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _pending_scope(db, uid):
    from . import heartbeat

    return uid, json.dumps(heartbeat.obsolete_conflict_ids(db, uid))


_PENDING_FILTER = ("WHERE user_id=? AND status='pending' AND tier='action' "
                   "AND id NOT IN (SELECT value FROM json_each(?)) ")


def build_user_context(db, user_id: int, lang: str, seat: str = "", prompt: str = "", project_id: int | None = None,
                       *, busy_only: bool = False) -> dict:
    """Limit both row count and user-controlled field sizes sent to the gateway."""
    user = db.execute("SELECT home_timezone FROM users WHERE id=?", (user_id,)).fetchone()
    tz = user["home_timezone"] if user else "UTC"
    clock = timezones.tz_snapshot(tz)
    today = clock["date"]
    query_date = requested_day(prompt, date.fromisoformat(today)).isoformat()
    suffix = "en" if lang == "en" else "zh"

    def rows(query, params):
        return [dict(row) for row in db.execute(query, params)]

    seat = AGENT_ALIASES.get(seat, seat) or "navi"
    context = {
        "today": today,
        "local_time": clock["local_time"],
        "query_date": query_date,
        "timezone": tz,
        "memories": [
            {"agent_key": m["agent_key"], "category": m["category"], "content": m["content"][:120],
             "rule_json": json.dumps(m["rule_json"])[:160], "exception": m["exception"]}
            for m in active_memories(db, user_id, seat, project_id, query_date)[:8]
        ],
        "schedule": rows(
            f"SELECT id,substr(title_{suffix},1,80) AS title,start_time,end_time,kind,task_id FROM schedule_blocks "
            "WHERE user_id=? AND date=? ORDER BY track DESC,start_time LIMIT 8", (user_id, query_date),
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
        "trips": _trips_with_travelers(db, rows(
            f"SELECT p.id,substr(p.name_{suffix},1,70) AS title,p.start_date,p.end_date,m.role "
            "FROM projects p JOIN project_members m ON m.project_id=p.id WHERE m.user_id=? AND p.domain='trip' "
            "AND (p.end_date='' OR p.end_date>=?) ORDER BY p.start_date='',p.start_date,p.id LIMIT 4", (user_id, query_date),
        )),
        "trip_items": rows(
            f"SELECT ti.id,ti.project_id,ti.kind,substr(ti.title_{suffix},1,60) AS title,ti.day_index,ti.start_time,ti.end_time,ti.code_badge AS badge,"
            "ti.travelers_json AS travelers,ti.day_offset,ti.origin_tz,ti.dest_tz,p.status AS trip_status, "
            "date(p.start_date,printf('%+d days',ti.day_index-1)) AS date "
            "FROM trip_items ti JOIN projects p ON p.id=ti.project_id "
            "JOIN project_members m ON m.project_id=p.id AND m.user_id=? "
            "WHERE p.domain='trip' AND ti.kind!='checklist' AND (p.end_date='' OR p.end_date>=?) "
            "ORDER BY p.id=? DESC,p.start_date='',p.start_date,ti.day_index,ti.start_time,ti.id LIMIT 14",
            (user_id, query_date, project_id),
        ),
        "vault": rows(
            f"SELECT id,substr(title_{suffix},1,70) AS title,kind,expiry_date,amount,currency,billing_cycle FROM life_vault "
            "WHERE user_id=? ORDER BY expiry_date,id LIMIT 5", (user_id,),
        ),
        "habits": _habit_context(db, user_id, today),
        "habit_list": rows(
            "SELECT id,substr(title,1,60) AS title,cadence FROM habits WHERE user_id=? AND active=1 ORDER BY id LIMIT 8",
            (user_id,),
        ),
        "triage_pending_count": db.execute(
            "SELECT COUNT(*) FROM triage_items " + _PENDING_FILTER, _pending_scope(db, user_id),
        ).fetchone()[0],
    }
    if seat == "tempo" or busy_only:
        # Free/busy is sufficient for scheduling, including when a block came from a private calendar.
        for block in context["schedule"]:
            block["title"] = "Busy" if lang == "en" else "忙碌"
        context["vault"] = []
        context["habits"] = {}
        context["habit_list"] = []
    sections = ["memories", "schedule", "vault", "trip_items", "trips", "tasks", "habit_list"]
    focus = SEAT_PERSONAS.get(seat, {}).get("focus", ())
    sections.sort(key=lambda section: section in focus)
    # Leave headroom for the current project id added to the wire context.
    while _json_size(context) > 8400:
        largest = max((key for key in sections if context[key]),
                      key=lambda key: (key not in focus, _json_size(context[key])))
        context[largest].pop()
    return context


def resolve_chat_routing(text: str, mode: str, target: str, cabin: str, lead_map: dict, *, flight_status=False) -> str:
    if mode == "direct":
        return AGENT_ALIASES.get(target, target)
    if mode == "router" and (mention := _MENTION.search(text)):
        return _SEAT_MENTIONS[mention[0][1:].casefold()]
    if mode == "router" and flight_status:
        return "roam"
    return lead_map.get(cabin, "navi")


_FLIGHT_NUMBER = re.compile(
    r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]|[0-9][A-Z])([ \t]*[-‐]?[ \t]*)([0-9]{1,4})(?![A-Za-z0-9])", re.I | re.ASCII,
)
_FLIGHT_CUE = re.compile(r"(?:\bflight(?: (?:no\.?|number))?|航班号?|便名)[ \t]*[:#]?[ \t]*$", re.I)
_ENGLISH_GLUE = frozenset("IN ON AT BY TO OF OR IS AS IF AN AM PM UP NO ID BE IT DO MY WE US SO".split())
_FLIGHT_SUBJECT = re.compile(r"航班|航段|飞机|\b(?:flights?|plane)\b", re.I)
_FLIGHT_STATUS = re.compile(
    r"动态|状态|晚点|延误|延后|延迟|准点|正点|改时|落地|降落|着陆|起飞|取消|备降|(?:航班|航段).{0,8}时间|"
    r"\b(?:status|delay(?:ed)?|late|on[- ]time|land(?:ed|ing)?|depart(?:ed|ure)?|arriv(?:ed|al)|cancel(?:led|ed)?)\b", re.I,
)
_FLIGHT_ASK = re.compile(r"[?？]|查|核实|确认|刷新|更新|最新|实时|吗|没|几点|多久|什么时候|到底|"
                         r"\b(?:check|look up|verify|refresh|update|current|live|when|whether|status)\b", re.I)
_FLIGHT_NAMED_STATUS = re.compile(r"航班动态|航班状态|是否延误|\bflight status\b", re.I)
_FLIGHT_FOLLOWUP = re.compile(r"^(?:(?:那|好[，, ]*)?(?:请|麻烦)?(?:你)?(?:帮我|自己|再|继续|去|重新)*)"
                              r"(?:查(?:询|一?下)?|核实(?:一下)?|刷新(?:一下)?|确认一下)(?:吧|呢|一下)?[。！!?？. ]*$|"
                              r"^(?:(?:please|can you) )?(?:check|verify|look it up)(?: again| yourself| please)?[.!? ]*$", re.I)
_WEB_OPT_OUT = re.compile(r"(?:不|不要|不用|无需|别|禁止|不许|关闭|不开启|不允许|不可以|不需要)\s*(?:再)?(?:联网|上网|搜网页|搜索网络|外发)|离线|"
                          r"\b(?:offline|no web search|(?:do not|don't) (?:browse|go online|search online|search the web))\b", re.I)
_FLIGHT_WEB_OPT_IN = re.compile(
    r"(?:(?:现在)?(?:可以|允许|开启|打开|重新开启|恢复)(?:你)?(?:联网|上网)了?|(?:联网|上网)(?=再?查|核实|刷新|搜索))|"
    r"\b(?:search online|search the web|go online|enable web search)\b", re.I,
)
_FLIGHT_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_FLIGHT_CALENDAR_DATE = (
    r"(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|(?:\d{4}[ \t]*年[ \t]*)?"
    r"\d{1,2}[ \t]*月[ \t]*\d{1,2}(?:[ \t]*[日号])?|\d{1,2}/\d{1,2})(?!\d)"
)
_FLIGHT_DATE = (
    rf"(?<!\d){_FLIGHT_CALENDAR_DATE}"
    # Avoid interpreting a flight code, clock range, duration or fare as a new service date.
    r"|(?<![A-Za-z\d:.$¥€£-])\d{1,2}[-.]\d{1,2}(?![A-Za-z\d:]|[.-]\d)"
    r"(?![ \t]*(?:[ap]\.?m\b|minutes?\b|mins?\b|hours?\b|hrs?\b|days?\b|分钟|小时|天|[美欧日]?元|英镑|USD\b|JPY\b|CNY\b|EUR\b|GBP\b))"
    rf"|\b(?:{_FLIGHT_MONTH}\.? +\d{{1,2}}(?:st|nd|rd|th)?|\d{{1,2}} +{_FLIGHT_MONTH}\.?)(?:,? +\d{{4}})?\b"
    r"|前天|[昨今明][天日早晨晚夜]|大?后天|\b(?:yesterday|today|tonight|(?:day after )?tomorrow)\b"
    rf"|(?:[上下]一?|本|这|(?:last|next|this) +)?(?:{_WEEKDAY_RE.pattern})"
    r"|[上下](?:周|月|星期|礼拜)|\b(?:next|last) (?:week|month)\b"
)
_FLIGHT_DATE_REPLY = re.compile(
    r"(?:那就?|换成|改成|换到|改到|(?:what|how) about |on )?\s*(?:" + _FLIGHT_DATE + r")(?:的?呢|那班呢)?", re.I,
)
_PRIVATE_FLIGHT_TOKEN = re.compile(
    r"(?:订座(?:编号|号码?|代码|码)?|预订(?:人|号|编号)?|票号|订单(?:号|编号)?|验证码|确认号|护照(?:号)?|证件(?:号)?|"
    r"身份证(?:号)?|出生日期|生日|工号|会员号|手机号|密码|(?<![A-Za-z])(?:pnr|booking(?: reference| ref| code)?|"
    r"confirmation (?:code|number)|reference number|record locator|passport|ticket (?:no\.?|number)|"
    r"date of birth|dob|password|secret|token)(?![A-Za-z]))\s*(?:是|为|is\b)?\s*[:：=#]?\s*"
    # Consume the entire private date before a shorter identifier can leave a month/day behind.
    rf"(?:{_FLIGHT_CALENDAR_DATE}|[A-Za-z0-9-]+)", re.I,
)


def flight_public_text(text: str) -> str:
    # Use the same identifier filter as the private intent classifier, then
    # suppress extra date fields and legacy flight-specific labels.
    public = skill_privacy.redact(unicodedata.normalize("NFKC", text))
    return _PRIVATE_FLIGHT_TOKEN.sub(" ", public)


def flight_dates(text: str) -> list[str]:
    return [m[0] for m in re.finditer(_FLIGHT_DATE, flight_public_text(text), re.I)]


def is_flight_weekday(value: str) -> bool:
    return bool(_WEEKDAY_RE.search(value.casefold()))


def _flight_matches(public: str):
    for match in _FLIGHT_NUMBER.finditer(public):
        carrier, gap, _ = match.groups()
        # Keep "IN20" and "flight IN 20", never publish filler words, times or durations.
        if gap:
            after = public[match.end():match.end() + 24]
            if re.match(r":\d\d|[-/.]\d{1,2}(?!\d)|[年月日号]|[ \t]*(?:minutes?|mins?|hours?|hrs?|days?|kg|km)\b", after, re.I):
                continue
            if gap[0].isspace() and carrier.upper() in _ENGLISH_GLUE and not _FLIGHT_CUE.search(public[:match.start()]):
                continue
        yield match


def flight_numbers(text: str) -> set[str]:
    return {m[1].upper() + m[3] for m in _flight_matches(flight_public_text(text))}


def _flight_details_reply(text: str) -> bool:
    public = flight_public_text(text).strip(" ,;。.!?")
    matches = list(_flight_matches(public))
    if len(matches) == 1:
        code = matches[0]
        public = (public[:code.start()] + " " + public[code.end():]).strip(" ,;。.!?")
        if not public:
            return True
    return bool(_FLIGHT_DATE_REPLY.fullmatch(public))


def chat_web_disabled(text: str) -> bool:
    return bool(_WEB_OPT_OUT.search(text))


def flight_weather_lookup(text: str) -> bool:
    return bool(re.search(r"(?:天气|预报).{0,12}(?:和|以及|与|、).{0,24}(?:航班动态|航班状态)|"
                          r"\b(?:weather|forecast).{0,24}\band\b.{0,24}\bflight status\b", text, re.I))


def flight_status_requested(text: str, *, has_context=False) -> bool:
    subject = bool(_FLIGHT_SUBJECT.search(text) or flight_numbers(text))
    status = bool(_FLIGHT_STATUS.search(text))
    ask = bool(_FLIGHT_ASK.search(text) or _FLIGHT_NAMED_STATUS.search(text))
    if subject and status and ask:
        return not flight_weather_lookup(text)
    followup = _FLIGHT_WEB_OPT_IN.sub("", _WEB_OPT_OUT.sub("", text)).strip(" ，,；;。.!！?？")
    return has_context and bool(_FLIGHT_FOLLOWUP.fullmatch(followup) or status and ask and not subject
                                or _flight_details_reply(followup)
                                or not followup and _FLIGHT_WEB_OPT_IN.search(text))


def unbound_lookup(text: str) -> bool:
    """A bare request to retry has no task title and grants no write authority."""
    return bool(_FLIGHT_FOLLOWUP.fullmatch(text.strip()) or
                (flight_numbers(text) and _flight_details_reply(text)))


def flight_chat_context(db, uid: int, mode: str, lead: str, text: str, project_id: int | None,
                        *, reply_to_id=..., semantic=False) -> dict | None:
    """New clients pin an answer (or explicitly pin nothing). Only old clients scan user text."""
    from . import followups

    if not semantic and not flight_status_requested(text, has_context=True):
        return None
    legacy = reply_to_id is ...
    sql = ("SELECT m.content_zh, m.project_id, m.meta_json FROM agent_messages m "
           "WHERE m.user_id=? AND m.mode=? AND (m.mode!='direct' OR m.speaker_slug=?) AND m.created_at>=? ")
    args = (uid, mode, lead, int(time.time()) - 12 * 3600)
    if legacy:
        recent = db.execute(sql + "AND m.sender_kind='user' ORDER BY m.id DESC LIMIT 5", args)
    elif reply_to_id is None:
        recent = ()
    else:
        recent = db.execute(sql + "AND m.sender_kind='agent' AND m.id=?", (*args, reply_to_id))
    prior = {}
    unresolved = {}
    offline = False
    for row in recent:
        meta = json.loads(row["meta_json"])
        lookup = meta.get("flight_lookup") or {}
        if not legacy and not lookup:
            break
        scope = row["project_id"] or lookup.get("trip_id")
        if project_id is not None and scope not in (project_id, None) and lookup.get("trip_id") != project_id:
            if lookup and not flight_status_requested(text):
                return {"unavailable": True, "project_id": None}
            break
        if lookup.get("unavailable") or not followups.readable_chat(db, uid, row):
            # Don't fall through to an older flight or the generic online planner.
            if lookup and (not flight_numbers(text) or not flight_status_requested(text)):
                return {"unavailable": True, "project_id": None}
            break
        # Never treat assistant prose (including an offline notice) as a user instruction.
        previous = chat_instruction(row["content_zh"]) if legacy else ""
        prior = lookup
        if prior:
            prior.update(project_id=row["project_id"])
            offline = offline or prior.get("offline_requested", prior.get("offline")) or chat_web_disabled(previous)
            break
        if meta.get("private_query") or meta.get("ledger_id"):
            break
        numbers = flight_numbers(previous)
        if len(numbers) == 1 and (_FLIGHT_SUBJECT.search(previous) or flight_status_requested(previous)
                                  or _FLIGHT_NUMBER.fullmatch(previous)):
            offline = offline or chat_web_disabled(previous)
            prior = {"number": next(iter(numbers)), "text": previous, "project_id": row["project_id"],
                     "offline": offline}
            break
        if not numbers and _FLIGHT_SUBJECT.search(previous) and _FLIGHT_ASK.search(previous):
            offline = offline or chat_web_disabled(previous)
            unresolved = unresolved or {"text": previous, "project_id": row["project_id"], "offline": offline}
            continue
        if not flight_status_requested(previous, has_context=True):
            break
        offline = offline or chat_web_disabled(previous)
    prior = prior or unresolved
    if not semantic and not flight_status_requested(text, has_context=bool(prior)):
        return None
    numbers = flight_numbers(text)
    if semantic and not (prior or numbers or _FLIGHT_SUBJECT.search(text)):
        return {"unavailable": True, "project_id": None}
    number = next(iter(numbers)) if len(numbers) == 1 else "" if numbers else prior.get("number", "")
    pending_number = not prior.get("number") and not prior.get("item_id") and not prior.get("ambiguous")
    same_leg = not numbers or (len(numbers) == 1 and (number == prior.get("number") or pending_number))
    if not same_leg and number and prior.get("item_id") and prior.get("follow_item", True):
        # A traveler can name the replacement flight before asking us to refresh.
        current = followups.flight_item(db, uid, prior)
        same_leg = current is not None and numbers == flight_numbers(current["code_badge"])
    # The browser sends web_search=True by default; only explicit wording lifts a textual opt-out.
    reopen = bool(_FLIGHT_WEB_OPT_IN.search(text))
    return {"number": number, "ambiguous": len(numbers) > 1 or (not numbers and bool(prior.get("ambiguous"))),
            "prior": prior if same_leg else {},
            "offline": chat_web_disabled(text) or bool(offline and not reopen), "reopen": reopen,
            "project_id": prior.get("project_id") if same_leg else None}


def chat_instruction(text: str) -> str:
    return _MENTION.sub("", text).strip(" \t\n,，:：")


def chat_peer_time(text: str) -> tuple[str, str] | None:
    zone = next((zone for name, zone in _PEER_ZONES.items() if re.search(
        rf"\b{re.escape(name)}\b" if name.isascii() else re.escape(name), text, re.IGNORECASE,
    )), None)
    match = _RANGE.search(text)
    clock = match["start"] if match else (found[0] if (found := re.search(_CLOCK, text, re.IGNORECASE)) else "")
    minutes = _clock_minutes(clock.casefold(), None) if zone and clock else None
    if minutes is not None and minutes < 1440:
        return zone, f"{minutes // 60:02d}:{minutes % 60:02d}"
    return None


def chat_tool(text: str) -> str:
    if _BOOKING.search(text) or (re.search(r"\b(?:[A-Z]{2}|[GD])\d{2,4}\b", text.upper())
                                  and re.search(rf"{_CLOCK}|→|->", text, re.IGNORECASE)):
        return "booking"
    if _FLIGHT_QUERY.search(text):
        return "flights"
    if chat_peer_time(text):
        return "timezone"
    if _TRIP_AUDIT.search(text):
        return "radar"
    if _MULTISTEP.search(text):
        return "manifest"
    return ""


def is_read_only_question(text: str) -> bool:
    if _MUTATION_FOLLOWUP_RE.search(text.strip()):
        return False
    # Instructions often frame a question between context and a constraint.
    # A follow-up sentence must not turn that question into a task proposal.
    if not has_write_verb(text) and re.search(r"(?:^|[.!?。！？]\s*)(?:what|how|where|which|when|who|why)\b[^?？]*[?？]", text, re.I):
        return True
    return bool(text.rstrip().endswith(("?", "？")) or re.search(
        r"吗|哪些|几个|多少|能不能|可不可以|是否|有没有|"
        r"^(?:what|how|where|which|when|who|why|can|could|is|are|do|does|did|should|would)\b",
        text, re.IGNORECASE,
    ))


CABIN_LABELS: dict[str, dict[str, str]] = {
    "triage": {"zh": "今天", "en": "Today"},
    "schedule": {"zh": "日程与时区", "en": "Schedule & TZ"},
    "work": {"zh": "工作舱", "en": "Work"},
    "trips": {"zh": "出行舱", "en": "Trips"},
    "ledger": {"zh": "账本舱", "en": "Ledger"},
    "life": {"zh": "生活舱", "en": "Life"},
    "connections": {"zh": "联络舱", "en": "Connections"},
    "agents": {"zh": "伙伴设置", "en": "Assistant settings"},
}
_NAV_VERB_RE = re.compile(
    r"^(?:请|帮我|带我|给我|我想|麻烦)?\s*(?:打开|切到|切换(?:到|至)?|跳到|跳转(?:到|至)?|进入|去|回到|看看|看一下|看下|查看|展示|显示)|"
    r"^(?:please\s+)?(?:open|go\s+to|switch\s+to|jump\s+to|show|take\s+me\s+to|navigate\s+to)\b",
    re.IGNORECASE,
)
_NAV_CREATE_BLOCKER_RE = re.compile(
    r"(?:新建|创建|添加|加入|安排|约|提醒|拆解|起草|记住|\b(?:create|add|new|schedule|book|remind|remember)\b)",
    re.IGNORECASE,
)
_WRITE_VERB_RE = re.compile(
    r"添加|加入|加上|录入|导入|记录|记下|新建|创建|写入|存入|安排|改成|改为|修改|更新|删除|移除|归到|合并|确认写入|确认添加|"
    r"\b(?:add|import|record|create|save|update|delete|remove|assign|merge)\b",
    re.IGNORECASE,
)


def has_write_verb(text: str) -> bool:
    return bool(_WRITE_VERB_RE.search(chat_instruction(text or "")))


def make_cabin_intent(cabin: str, *, ritual: str = "") -> dict:
    if ritual in ("kickoff", "shutdown"):
        label = (
            {"zh": "打开「晨间开舱」", "en": "Open Morning Kickoff"}
            if ritual == "kickoff"
            else {"zh": "打开「晚间收工」", "en": "Open Evening Shutdown"}
        )
        return {
            "protocol": "orbit.ui_intent.v1",
            "action_id": "ritual.open",
            "change_kind": "navigate",
            "cabin": "triage",
            "target_kind": "ritual",
            "target_id": ritual,
            "label": label,
        }
    target_cabin = cabin if cabin in CABIN_LABELS else "triage"
    lbl = CABIN_LABELS[target_cabin]
    return {
        "protocol": "orbit.ui_intent.v1",
        "action_id": "cabin.navigate",
        "change_kind": "navigate",
        "cabin": target_cabin,
        "target_kind": "cabin",
        "target_id": target_cabin,
        "label": {"zh": f"切换至「{lbl['zh']}」", "en": f"Switch to {lbl['en']}"},
    }


def detect_navigation_intent(text: str) -> dict | None:
    cleaned = chat_instruction(text).strip()
    if not cleaned or len(cleaned) > 72 or is_read_only_question(cleaned):
        return None
    if _NAV_CREATE_BLOCKER_RE.search(cleaned):
        return None
    if not _NAV_VERB_RE.search(cleaned):
        return None
    if re.search(r"晨间开舱|早间开舱|\bmorning\s+kickoff\b|\bkickoff\b", cleaned, re.IGNORECASE):
        return make_cabin_intent("triage", ritual="kickoff")
    if re.search(r"晚间收工|晚间关舱|\bevening\s+shutdown\b|\bshutdown\b", cleaned, re.IGNORECASE):
        return make_cabin_intent("triage", ritual="shutdown")
    for cabin, pattern in (
        ("schedule", r"日程|时区|周视图|周矩阵|\b(?:schedule|calendar|timezone|week\s+view)\b"),
        ("work", r"工作舱|看板|任务板|\b(?:work\s+cabin|work\s+board|kanban|work)\b"),
        ("trips", r"出行舱|行程舱|差旅|\b(?:trips?|itinerary|travel)\b"),
        ("life", r"生活舱|生活金库|习惯打卡|\b(?:life\s+cabin|life\s+vault|habits?|life)\b"),
        ("connections", r"联络舱|好友|关系网|同路人|\b(?:connections?|friends?|contacts?|network)\b"),
        ("agents", r"伙伴设置|六席伙伴|伙伴舱|记忆与值守|\b(?:companions?|agents?|memory|duty)\b"),
        ("triage", r"分诊台|今天页|今天$|首页|总览|\b(?:triage|home|inbox|today)\b"),
    ):
        if re.search(pattern, cleaned, re.IGNORECASE):
            return make_cabin_intent(cabin)
    return None


def intents_for_action_refs(refs: list[dict], steps: list[dict] | None = None) -> list[dict]:
    intents: list[dict] = []
    step_list = steps or []
    for idx, ref in enumerate(refs):
        table = ref.get("table", "")
        title = ""
        if idx < len(step_list) and isinstance(step_list[idx], dict):
            title = str(step_list[idx].get("title") or step_list[idx].get("title_zh") or "").strip()[:36]
        if table == "tasks":
            intents.append({
                "protocol": "orbit.ui_intent.v1",
                "action_id": "work.focus_task",
                "change_kind": "write",
                "cabin": "work",
                "target_kind": "task",
                "target_id": ref.get("id"),
                "label": {
                    "zh": f"定位至任务「{title}」" if title else "定位至工作舱任务",
                    "en": f"Focus task “{title}”" if title else "Focus task in Work",
                },
            })
        elif table == "schedule_blocks":
            intents.append({
                "protocol": "orbit.ui_intent.v1",
                "action_id": "schedule.focus_block",
                "change_kind": "write",
                "cabin": "schedule",
                "target_kind": "block",
                "target_id": ref.get("id"),
                "date": ref.get("new_date", ""),
                "label": {
                    "zh": f"定位至日程「{title}」" if title else "定位至日程块",
                    "en": f"Focus schedule block “{title}”" if title else "Focus schedule block",
                },
            })
        elif table == "trip_items":
            intents.append({
                "protocol": "orbit.ui_intent.v1",
                "action_id": "trips.focus_item",
                "change_kind": "write",
                "cabin": "trips",
                "target_kind": "trip_item",
                "target_id": ref.get("id"),
                "label": {
                    "zh": f"定位至行程「{title}」" if title else "定位至出行行程",
                    "en": f"Focus trip stop “{title}”" if title else "Focus trip item",
                },
            })
        elif table == "life_vault":
            intents.append({
                "protocol": "orbit.ui_intent.v1",
                "action_id": "life.focus_vault",
                "change_kind": "write",
                "cabin": "life",
                "target_kind": "vault",
                "target_id": ref.get("id"),
                "label": {
                    "zh": f"定位至生活金库「{title}」" if title else "定位至生活金库",
                    "en": f"Focus Life Vault “{title}”" if title else "Focus Life Vault item",
                },
            })
    return intents


def intents_for_results(results: list[dict]) -> list[dict]:
    mapping = {
        "create_trip": ("trips", "trip", "trips.focus_trip", "创建并打开行程", "Open trip"),
        "create_task": ("work", "task", "work.focus_task", "定位至任务", "Focus task"),
        "update_task": ("work", "task", "work.focus_task", "定位至任务", "Focus task"),
        "move_task": ("work", "task", "work.focus_task", "定位至任务", "Focus task"),
        "create_block": ("schedule", "block", "schedule.focus_block", "定位至日程", "Focus block"),
        "move_block": ("schedule", "block", "schedule.focus_block", "定位至日程", "Focus block"),
        "create_trip_item": ("trips", "trip_item", "trips.focus_item", "定位至行程", "Focus trip item"),
        "update_trip_item": ("trips", "trip_item", "trips.focus_item", "定位至行程", "Focus trip item"),
        "add_trip_expense": ("trips", "trip_expense", "trips.focus_expense", "定位至账本", "Focus trip expense"),
        "add_ledger_expense": ("ledger", "ledger_entry", "ledger.focus_entry", "定位至账本舱", "Focus ledger entry"),
        "create_booking": ("trips", "trip_item", "trips.focus_item", "定位至票务", "Focus booking"),
        "toggle_habit": ("life", "habit", "life.focus_habit", "定位至习惯打卡", "Focus habit"),
        "create_vault_item": ("life", "vault", "life.focus_vault", "定位至生活金库", "Focus vault item"),
        "update_vault_item": ("life", "vault", "life.focus_vault", "定位至生活金库", "Focus vault item"),
        "create_contact": ("connections", "cabin", "cabin.switch", "打开联络舱", "Open Connections"),
        "save_memory": ("agents", "memory", "agents.focus_memory", "定位至伙伴记忆", "Focus memory"),
    }
    has_created_trip = any(r.get("status") == "applied" and r.get("type") == "create_trip" for r in results)
    intents: list[dict] = []
    for item in results:
        if item.get("status") != "applied":
            continue
        kind = item.get("type")
        address_change = kind in ("update_trip_item", "create_trip_item") and "address" in item
        target_id = _ref(item, "id") if address_change else item.get("id")
        if address_change:
            if target_id is None:
                continue
            spec = ("trips", "trip_item", "trips.focus_address", "查看地图地址", "View address on map")
        elif has_created_trip and kind in ("create_trip_item", "create_booking"):
            continue
        else:
            spec = mapping.get(kind)
        if not spec:
            continue
        cabin, target_kind, action_id, zh_prefix, en_prefix = spec
        title = str(item.get("title") or "").strip()[:36]
        intents.append({
            "protocol": "orbit.ui_intent.v1",
            "action_id": action_id,
            "change_kind": "write",
            "cabin": cabin,
            "target_kind": target_kind,
            "target_id": target_id,
            **({"date": item["focus_date"]} if target_kind == "block" and item.get("focus_date") else {}),
            "label": {
                "zh": f"{zh_prefix}「{title}」" if title else zh_prefix,
                "en": f"{en_prefix} “{title}”" if title else en_prefix,
            },
        })
    return intents


def classify_local_intent(text: str, cabin: str, mode: str, *, has_attachments=False) -> str:
    text = chat_instruction(text)
    if explicit_chat_action(text, "navi"):
        return "explicit"
    if chat_tool(text):
        return "tool"
    if has_attachments:
        return "image"
    if detect_navigation_intent(text):
        return "navigate"
    greeting = "".join(ch if not unicodedata.category(ch).startswith("P") else " " for ch in text)
    if _GREETING.fullmatch(" ".join(greeting.split())):
        return "greeting"
    if _CAPABILITY.search(text):
        return "capability"
    if is_read_only_question(text) or (_INQUIRY.search(text) and not _ACTION_REQUEST.match(text) and not _MUTATION_FOLLOWUP_RE.search(text)):
        return "grounded_qa"
    if text and (cabin in {"work", "trips", "life", "schedule"} or mode == "roundtable"
                 or _ACTION_REQUEST.match(text)
                 or _MUTATION_FOLLOWUP_RE.search(text)
                 or re.match(r"^(?:任务|待办|提醒|todo|task|reminder)\s*[:：]\s*\S", text, re.IGNORECASE)):
        return "proposal"
    return "clarify"


def _history_text(text: str) -> str:
    return " ".join(text.split())[:800]


def _history_applied_facts(db, user_id: int, lang: str) -> list[str]:
    suffix = "en" if lang == "en" else "zh"
    facts = []
    for row in db.execute(
        f"SELECT action_json,action_state,content_{suffix} AS content FROM agent_messages m "
        "WHERE user_id=? AND sender_kind='agent' AND action_json!='' AND action_state!='undone' "
        "AND json_extract(m.meta_json,'$.private_query') IS NULL AND json_extract(m.meta_json,'$.ledger_id') IS NULL "
        "AND (m.project_id IS NOT NULL OR json_extract(m.meta_json,'$.scope_project') IS NULL) "
        "AND (m.project_id IS NULL OR EXISTS (SELECT 1 FROM project_members p "
        "WHERE p.project_id=m.project_id AND p.user_id=m.user_id)) "
        "AND mode!='direct' ORDER BY id DESC LIMIT 30", (user_id,),
    ):
        action = json.loads(row["action_json"])
        if action["kind"] == "structured_plan":
            facts.extend(item["title"] for item in action["results"] if item["status"] == "applied")
        elif row["action_state"] == "applied":
            facts.append(action.get("title") or row["content"])
        if len(facts) >= 2:
            break
    return [_history_text(fact)[:100] for fact in facts[:2] if fact]


def _history_reply(row):
    reply = {"seat": row["speaker_slug"], "text": _history_text(row["content"])}
    # The UI can show the actual options only under "View sources". Include
    # those visible labels, never the hidden evidence, actions or engine data.
    meta = json.loads(row["meta_json"])
    for key in ("bullets", "citations"):
        labels = [s[:160] for s in meta.get(key) or [] if isinstance(s, str) and s.strip()]
        if labels:
            reply[key] = labels[:6]
    return reply


def chat_image_message(db, uid, source):
    """Recheck the original message, including its project, after a model call."""
    from . import followups

    message = db.execute(
        "SELECT project_id,meta_json,attachments_json FROM agent_messages "
        "WHERE id=? AND user_id=? AND sender_kind='user' AND mode='router' "
        "AND json_extract(meta_json,'$.private_query') IS NULL AND json_extract(meta_json,'$.ledger_id') IS NULL",
        (source["message_id"], uid),
    ).fetchone()
    return message if message and followups.readable_chat(db, uid, message) else None


def review_chat_images(db, uid, source, *, vision_capable):
    """The model cannot supply IDs. Keep missing slots so a deleted photo
    never makes the next one become "the first" or selects an older group.
    """
    source["inputs"] = [None] * source["count"]
    if not vision_capable or not (message := chat_image_message(db, uid, source)):
        return []
    refs = [a for a in json.loads(message["attachments_json"]) if a.get("mime_type") in ALLOWED_IMAGE_MIMES]
    if len(refs) != source["count"] or len(refs) > MAX_ATTACHMENTS_PER_MESSAGE:
        return []
    urls = []
    for index, ref in enumerate(refs):
        row = db.execute(
            "SELECT * FROM chat_attachments WHERE id=? AND message_id=? AND user_id=? "
            "AND purged_at IS NULL AND created_at>=?",
            (ref["id"], source["message_id"], uid, int(time.time()) - _ATTACHMENT_RETENTION),
        ).fetchone()
        if not row or row["mime_type"] not in ALLOWED_IMAGE_MIMES:
            continue
        try:
            raw = read_chat_attachment(row)
        except OSError:
            continue
        urls.append(f"data:{row['mime_type']};base64,{base64.b64encode(raw).decode('ascii')}")
        source["inputs"][index] = len(urls)
    return urls


def build_chat_history_window(db, user_id, mode, lead_slug, lang, *, through=..., max_turns=6, max_bytes=7200) -> dict:
    from . import followups

    # A draft belongs to the answer on screen when composing began. A reply
    # arriving in another tab must never silently replace its source image.
    if through is ...:
        through = 2**63 - 1
    else:
        anchor = db.execute(
            "SELECT project_id,meta_json FROM agent_messages WHERE user_id=? AND id=? AND mode=? AND sender_kind='agent'",
            (user_id, through, mode),
        ).fetchone() if through else None
        if not anchor or not followups.readable_chat(db, user_id, anchor):
            return {"recent_turns": [], "rolling_summary": ""}
    suffix = "en" if lang == "en" else "zh"
    turns = []
    filters, params = "", ()
    if mode == "direct":
        filters = (
            " AND m.mode='direct' AND (m.speaker_slug=? OR (m.speaker_slug='' AND ?=("
            "SELECT n.speaker_slug FROM agent_messages n WHERE n.user_id=m.user_id AND n.id>m.id ORDER BY n.id LIMIT 1)))"
        )
        params = (lead_slug, lead_slug)
    elif mode == "router":
        filters = " AND m.mode='router'"
    elif mode == "roundtable":
        filters = " AND m.mode!='direct'"
        max_turns = min(max_turns, 4)
    starts = db.execute(
        f"SELECT m.id,m.mode,m.attachments_json,m.content_{suffix} AS content FROM agent_messages m "
        "WHERE m.user_id=? AND m.sender_kind='user' AND m.id<? "
        "AND json_extract(m.meta_json,'$.private_query') IS NULL AND json_extract(m.meta_json,'$.ledger_id') IS NULL "
        "AND (m.project_id IS NOT NULL OR json_extract(m.meta_json,'$.scope_project') IS NULL) "
        "AND (m.project_id IS NULL OR EXISTS (SELECT 1 FROM project_members p "
        f"WHERE p.project_id=m.project_id AND p.user_id=m.user_id)){filters} ORDER BY m.id DESC LIMIT ?",
        (user_id, through, *params, max_turns + 8),
    ).fetchall()
    for start in reversed(starts):
        turn = {"mode": start["mode"], "user": _history_text(start["content"])}
        if mode != "roundtable":
            replies = db.execute(
                f"SELECT speaker_slug,meta_json,content_{suffix} AS content FROM agent_messages m "
                "WHERE user_id=? AND id>? AND id<=? AND sender_kind='agent' AND mode=? "
                "AND json_extract(m.meta_json,'$.private_query') IS NULL AND json_extract(m.meta_json,'$.ledger_id') IS NULL "
                "AND (m.project_id IS NOT NULL OR json_extract(m.meta_json,'$.scope_project') IS NULL) "
                "AND id<COALESCE((SELECT MIN(id) FROM agent_messages WHERE user_id=? AND id>? AND sender_kind='user'),"
                " 9223372036854775807) AND (m.project_id IS NULL OR EXISTS (SELECT 1 FROM project_members p "
                "WHERE p.project_id=m.project_id AND p.user_id=m.user_id)) ORDER BY id LIMIT 3",
                (user_id, start["id"], through, start["mode"], user_id, start["id"]),
            )
            turn["replies"] = [_history_reply(reply) for reply in replies]
            count = sum(a.get("mime_type") in ALLOWED_IMAGE_MIMES for a in json.loads(start["attachments_json"] or "[]"))
            if count:
                turn["images"] = {"message_id": start["id"], "count": count}
        turns.append(turn)

    recent = turns[-max_turns:] if max_turns else []
    earlier = turns[:len(turns) - len(recent)]
    applied = _history_applied_facts(db, user_id, lang) if mode == "direct" else []

    def summary():
        facts = [f"{'已执行' if lang == 'zh' else 'Applied'}: {fact}" for fact in applied]
        for turn in reversed(earlier):
            if turn["user"]:
                text = turn["user"][:120]
                if turn.get("replies"):
                    text += f" → {turn['replies'][-1]['text'][:100]}"
                facts.append(text)
        return "\n".join(facts)[:800]

    window = {"recent_turns": recent, "rolling_summary": summary()}
    # Spend the budget on the visible exchange before older summaries. Long
    # replies with many citations must not eject the photo after one follow-up.
    while len(recent) > 1 and _json_size({"recent_turns": recent, "rolling_summary": ""}) > max_bytes:
        if len(recent) <= 3 and recent[0].get("images"):
            for turn in recent:
                turn["user"] = turn["user"][:120]
                for reply in turn.get("replies", []):
                    reply["text"] = reply["text"][:240]
                    for key in ("bullets", "citations"):
                        if key in reply:
                            reply[key] = [s[:30] for s in reply[key]]
            if _json_size({"recent_turns": recent, "rolling_summary": ""}) <= max_bytes:
                break
        earlier.append(recent.pop(0))
        window["rolling_summary"] = summary()
    while window["rolling_summary"] and _json_size(window) > max_bytes:
        window["rolling_summary"] = window["rolling_summary"][:max(0, len(window["rolling_summary"]) - 50)]
    if recent and _json_size(window) > max_bytes:
        for reply in recent[0].get("replies", []):
            for key in ("citations", "bullets"):
                if _json_size(window) > max_bytes:
                    reply.pop(key, None)
        if _json_size(window) > max_bytes:
            recent[0].pop("replies", None)
        while recent[0]["user"] and _json_size(window) > max_bytes:
            recent[0]["user"] = recent[0]["user"][:-25]
        if _json_size(window) > max_bytes:
            recent.clear()
    return window


def requested_day(text: str, today: date) -> date:
    if match := re.search(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)", text):
        try:
            return date.fromisoformat(match[0])
        except ValueError:
            pass
    if re.search(r"元旦|\bnew year(?:'s day)?\b", text, re.IGNORECASE):
        return date(today.year + ((today.month, today.day) > (1, 1)), 1, 1)
    if "大后天" in text:
        return today + timedelta(days=3)
    if re.search(r"后天|\bday after tomorrow\b", text, re.I):
        return today + timedelta(days=2)
    if match := _WEEKDAY_RE.search(text.casefold()):
        day = _ZH_WEEKDAYS[match["zh"]] if match["zh"] else _EN_WEEKDAYS[match["en"][:3]]
        delta = day - today.weekday()
        if re.search(r"下(?:一)?(?:周|星期|礼拜)|\bnext\b", text, re.I):
            delta += 7
        elif delta < 0 and not re.search(r"[本这](?:周|星期|礼拜)|\bthis\b", text, re.I):
            delta += 7
        return today + timedelta(days=delta)
    if re.search(r"明天|明早|明晚|\btomorrow\b", text, re.IGNORECASE):
        return today + timedelta(days=1)
    return today


def _briefing_scope(text: str, cabin: str, lead_slug: str) -> str:
    for scope, pattern in (
        ("triage", r"待确认|待拍板|待审批|approvals?|triage"),
        ("life", r"习惯|打卡|到期|有效期|证照|护照|签证|\b(?:habits?|streaks?|vault|expiry|expir(?:ation|es?))\b"),
        ("trips", r"出行|差旅|行程|航班|\b(?:trips?|travel|itinerary|flights?)\b"),
        ("work", r"项目|任务|研发|发布|看板|卡住|\b(?:work|tasks?|launch|release|blocked|board)\b"),
        ("schedule", r"日程|空档|时区|开会|\b(?:calendar|schedule|slots?|meetings?|available)\b"),
    ):
        if re.search(pattern, text, re.IGNORECASE):
            return scope
    return {"tempo": "schedule", "forge": "work", "roam": "trips", "iggy": "life"}.get(lead_slug, cabin)


_BRIEFING_ROLES = (
    ("navi", "triage", r"待确认|待办优先级|待审批|\b(?:approvals?|triage|priorities)\b"),
    ("tempo", "schedule", r"日程|空档|时区|会议|\b(?:calendar|schedule|slots?|meetings?|availability)\b"),
    ("forge", "work", r"项目|任务|研发|发布|看板|\b(?:projects?|tasks?|launch|release|board)\b"),
    ("roam", "trips", r"出行|差旅|行程|航班|\b(?:trips?|travel|itinerary|flights?)\b"),
    ("iggy", "life", r"习惯|打卡|证照|\b(?:habits?|streaks?|vault)\b"),
    ("scout", "external", r"查证|核实|调研|查官网|最新|天气|新闻|\b(?:verify|research|weather|news|latest)\b"),
)


def briefing_roles(text: str) -> tuple[tuple[str, str], ...]:
    if re.search(r"六席|六位伙伴|\b(?:all six|six companions)\b", text, re.I):
        return tuple((seat, scope) for seat, scope, _ in _BRIEFING_ROLES)
    return tuple((seat, scope) for seat, scope, pattern in _BRIEFING_ROLES if re.search(pattern, text, re.I))


def _briefing_work(db, uid: int, day: str, project_id: int | None = None) -> tuple[str, str, list[str], list[str]]:
    scope = (
        "FROM tasks t LEFT JOIN project_members m ON m.project_id=t.project_id AND m.user_id=? "
        "WHERE (m.user_id IS NOT NULL OR (t.project_id IS NULL AND t.owner_id=?)) AND t.status!='done'"
    )
    args = [uid, uid]
    if project_id is not None:
        scope += " AND t.project_id=?"
        args.append(project_id)
    counts = db.execute(
        "SELECT COUNT(*),COALESCE(SUM(status='in_progress'),0),COALESCE(SUM(status='review'),0),"
        "COALESCE(SUM(due_date!='' AND due_date<=?),0) " + scope, (day, *args),
    ).fetchone()
    total, active, review, due = counts
    rows = db.execute(
        "SELECT t.id,substr(t.title_zh,1,65) AS zh,substr(t.title_en,1,65) AS en " + scope
        + " ORDER BY t.due_date='',t.due_date,t.priority,t.id LIMIT 3", args,
    ).fetchall()
    zh = f"工作区有 {total} 项未完成任务，{active} 项进行中，{review} 项待评审。截至 {day} 有 {due} 项到期或逾期。"
    en = f"There are {total} open tasks, {active} in progress and {review} in review. {due} are due or overdue by {day}."
    if project_id is not None:
        zh = f"这个项目还有 {total} 项未完成，其中 {active} 项进行中，{review} 项待评审。"
        en = f"This project has {total} open tasks, {active} in progress and {review} in review."
    if rows:
        zh += " 优先核对：" + "、".join(row["zh"] for row in rows) + "。"
        en += " Check first: " + ", ".join(row["en"] for row in rows) + "."
    return zh, en, [f"任务 #{r['id']}" for r in rows] or ["工作舱"], [f"Task #{r['id']}" for r in rows] or ["Work"]


def _briefing_schedule(db, user: dict, day: str, text: str) -> tuple[str, str, list[str], list[str]]:
    from . import life_calendar, schedule

    uid = user["id"]
    planned = schedule.planned_hours(db, uid, day)
    limit = float(user["daily_capacity_hours"] or 5)
    start, end = "09:00", "20:30"
    if re.search(r"上午|早上|明早|\bmorning\b", text, re.I):
        end = "12:00"
    elif re.search(r"下午|\bafternoon\b", text, re.I):
        start, end = "12:00", "18:00"
    elif re.search(r"晚上|明晚|今晚|\b(?:tonight|evening)\b", text, re.I):
        start = "18:00"
    slots = schedule.upcoming_slots(db, uid, day, 60, day_start=start, day_end=end, private_calendar=True)
    unchecked = schedule.unchecked_window(db, uid, day, start, end, user["home_timezone"])
    remaining = max(0.0, limit - planned)
    zh = f"{day} 已排 {planned:.1f}/{limit:g} 小时，还剩 {remaining:.1f} 小时容量。"
    en = f"On {day}, {planned:.1f} of {limit:g} hours are scheduled, leaving {remaining:.1f} hours of capacity."
    if slots:
        window = f"{slots[0]['start']}–{slots[0]['end']}"
        zh += f" 已核实的 60 分钟空档是 {window}。" if unchecked else f" 日历中最早的 60 分钟空档是 {window}。"
        en += f" A verified 60-minute opening is {window}." if unchecked else f" The earliest 60-minute opening is {window}."
    elif not unchecked:
        zh += " 日历中没有可用的 60 分钟空档。"
        en += " The calendar has no 60-minute opening."
    if unchecked:
        zh += " " + life_calendar.UNCHECKED["zh"]
        en += " " + life_calendar.UNCHECKED["en"]
    # Only report proposed times. Reviewing them in chat never commits a change.
    review = schedule.reflow(db, uid, day, dry_run=True)
    for move in review["changes"][:3]:
        window = f"{move['old_start']}–{move['old_end']} → {move['new_start']}–{move['new_end']}"
        zh += f"\n\n「{move['title']['zh']}」有冲突，可顺延至新时段（{window}）。"
        en += f"\n\n“{move['title']['en']}” overlaps another commitment. Suggested change: {window}."
    if review["remaining"]:
        zh += "\n\n以下时段仍有冲突，保留原时间。"
        en += "\n\nThese conflicts still need your input. The original times are unchanged."
        for block in review["remaining"][:3]:
            window = f"{block['start']}–{block['end']}"
            zh += f"\n- {window}  {block['title']['zh']}"
            en += f"\n- {window}  {block['title']['en']}"
        if any(block["reason"] == "choose" for block in review["remaining"]):
            zh += "\n\n请在日历中选择要调整的安排。"
            en += "\n\nChoose which event to adjust in the calendar."
        if any(block["reason"] in ("worked", "unavailable") for block in review["remaining"]):
            zh += "\n\n已开始专注、已完成或不可用的任务会保留原时间。"
            en += "\n\nStarted focus blocks and completed or unavailable tasks keep their original times."
        if not unchecked and any(block["reason"] == "unchecked" for block in review["remaining"]):
            zh += "\n\n" + life_calendar.UNCHECKED["zh"]
            en += "\n\n" + life_calendar.UNCHECKED["en"]
        if any(block["reason"] == "no_slot" for block in review["remaining"]):
            zh += "\n\n部分安排在 21 点前放不下，可以缩短或改天。"
            en += "\n\nSome events won’t fit before 21:00. Consider shortening them or choosing another day."
    if review["changes"]:
        zh += "\n\n尚未移动日程，可在日历中预览并确认。"
        en += "\n\nNo events moved. Review and confirm changes in the calendar."
    return zh, en, [f"日程 · {day}"], [f"Schedule · {day}"]


def _briefing_trips(db, uid: int, day: date, today: date) -> tuple[str, str, list[str], list[str]]:
    trip = db.execute(
        "SELECT p.* FROM projects p JOIN project_members m ON p.id=m.project_id "
        "WHERE m.user_id=? AND p.domain='trip' AND (p.end_date='' OR p.end_date>=?) "
        "AND (? OR p.start_date='' OR p.start_date<=?) ORDER BY p.start_date='',p.start_date,p.id LIMIT 1",
        (uid, day.isoformat(), day == today, day.isoformat()),
    ).fetchone()
    if not trip:
        return (f"出行舱里没有覆盖 {day} 的行程。", f"Trips has no itinerary covering {day}.", ["出行舱"], ["Trips"])
    start = trip["start_date"]
    day_index = (day - date.fromisoformat(start)).days + 1 if start and day >= date.fromisoformat(start) else None
    count, transit, stays = db.execute(
        "SELECT COUNT(*),COALESCE(SUM(kind='transit'),0),COALESCE(SUM(kind='stay'),0) FROM trip_items "
        "WHERE project_id=? AND (? IS NULL OR day_index=?)", (trip["id"], day_index, day_index),
    ).fetchone()
    scope_zh, scope_en = (f"在 {day} ", f"on {day}") if day_index else ("合计", "in total")
    zh = f"「{trip['name_zh']}」{scope_zh}录有 {count} 项行程，其中交通 {transit} 项、住宿 {stays} 项。"
    en = f"{trip['name_en']} has {count} itinerary items {scope_en}, including {transit} transport and {stays} stays."
    return zh, en, [f"行程 #{trip['id']}"], [f"Trip #{trip['id']}"]


def _briefing_life(db, uid: int, day: str) -> tuple[str, str, list[str], list[str]]:
    active, done = db.execute(
        "SELECT COUNT(*),COALESCE(SUM(EXISTS(SELECT 1 FROM habit_logs l WHERE l.habit_id=h.id "
        "AND l.user_id=h.user_id AND l.log_date=? AND l.done=1)),0) FROM habits h WHERE h.user_id=? AND h.active=1",
        (day, uid),
    ).fetchone()
    vault = db.execute(
        "SELECT id,substr(title_zh,1,65) AS zh,substr(title_en,1,65) AS en,expiry_date "
        "FROM life_vault WHERE user_id=? AND expiry_date!='' ORDER BY expiry_date,id LIMIT 1", (uid,),
    ).fetchone()
    zh, en = f"{day} 的 {active} 个活跃习惯已打卡 {done} 个。", f"On {day}, {done} of {active} active habits are checked in."
    if done < active:
        pending = [row[0] for row in db.execute(
            "SELECT substr(h.title,1,65) FROM habits h WHERE h.user_id=? AND h.active=1 "
            "AND NOT EXISTS(SELECT 1 FROM habit_logs l WHERE l.habit_id=h.id AND l.user_id=h.user_id "
            "AND l.log_date=? AND l.done=1) ORDER BY h.created_at,h.id LIMIT 3", (uid, day),
        )]
        if pending:
            zh += " 尚未打卡：" + "、".join(pending) + "。"
            en += " Still unchecked: " + ", ".join(pending) + "."
    sources_zh, sources_en = ["习惯打卡"], ["Habit check-ins"]
    if vault:
        zh += f" 证照库最早记录的到期日是 {vault['expiry_date']}（{vault['zh']}）。"
        en += f" The earliest recorded Life Vault expiry is {vault['expiry_date']} ({vault['en']})."
        sources_zh.append(f"证照库 #{vault['id']}")
        sources_en.append(f"Life Vault #{vault['id']}")
    return zh, en, sources_zh, sources_en


def build_grounded_briefing(db, user: dict, text: str, cabin: str, lead_slug: str, *, scope: str = "",
                            work_project_id: int | None = None) -> dict:
    uid = user["id"]
    today = date.fromisoformat(timezones.today_in(user["home_timezone"]))
    day = requested_day(text, today)
    scope = scope or _briefing_scope(text, cabin, lead_slug)
    if scope == "work":
        zh, en, sources_zh, sources_en = _briefing_work(db, uid, day.isoformat(), work_project_id)
    elif scope == "schedule":
        zh, en, sources_zh, sources_en = _briefing_schedule(db, user, day.isoformat(), text)
    elif scope == "trips":
        zh, en, sources_zh, sources_en = _briefing_trips(db, uid, day, today)
    elif scope == "life":
        zh, en, sources_zh, sources_en = _briefing_life(db, uid, day.isoformat())
    else:
        params = _pending_scope(db, uid)
        pending = db.execute("SELECT COUNT(*) FROM triage_items " + _PENDING_FILTER, params).fetchone()[0]
        rows = db.execute(
            "SELECT id,substr(title_zh,1,65) AS zh,substr(title_en,1,65) AS en FROM triage_items "
            + _PENDING_FILTER + "ORDER BY repeat_count DESC,created_at,id LIMIT 3", params,
        ).fetchall()
        zh, en = f"「今天」里有 {pending} 项待确认。", f"Today has {pending} pending approvals."
        sources_zh, sources_en = ["今天"], ["Today"]
        if rows:
            zh += " " + "、".join(row["zh"] for row in rows) + "。"
            en += " " + ", ".join(row["en"] for row in rows) + "."
            sources_zh = [f"待确认 #{row['id']}" for row in rows]
            sources_en = [f"Approval #{row['id']}" for row in rows]
    return {"zh": zh, "en": en, "citations": {"zh": sources_zh, "en": sources_en}, "reply_kind": "grounded_qa"}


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


_COMMAND_BREAK = re.compile(r"[。；;，,\n]+\s*(?:然后|顺便|同时|并且|并|再|and (?:then )?)?\s*|\s+and (?:then )?", re.I)


def instruction_on_hold(text: str, *, include_questions: bool = True, include_conditions: bool = True) -> bool:
    """Do not turn a question, dry run or conditional into an immediate change."""
    if include_questions and re.search(
        r"(?:会|要|该|能|有)(?:怎样|怎么样|怎么|如何|什么|哪些)|需要什么|能否|可否|会不会|能不能", text,
    ):
        return True
    if include_conditions and re.search(r"如果|假如|假设|\b(?:if|unless)\b", text, re.I):
        return True
    return bool(re.search(
        r"只(?:是|做)?(?:演示|预览|模拟)|(?:先别|不(?:要|用|许)|暂(?:时)?不|禁止)(?:直接)?(?:执行|操作|做|提交|写入)|"
        r"\b(?:what happens|only after|dry run|preview only|do not execute|don't execute)\b",
        text, re.I,
    ))


def held_change(text: str) -> bool:
    if _REMEMBER.match(text):
        return False  # Conditions can be part of the user's saved rule.
    if _CREATE_TASK.match(text):
        return instruction_on_hold(text) or is_read_only_question(text)
    return bool(_ACTION_REQUEST.match(text) and instruction_on_hold(text))


def explicit_task_batch(text: str, agent_key: str) -> list[dict]:
    """Only split separate, literal commands. Never extract commands from memory content."""
    if not _CREATE_TASK.match(text) or is_read_only_question(text) or instruction_on_hold(text) or re.search(
        r"[「」『』“”\"‘’\x60]|例如|比如|不要|先别|暂不|\b(?:example|don't|do not)\b", text, re.I,
    ):
        return []
    actions = []
    start = 0
    for sep in _COMMAND_BREAK.finditer(text):
        rest = text[sep.end():]
        if not (_CREATE_TASK.match(rest) or _REMEMBER.match(rest)):
            continue
        action = explicit_chat_action(text[start:sep.start()].strip(), agent_key)
        if not action:
            return []
        actions.append(action)
        start = sep.end()
        if _REMEMBER.match(rest):
            break
    last = explicit_chat_action(text[start:], agent_key)
    return [*actions, last] if actions and last else []


_ACTION_TYPES = frozenset((
    "create_trip", "create_task", "update_task", "move_task", "create_block", "move_block", "delete_block",
    "create_trip_item", "update_trip_item", "delete_trip_item", "add_trip_expense", "add_ledger_expense",
    "create_trip_todo", "update_trip_memo", "create_contact",
    "toggle_habit", "create_vault_item", "update_vault_item", "save_memory",
))
# Gateway categories are normalized to the existing Work, Schedule, Trip and Life Vault schemas.
_PRIORITIES = {"p1": "P0", "p2": "P1", "p3": "P2"}
_TASK_STATES = {"todo": "backlog", "in_progress": "in_progress", "review": "review", "done": "done"}
_BLOCK_KINDS = {"deep": "focus", "meeting": "meeting", "life": "focus"}
_TRIP_KINDS = {"flight": "transit", "train": "transit", "transit": "transit", "hotel": "stay", "stay": "stay", "activity": "activity"}
_VAULT_KINDS = {"document": "document", "warranty": "document", "subscription": "subscription"}


def preview_fields(action: dict) -> dict:
    """Expose the changes being approved, never the full internal action or its access checks."""
    kind = action["type"]
    if kind == "update_trip_item" and action.get("_leg_preview"):
        return dict(action["_leg_preview"])
    if kind == "create_block" and (action.get("task_id") or action.get("_bind_created")):
        return {"linked_task": True}
    if kind in ("create_task", "update_task"):
        fields = {k: action[k] for k in ("status", "due_date", "estimate_min") if k in action}
        if action.get("priority") in _PRIORITIES:
            fields["priority"] = _PRIORITIES[action["priority"]]
        return fields
    if kind in ("add_ledger_expense", "add_trip_expense") and not action.get("_debt_entry"):
        return {k: action[k] for k in ("amount", "currency") if k in action}
    if kind == "toggle_habit":
        return {"done": action["done"]}
    if kind in ("create_vault_item", "update_vault_item"):
        return {k: action[k] for k in ("expires_on", "expiry_date") if k in action}
    return {}


def _valid_tz(value: str, fallback: str = "") -> str:
    if value:
        try:
            ZoneInfo(value)
            return value
        except Exception:
            pass
    return fallback


def trip_roster_keys(db, trip_id: int) -> set[str]:
    members = [dict(r) for r in db.execute(
        "SELECT u.username, u.display_name, m.role FROM project_members m JOIN users u ON u.id=m.user_id WHERE m.project_id=?",
        (trip_id,),
    ).fetchall()]
    row = db.execute("SELECT companions_json FROM projects WHERE id=?", (trip_id,)).fetchone()
    return {tv["username"] for tv in travel.merge_trip_travelers(members, row["companions_json"] if row else "[]")}


def _trips_with_travelers(db, trips: list[dict]) -> list[dict]:
    for trip in trips:
        members = [dict(r) for r in db.execute(
            "SELECT u.username, u.display_name, m.role FROM project_members m JOIN users u ON u.id=m.user_id WHERE m.project_id=?",
            (trip["id"],),
        ).fetchall()]
        row = db.execute("SELECT companions_json FROM projects WHERE id=?", (trip["id"],)).fetchone()
        roster = travel.merge_trip_travelers(members, row["companions_json"] if row else "[]")
        trip["travelers"] = ", ".join(f"{tv['username']}({tv['display_name']})" for tv in roster)[:160]
    return trips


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


_ADDRESS_WRITE = re.compile(r"修改|更改|改成|改为|更新|补充|补上|设为|设置|填写|填上|录入|写入|清空|"
                            r"\b(?:change|update|set|clear|replace|save)\b", re.I)
_ADDRESS_FIELD = re.compile(r"地址|\baddress\b", re.I)
_ADDRESS_VALUE = re.compile(r"(?:地址(?:信息)?|\baddress)\s*(?:(?:修改|更改|更新|补充|设置|设|改|填|记|写|录)\s*)?"
                            r"(?:为|成|是|到|[：:]|\bto\b|\bis\b)\s*(.+)$", re.I | re.S)
_ADDRESS_CLEAR = re.compile(r"清空.{0,32}地址|地址.{0,4}清空|\bclear\b.{0,70}\baddress\b", re.I)
_NO_ADDRESS_WRITE = re.compile(r"不要|不用|请勿|先别|如何|怎么|只查看|了吗|过吗|了没|是否已|有没有|"
                               r"\b(?:don't|do not|without changing|how to|did you|have you|has .+ been)\b", re.I)


def address_change_requested(text):
    return bool(_ADDRESS_FIELD.search(text) and _ADDRESS_WRITE.search(text) and not _NO_ADDRESS_WRITE.search(text))


def address_followup(db, uid, trip_id, mode, text):
    """A date-only reply can disambiguate only the immediately preceding address question in this trip."""
    if not re.fullmatch(r"(?:就|是|就选|选)?\s*(?:(?:\d{4}[-/年])?\d{1,2}[-/月])?\d{1,2}(?:日|号)?(?:的|那天|那家|那个|那一项)?[。.!！]?", text.strip()):
        return text
    last = db.execute("SELECT sender_kind,meta_json FROM agent_messages WHERE user_id=? AND project_id=? AND mode=? "
                      "ORDER BY id DESC LIMIT 1", (uid, trip_id, mode)).fetchone()
    if last and last["sender_kind"] == "agent":
        source_id = json.loads(last["meta_json"] or "{}").get("address_clarification_source")
        if source_id:
            request = db.execute("SELECT content_zh FROM agent_messages WHERE id=? AND user_id=? AND project_id=? AND mode=? "
                                 "AND sender_kind='user'", (source_id, uid, trip_id, mode)).fetchone()
            if request:
                return text + " " + request["content_zh"]
    return text


def explicit_trip_address(db, uid, trip_id, text, page, lang):
    """Resolve an explicitly supplied address against the caller's trip, including duplicate hotel names."""
    verify = bool(_ADDRESS_FIELD.search(text) and _ADDRESS_WRITE.search(text) and _NO_ADDRESS_WRITE.search(text))
    if not verify and not address_change_requested(text):
        return None
    clear = bool(_ADDRESS_CLEAR.search(text))
    value = _ADDRESS_VALUE.search(text)
    if not (verify or clear or value):
        return None
    address = "" if clear or verify else value[1].strip().rstrip("。").strip("「」『』“”\"").strip()
    if re.search(r"(?:[；;。]|[，,]\s*(?:再|顺便|然后|同时|另外|并且|并把)).+", address):
        # Multiple instructions need the normal planner and an individual receipt for each change.
        return None
    en = lang == "en"
    def answer(zh, english, action=None):
        return {"reply": english if en else zh, "actions": [action] if action else []}
    if (not verify and not clear and not address) or len(address) > 400:
        return answer("请提供 1 到 400 个字符的完整地址。", "Please provide the full address in 1 to 400 characters.")
    source = text[:value.start()] if value and not clear else text
    month_day = re.search(r"(?:(\d{4})[-/年])?(\d{1,2})[-/月](\d{1,2})(?:日|号)?", source)
    day_only = re.search(r"(?<![0-9月])(\d{1,2})[日号]", source) if not month_day else None
    scoped = db.execute(
        "SELECT t.id,t.kind,t.title_zh,t.title_en,t.address,t.travelers_json,t.start_time,m.role,"
        "date(p.start_date,printf('%+d days',t.day_index-1)) AS local_date "
        "FROM trip_items t JOIN projects p ON p.id=t.project_id JOIN project_members m ON m.project_id=p.id "
        "WHERE t.project_id=? AND p.domain='trip' AND m.user_id=? AND t.kind IN ('stay','activity') "
        "AND (instr(lower(?),lower(NULLIF(t.title_zh,'')))>0 OR instr(lower(?),lower(NULLIF(t.title_en,'')))>0) "
        "ORDER BY t.day_index,t.start_time,t.id", (trip_id, uid, source, source),
    )
    candidates = []
    for row in scoped:
        if month_day:
            yyyy, month, day = month_day.groups()
            if not row["local_date"] or not row["local_date"].endswith(f"-{int(month):02d}-{int(day):02d}"):
                continue
            if yyyy and not row["local_date"].startswith(yyyy):
                continue
        if day_only and (not row["local_date"] or not row["local_date"].endswith(f"-{int(day_only[1]):02d}")):
            continue
        if page.get("traveler") and not travel.item_applies_to_traveler(dict(row), page["traveler"]):
            continue
        candidates.append(row)
    if not candidates:
        return answer("请给出当前行程中的地点名称和日期，以便核对要改哪一项。", "Please give the itinerary item's name and date so I can identify it.")
    if len(candidates) > 1:
        labels = [f"{r['local_date'] or ''} {r['start_time'] or ''} {r['title_en' if en else 'title_zh']}".strip() for r in candidates[:6]]
        reply = answer("匹配到多项，请指定日期、地点或同行人：" + "；".join(labels),
                       "Several items match. Please specify the date, place or traveler: " + "; ".join(labels))
        reply["needs_date"] = True
        return reply
    row = candidates[0]
    if verify:
        return answer(f"{row['local_date']} {row['title_zh']} 当前保存的地址是 {row['address'] or '（空）'}。",
                      f"{row['local_date']} {row['title_en']} currently has this address: {row['address'] or '(empty)'}.")
    if row["role"] not in {"editor","owner"}:
        return answer("你可以查看这项行程，地址需要由所有者或编辑者修改。",
                      "You have read access. An owner or editor can change this address.")
    if row["address"] == address:
        return answer("此行程已保存该地址。" if address else "此行程的地址已为空。",
                      "This address is already saved." if address else "The address is already empty.")
    action = {"type": "update_trip_item", "trip_id": trip_id, "item_id": row["id"], "address": address,
              "_expected_address": row["address"], "_target_date": row["local_date"], "_target_title": row["title_zh"]}
    return answer("已找到对应行程，地址变更将在下方列出。", "I found the item. Its address change is listed below.", action)


def selected_task_focus(text: str, page: dict, today: str) -> dict | None:
    """A selected task or the last task created in this chat can be scheduled without a provider."""
    task_id = page.get("task_id")
    match = re.fullmatch(
        r"(?:(?:请|帮我|请帮我)?(?:把|将|给)(?:(?:当前|这个|这项|这条|刚才的?)任务|它)(?:安排到|排到|排在|安排在|安排|排进|排入)"
        r"(?:今天|明天|后天)(?:的)?(?:日程|日历)?[，,\s]*(?:找个空档|预留|留出|留|安排)?\s*"
        r"(?:(\d{1,3})\s*分钟)?(?:的?专注时间|专注)?|"
        r"(?:please )?schedule (?:this task|the selected task|it) (?:today|tomorrow)(?: for (\d{1,3}) min(?:ute)?s?)?)[。.!！]?",
        text, re.I,
    )
    if not match:
        return None
    day = requested_day(text, date.fromisoformat(today))
    action = {"type": "create_block", "kind": "deep", "task_id": task_id, "date": day.isoformat(), "find_slot": True}
    if duration := match[1] or match[2]:
        action["duration_min"] = int(duration)
    return action


def _task_focus(db, uid, action, day, start, end, approving, pending):
    """Bind focus to a readable task. Resolve a slot only once, then recheck the exact preview."""
    from . import heartbeat, schedule

    if not day or action.get("kind") != "deep":
        return None
    task = db.execute(
        "SELECT t.id,t.project_id,t.title_zh,t.title_en,t.estimate_min FROM tasks t "
        "WHERE t.id=? AND t.status!='done' AND ((t.project_id IS NULL AND t.owner_id=?) OR EXISTS "
        "(SELECT 1 FROM project_members m WHERE m.project_id=t.project_id AND m.user_id=?))",
        (_ref(action, "task_id"), uid, uid),
    ).fetchone()
    if not task:
        return None
    link = {"task_id": task["id"], "title": task["title_zh"], "title_en": task["title_en"],
            "_task_project": task["project_id"]}
    if approving and any(action.get(k) != v for k, v in link.items()):
        return None
    zone = schedule._user_home_tz(db, uid)
    if approving and action.get("_timezone", zone) != zone:
        return None
    link["_timezone"] = zone
    version = heartbeat.task_fingerprint(db, task["id"])
    if approving and action.get("_task_version", version) != version:
        return None
    link["_task_version"] = version
    reserved = [item["action"] for item in pending if item["action"]["type"] == "create_block"
                and item["action"]["date"] == day]
    busy = [(schedule.minutes(item["start_time"]), schedule.minutes(item["end_time"])) for item in reserved]
    if action.get("find_slot") is True:
        if any(item.get("task_id") == task["id"] for item in reserved) or db.execute(
            "SELECT 1 FROM schedule_blocks WHERE user_id=? AND task_id=? AND date=? AND track='human'",
            (uid, task["id"], day),
        ).fetchone():
            return None
        if not approving:
            duration = action.get("duration_min", task["estimate_min"] or 30)
            if start or end or type(duration) is not int or not 5 <= duration <= 480:
                return None
            capacity = db.execute("SELECT daily_capacity_hours FROM users WHERE id=?", (uid,)).fetchone()[0]
            slots = schedule.upcoming_slots(db, uid, day, duration, project_id=task["project_id"], extra_busy=busy,
                                            capacity=capacity - sum(b-a for a, b in busy) / 60, private_calendar=True)
            if not slots:
                return None
            start, end = slots[0]["start"], slots[0]["end"]
        link["find_slot"] = True
    if not start or not end:
        return None
    return {**link, "start_time": start, "end_time": end}


def _transit_update(db, item, project, action, updates):
    """Validate a complete pair of local endpoints, even on a one-field change."""
    if "match_date" in action and action["match_date"] != item["local_date"]:
        return None
    if any(k in action and k not in updates for k in ("start_time", "end_time", "meta", "day_index", "travelers")):
        return None
    if "title" in action and not _text(action, "title", 120):
        return None
    if "badge" in action or "code_badge" in action:
        badge = _text(action, "badge" if "badge" in action else "code_badge", 24)
        if not badge or travel.is_flight_estimate(badge) or ("code_badge" in action and action["code_badge"] != badge):
            return None
        updates["badge"] = badge
    for key in ("origin_tz", "dest_tz"):
        if key in action:
            zone = _text(action, key, 64)
            if not zone or not timezones.valid_tz(zone):
                return None
            updates[key] = zone
    offset = action.get("day_offset", item["day_offset"])
    if type(offset) is not int or not -1 <= offset <= 3:
        return None
    day = updates.get("date", item["local_date"])
    try:
        if "day_index" in updates:
            if updates["day_index"] > 60:
                return None
            if project["start_date"]:
                day = (date.fromisoformat(project["start_date"]) + timedelta(days=updates.pop("day_index") - 1)).isoformat()
                if updates.get("date", day) != day:
                    return None
                updates["date"] = day
        if "arrival_date" in action:
            arrival = _iso_day(_text(action, "arrival_date"))
            if not day or not arrival:
                return None
            delta = (date.fromisoformat(arrival) - date.fromisoformat(day)).days
            if not -1 <= delta <= 3 or ("day_offset" in action and delta != offset):
                return None
            offset = delta
        if "day_offset" in action or "arrival_date" in action:
            updates["day_offset"] = offset
        if not updates:
            return None
        # A time-only change is still tied to the same absolute departure date.
        # Never reinterpret Day N after another ticket extended the group window.
        if day:
            trip_calendar.booking_window(db, project, day, duration_days=offset)
            updates["date"] = day
        row = {**dict(item), **updates, "day_index": 1, "day_offset": offset}
        if "new_title" in updates:
            row["title_zh"] = row["title_en"] = updates["new_title"]
        if "meta" in updates:
            row["meta_zh"] = updates["meta"]
        origin, destination = trip_status.transit_zones(row)
        departure, arrival = trip_status.scheduled_transit({"start_date": day}, row, validate=True)
        arrival_day = (date.fromisoformat(day) + timedelta(days=offset)).isoformat() if day else ""
    except (OverflowError, ValueError):
        return None
    return {"kind_item": "transit", "previous_badge": item["code_badge"],
            "badge": updates.get("badge", item["code_badge"]), "date": day or "", "arrival_date": arrival_day,
            "start": row["start_time"], "end": row["end_time"], "day_offset": offset,
            "origin_tz": origin, "dest_tz": destination,
            "departure_offset": timezones.offset_label(origin, departure) if departure else "",
            "arrival_offset": timezones.offset_label(destination, arrival) if arrival else ""}


def guard_action(db, user_id: int, action, project_id: int | None, *, pending_trip: bool = False,
                 approving: bool = False, pending=(), selected_trip_id=None, selected_ledger_id=None) -> dict | None:
    """Validate type, values and writable ownership, then rebuild from allowed fields."""
    if not isinstance(action, dict) or (kind := _text(action, "type")) not in _ACTION_TYPES:
        return None
    clean = {"type": kind}
    # project_id may just be the chat router's default. Bind only a real page
    # selection, once, before queuing. Never reinterpret an invalid ID or a
    # missing target at approval time, or redirect a pending new trip.
    if (not approving and not pending_trip and selected_trip_id is not None and "trip_id" not in action
            and kind in ("update_trip_memo", "create_trip_todo", "create_trip_item",
                         "update_trip_item", "delete_trip_item", "add_trip_expense")):
        action = {**action, "trip_id": selected_trip_id}
    if kind == "save_memory":
        key, category, content = _text(action, "agent_key"), _text(action, "category"), _text(action, "content", 2000)
        if key in AGENT_KEYS and category in MEMORY_CATEGORIES and content:
            return {**clean, "agent_key": key, "category": category, "content": content, "title": content[:120]}
        return None
    if kind == "update_trip_memo":
        trip_id = _ref(action, "trip_id")
        memo_text = _text(action, "content", 2000) or _text(action, "append", 2000)
        mode = "replace" if _text(action, "mode", 16).lower() == "replace" else "append"
        trip_row = db.execute(
            "SELECT p.id, p.name_zh, p.name_en FROM projects p JOIN project_members m ON p.id=m.project_id "
            "WHERE p.id=? AND p.domain='trip' AND m.user_id=? AND m.role IN ('owner','editor')",
            (trip_id, user_id),
        ).fetchone()
        if trip_row and memo_text:
            return {
                **clean, "trip_id": int(trip_row["id"]), "content": memo_text, "mode": mode,
                "title": f"{trip_row['name_zh']} · 备忘录", "title_en": f"{trip_row['name_en']} · Memo",
            }
        return None
    if kind == "create_contact":
        c_name = _text(action, "display_name", 80) or _text(action, "title", 80)
        if not c_name:
            return None
        c_circle = _text(action, "circle", 20).lower()
        if c_circle not in ("inner", "friend", "travel", "work", "external"):
            c_circle = "friend"
        c_tz = _valid_tz(_text(action, "timezone", 40), "Asia/Shanghai")
        return {
            "type": "create_contact",
            "title": c_name,
            "title_en": c_name,
            "display_name": c_name,
            "handle": _text(action, "handle", 48),
            "circle": c_circle,
            "role_title": _text(action, "role_title", 80),
            "timezone": c_tz,
            "preferences": _text(action, "preferences", 240),
            "notes": _text(action, "notes", 500),
        }
    if kind == "create_trip_todo":
        trip_id = _ref(action, "trip_id")
        raw_trip = action.get("trip_id")
        todo_title = _text(action, "title", 120)
        if not todo_title:
            return None
        stage = _text(action, "stage", 20).lower()
        if stage not in ("pre_trip", "booking", "on_trip", "return"):
            stage = "pre_trip"
        assignee = _text(action, "assignee", 40)
        due_date = _iso_day(_text(action, "due_date"))
        if trip_id is not None:
            ok_trip = db.execute(
                "SELECT 1 FROM projects p JOIN project_members m ON p.id=m.project_id "
                "WHERE p.id=? AND p.domain='trip' AND m.user_id=? AND m.role IN ('owner','editor')",
                (trip_id, user_id),
            ).fetchone()
            if not ok_trip:
                return None
        elif not pending_trip or raw_trip not in (None, "", "new", "NEW", 0, "0"):
            return None
        return {
            **clean, "trip_id": trip_id, "title": todo_title, "stage": stage,
            "assignee": assignee, "due_date": due_date,
        }
    if kind == "move_task":
        task_id, dest = _ref(action, "task_id"), _ref(action, "destination_project_id")
        task = db.execute(
            "SELECT t.project_id,t.title_zh,t.title_en,p.name_zh,p.name_en FROM tasks t "
            "JOIN projects p ON p.id=? AND p.domain='work' JOIN project_members dst "
            "ON dst.project_id=p.id AND dst.user_id=? AND dst.role IN ('owner','editor') "
            "LEFT JOIN project_members src ON src.project_id=t.project_id AND src.user_id=dst.user_id "
            "WHERE t.id=? AND t.owner_id=? AND (t.project_id IS NULL OR src.role IN ('owner','editor'))",
            (dest, user_id, task_id, user_id),
        ).fetchone()
        if not task or task["project_id"] == dest:
            return None
        if "source_project_id" in action and action["source_project_id"] != task["project_id"]:
            return None
        return {**clean, "task_id": task_id, "source_project_id": task["project_id"],
                "destination_project_id": dest, "title": f"{task['title_zh']} → {task['name_zh']}",
                "title_en": f"{task['title_en']} → {task['name_en']}"}
    if kind == "update_task":
        task_id = _ref(action, "task_id")
        status = _text(action, "status")
        priority = _text(action, "priority").lower()
        due_raw = action.get("due_date")
        due_date = _iso_day(due_raw) if isinstance(due_raw, str) and len(due_raw) == 10 else None
        raw_est = action.get("estimate_min")
        estimate_min = raw_est if type(raw_est) is int and 5 <= raw_est <= 480 else None
        task = db.execute(
            "SELECT t.project_id,t.title_zh,t.title_en FROM tasks t "
            "LEFT JOIN project_members m ON m.project_id=t.project_id AND m.user_id=? "
            "WHERE t.id=? AND (m.role IN ('owner','editor') OR (t.project_id IS NULL AND t.owner_id=?))",
            (user_id, task_id, user_id),
        ).fetchone()
        if "project_id" in action:
            expected = _ref(action, "project_id")
            if (expected is None and action["project_id"] is not None) or not task or task["project_id"] != expected:
                return None
        updates: dict = {}
        if status in _TASK_STATES:
            updates["status"] = status
        if priority in _PRIORITIES:
            updates["priority"] = priority
        if due_raw == "" or due_date:
            updates["due_date"] = due_date or ""
        if estimate_min is not None:
            updates["estimate_min"] = estimate_min
        if task and updates:
            return {**clean, "task_id": task_id, **updates, "title": task["title_zh"], "title_en": task["title_en"]}
        return None
    if kind == "delete_block":
        block_id = _ref(action, "block_id")
        block = action_receipts.block_state(db, user_id, block_id)
        if block and block["track"] == "human" and block["kind"] in ("focus", "meeting") and not block["used"]:
            return {**clean, "block_id": block_id, "title": block["title_zh"], "title_en": block["title_en"]}
        return None
    if kind == "update_trip_item":
        item_id = _ref(action, "item_id")
        item = db.execute(
            "SELECT ti.*,date(p.start_date,printf('%+d days',ti.day_index-1)) AS local_date FROM trip_items ti "
            "JOIN project_members m ON m.project_id=ti.project_id AND m.user_id=? AND m.role IN ('owner','editor') "
            "JOIN projects p ON p.id=ti.project_id WHERE ti.id=? AND p.domain='trip' "
            "AND (ti.kind!='checklist' OR ti.packing_scope='shared' OR COALESCE(ti.packing_user_id,p.owner_id)=?)",
            (user_id, item_id, user_id),
        ).fetchone()
        if not item or ("trip_id" in action and _ref(action, "trip_id") != item["project_id"]):
            return None
        updates = {}
        is_review = "_expected_address" in action
        if item["kind"] == "transit":
            project = db.execute("SELECT * FROM projects WHERE id=?", (item["project_id"],)).fetchone()
            item_fields = dict(item)
            del item_fields["local_date"]
            revision = trip_changes.transit_version(item_fields, project)
            if approving and action.get("_expected_transit_version") != revision:
                return None
            clean["_expected_transit_version"] = revision
            is_review = approving
        if "address" in action:
            value = action["address"]
            if (not isinstance(value, str) or len(value.strip()) > 400 or item["kind"] not in {"activity", "stay"}
                    or (project_id is not None and project_id != item["project_id"])):
                return None
            if is_review and (value.strip() == item["address"] or action["_expected_address"] != item["address"]
                    or action.get("_target_title") != item["title_zh"] or action.get("_target_date") != item["local_date"]):
                return None
            if "match_date" in action and action["match_date"] != item["local_date"]:
                return None
            if not is_review and db.execute(
                "SELECT 1 FROM trip_items t JOIN projects p ON p.id=t.project_id WHERE t.project_id=? "
                "AND t.id!=? AND t.kind IN ('activity','stay') AND (t.title_zh=? OR t.title_en=?) "
                "AND (? IS NULL OR date(p.start_date,printf('%+d days',t.day_index-1))=?) LIMIT 1",
                (item["project_id"], item_id, item["title_zh"], item["title_en"], action.get("match_date"), action.get("match_date")),
            ).fetchone():
                return None
            updates.update(address=value.strip(), _expected_address=item["address"], _target_title=item["title_zh"],
                           _target_date=item["local_date"], trip_id=item["project_id"])
        # Queued actions carry display titles separately from an explicitly requested rename.
        new_title = _text(action, "new_title" if is_review else "title", 120)
        if new_title and ("address" not in updates or new_title not in (item["title_zh"], item["title_en"])):
            updates["new_title"] = new_title
        raw_day = action.get("day_index")
        if type(raw_day) is int and 1 <= raw_day <= 90:
            updates["day_index"] = raw_day
        if "date" in action:
            if not (new_date := _iso_day(_text(action, "date"))):
                return None
            updates["date"] = new_date
        time_re = r"(?:[01]\d|2[0-3]):[0-5]\d"
        if (st := _text(action, "start_time", 10)) and re.fullmatch(time_re, st):
            updates["start_time"] = st
        if (et := _text(action, "end_time", 10)) and re.fullmatch(time_re, et):
            updates["end_time"] = et
        if isinstance(action.get("meta"), str) and len(action["meta"].strip()) <= 160:
            updates["meta"] = action["meta"].strip()
        if "travelers" in action:
            requested = travel.selected_travelers(action["travelers"], trip_roster_keys(db, int(item["project_id"])))
            if requested is None:
                return None
            version = db.execute("SELECT members_version FROM projects WHERE id=?", (item["project_id"],)).fetchone()[0]
            if approving and action.get("_expected_members_version") != version:
                return None
            clean["_expected_members_version"] = version
            updates["travelers"] = requested
        if item["kind"] == "transit":
            leg = _transit_update(db, item, project, action, updates)
            if not leg:
                return None
            clean.update(_leg_preview=leg, trip_id=item["project_id"])
        if "address" in updates:
            if updates["address"] == item["address"] and not (set(updates) & {"new_title", "day_index", "date", "start_time", "end_time", "meta", "travelers"}):
                return None
        if updates:
            return {**clean, "item_id": item_id, **updates, "title": updates.get("new_title", item["title_zh"]), "title_en": updates.get("new_title", item["title_en"])}
        return None
    if kind == "delete_trip_item":
        item_id = _ref(action, "item_id")
        item = db.execute(
            "SELECT ti.project_id,ti.title_zh,ti.title_en FROM trip_items ti "
            "JOIN project_members m ON m.project_id=ti.project_id AND m.user_id=? AND m.role IN ('owner','editor') "
            "JOIN projects p ON p.id=ti.project_id WHERE ti.id=? AND (ti.kind!='checklist' OR ti.packing_scope='shared' "
            "OR COALESCE(ti.packing_user_id,p.owner_id)=?)",
            (user_id, item_id, user_id),
        ).fetchone()
        if item and ("trip_id" not in action or _ref(action, "trip_id") == item["project_id"]):
            return {**clean, "item_id": item_id, "title": item["title_zh"], "title_en": item["title_en"]}
        return None
    if kind == "add_trip_expense":
        trip_id = _ref(action, "trip_id")
        title = _text(action, "title", 100)
        try:
            amount = round(float(action.get("amount") or 0), 2)
        except (TypeError, ValueError):
            amount = 0.0
        currency = _text(action, "currency", 8).upper() or "CNY"
        category = _text(action, "category", 20).lower() or "other"
        if category not in ("dining", "transit", "stay", "tickets", "shopping", "other"):
            category = "other"
        if currency not in travel.FX_TO_CNY:
            currency = "CNY"
        trip = db.execute(
            "SELECT 1 FROM projects p JOIN project_members m ON p.id=m.project_id "
            "WHERE p.id=? AND p.domain='trip' AND m.user_id=? AND m.role IN ('owner','editor')",
            (trip_id, user_id),
        ).fetchone() if trip_id else None
        raw_ben = action.get("beneficiaries")
        beneficiaries = [str(b).strip()[:40] for b in raw_ben if isinstance(b, str) and b.strip()][:12] if isinstance(raw_ben, list) else []
        if trip and title and 0 < amount <= 1_000_000:
            return {**clean, "trip_id": trip_id, "title": title, "amount": amount,
                    "currency": currency, "category": category, "beneficiaries": beneficiaries}
        return None
    if kind == "add_ledger_expense":
        ledger_id = _ref(action, "ledger_id")
        title = _text(action, "title", 100)
        try:
            raw_amount = float(action.get("amount") or 0)
            amount = round(raw_amount, 2)
        except (TypeError, ValueError, OverflowError):
            raw_amount = amount = 0.0
        raw_currency = _text(action, "currency", 8).upper()
        currency = raw_currency if raw_currency in travel.FX_TO_CNY else "CNY"
        category = _text(action, "category", 20).lower() or "other"
        if category not in ("dining", "transit", "stay", "tickets", "shopping", "groceries", "utilities", "other"):
            category = "other"
        split_mode = _text(action, "split_mode", 16).lower() or "equal"
        if split_mode not in ("equal", "shares", "exact", "reimburse"):
            split_mode = "equal"
        if "ledger_id" not in action and not approving and not pending_trip:
            ledger_id = selected_ledger_id
            if ledger_id is None and selected_trip_id is not None:
                row = db.execute("SELECT id FROM ledgers WHERE project_id=?", (selected_trip_id,)).fetchone()
                ledger_id = row["id"] if row else None
        lrow = ledger_mod.member_book(db, ledger_id, user_id)
        if not ledger_mod.can_write(lrow):
            return None
        raw_ben = action.get("beneficiaries")
        beneficiaries = [str(b).strip()[:40] for b in raw_ben if isinstance(b, str) and b.strip()][:12] if isinstance(raw_ben, list) else []
        if lrow and lrow["purpose"] == "debt":
            payer = _text(action, "payer_key", 48)
            entry_type = _text(action, "entry_type")
            members = {r[0] for r in db.execute("SELECT member_key FROM ledger_participants WHERE ledger_id=?", (lrow["id"],))}
            if (not _ref(action, "ledger_id") or not title or not 0 < amount <= 10_000_000 or raw_amount != amount
                    or isinstance(action.get("amount"), bool) or entry_type not in {"expense", "settlement"}
                    or raw_currency != lrow["base_currency"] or payer not in members or len(beneficiaries) != 1
                    or not isinstance(raw_ben, list) or len(raw_ben) != 1 or beneficiaries[0] not in members or beneficiaries[0] == payer):
                return None
            return {**clean, "ledger_id": ledger_id, "title": title, "amount": amount, "currency": currency,
                    "payer_key": payer, "split_mode": "reimburse", "beneficiaries": beneficiaries,
                    "entry_type": entry_type, "_debt_entry": True, "category": "other" if entry_type == "settlement" else category}
        if action.get("_debt_entry") or action.get("entry_type") == "settlement":
            return None
        if lrow and title and 0 < amount <= 10_000_000:
            return {**clean, "ledger_id": int(lrow["id"]), "title": title, "amount": amount,
                    "currency": currency, "category": category, "split_mode": split_mode, "beneficiaries": beneficiaries}
        return None
    if kind == "toggle_habit":
        habit_id = _text(action, "habit_id", 64)
        habit = db.execute("SELECT title FROM habits WHERE id=? AND user_id=? AND active=1", (habit_id, str(user_id))).fetchone()
        if habit:
            done = bool(action.get("done", True))
            return {**clean, "habit_id": habit_id, "done": done, "title": habit["title"], "title_en": habit["title"]}
        return None
    if kind == "update_vault_item":
        item_id = _ref(action, "item_id")
        item = db.execute("SELECT title_zh,title_en FROM life_vault WHERE id=? AND user_id=?", (item_id, user_id)).fetchone()
        if not item:
            return None
        updates = {}
        # Queued titles label the preview. Only the normalized patch represents intent.
        title_key, date_key = ("new_title", "expiry_date") if approving else ("title", "expires_on")
        if action.get(title_key) not in (None, ""):
            if not (new_title := _text(action, title_key, 100)):
                return None
            if new_title not in (item["title_zh"], item["title_en"]):
                updates["new_title"] = new_title
        if action.get(date_key) not in (None, ""):
            if not (exp := _iso_day(_text(action, date_key))):
                return None
            updates["expiry_date"] = exp
        if "amount" in action:
            try:
                amt = round(max(0.0, float(action["amount"])), 2)
                if amt <= 1_000_000:
                    updates["amount"] = amt
            except (TypeError, ValueError):
                pass
        if (cur := _text(action, "currency", 8).upper()) in ("CNY", "JPY", "USD", "EUR", "GBP", "HKD"):
            updates["currency"] = cur
        if (cyc := _text(action, "billing_cycle", 16).lower()) in ("monthly", "quarterly", "yearly", "once"):
            updates["billing_cycle"] = cyc
        if updates:
            return {**clean, "item_id": item_id, **updates, "title": updates.get("new_title", item["title_zh"]), "title_en": updates.get("new_title", item["title_en"])}
        return None
    if kind in ("create_block", "move_block"):
        from . import google_link, schedule

        # A time checked against a private calendar cannot silently become
        # a local-only suggestion on another device or after access changes.
        # Derive this binding here, never from a model or a client field.
        revision = google_link.busy_revision(db, user_id)
        if action.get("_busy_revision") and action["_busy_revision"] != revision:
            return None
        if revision:
            clean["_busy_revision"] = revision
        day = _iso_day(_text(action, "date"))
        start, end = _text(action, "start_time"), _text(action, "end_time")
        if kind == "create_block" and ("task_id" in action or action.get("find_slot")):
            link = _task_focus(db, user_id, action, day, start, end, approving, pending)
            if not link:
                return None
            clean.update(link)
            project_id = link["_task_project"]
            start, end = link["start_time"], link["end_time"]
        time_pattern = r"(?:[01]\d|2[0-3]):[0-5]\d"
        if not day or not re.fullmatch(time_pattern, start) or not re.fullmatch(time_pattern, end) or end <= start:
            return None
        timing = {"date": day, "start_time": start, "end_time": end}
        if kind == "move_block":
            block_id = _ref(action, "block_id")
            block = action_receipts.block_state(db, user_id, block_id)
            if (block and block["track"] == "human" and block["kind"] in ("focus", "meeting") and not block["used"]
                    and not schedule.placement_error(db, user_id, day, start, end, exclude_block_id=block_id,
                                                     project_id=project_id, focus=block["kind"] == "focus",
                                                     private_calendar=True)):
                return {**clean, **timing, "block_id": block_id, "title": block["title_zh"], "title_en": block["title_en"]}
            return None
        title, block_kind = clean.get("title") or _text(action, "title"), _text(action, "kind")
        if title and block_kind in _BLOCK_KINDS and not schedule.placement_error(
            db, user_id, day, start, end, focus=_BLOCK_KINDS[block_kind] == "focus", project_id=project_id,
            private_calendar=True,
        ):
            return {**clean, **timing, "title": title, "kind": block_kind}
        return None
    title = _text(action, "title", 100 if kind == "create_vault_item" else 120)
    if not title:
        return None
    if kind == "create_trip":
        destination = _text(action, "destination", 80) or title
        start_date = _iso_day(_text(action, "start_date"))
        end_date = _iso_day(_text(action, "end_date"))
        if start_date and end_date and end_date < start_date:
            start_date, end_date = end_date, start_date
        user_row = db.execute("SELECT home_timezone FROM users WHERE id=?", (user_id,)).fetchone()
        home_tz = user_row["home_timezone"] if user_row else "Asia/Shanghai"
        tz = _valid_tz(_text(action, "timezone", 64), home_tz)
        return {
            **clean, "title": title, "destination": destination,
            "start_date": start_date, "end_date": end_date, "timezone": tz,
        }
    if kind == "create_vault_item":
        category, expires_on = _text(action, "category"), _iso_day(_text(action, "expires_on"))
        return {**clean, "title": title, "category": category, "expires_on": expires_on} if category in _VAULT_KINDS and expires_on else None
    if kind == "create_trip_item":
        item_kind = _text(action, "kind").lower()
        if item_kind not in _TRIP_KINDS:
            return None
        trip_id = _ref(action, "trip_id")
        raw_trip = action.get("trip_id")
        if trip_id is not None:
            trip = db.execute(
                "SELECT p.members_version FROM projects p JOIN project_members m ON p.id=m.project_id WHERE p.id=? "
                "AND p.domain='trip' AND m.user_id=? AND m.role IN ('owner','editor')", (trip_id, user_id),
            ).fetchone()
            if not trip or (approving and action.get("_expected_members_version") != trip["members_version"]):
                return None
            clean["_expected_members_version"] = trip["members_version"]
        elif pending_trip and raw_trip in (None, "", "new", "NEW", 0, "0"):
            if action.get("travelers"):
                return None
            trip_id = None
        else:
            return None
        item_date = _iso_day(_text(action, "date"))
        raw_day = action.get("day_index")
        day_index = raw_day if type(raw_day) is int and 1 <= raw_day <= 90 else (
            int(raw_day) if isinstance(raw_day, str) and raw_day.isdigit() and 1 <= int(raw_day) <= 90 else 0
        )
        time_re = r"(?:[01]\d|2[0-3]):[0-5]\d"
        raw_start, raw_end = _text(action, "start_time", 10), _text(action, "end_time", 10)
        start_time = raw_start if re.fullmatch(time_re, raw_start) else ""
        end_time = raw_end if re.fullmatch(time_re, raw_end) else ""
        badge = _text(action, "badge", 24)
        origin_tz = _valid_tz(_text(action, "origin_tz", 64))
        dest_tz = _valid_tz(_text(action, "dest_tz", 64))
        raw_off = action.get("day_offset")
        day_offset = raw_off if type(raw_off) is int and -1 <= raw_off <= 3 else 0
        meta = _text(action, "meta", 120)
        travelers: list[str] = []
        if trip_id is not None:
            roster = trip_roster_keys(db, trip_id)
            if "travelers" in action:
                selected = travel.selected_travelers(action["travelers"], roster)
                if selected is None:
                    return None
                travelers = selected
            elif _TRIP_KINDS[item_kind] == "transit" and len(roster) >= 2:
                me = db.execute("SELECT username FROM users WHERE id=?", (user_id,)).fetchone()
                me_key = travel.normalize_traveler_id(me["username"]) if me else ""
                travelers = [me_key] if me_key in roster else []
        if "address" in action:
            if not isinstance(action["address"], str) or len(action["address"].strip()) > 400:
                return None
            if location := action["address"].strip():
                if item_kind not in {"hotel", "activity"}:
                    return None
                clean["address"] = location
        return {
            **clean, "trip_id": trip_id, "kind": item_kind, "title": title,
            "date": item_date, "day_index": day_index, "start_time": start_time, "end_time": end_time,
            "badge": badge, "origin_tz": origin_tz, "dest_tz": dest_tz, "day_offset": day_offset, "meta": meta,
            "travelers": travelers,
        }

    # Tasks live in Work or Life. Trip checklists use create_trip_todo.
    if "project_id" in action:
        project_id = _ref(action, "project_id")
        if project_id is None:
            return None
    if project_id is not None:
        if not db.execute(
            "SELECT 1 FROM projects p JOIN project_members m ON m.project_id=p.id "
            "WHERE p.id=? AND p.domain IN ('work','life') AND m.user_id=? AND m.role IN ('owner','editor')",
            (project_id, user_id),
        ).fetchone():
            return None
        clean["project_id"] = project_id
    elif db.execute(
        "SELECT 1 FROM projects p JOIN project_members m ON p.id=m.project_id "
        "WHERE m.user_id=? AND p.domain='work' AND m.role IN ('owner','editor') LIMIT 1", (user_id,),
    ).fetchone():
        return None
    priority, due = _text(action, "priority"), action.get("due_date")
    due_date = _iso_day(due) if isinstance(due, str) and len(due) == 10 else ""
    if priority in _PRIORITIES and (due in (None, "") or due_date):
        return {**clean, "title": title, "priority": priority, "due_date": due_date}
    return None


def apply_action(db, user_id: int, agent_key: str, action: dict, project_id: int | None, *,
                 created_trip_id: int | None = None) -> tuple[str | int, dict]:
    """Apply one guarded action and return an ownership-checkable reversal."""
    from . import schedule, seed

    kind = action["type"]
    title = action["title"]
    if kind == "save_memory":
        memory = create_memory(db, user_id, action["agent_key"], action["category"], action["content"], source="chat")
        undo = {"kind": "delete_memory", "memory_id": memory["id"]}
        return memory["id"], action_receipts.seal(db, user_id, undo, agent_key=action["agent_key"],
             category=action["category"], content=action["content"], source="chat", active=1)
    if kind == "create_trip":
        start_d, end_d = action.get("start_date", ""), action.get("end_date", "")
        cycle = f"{start_d} – {end_d}".strip(" –") if (start_d or end_d) else ""
        ref = seed.add_project(
            db, user_id, f"trip-{uuid4().hex[:8]}", title, title, "", "", cycle,
            domain="trip", tz=action.get("timezone") or "Asia/Shanghai",
            start=start_d, end=end_d,
            dest_zh=action.get("destination") or title, dest_en=action.get("destination") or title,
        )
        return ref, action_receipts.seal(db, user_id, {"kind": "delete_trip_project", "project_id": ref},
                                         name_zh=title, start_date=start_d, end_date=end_d)
    if kind == "create_trip_todo":
        target_trip_id = action["trip_id"] if action.get("trip_id") is not None else created_trip_id
        if target_trip_id is None:
            raise ValueError("missing trip_id for create_trip_todo")
        user_row = db.execute("SELECT display_name, username FROM users WHERE id=?", (user_id,)).fetchone()
        creator = (user_row["display_name"] or user_row["username"]) if user_row else "Orbit"
        now_ts = int(time.time())
        cur = db.execute(
            "INSERT INTO trip_todos(project_id,title,stage,assignee,due_date,done,note,created_by,created_at,updated_at) "
            "VALUES(?,?,?,?,?,0,'',?,?,?)",
            (int(target_trip_id), title, action.get("stage", "pre_trip"), action.get("assignee", ""),
             action.get("due_date", ""), creator, now_ts, now_ts),
        )
        tid = int(cur.lastrowid)
        return tid, action_receipts.seal(db, user_id, {"kind": "delete_trip_todo", "todo_id": tid},
                                         title=title, project_id=target_trip_id)
    if kind == "update_trip_memo":
        target_trip_id = int(action["trip_id"])
        prev_row = db.execute(
            "SELECT trip_memo_md, trip_memo_updated_by, trip_memo_updated_at FROM projects WHERE id=?",
            (target_trip_id,),
        ).fetchone()
        prev_md = prev_row["trip_memo_md"] if prev_row else ""
        if action.get("mode") == "replace" or not prev_md.strip():
            next_md = action["content"].strip()
        else:
            next_md = f"{prev_md.rstrip()}\n\n{action['content'].strip()}"
        user_row = db.execute("SELECT display_name, username FROM users WHERE id=?", (user_id,)).fetchone()
        updater = (user_row["display_name"] or user_row["username"]) if user_row else "Orbit"
        now_ts = int(time.time())
        db.execute(
            "UPDATE projects SET trip_memo_md=?, trip_memo_updated_by=?, trip_memo_updated_at=?, updated_at=? WHERE id=?",
            (next_md[:12000], updater, now_ts, now_ts, target_trip_id),
        )
        return target_trip_id, action_receipts.seal(db, user_id, {
            "kind": "restore_trip_memo",
            "project_id": target_trip_id,
            "prev_md": prev_md,
            "prev_by": prev_row["trip_memo_updated_by"] if prev_row else "",
            "prev_at": int(prev_row["trip_memo_updated_at"] or 0) if prev_row else 0,
        }, trip_memo_md=next_md[:12000])
    if kind == "create_task":
        target_pid = action.get("project_id", project_id)
        if target_pid is None:
            row = db.execute(
                "SELECT p.id FROM projects p JOIN project_members m ON p.id=m.project_id "
                "WHERE m.user_id=? AND p.domain='work' AND m.role IN ('owner','editor') ORDER BY p.id LIMIT 1", (user_id,),
            ).fetchone()
            target_pid = row["id"] if row else seed.add_project(
                db, user_id, f"work-{uuid4().hex[:6]}", "工作空间", "Workspace", "", "", "", domain="work",
            )
        ref = seed.add_task(db, target_pid, title, title, prio=_PRIORITIES[action["priority"]], due=action["due_date"])
        action_receipts.check(db.execute("SELECT * FROM tasks WHERE id=?", (ref,)).fetchone(),
                              project_id=target_pid, title_zh=title, status="backlog",
                              priority=_PRIORITIES[action["priority"]], due_date=action["due_date"])
        from .heartbeat import task_fingerprint
        return ref, {"kind": "delete_task", "task_id": ref, "version": task_fingerprint(db, ref)}
    if kind == "move_task":
        ref, dest = action["task_id"], action["destination_project_id"]
        prev = db.execute("SELECT project_id,milestone_id FROM tasks WHERE id=?", (ref,)).fetchone()
        db.execute("UPDATE tasks SET project_id=?, owner_id=(SELECT owner_id FROM projects WHERE id=?), "
                   "milestone_id=NULL, updated_at=? WHERE id=?", (dest, dest, int(time.time()), ref))
        return ref, {"kind": "restore_task_project", "task_id": ref, "from_project": prev["project_id"],
                     "from_milestone": prev["milestone_id"], "to_project": dest}
    if kind == "update_task":
        ref = action["task_id"]
        prev_row = dict(db.execute("SELECT status,priority,due_date,estimate_min FROM tasks WHERE id=?", (ref,)).fetchone())
        new_status = _TASK_STATES[action["status"]] if "status" in action else prev_row["status"]
        new_prio = _PRIORITIES[action["priority"]] if "priority" in action else prev_row["priority"]
        new_due = action["due_date"] if "due_date" in action else prev_row["due_date"]
        new_est = action["estimate_min"] if "estimate_min" in action else prev_row["estimate_min"]
        db.execute(
            "UPDATE tasks SET status=?,priority=?,due_date=?,estimate_min=?,updated_at=? WHERE id=?",
            (new_status, new_prio, new_due, new_est, int(time.time()), ref),
        )
        values = {"status": new_status, "priority": new_prio, "due_date": new_due, "estimate_min": new_est}
        written = {k: v for k, v in values.items() if k in action}
        if written.keys() == {"status"}:
            undo = {"kind": "restore_task_status", "task_id": ref, "prev_status": prev_row["status"], "new_status": new_status}
        else:
            undo = {"kind": "restore_task_fields", "task_id": ref, "prev": {k: prev_row[k] for k in written}}
        return ref, action_receipts.seal(db, user_id, undo, **written)
    if kind == "delete_block":
        ref = action["block_id"]
        snap = dict(db.execute("SELECT * FROM schedule_blocks WHERE id=? AND user_id=?", (ref, user_id)).fetchone())
        if db.execute("DELETE FROM schedule_blocks WHERE id=? AND user_id=?", (ref, user_id)).rowcount != 1:
            raise ValueError("schedule block is no longer available")
        schedule.recompute_conflicts(db, user_id, snap["date"])
        return ref, {"kind": "restore_deleted_block", "snapshot": snap}
    if kind == "update_trip_item":
        ref = action["item_id"]
        if "address" in action:
            updated = db.execute(
                "UPDATE trip_items SET address=? WHERE id=? AND project_id=? AND address=? AND kind IN ('stay','activity') "
                "AND EXISTS(SELECT 1 FROM project_members m WHERE m.project_id=trip_items.project_id AND m.user_id=? "
                "AND m.role IN ('editor','owner'))", (action["address"], ref, action["trip_id"], action["_expected_address"], user_id),
            )
            if updated.rowcount != 1:
                raise ValueError("address or trip access changed")
            if not (action.keys() & {"new_title", "day_index", "date", "start_time", "end_time", "meta", "travelers"}):
                return ref, {"kind": "restore_trip_address", "item_id": ref, "project_id": action["trip_id"],
                             "address": action["_expected_address"], "applied_address": action["address"]}
        prev = dict(db.execute(
            "SELECT t.project_id,t.kind,t.day_index,t.end_day,t.day_offset,t.start_time,t.end_time,t.origin_tz,t.dest_tz,t.title_zh,t.title_en,"
            "t.meta_zh,t.meta_en,t.code_badge,t.travelers_json,date(p.start_date,'+'||(t.day_index-1)||' days') AS date "
            "FROM trip_items t JOIN projects p ON p.id=t.project_id WHERE t.id=?", (ref,),
        ).fetchone())
        if prev["kind"] == "transit":
            prior_trip = db.execute("SELECT * FROM projects WHERE id=?", (prev["project_id"],)).fetchone()
        stay_nights = max(0, prev["end_day"] - prev["day_index"]) if prev["kind"] == "stay" else 0
        day_idx = action.get("day_index", prev["day_index"])
        if action.get("date"):
            duration = stay_nights if prev["kind"] == "stay" else action.get("day_offset", prev["day_offset"])
            day_idx = travel.ensure_trip_date(db, prev["project_id"], action["date"], duration_days=duration)
        st = action.get("start_time", prev["start_time"])
        et = action.get("end_time", prev["end_time"])
        tz_title = action.get("new_title", prev["title_zh"])
        te_title = action.get("new_title", prev["title_en"])
        mz = action.get("meta", prev["meta_zh"])
        me = action.get("meta", prev["meta_en"])
        db.execute(
            "UPDATE trip_items SET day_index=?,start_time=?,end_time=?,title_zh=?,title_en=?,meta_zh=?,meta_en=? WHERE id=?",
            (day_idx, st, et, tz_title, te_title, mz, me, ref),
        )
        if stay_nights:
            db.execute("UPDATE trip_items SET end_day=? WHERE id=?", (day_idx + stay_nights, ref))
        if "travelers" in action:
            db.execute("UPDATE trip_items SET travelers_json=? WHERE id=?",
                       (json.dumps(action["travelers"] or [], ensure_ascii=False), ref))
        reversal = {"kind": "restore_trip_item", "item_id": ref, "prev": prev}
        expected = {}
        if prev["kind"] == "transit":
            expected = {key: action.get(key, prev[key]) for key in ("day_offset", "origin_tz", "dest_tz")}
            expected["code_badge"] = action.get("badge", prev["code_badge"])
            db.execute("UPDATE trip_items SET day_offset=?,origin_tz=?,dest_tz=?,code_badge=? WHERE id=?",
                       (expected["day_offset"], expected["origin_tz"], expected["dest_tz"], expected["code_badge"], ref))
            current = db.execute("SELECT * FROM trip_items WHERE id=?", (ref,)).fetchone()
            project = db.execute("SELECT start_date,timezone FROM projects WHERE id=?", (prev["project_id"],)).fetchone()
            trip_status.scheduled_transit(project, current, validate=True)
            if action.get("date"):
                expected["departure"] = action["date"]
            reversal["applied_transit_version"] = trip_changes.transit_version(current, project)
            trip_changes.after_edit(db, {**prev, "id": ref}, prior_trip)
        if "address" in action:
            reversal.update(address=action["_expected_address"], applied_address=action["address"], project_id=action["trip_id"])
        return ref, action_receipts.seal(db, user_id, reversal, title_zh=tz_title, start_time=st, end_time=et, meta_zh=mz, **expected)
    if kind == "delete_trip_item":
        from . import trash

        ref = action["item_id"]
        item = db.execute("SELECT * FROM trip_items WHERE id=?", (ref,)).fetchone()
        snapshot = trash.snapshot_trip_item(db, item)
        db.execute("DELETE FROM trip_items WHERE id=?", (ref,))
        trip_changes.after_delete(db, item)
        return ref, {"kind": "restore_deleted_trip_item", "snapshot": snapshot["trip_item"],
                     "departure_date": snapshot["departure_date"], "_document_links": snapshot["_document_links"],
                     "_reminders": snapshot["_reminders"]}
    if kind == "add_trip_expense":
        user_row = db.execute("SELECT username FROM users WHERE id=?", (user_id,)).fetchone()
        payer = user_row["username"] if user_row else ""
        ben_json = json.dumps(action.get("beneficiaries") or [], ensure_ascii=False)
        eid = seed.add_trip_expense(
            db, action["trip_id"], payer, action["amount"], action["currency"],
            action["category"], title, title, user_id=user_id,
        )
        if action.get("beneficiaries"):
            db.execute("UPDATE trip_expenses SET beneficiaries_json=? WHERE id=?", (ben_json, eid))
        ledger_mod.sync_trip_expense_to_ledger(db, action["trip_id"], eid, user_id)
        return eid, {"kind": "delete_trip_expense", "expense_id": eid}
    if kind == "add_ledger_expense":
        user_row = db.execute("SELECT username, display_name, home_timezone FROM users WHERE id=?", (user_id,)).fetchone()
        payer_key = user_row["username"] if user_row else "me"
        lrow = ledger_mod.member_book(db, action["ledger_id"], user_id)
        if not ledger_mod.can_write(lrow):
            raise ValueError("ledger is no longer writable")
        if ledger_mod.debt.is_debt(lrow):
            if not action.get("_debt_entry"):
                raise ledger_mod.debt.DebtError("Review the converted ledger before recording a debt entry.")
            payer_key = action["payer_key"]
            rate = 1.0
            if action["entry_type"] == "settlement":
                ledger_mod.debt.check_change(db, lrow["id"], adding={"entry_type": "settlement", "payer_key": payer_key,
                    "beneficiaries_json": json.dumps(action["beneficiaries"]), "amount_base": action["amount"]})
        else:
            fx, _, _ = ledger_mod.get_fx_to_cny(db)
            rate = ledger_mod.compute_cross_rate(action["currency"], lrow["base_currency"], fx)
        amt_base = round(float(action["amount"]) * rate, 2)
        today = timezones.today_in(user_row["home_timezone"] if user_row else "UTC")
        cur = db.execute(
            "INSERT INTO ledger_entries(ledger_id,entry_type,payer_key,amount,currency,fx_rate_to_base,amount_base,"
            "category,split_mode,splits_json,beneficiaries_json,title_zh,title_en,note,spent_date,"
            "created_by_user_id,created_by_label,created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, '', ?, ?, ?, ?)",
            (
                action["ledger_id"], action.get("entry_type", "expense"), payer_key, action["amount"], action["currency"], rate, amt_base,
                action["category"], action.get("split_mode", "equal"),
                json.dumps(action.get("beneficiaries") or [], ensure_ascii=False),
                title, title, today, user_id, (user_row["display_name"] if user_row else payer_key), int(time.time()),
            ),
        )
        entry_id = int(cur.lastrowid)
        entry_row = db.execute("SELECT * FROM ledger_entries WHERE id=?", (entry_id,)).fetchone()
        ledger_mod.sync_ledger_entry_to_trip_expense(db, lrow, entry_row, user_id)
        return entry_id, {"kind": "delete_ledger_entry", "entry_id": entry_id}
    if kind == "toggle_habit":
        user_row = db.execute("SELECT home_timezone FROM users WHERE id=?", (user_id,)).fetchone()
        today = timezones.today_in(user_row["home_timezone"] if user_row else "UTC")
        hid = action["habit_id"]
        prev = db.execute(
            "SELECT done FROM habit_logs WHERE habit_id=? AND user_id=? AND log_date=?",
            (hid, str(user_id), today),
        ).fetchone()
        done_val = 1 if action["done"] else 0
        if prev:
            db.execute("UPDATE habit_logs SET done=? WHERE habit_id=? AND user_id=? AND log_date=?",
                       (done_val, hid, str(user_id), today))
        else:
            db.execute("INSERT INTO habit_logs(id,habit_id,user_id,log_date,done,created_at) VALUES(?,?,?,?,?,?)",
                       (uuid4().hex, hid, str(user_id), today, done_val, datetime.now(timezone.utc).isoformat()))
        return hid, action_receipts.seal(db, user_id, {
            "kind": "restore_habit_log", "habit_id": hid, "log_date": today,
            "prev_exists": bool(prev), "prev_done": bool(prev["done"]) if prev else False,
        }, done=done_val)
    if kind == "update_vault_item":
        ref = action["item_id"]
        prev = dict(db.execute(
            "SELECT title_zh,title_en,kind,expiry_date,amount,currency,billing_cycle,cadence_days FROM life_vault WHERE id=? AND user_id=?",
            (ref, user_id),
        ).fetchone())
        db.execute(
            "UPDATE life_vault SET title_zh=?,title_en=?,expiry_date=?,amount=?,currency=?,billing_cycle=? WHERE id=? AND user_id=?",
            (action.get("new_title", prev["title_zh"]), action.get("new_title", prev["title_en"]),
             action.get("expiry_date", prev["expiry_date"]), action.get("amount", prev["amount"]),
             action.get("currency", prev["currency"]), action.get("billing_cycle", prev["billing_cycle"]),
             ref, user_id),
        )
        expected = {k: action[k] for k in ("expiry_date", "amount", "currency", "billing_cycle") if k in action}
        return ref, action_receipts.seal(db, user_id, {"kind": "restore_vault_item", "item_id": ref, "prev": prev},
                                         title_zh=action.get("new_title", prev["title_zh"]), **expected)
    if kind == "create_block":
        day = action["date"]
        ref = seed.add_block(db, user_id, day, action["start_time"], action["end_time"], title, action.get("title_en", title),
                             "human", _BLOCK_KINDS[action["kind"]], source=agent_key, task_id=action.get("task_id"))
        schedule.recompute_conflicts(db, user_id, day)
        return ref, action_receipts.seal(db, user_id, {
            "kind": "delete_block", "block_id": ref, "new_date": day,
            "new_start": action["start_time"], "new_end": action["end_time"],
        }, date=day, start_time=action["start_time"], end_time=action["end_time"], title_zh=title,
            kind=_BLOCK_KINDS[action["kind"]], task_id=action.get("task_id"))
    if kind == "move_block":
        ref, day, start, end = action["block_id"], action["date"], action["start_time"], action["end_time"]
        previous = db.execute("SELECT date,start_time,end_time FROM schedule_blocks WHERE id=? AND user_id=?", (ref, user_id)).fetchone()
        db.execute("UPDATE schedule_blocks SET date=?,start_time=?,end_time=? WHERE id=? AND user_id=?", (day, start, end, ref, user_id))
        for touched_day in {previous["date"], day}:
            schedule.recompute_conflicts(db, user_id, touched_day)
        return ref, action_receipts.seal(db, user_id, {
            "kind": "restore_block", "block_id": ref, "prev_date": previous["date"], "prev_start": previous["start_time"],
            "prev_end": previous["end_time"], "new_date": day, "new_start": start, "new_end": end,
        }, date=day, start_time=start, end_time=end)
    if kind == "create_trip_item":
        target_trip_id = action["trip_id"] or created_trip_id
        if not target_trip_id:
            raise ValueError("missing trip_id")
        trip_row = db.execute("SELECT start_date FROM projects WHERE id=?", (target_trip_id,)).fetchone()
        day_idx = int(action.get("day_index") or 0)
        if action.get("date") and trip_row and trip_row["start_date"]:
            delta = (date.fromisoformat(action["date"]) - date.fromisoformat(trip_row["start_date"])).days + 1
            if 1 <= delta <= 90:
                day_idx = delta
        if not 1 <= day_idx <= 90:
            day_idx = 1
        note = action.get("meta", "")
        actor = db.execute("SELECT username FROM users WHERE id=?", (user_id,)).fetchone()
        ref = seed.add_trip_item(
            db, target_trip_id, _TRIP_KINDS[action["kind"]], title, title,
            day=day_idx, start=action.get("start_time", ""), end=action.get("end_time", ""),
            origin_tz=action.get("origin_tz", ""), dest_tz=action.get("dest_tz", ""),
            offset=int(action.get("day_offset") or 0), badge=action.get("badge", ""),
            mz=note, me=note, who=actor["username"] if actor else agent_key,
            travelers_json=json.dumps(action.get("travelers") or [], ensure_ascii=False),
            departure_date=action.get("date") or "", address=action.get("address", ""),
        )
        return ref, action_receipts.seal(db, user_id, {"kind": "delete_trip_item", "item_id": ref},
                                         project_id=target_trip_id, title_zh=title, kind=_TRIP_KINDS[action["kind"]])
    if kind == "create_vault_item":
        ref = seed.add_vault_item(db, user_id, _VAULT_KINDS[action["category"]], title, title, action["expires_on"])
        return ref, action_receipts.seal(db, user_id, {"kind": "delete_vault_item", "item_id": ref},
                                         title_zh=title, expiry_date=action["expires_on"])
    if kind == "create_contact":
        from . import connections as conn_mod
        created = conn_mod.create_external_contact(
            db,
            user_id,
            display_name=action["display_name"],
            handle=action.get("handle", ""),
            circle=action.get("circle", "friend"),
            role_title=action.get("role_title", ""),
            timezone=action.get("timezone", "Asia/Shanghai"),
            preferences=action.get("preferences", ""),
            notes=action.get("notes", ""),
        )
        return created["id"], action_receipts.seal(db, user_id, {"kind": "delete_contact", "contact_id": created["id"]})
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


def private_task_project(db, uid: int, project_id: int | None = None) -> int | None:
    """Pick a private workspace for unscoped tasks, or recheck only the original destination."""
    row = db.execute(
        "SELECT p.id FROM projects p JOIN project_members m ON m.project_id=p.id "
        "WHERE p.domain='work' AND p.owner_id=? AND m.user_id=? AND m.role='owner' "
        "AND p.visibility='private' AND NOT p.share_enabled AND NOT EXISTS "
        "(SELECT 1 FROM project_members other WHERE other.project_id=p.id AND other.user_id!=?) "
        "AND (? IS NULL OR p.id=?) ORDER BY p.id LIMIT 1", (uid, uid, uid, project_id, project_id),
    ).fetchone()
    return row["id"] if row else None


def run_chat_plan(db, user_id: int, agent_key: str, gear: str, lang: str, project_id: int | None,
                  candidates: list, explicit: dict | None, *, from_documents: bool = False, existing_trip_leg=None,
                  focus_chain: bool = False, selected_trip_id=None, selected_ledger_id=None, implicit_work_id=None) -> dict:
    from . import task_chain
    from .heartbeat import record_autopilot_run

    outcomes, queued, observed, runs = [], [], [], {}
    if explicit:
        same_type = [action for action in candidates if isinstance(action, dict) and action.get("type") == explicit["type"]]
        if explicit["type"] == "create_task" and same_type:
            # Only enrich the user-supplied title's task, even when the model proposes another title.
            proposed = guard_action(db, user_id, same_type[0], project_id)
            if proposed and proposed["title"].casefold() == explicit["title"].casefold():
                explicit = {**explicit, "priority": proposed["priority"], "due_date": proposed["due_date"]}
        candidates = [explicit]
    pending_trip = False
    created_trip_id: int | None = None
    created_trips = []
    for idx, raw in enumerate(candidates[:MAX_PLAN_ACTIONS]):
        if focus_chain:
            action = task_chain.validate(db, user_id, project_id, raw, outcomes)
        else:
            action = guard_action(db, user_id, raw, project_id, pending_trip=pending_trip, pending=queued,
                                  selected_trip_id=selected_trip_id, selected_ledger_id=selected_ledger_id)
        # The project may have been shared during inference. Even a model echo of
        # the default ID is not a page selection. Keep provenance outside model fields.
        private_task = (implicit_work_id is not None and action and action["type"] == "create_task"
                        and action.get("project_id") == implicit_work_id)
        if private_task and private_task_project(db, user_id, implicit_work_id) is None:
            action = None
        if not action:
            kind = _text(raw, "type") if isinstance(raw, dict) else ""
            outcomes.append({"type": kind if kind in _ACTION_TYPES else "unknown", "status": "skipped"})
            if focus_chain:
                outcomes[-1].update(title=raw["title"], task_focus=True)
            continue
        if from_documents:
            action["_source_document_id"] = raw["_source_document_id"]
            action["_source_traveler"] = raw["_source_traveler"]
            if "_source_members_version" in raw:
                action["_source_members_version"] = raw["_source_members_version"]
            if raw.get("_source_existing_item_id"):
                action["_source_existing_item_id"] = raw["_source_existing_item_id"]
            action["travelers"] = [raw["_source_traveler"]]
        if action["type"] == "create_trip":
            pending_trip = True
        result = {"type": action["type"], "title": action["title"]}
        if focus_chain:
            result["task_focus"] = True
        if action["type"] in ("create_block", "move_block") and (action.get("task_id") or focus_chain):
            result.update(focus_date=action["date"], start=action["start_time"], end=action["end_time"])
            if focus_chain and action.get("shift"):
                result["shift_until"] = action["latest"]
        if "address" in action:
            result.update(address=action["address"], target_date=action.get("_target_date") or action.get("date") or "")
        if gear == "shadow":
            result["status"] = "observed"
            observed.append(action)
        elif not from_documents and not action.get("_debt_entry") and action["type"] != "move_task" and (gear == "autopilot" or (idx == 0 and explicit)):
            if existing_trip_leg and action["type"] == "create_trip_item":
                existing_id = existing_trip_leg(action)
                if existing_id is not None:
                    outcomes.append({**result, "status": "applied", "id": existing_id, "effect": "already_linked"})
                    continue
            ref, reverse = apply_action(db, user_id, agent_key, action, project_id, created_trip_id=created_trip_id)
            if action["type"] == "create_trip":
                created_trip_id = int(ref)
            result.update(status="applied", id=ref)
            memory = action["type"] == "save_memory"
            action_type = "auto_memory_note" if gear == "autopilot" and memory else f"{'auto' if gear == 'autopilot' else 'chat'}_{action['type']}"
            title_zh, title_en = ("已保存记忆", "Saved memory") if memory else ("已执行对话操作", "Applied chat action")
            summary_zh, summary_en = action["title"], action.get("title_en", action["title"])
            run = record_autopilot_run(
                db, user_id, agent_key, gear, action_type, title_en if lang == "en" else title_zh,
                summary_en if lang == "en" else summary_zh, undo_payload=reverse,
                title_zh=title_zh, title_en=title_en, summary_zh=summary_zh, summary_en=summary_en,
            )
            runs[run["id"]] = idx
            if action["type"] == "create_trip":
                created_trips.append((run["id"], reverse))
        else:
            result["status"] = "queued"
            item = {"index": idx, "action": action}
            if private_task:
                item["private_project_id"] = implicit_work_id
            if (version := action_receipts.before(db, user_id, action)) is not None:
                item["before"] = version
            queued.append(item)
        outcomes.append(result)
    if observed:
        record_chat_observations(db, user_id, agent_key, lang, observed)
    # Later legs in this transaction can extend the newly created trip's dates.
    for run_id, undo in created_trips:
        action_receipts.seal(db, user_id, undo)
        db.execute("UPDATE autopilot_runs SET undo_payload=? WHERE id=? AND user_id=?",
                   (json.dumps(undo), run_id, user_id))
    plan = {"kind": "structured_plan", "queued": queued, "results": outcomes}
    if runs:
        plan["_runs"] = runs
    if focus_chain:
        plan["focus_chain"] = {key: candidates[-1].get(key)
                               for key in ("latest", "date", "earliest", "duration", "task_id", "flexible", "shift")}
        if candidates[-1].get("_retry"):
            plan["retry_source"] = candidates[-1]["_retry"]
        plan["focus_chain"]["timezone"] = candidates[-1]["_timezone"]
        task_chain.remember_version(db, user_id, plan)
    return plan

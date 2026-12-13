"""Recognize original travel vouchers per file and select only an evidenced destination."""

import re
from datetime import date

# Deliberately narrower than the vault's display-category guess (e.g. "inn" in "dinner").
_MARKERS = (
    ("flight", r"机票|登机牌|电子客票|航空运输电子|boarding[ _-]?pass|flight[ _-]?(?:ticket|confirmation)|e[ _-]?ticket"),
    ("hotel", r"(?:酒店|民宿|住宿)(?:预订|预定|确认|订单)|(?:hotel|accommodation|lodging)[ _-]?(?:booking|confirmation|reservation|voucher)|宿泊予約確認|宿泊確認書|booking\.com.{0,20}confirmation"),
    ("train", r"火车票|高铁票|铁路(?:车票|电子客票)|(?:train|rail)[ _-]?(?:ticket|reservation|confirmation)"),
    ("visa", r"电子签证|签证批准|e[- ]?visa approval|visa grant notice"),
    ("insurance", r"旅行保单|旅(?:行|游)保险单|travel insurance (?:policy|certificate)"),
    ("ticket", r"门票|预约确认|入场券|预订凭证|(?:entry|admission|event)[ _-]?ticket|booking[ _-]?confirmation"),
)
_MARKERS = [(kind, re.compile(pattern, re.I)) for kind, pattern in _MARKERS]
_FLIGHT = re.compile(r"\b(?:[A-Z]{2}|[A-Z]\d|\d[A-Z])\s?\d{2,4}\b", re.I)
_FLIGHT_SERVICE = re.compile(r"(?:[A-Z]{2}|[A-Z]\d|\d[A-Z])\s?\d{1,4}[A-Z]?", re.I | re.ASCII)
_DATE = re.compile(r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b|\d{1,2}月\d{1,2}日")
_TIME = re.compile(r"(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)")
_DECLARED = re.compile(r"(?:这[个份张是些]|附上|附件|这里是|看看|看下|核对|上传|导入|归档|这就是)(?:一下|这[份张个些]|是|我的|我们的|她的|他的|的|电子|航班|\s){0,5}(?:机票|凭证|存根|登机牌|酒店确认|门票|车票)|"
                       r"(?:this|attached|here(?:'s| is)|my)\s+(?:hotel confirmation|ticket|boarding pass|voucher)", re.I)
_OPT_OUT = re.compile(
    r"(?:别|不必|暂不|不(?:要|用|能|想)).{0,12}(?:存|归档|上传|共享|放进|放入|公开|外传)|"
    r"(?:只|仅)(?:给|让)我(?:自己)?看|仅(?:限|供)?(?:我|自己)(?:本人)?(?:可见|查看)|"
    r"(?:别|不要|不能|请勿)(?:让|给).{0,12}(?:看|访问)|(?:请|记得|务必)保密|"
    r"(?:do not|don['’]t|never|no need to)\s+(?:auto[- ]?)?(?:save|store|archive|share|upload|file)|"
    r"\b(?:keep (?:this|it|these|them) private|for my eyes only|only (?:for )?me)\b|"
    r"\b(?:do not|don['’]t|never)\s+(?:make (?:this|it|them|these) public|"
    r"(?:let|allow) .{1,40}\b(?:see|view|access))\b|"
    r"(?:不属于|不是).{0,8}(?:这趟|本次|这个行程)",
    re.I,
)
_NEW_TRIP = re.compile(r"(?:新建|创建|另建|另开).{0,5}行程|(?:new|another)\s+(?:trip|itinerary)", re.I)
_ARCHIVE_ACTION = re.compile(
    r"归档|存入|存到|保存|放[进入到]|"
    r"^(?:(?:please|could you|would you|can you|help me|i want to)\s+)*(?:archive|save|store|file|put|add)\b",
    re.I,
)
_ARCHIVE_FILE = re.compile(r"附件|文件|照片|图片|截图|凭证|机票|登机牌|收据|\b(?:attachments?|files?|photos?|images?|screenshots?|vouchers?|tickets?|receipts?|pdfs?)\b", re.I)
_ARCHIVE_EXTENSION = re.compile(r"\.(?:pdf|png|jpe?g|webp)(?![a-z0-9_])", re.I)
_ARCHIVE_VAULT = re.compile(r"行程|出行|旅行|网盘|存根|\b(?:trip|itinerary|vault)\b", re.I)
_ITINERARY_EDIT = re.compile(
    r"(?:添加|录入|导入|新增|更新|修改).{0,25}(?:航班|航段|行程项|住宿|日程)|"
    r"\b(?:add|import|record|update|save)\s+(?:\w+\s+){0,4}(?:flights?|stops?|legs?|itinerary items?)\b"
    r"(?!\s+(?:tickets?|vouchers?))", re.I,
)
_RECENT_ATTACHMENT = re.compile(
    r"这(?:个|张|一份|份)|那(?:个|张|一份|份)|刚(?:才|刚)|上(?:一|个)|最后|最近上传|"
    r"\b(?:(?:the|this|that|previous|last|latest|most recent) (?:chat |previous |last |latest |uploaded )?"
    r"(?:attachment|file|photo|image|screenshot|voucher|ticket|receipt|pdf|upload)|(?:i|we) (?:just )?uploaded)\b",
    re.I,
)
VISION_INSTRUCTIONS = (
    " In the outermost JSON object you may also return voucher_images. For each actual booking document "
    "visibly present in an attached image, give its 1-based image position, kind (flight/hotel/train/ticket), "
    "printed travel date (YYYY-MM-DD), and public service number, hotel or venue name. For a flight voucher "
    "include every leg in that image, including connections and return flights, as separate entries, e.g. "
    '{"image":1,"kind":"flight","legs":[{"service":"AB123","date":"2030-01-02","start_time":"08:30",'
    '"origin_code":"HGH","dest_code":"KIX"}]}. Use the printed local departure date and clock per leg. '
    "Omit legs with any uncertain or missing field. Omit uncertain images, unrelated "
    "photos, generic itineraries or booking search results. Use only what is visible in that specific image. "
    "Never provide passenger details or reservation numbers. This describes originals only, including in Q&A. "
    "The app offers archiving separately after recognition. Never say an original has been archived by this reply or plan."
)


def _vision_rows(obj, count):
    rows = obj.get("voucher_images") if isinstance(obj, dict) else None
    if not isinstance(rows, list) or len(rows) > count:
        return {}
    images = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        index = row.get("image")
        if type(index) is not int or not 1 <= index <= count:
            continue
        images[index] = row if index not in images else None
    return {i: row for i, row in images.items() if row is not None}


def _valid_day(day):
    if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return False
    try:
        date.fromisoformat(day)
    except ValueError:
        return False
    return True


def _flight_legs(row):
    evidence = {}
    legs = row.get("legs")
    if not isinstance(legs, list):
        return []
    for leg in legs[:32]:
        if not isinstance(leg, dict):
            continue
        service = str(leg.get("service") or leg.get("badge") or "").strip()
        day = leg.get("date")
        clock = _TIME.fullmatch(str(leg.get("start_time") or "").strip())
        origin = str(leg.get("origin_code") or "").strip().upper()
        dest = str(leg.get("dest_code") or "").strip().upper()
        if not _FLIGHT_SERVICE.fullmatch(service) or not _valid_day(day) or not clock:
            continue
        if origin == dest or not all(re.fullmatch("[A-Z]{3}", airport) for airport in (origin, dest)):
            continue
        badge = re.sub(r"\s+", "", service).upper()
        start_time = clock[0].zfill(5)
        slot = (badge, day, start_time)
        flight = {"kind": "flight", "badge": badge, "date": day, "start_time": start_time,
                  "origin_code": origin, "dest_code": dest}
        if slot not in evidence:
            evidence[slot] = flight
        elif evidence[slot] != flight:
            evidence[slot] = None
    return [flight for flight in evidence.values() if flight is not None][:12]


def vision_flights_by_image(obj, count):
    return {i: flights for i, row in _vision_rows(obj, count).items()
            if row.get("kind") == "flight" and (flights := _flight_legs(row))}


def vision_kinds(obj, count):
    kinds = {}
    for index, row in _vision_rows(obj, count).items():
        kind, day, service = (row.get(k) for k in ("kind", "date", "service"))
        if kind == "flight" and _flight_legs(row):
            kinds[index] = kind
            continue
        if kind not in ("flight", "train", "hotel", "ticket") or not _valid_day(day):
            continue
        if not isinstance(service, str) or not 2 <= len(service.strip()) <= 100:
            continue
        if kind == "flight" and not _FLIGHT_SERVICE.fullmatch(service.strip()):
            continue
        kinds[index] = kind
    return kinds


def marker_kind(text):
    return next((kind for kind, pattern in _MARKERS if pattern.search(text or "")), None)


def recognized(blobs, message, visual=None, *, total):
    if _OPT_OUT.search(message):
        return {}
    selected = {}
    for att, _, text in blobs:
        name = att["original_name"]
        kind = (visual or {}).get(att["id"]) or marker_kind(text)
        if not kind and att["mime_type"] == "application/pdf":
            kind = marker_kind(name)
        if not kind and _FLIGHT.search(text) and _DATE.search(text) and _TIME.search(text):
            kind = "flight"
        if not kind and total == 1 and att["mime_type"] == "application/pdf" and _DECLARED.search(message):
            kind = marker_kind(message)
        if kind:
            selected[att["id"]] = kind
    return selected


def explicit_archive_requested(message, *, has_attachments):
    if not _ARCHIVE_ACTION.search(message) or any(pattern.search(message)
                                                for pattern in (_OPT_OUT, _NEW_TRIP, _ITINERARY_EDIT)):
        return False
    return bool(_ARCHIVE_FILE.search(message) or _ARCHIVE_EXTENSION.search(message)
                or (has_attachments and _ARCHIVE_VAULT.search(message)))


def select_archive_source(message, attachments, *, current):
    """A filename or a single file in the referenced turn is sufficient to ask for consent."""
    named = [row for row in attachments if row["original_name"] and re.search(
        r"(?<![a-z0-9_.-])" + re.escape(row["original_name"]) + r"(?![a-z0-9_.-])", message, re.I,
    )]
    if named or _ARCHIVE_EXTENSION.search(message):
        return named[0] if len(named) == 1 else None
    if not current and attachments and _RECENT_ATTACHMENT.search(message):
        latest = attachments[0]["message_id"]
        attachments = [row for row in attachments if row["message_id"] == latest]
    elif not current:
        return None
    return attachments[0] if len(attachments) == 1 else None


def _mentions_trip(message, name):
    label = name.strip().casefold()
    if len(label) < 2:
        return False
    if label in {"行程", "出行", "旅行", "出差", "trip", "travel", "holiday", "vacation"} or (label.isascii() and len(label) <= 3):
        return any(f"{left}{label}{right}" in message for left, right in (("「","」"),("“","”"),('"','"'),("'","'")))
    if label.isascii():
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(label) + r"(?![a-z0-9])", message))
    return label in message


def destination(db, uid, message, selected_trip, actions, outcomes):
    # Never use the server's automatically picked project. A named destination must
    # identify just one of the caller's trips, including any read-only memberships.
    named = set()
    folded = message.casefold()
    for row in db.execute("SELECT p.id,p.name_zh,p.name_en FROM projects p JOIN project_members m "
                          "ON m.project_id=p.id WHERE p.domain='trip' AND m.user_id=?", (uid,)):
        if any(_mentions_trip(folded, name) for name in (row["name_zh"], row["name_en"])):
            named.add(row["id"])
    targets = named | ({selected_trip} if selected_trip else set())
    created = {r["id"] for r in outcomes if r.get("type") == "create_trip" and r.get("status") == "applied"}
    creating = any(a.get("type") == "create_trip" for a in actions) or _NEW_TRIP.search(message)
    planned = {int(a["trip_id"]) for a in actions if a.get("type") == "create_trip_item"
               and re.fullmatch(r"[1-9][0-9]{0,17}", str(a.get("trip_id", "")))}
    applied = {row[0] for r in outcomes if r.get("type") == "create_trip_item" and r.get("status") == "applied"
               for row in db.execute("SELECT project_id FROM trip_items WHERE id=?", (r["id"],))}
    if creating:
        destinations = created | applied | planned
        return next(iter(created)) if len(created) == len(destinations) == 1 else None
    confirmed = targets | applied
    return next(iter(confirmed)) if len(confirmed) == len(confirmed | planned) == 1 else None

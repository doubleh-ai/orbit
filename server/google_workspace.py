"""Bounded Workspace operations. Writes require an expiring preview tied to a grant."""
import base64
import json
import logging
from math import ceil, floor, isfinite
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from time import sleep
from typing import Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import Field

from . import google_cell_guard as cells
from . import google_link as link
from .db import get_db
from .google_link import Input, PREFIX, access, checked, decoded, digest, get, now, put

CAL = "https://www.googleapis.com/calendar/v3"
DRIVE = "https://www.googleapis.com/drive/v3/files/"
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets/"
MAIL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
MIMES = {"application/pdf": "pdf", "application/vnd.google-apps.document": "doc",
         "application/vnd.google-apps.spreadsheet": "sheet"}
SAMPLE = {"sample-doc": ("Kyoto · itinerary", "doc"), "sample-sheet": ("Kyoto · JPY", "sheet"),
          "sample-pdf": ("Hotel.pdf", "pdf")}


class BoundInput(Input):
    revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{24}$")


class Day(BoundInput):
    day: date
    zone: str = Field(max_length=70)
    details: bool = False
    private_preview: bool = False


class Event(BoundInput):
    title: str = Field(min_length=1, max_length=150)
    start: datetime
    end: datetime
    reminders: Literal["default", "none"] = "default"


class ReceiptCheck(BoundInput):
    ticket: str = Field(pattern="^[a-f0-9]{32}$")


class File(BoundInput):
    file_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{5,200}$")
    area: str = Field(default="A1:D12", pattern=r"^(?:[^!:?*\[\]/\\\r\n]{1,64}!)?[A-Za-z]{1,3}[1-9][0-9]{0,5}(?::[A-Za-z]{1,3}[1-9][0-9]{0,5})?$")


class FileRead(File):
    # Only the initial read accepts a tab ID. For edits use the stored selection.
    gid: int | None = Field(default=None, strict=True, ge=0, le=2147483647)


class Cell(File):
    selection: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    version: str = Field(max_length=60)
    old: str = Field(max_length=1000)
    value: str = Field(min_length=1, max_length=1000)


class Confirmation(Input):
    kind: Literal["calendar", "files"]
    ticket: str = Field(pattern="^[a-f0-9]{32}$")
    confirm: Literal[True]


class Message(Input):
    message: str = Field(default="", pattern="^[A-Za-z0-9_-]{0,128}$")
    older_trip: bool = Field(default=False, strict=True)
    view: str = Field(default="", pattern=r"^(?:[A-Za-z0-9_-]{16,64})?$")
    revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{24}$")
    check: bool = False


class Scope:
    def __init__(self, ctx, kind, revision=None):
        self.ctx = ctx
        self.kind = kind
        if revision:
            with get_db() as db:
                if revision != digest(checked(db, ctx, kind)["generation"])[:24]:
                    raise HTTPException(409, "google_changed")
        self.grant, self.token, self.busy_reservation = access(ctx, kind, revision)
        if revision and revision != digest(self.grant["generation"])[:24]:
            raise HTTPException(409, "google_changed")
        self.demo = self.grant["demo"]

    def validate(self, db):
        return checked(db, self.ctx, self.kind, self.grant["generation"])

    def fetch(self, url, method="GET", *, raw=False, **kw):
        if self.demo:
            raise HTTPException(403, "google_inactive")
        with get_db() as db:
            self.validate(db)
        try:
            data = link.request(method, url, headers={"Authorization": "Bearer " + self.token}, **kw)
        except HTTPException as error:
            link.retire_invalid(self.grant, error)
            raise
        with get_db() as db:
            self.validate(db)
        return data if raw else decoded(data)

    def read(self, key):
        with get_db() as db:
            return get(db, self.validate(db), key)

    def store(self, key, data, ttl=600):
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            put(db, self.validate(db), key, data, ttl)

    def preview(self, payload, *, source_hash=None):
        key = secrets.token_hex(16)
        self.store("confirm/" + key, {"status": "ready", "payload": payload, "source_hash": source_hash,
                                      "session": digest(self.ctx["csrf"])}, 300)
        return {"ticket": key, "preview": payload}


def moment(value):
    return int(datetime.fromisoformat(value).timestamp())


def _busy_interval(record):
    start = datetime.fromisoformat(record["start"])
    end = datetime.fromisoformat(record["end"])
    if not start.tzinfo or not end.tzinfo or start >= end:
        raise ValueError("invalid busy interval")
    return floor(start.timestamp()), ceil(end.timestamp())


def busy(s, day, end):
    lo, hi = int(day.timestamp()), int(end.timestamp())
    if lo >= hi:
        raise HTTPException(422, "google_date")
    if s.demo:
        intervals = [[int(day.replace(hour=19).timestamp()), int(day.replace(hour=19, minute=30).timestamp())]]
    else:
        data = s.fetch(CAL + "/freeBusy", "POST", json={"timeMin": day.isoformat(), "timeMax": end.isoformat(),
                                                       "items": [{"id": "primary"}]})
        calendars = data.get("calendars")
        own = calendars.get("primary") if isinstance(calendars, dict) else None
        if not isinstance(own, dict) or own.get("errors") or not isinstance(own.get("busy"), list):
            raise HTTPException(502, "google_unavailable")
        try:
            # An empty list proves availability only for the window the provider actually checked.
            if (datetime.fromisoformat(data["timeMin"]) != day.astimezone(timezone.utc)
                    or datetime.fromisoformat(data["timeMax"]) != end.astimezone(timezone.utc)):
                raise ValueError("unverified busy range")
            intervals = [_busy_interval(r) for r in own["busy"]]
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise HTTPException(502, "google_unavailable") from exc
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        return link.store_busy(db, s.validate(db), s.busy_reservation, lo, hi, intervals)


EVENT_SYNC_TTL = 1800


def _reserve_event_read(ctx, revision):
    # A credential refresh can itself return out of order. Claim a sequence
    # before any remote calls and pin the read to this exact grant.
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        grant = checked(db, ctx, "events")
        current = digest(grant["generation"])[:24]
        if revision and revision != current:
            raise HTTPException(409, "google_changed")
        order = (get(db, grant, "event-read-order") or 0) + 1
        expires = link.now() + EVENT_SYNC_TTL
        put(db, grant, "event-read-order", order, EVENT_SYNC_TTL)
        return current, (order, expires)


def _publish_events(s, key, reservation, items, cursor):
    order, expires = reservation
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        grant = s.validate(db)
        remaining = expires - link.now()
        if remaining <= 0:
            raise HTTPException(409, "google_changed")
        # Only compare completed reads in the same window. A failed or
        # incomplete refresh must not erase the previous successful snapshot.
        current = get(db, grant, key)
        if current and current["order"] > order:
            return current["items"]
        put(db, grant, key, {"order": order, "items": items, "sync": cursor}, remaining)
        return items


def events(ctx, day, end, *, revision=None, private_preview=False):
    if day.timestamp() >= end.timestamp():
        raise HTTPException(422, "google_date")
    reservation = None
    if not private_preview and not link.config.demo_enabled():
        revision, reservation = _reserve_event_read(ctx, revision)
    s = Scope(ctx, "events", revision)
    if s.demo:
        return [{"title": "Kyoto · review", "start": day.replace(hour=19).isoformat(),
                 "end": day.replace(hour=19, minute=30).isoformat()}]
    # Different zones can share a midnight but diverge before the next one.
    key = "events/" + digest(json.dumps([str(day.tzinfo), day.isoformat(), end.isoformat()]))
    initial = (s.read(key) or {}) if reservation else {}
    if reservation and initial and initial["order"] > reservation[0]:
        return sorted(initial["items"].values(), key=lambda x: x["start"])
    for _ in range(2):
        params = {"singleEvents": "true", "showDeleted": "true", "maxResults": 250, "timeZone": str(day.tzinfo)}
        if initial.get("sync"):
            params["syncToken"] = initial["sync"]
            items = initial["items"]
        else:
            params.update(timeMin=day.isoformat(), timeMax=end.isoformat())
            items = {}
        for _page in range(8):
            try:
                page = s.fetch(CAL + "/calendars/primary/events", params=params)
            except HTTPException as exc:
                if exc.status_code == 410 and "syncToken" in params:
                    initial = {}
                    break
                raise
            for r in page.get("items", []):
                items.pop(r["id"], None)
                if r.get("status") == "cancelled":
                    continue
                a, b = r.get("start", {}), r.get("end", {})
                x, y = a.get("dateTime") or a.get("date"), b.get("dateTime") or b.get("date")
                if not x or not y:
                    continue
                overlaps = (moment(x) < end.timestamp() and moment(y) > day.timestamp()
                            if "dateTime" in a else x <= day.date().isoformat() < y)
                if overlaps:
                    items[r["id"]] = {"title": r.get("summary", "")[:180], "start": x, "end": y}
            if not page.get("nextPageToken"):
                if reservation:
                    items = _publish_events(s, key, reservation, items, page.get("nextSyncToken"))
                return sorted(items.values(), key=lambda x: x["start"])
            params["pageToken"] = page["nextPageToken"]
        else:
            raise HTTPException(413, "google_large")
    raise HTTPException(502, "google_unavailable")


EVENT_WINDOW = 24 * 3600


def _event_key(salt, payload):
    # Equal instants from devices in different zones must share one write guard.
    times = [datetime.fromisoformat(payload[k]) for k in ("start", "end")]
    if not all(t.tzinfo for t in times):
        raise ValueError("missing offset")
    identity = [salt, payload["title"], *(t.astimezone(timezone.utc).isoformat() for t in times)]
    return "event-write/" + digest(json.dumps(identity))


def _prior_event(db, grant, item, ticket):
    if item["status"] not in ("ready", "unknown") or not item.get("event_key"):
        return None
    marker = get(db, grant, item["event_key"])
    if not marker or marker["ticket"] != item.get("target", marker["ticket"]):
        # A second preview may have been opened while the refused POST was
        # in flight. Share only the refusal, never the other session's receipt.
        if item.get("target") and item["target"] != ticket:
            original = get(db, grant, "confirm/" + item["target"])
            if original and original["status"] == "rejected" and original["reason"] == "google_limited":
                raise HTTPException(429, "google_limited")
        return None
    if marker["status"] != "done":
        return {"status": "unknown"}
    # Never disclose another preview's ticket or Google link.
    return {"status": "done", "id": ticket} if marker["ticket"] == ticket else {"status": "duplicate"}


def preview_event(ctx, body):
    ticket = secrets.token_hex(16)
    payload = body.model_dump(mode="json", exclude={"revision"}, exclude_defaults=True)
    payload["title"] = body.title.strip()
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        grant = checked(db, ctx, "calendar")
        if body.revision and digest(grant["generation"])[:24] != body.revision:
            raise HTTPException(409, "google_changed")
        salt = get(db, grant, "event-salt")
        if not salt:
            salt = secrets.token_hex(32)
            put(db, grant, "event-salt", salt, 0)
        identity = _event_key(salt, payload)
        item = {"session": digest(ctx["csrf"]), "event_key": identity}
        result = {"ticket": ticket, "preview": payload}
        marker = get(db, grant, identity)
        if marker:
            status = "duplicate" if marker["status"] == "done" else "unknown"
            result["receipt"] = {"status": status}
            item.update(status=status, target=marker["ticket"])
        else:
            item.update(status="ready", payload=payload)
        put(db, grant, "confirm/" + ticket, item, EVENT_WINDOW if marker else 300)
    return result


def _calendar_url(s, calendar):
    owner = link.unseal(s.grant["account"], False).get("email", "")
    if (not isinstance(calendar, str) or not calendar.strip()
            or calendar.strip().casefold() in {"primary", owner.casefold()}):
        raise HTTPException(502, "google_unavailable")
    return CAL + "/calendars/" + quote(calendar, safe="") + "/events"


def _event_marker(ticket, payload):
    # A retry can come from another device with different form defaults.
    marker = {"ticket": ticket, "status": "unknown"}
    if payload.get("reminders") == "none":
        marker["reminders"] = "none"
    return marker


def _verified_event(result, ticket, salt, identity, *, silent=False):
    if silent:
        reminders = result.get("reminders")
        if (not isinstance(reminders, dict) or reminders.get("useDefault") is not False
                or reminders.get("overrides", []) != []):
            raise HTTPException(502, "google_unavailable")
    if (result.get("id") != ticket or result.get("status", "confirmed") != "confirmed"
            or result.get("visibility") != "private" or result.get("attendees")
            or result.get("attendeesOmitted") or result.get("recurrence") or result.get("recurringEventId")):
        raise HTTPException(502, "google_unavailable")
    try:
        actual = {"title": result["summary"], "start": result["start"]["dateTime"],
                  "end": result["end"]["dateTime"]}
        if _event_key(salt, actual) != identity:
            raise ValueError
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(502, "google_unavailable") from exc
    url = result.get("htmlLink")
    return {"id": ticket, "link": url if isinstance(url, str) and re.match(r"^https://(?:calendar|www)\.google\.com/", url) else ""}


def _calendar_post(s, ticket, url, **kwargs):
    # Only a refusal of the mutation itself is definitive. A rate limit on a
    # subsequent GET says nothing about the outcome of the original POST.
    try:
        return s.fetch(url, "POST", **kwargs)
    except HTTPException as exc:
        if exc.status_code != 429 or exc.detail != "google_limited":
            raise
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        grant = s.validate(db)
        ref = "confirm/" + ticket
        item = _ticket(db, grant, s.ctx, ref)
        identity = item.get("event_key")
        marker = get(db, grant, identity) if identity else None
        if (item["status"] != "unknown" or not marker or marker.get("ticket") != ticket
                or marker.get("status") != "unknown"):
            raise HTTPException(409, "google_changed")
        link.settle_dispatch(db, grant, ticket)
        put(db, grant, ref, {"status": "rejected", "reason": "google_limited",
                             "session": item["session"]}, EVENT_WINDOW)
        db.execute("DELETE FROM google_cache WHERE generation=? AND name=?", (grant["generation"], identity))
        if get(db, grant, "calendar-creating") == ticket:
            db.execute("DELETE FROM google_cache WHERE generation=? AND name='calendar-creating'",
                       (grant["generation"],))
    raise cells.WriteDeclined(429, "google_limited")


def write_event(s, ticket, payload):
    if s.demo:
        return {"id": ticket}
    calendar = s.read("secondary")
    if not calendar:
        calendar = _calendar_post(s, ticket, CAL + "/calendars", json={"summary": "Orbit"}).get("id")
        _calendar_url(s, calendar)
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            grant = s.validate(db)
            if get(db, grant, "calendar-creating") != ticket:
                raise HTTPException(409, "google_changed")
            put(db, grant, "secondary", calendar, 0)
            link.settle_dispatch(db, grant, ticket, "calendar-creating")
            identity = _event_key(get(db, grant, "event-salt"), payload)
            put(db, grant, identity, _event_marker(ticket, payload), EVENT_WINDOW)
    url = _calendar_url(s, calendar)
    data = {"id": ticket, "summary": payload["title"], "start": {"dateTime": payload["start"]},
            "end": {"dateTime": payload["end"]}, "visibility": "private"}
    silent = payload.get("reminders") == "none"
    if silent:
        data["reminders"] = {"useDefault": False}
    try:
        result = _calendar_post(s, ticket, url, json=data, params={"sendUpdates": "none"})
    except HTTPException as exc:
        if exc.status_code != 409 and exc.status_code < 500:
            raise
        result = s.fetch(url + "/" + ticket)
    else:
        # Never fill missing evidence with the values we *asked* Google to save.
        if (silent or data.keys() - result.keys()) and result.get("id", ticket) == ticket:
            result = s.fetch(url + "/" + ticket)
    salt = s.read("event-salt")
    return _verified_event(result, ticket, salt, _event_key(salt, payload), silent=silent)


def _finish_event(s, identity, result):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        grant = s.validate(db)
        marker = get(db, grant, identity)
        if not marker or marker["ticket"] != result["id"]:
            raise HTTPException(409, "google_changed")
        link.settle_dispatch(db, grant, result["id"])
        # Only change the marker's state. Rechecking cannot extend the window.
        marker["status"] = "done"
        db.execute("UPDATE google_cache SET value=? WHERE generation=? AND name=?",
                   (link.seal(marker, grant["demo"]), grant["generation"], identity))
        key = "confirm/" + result["id"]
        original = get(db, grant, key)
        if original and original.get("session") == digest(s.ctx["csrf"]):
            put(db, grant, key, {"status": "done", **result, "session": original["session"]}, EVENT_WINDOW)


def check_event(ctx, body):
    with get_db() as db:
        db.execute("BEGIN")
        grant = checked(db, ctx, "calendar")
        revision = digest(grant["generation"])[:24]
        if body.revision and body.revision != revision:
            raise HTTPException(409, "google_changed")
        item = _ticket(db, grant, ctx, "confirm/" + body.ticket)
        identity = item.get("event_key")
        marker = get(db, grant, identity) if identity else None
        calendar = get(db, grant, "secondary")
        salt = get(db, grant, "event-salt")
        can_read = (marker and marker["status"] == "unknown" and calendar and salt and not grant["demo"]
                    and marker["ticket"] == item.get("target", marker["ticket"])
                    and not get(db, grant, "write/calendar"))
    if can_read:
        scope = Scope(ctx, "calendar", revision)
        target = marker["ticket"]
        result = scope.fetch(_calendar_url(scope, calendar) + "/" + target)
        _finish_event(scope, identity, _verified_event(result, target, salt, identity,
                                                       silent=marker.get("reminders") == "none"))
    return _receipt(ctx, "calendar", body.ticket)


def metadata(s, file_id):
    if s.demo:
        if file_id not in SAMPLE:
            raise HTTPException(404, "google_file")
        name, kind = SAMPLE[file_id]
        return {"kind": kind, "name": name, "version": s.read("sample-version") or "1", "shared": False}
    item = s.fetch(DRIVE + file_id, params={"fields": "id,name,mimeType,trashed,version,shared,driveId,ownedByMe,capabilities(canEdit)"})
    mime = item.get("mimeType")
    kind = MIMES.get(mime) if isinstance(mime, str) else None
    if not kind or item.get("trashed") or item.get("id") != file_id or not isinstance(item.get("name"), str):
        raise HTTPException(422, "google_file")
    caps = item.get("capabilities", {})
    version = str(item.get("version") or "")
    if not re.fullmatch(r"[0-9]{1,20}", version):
        version = ""
    readonly = (item.get("shared") is not False or bool(item.get("driveId"))
                or item.get("ownedByMe") is not True or not isinstance(caps, dict)
                or caps.get("canEdit") is not True or not version)
    return {"name": item["name"], "kind": kind, "version": version, "shared": readonly}


def _coordinates(cell):
    col, row = re.fullmatch(r"([A-Z]+)([0-9]+)", cell.upper()).groups()
    x = 0
    for letter in col:
        x = x * 26 + ord(letter) - 64
    return x, int(row)


def _range_target(area):
    tab, sep, address = area.rpartition("!")
    if not re.fullmatch(r"[A-Za-z]{1,3}[1-9][0-9]{0,5}(?::[A-Za-z]{1,3}[1-9][0-9]{0,5})?", address):
        raise HTTPException(409, "google_changed")
    if tab.startswith("'") and tab.endswith("'"):
        tab = tab[1:-1].replace("''", "'")
    if sep and not tab:
        raise HTTPException(409, "google_changed")
    start, _, end = address.partition(":")
    return tab.casefold(), start.upper(), (end or start).upper()


def _single_target(area):
    tab, first, last = _range_target(area)
    if first != last:
        raise HTTPException(409, "google_changed")
    return tab, first


def _bounds(area):
    tab, start, end = _range_target(area)
    x1, y1 = _coordinates(start)
    x2, y2 = _coordinates(end)
    if x2 < x1 or y2 < y1:
        raise HTTPException(422, "google_file")
    if x2 - x1 >= 24 or y2 - y1 >= 100:
        raise HTTPException(413, "google_large")
    return tab, x1, y1, x2, y2


def _demo_rows(s, area, bounds):
    tab, x1, y1, x2, y2 = bounds
    cells = {"A1": "JPY", "B1": "Amount", "A2": "Bus", "B2": "1300", "A3": "Refund", "B3": "-300"}
    for key, value in (s.read("sample-cells") or {}).items():
        name, address = _single_target(key)
        if name == tab:
            cells[address] = value
    rows = []
    for cell, value in cells.items():
        x, y = _coordinates(cell)
        if x1 <= x <= x2 and y1 <= y <= y2:
            while len(rows) <= y - y1:
                rows.append([])
            row = rows[y - y1]
            row.extend([""] * (x - x1 + 1 - len(row)))
            row[x - x1] = value
    return rows or ([[""]] if ":" not in area else [])


def _linked_area(s, file_id, gid, area):
    # A gid identifies a worksheet, not its position. Never retry a missing
    # worksheet as an unqualified A1 range on the first visible tab.
    if s.demo:
        raise HTTPException(409, "google_tab")
    book = s.fetch(SHEETS + file_id, params={"fields": "spreadsheetId,sheets.properties(sheetId,title)"},
                   limit=200_000)
    tabs = book.get("sheets")
    if book.get("spreadsheetId") != file_id or not isinstance(tabs, list):
        raise HTTPException(502, "google_unavailable")
    matches = []
    for tab in tabs:
        props = tab.get("properties") if isinstance(tab, dict) else None
        if isinstance(props, dict) and type(props.get("sheetId")) is int and props["sheetId"] == gid:
            matches.append(props.get("title"))
    if len(matches) != 1 or not isinstance(matches[0], str) or not matches[0]:
        raise HTTPException(409, "google_tab")
    title = matches[0]
    named, _, _ = _range_target(area)
    if (named and named != title.casefold()) or any(c in title for c in "!\r\n"):
        raise HTTPException(409, "google_tab")
    quoted = "'" + title.replace("'", "''") + "'!"
    return quoted + area.rpartition("!")[2]


def sheet(s, file_id, area, gid=None):
    bounds = _bounds(area)
    if gid is not None:
        area = _linked_area(s, file_id, gid, area)
        bounds = _bounds(area)
    if s.demo:
        return _demo_rows(s, area, bounds), area
    url = SHEETS + file_id + "/values/" + quote(area, safe="")
    result = s.fetch(url, params={"valueRenderOption": "FORMULA"}, limit=150_000)
    rows, resolved = result.get("values", []), result.get("range")
    if (not isinstance(rows, list) or not isinstance(resolved, str) or not resolved or len(resolved) > 256
            or result.get("majorDimension", "ROWS") != "ROWS"
            or any(not isinstance(row, list) or any(not isinstance(v, (int, float, str))
                   or isinstance(v, float) and not isfinite(v) for v in row) for row in rows)):
        raise HTTPException(502, "google_unavailable")
    if len(rows) > 100 or any(len(r) > 24 for r in rows):
        raise HTTPException(413, "google_large")
    # Values may omit trailing blank cells. The resolved rectangle, however,
    # must match the requested sheet, start and end before we label any data.
    tab, x1, y1, x2, y2 = bounds
    actual, start, end = _range_target(resolved)
    if (not actual or (tab and tab != actual)
            or _coordinates(start) != (x1, y1) or _coordinates(end) != (x2, y2)
            or len(rows) > y2 - y1 + 1 or any(len(row) > x2 - x1 + 1 for row in rows)):
        raise HTTPException(409, "google_changed")
    return rows, resolved


def old_cell(rows):
    value = rows[0][0] if rows and rows[0] else ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _cell_key(payload):
    return cells.key(payload["file_id"], _single_target(payload["resolved_area"]))


def check_cell(s, payload, source_hash):
    fid = payload["file_id"]
    if not payload.get("resolved_area"):
        raise HTTPException(409, "google_changed")

    address = _cell_key(payload)
    with get_db() as db:
        grant = s.validate(db)
        if get(db, grant, address) or link.dispatch_pending(db, grant, address):
            raise HTTPException(409, "google_cell_pending")

    def verify_file():
        item = metadata(s, fid)
        if item["shared"]:
            raise HTTPException(403, "google_shared")
        if (item["kind"] != "sheet" or not item["version"] or item["version"] != payload["version"]
                or item["name"] != payload["name"]):
            raise HTTPException(409, "google_changed")

    verify_file()
    rows, resolved = sheet(s, fid, payload["area"], payload.get("gid"))
    if (_single_target(resolved) != _single_target(payload["resolved_area"])
            or old_cell(rows) != payload["old"] or digest(json.dumps(rows)) != source_hash):
        raise HTTPException(409, "google_changed")
    # Drive version and sharing may change while values.get is in flight.
    verify_file()


def _verify_saved_cell(s, cell, marker, *, dispatch=False, acknowledged=False):
    fid, target = cell["file_id"], cell["resolved_area"]
    minimum = int(marker["version"])
    for attempt in range(2):
        info = metadata(s, fid)
        if info["shared"] or info["kind"] != "sheet" or int(info["version"]) < minimum:
            return False
        rows, area = sheet(s, fid, target, marker.get("gid"))
        if _single_target(area) != _single_target(target):
            return False
        after = metadata(s, fid)
        if info == after and int(info["version"]) > int(marker["version"]):
            return cells.reconcile(s, _cell_key(cell), marker, info, rows, dispatch=dispatch)
        # Sheets can echo the saved text before Drive publishes its revision.
        # Only a positive single-cell acknowledgement permits one more read.
        if (attempt or not acknowledged or after["shared"] or after["kind"] != "sheet"
                or info["name"] != cell["name"] or after["name"] != cell["name"]
                or int(after["version"]) < int(info["version"]) or rows != [[cell["value"]]]):
            return False
        minimum = int(after["version"])
        sleep(0.35)
    return False


def check_cell_receipt(ctx, body):
    # GET /receipt and /confirm replays are always local. This is a user-
    # initiated read; its target comes only from the original session ticket.
    with get_db() as db:
        db.execute("BEGIN")
        g = checked(db, ctx, "files")
        revision = digest(g["generation"])[:24]
        if body.revision and body.revision != revision:
            raise HTTPException(409, "google_changed")
        item = _ticket(db, g, ctx, "confirm/" + body.ticket)
        cell = item.get("cell")
        marker = get(db, g, _cell_key(cell)) if cell else None
        readable = (marker and marker.get("proof") and marker["ticket"] == body.ticket
                    and cells.released(marker) and not get(db, g, _resource("files", cell)))
    if readable:
        _verify_saved_cell(Scope(ctx, "files", revision), cell, marker)
    return _receipt(ctx, "files", body.ticket)


def _check_update_response(result, fid, target):
    updated = result.get("updatedRange", target)
    echoed = result.get("updatedData", {})
    counts = (result.get(k, 1) for k in ("updatedCells", "updatedRows", "updatedColumns"))
    if (result.get("spreadsheetId", fid) != fid or any(type(n) is not int or n != 1 for n in counts)
            or not isinstance(echoed, dict)
            or any(not isinstance(area, str) or _single_target(area) != _single_target(target)
                   for area in (updated, echoed.get("range", target)))):
        raise HTTPException(502, "google_unavailable")
    return result.get("spreadsheetId") == fid and "updatedRange" in result and result.get("updatedCells") == 1


def write_cell(s, payload, ticket):
    fid, target = payload["file_id"], payload["resolved_area"]
    address = _cell_key(payload)
    marker = s.read(address)
    if not marker or marker["ticket"] != ticket:
        raise HTTPException(409, "google_changed")
    acknowledged = False
    if s.demo:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            g = s.validate(db)
            if (get(db, g, "sample-version") or "1") != payload["version"]:
                raise HTTPException(409, "google_changed")
            values = get(db, g, "sample-cells") or {}
            # Quoted and unquoted spellings refer to the same worksheet.
            cell = _single_target(target)
            values = {k: v for k, v in values.items() if _single_target(k) != cell}
            values[target] = payload["value"]
            put(db, g, "sample-cells", values, 0)
            put(db, g, "sample-version", str(int(payload["version"]) + 1), 0)
    else:
        url = SHEETS + fid + "/values/" + quote(target, safe="")
        try:
            result = s.fetch(url, "PUT", params={"valueInputOption": "RAW"}, json={"values": [[payload["value"]]]})
        except HTTPException as exc:
            if exc.status_code == 429 and exc.detail == "google_limited":
                cells.reject_limited(s, address, ticket)
            if exc.status_code < 500:
                raise
            # A timeout may hide a saved value. Never repeat the PUT.
        else:
            try:
                acknowledged = _check_update_response(result, fid, target)
            except HTTPException:
                cells.disallow_recovery(s, address, ticket)
                raise
    if not _verify_saved_cell(s, payload, marker, dispatch=True, acknowledged=acknowledged):
        raise HTTPException(502, "google_unavailable")
    return {"id": payload["area"]}


def _ticket(db, grant, ctx, key):
    item = get(db, grant, key)
    # Receipts issued before the session binding may still be read by the same grant.
    if (not item or (item["status"] == "ready" and not item.get("session"))
            or (item.get("session") and item["session"] != digest(ctx["csrf"]))):
        raise HTTPException(409, "google_changed")
    if item["status"] == "rejected":
        status = {"google_shared": 403, "google_limited": 429}.get(item["reason"], 409)
        raise HTTPException(status, item["reason"])
    return item


def _resource(kind, payload):
    # A file has one version for all its cells. Calendar creation also needs serialization.
    return "write/" + (digest(payload["file_id"]) if kind == "files" else "calendar")


def _receipt(ctx, kind, ticket):
    # Local only, including a replay of /confirm after the access token expired.
    with get_db() as db:
        db.execute("BEGIN")
        g = checked(db, ctx, kind)
        item = _ticket(db, g, ctx, "confirm/" + ticket)
        prior = _prior_event(db, g, item, ticket)
        if prior:
            return prior
        if item["status"] == "ready":
            lease = get(db, g, _resource(kind, item["payload"]))
            if lease and lease["ticket"] == ticket:
                return {"status": "unknown"}
        return {k: item[k] for k in ("status", "id", "link") if k in item}


def confirm(s, ticket):
    key = "confirm/" + ticket
    blocked = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        g = s.validate(db)
        pending = _ticket(db, g, s.ctx, key)
        prior = _prior_event(db, g, pending, ticket)
        if prior:
            return prior
        if pending["status"] != "ready":
            return {k: pending[k] for k in ("status", "id", "link") if k in pending}
        payload = pending["payload"]
        resource = _resource(s.kind, payload)
        holder = get(db, g, resource)
        if holder and holder["ticket"] == ticket:
            return {"status": "unknown"}
        if holder:
            raise HTTPException(503, "google_unavailable")
        if s.kind == "calendar":
            if not pending.get("event_key"):
                raise HTTPException(409, "google_changed")  # Require a fresh preview from older clients.
            if not get(db, g, "secondary") and (
                    get(db, g, "calendar-creating") or link.dispatch_pending(db, g, "calendar-creating")):
                blocked = "google_calendar_pending"
            elif link.dispatch_pending(db, g, _event_key("", payload)):
                blocked = "google_event_pending"
        if blocked:
            # Reject this preview permanently before returning 409. Its own
            # expiry can be later than the in-flight write's exclusion window.
            put(db, g, key, {"status": "rejected", "session": pending["session"], "reason": blocked}, EVENT_WINDOW)
        else:
            lease = {"ticket": ticket, "nonce": secrets.token_hex(16)}
            put(db, g, resource, lease, 180)
    if blocked:
        raise HTTPException(409, blocked)
    # Do not keep a SQLite writer transaction open during network calls.
    session = digest(s.ctx["csrf"])
    try:
        if s.kind == "files":
            try:
                check_cell(s, payload, pending.get("source_hash"))
            except HTTPException as exc:
                # Definitive conflicts cannot become valid by replay. A transient
                # read failure leaves the original ready ticket and expiry intact.
                if exc.detail in ("google_shared", "google_changed", "google_file", "google_cell_pending", "google_tab"):
                    reason = exc.detail if exc.detail in ("google_shared", "google_cell_pending") else "google_conflict"
                    with get_db() as db:
                        db.execute("BEGIN IMMEDIATE")
                        g = s.validate(db)
                        if get(db, g, resource) == lease:
                            put(db, g, key, {"status": "rejected", "session": session, "reason": reason}, 86400)
                    raise HTTPException(403 if reason == "google_shared" else 409, reason) from exc
                raise
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            g = s.validate(db)
            if get(db, g, resource) != lease or _ticket(db, g, s.ctx, key)["status"] != "ready":
                raise HTTPException(409, "google_changed")
            # From this point a crash or failed verification can never replay a mutation.
            put(db, g, resource, lease, 180)
            record = {"status": "unknown", "session": session}
            if s.kind == "calendar":
                identity = pending["event_key"]
                record.update(event_key=identity, target=ticket)
                creating = not s.demo and not get(db, g, "secondary")
                # The private event salt changes after disconnect. Use the same
                # normalized instants across grants, keyed by the account in SQLite.
                if creating:
                    link.reserve_dispatch(db, g, "calendar-creating", ticket, 300, "google_calendar_pending")
                    put(db, g, "calendar-creating", ticket, 300)
                link.reserve_dispatch(db, g, _event_key("", payload), ticket, 300, "google_event_pending")
                put(db, g, identity, _event_marker(ticket, payload), 300 if creating else EVENT_WINDOW)
            else:
                record["cell"] = cells.reserve(db, g, payload, ticket, _cell_key(payload))
            put(db, g, key, record, 86400)
        try:
            result = write_event(s, ticket, payload) if s.kind == "calendar" else write_cell(s, payload, ticket)
            receipt = {"status": "done", **result}
            if s.kind == "calendar":
                _finish_event(s, identity, result)
        except cells.WriteDeclined:
            raise
        except HTTPException as exc:
            # Even a 4xx may be from readback, after the provider saved the write.
            if exc.status_code < 500:
                raise HTTPException(502, "google_unavailable") from exc
            raise
        return receipt
    finally:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            if s.kind == "files" and payload.get("resolved_area"):
                cells.end_request(db, s.grant, _cell_key(payload), ticket)
            if get(db, s.grant, resource) == lease:
                db.execute("DELETE FROM google_cache WHERE generation=? AND name=?", (s.grant["generation"], resource))


def _selection_key(ctx, token=None):
    key = "selection/" + digest(ctx["csrf"])
    return key + "/" + digest(token) if token else key


def file_preview(ctx, body):
    # A tab keeps its own snapshot. A legacy client without a token can use
    # only the latest request from this login, never a stale response arriving
    # after it. Reserve before refreshing credentials or calling Drive.
    token = secrets.token_hex(16)
    legacy, reservation = _selection_key(ctx), {"reading": digest(token)}
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        grant = checked(db, ctx, "files")
        revision = digest(grant["generation"])[:24]
        if body.revision and body.revision != revision:
            raise HTTPException(409, "google_changed")
        put(db, grant, legacy, reservation)
    s = Scope(ctx, "files", revision)
    fid = body.file_id
    original = metadata(s, fid)
    info = dict(original)
    selection = {}
    gid = getattr(body, "gid", None)
    if gid is not None and info["kind"] != "sheet":
        raise HTTPException(409, "google_tab")
    if info["kind"] == "sheet":
        rows, resolved = sheet(s, fid, body.area, gid)
        editable = not info["shared"] and info["version"] and ":" not in body.area
        if editable:
            address = cells.key(fid, _single_target(resolved))
            with get_db() as db:
                db.execute("BEGIN")
                grant = s.validate(db)
                marker = get(db, grant, address)
                detached = not marker and link.dispatch_pending(db, grant, address)
        if metadata(s, fid) != original:
            raise HTTPException(409, "google_changed")
        if editable:
            info["cell_text"] = old_cell(rows)
            if detached or (marker and (marker.get("gid", gid) != gid
                                        or not cells.reconcile(s, address, marker, info, rows))):
                info["pending"] = True
            else:
                selection = {"file_id": fid, "area": body.area, "resolved_area": resolved, "version": info["version"],
                             "source_hash": digest(json.dumps(rows)), "name": info["name"]}
                if gid is not None:
                    selection["gid"] = gid
        info.update(rows=rows, resolved_area=resolved)
    elif info["kind"] == "doc":
        data = (b"Kyoto review\nHotel: SAMPLE KYOTO HOTEL\nFlight: QA812\nCheck-in: 15:00" if s.demo else
                s.fetch(DRIVE + fid + "/export", params={"mimeType": "text/plain"}, raw=True, limit=500_000))
        text = data.decode("utf-8", "replace")
        info["text"] = text[:12000]
        if len(text) > 12000:
            info["truncated"] = True
    elif s.demo:
        info["text"] = "SAMPLE KYOTO HOTEL\nBooking QA-2026 · Check-in 15:00"
    else:
        data = s.fetch(DRIVE + fid, params={"alt": "media"}, raw=True, limit=12*1024*1024)
        if not data.startswith(b"%PDF-"):
            raise HTTPException(422, "google_file")
        info["pdf"] = base64.b64encode(data).decode()
    if not s.demo and info["kind"] != "sheet" and original["version"] and metadata(s, fid) != original:
        raise HTTPException(409, "google_changed")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        grant = s.validate(db)
        if selection:
            put(db, grant, _selection_key(ctx, token), selection)
            info["selection"] = token
        if get(db, grant, legacy) == reservation:
            put(db, grant, legacy, selection)
    return info


# Keep sample message identities stable so a new search cannot turn an old
# private draft into a different flight. No itinerary or mailbox is read here.
_DEMO_MAIL = {
    "kyoto-outbound": ("NH960 · PVG → KIX", "12:50 → 14:20 · Passenger: Avery"),
    "sample": ("QA812 · PVG → KIX", "15:40 → 17:10 · SAMPLE PASSENGER"),
}


def _mail_fetch(s, stage: Literal["list", "metadata", "open"], mid="", **options):
    # Log only the fixed operation and a bounded failure code. Never log the
    # exception, query, message ID, provider response or account information.
    try:
        return s.fetch(MAIL + ("/" + mid if mid else ""), **options)
    except link.GoogleUnavailable as error:
        if error.reason == 404 and mid:
            return None  # The individual message disappeared after listing.
        logging.getLogger(__name__).warning("gmail stage=%s reason=%s", stage, error.reason)
        raise


def _mail_candidates(s, key, pending, *, older_trip=False):
    from .google_mail import summary
    if s.demo:
        if older_trip:
            return {}
        return {mid: {"subject": subject, "from": "Example Air"} for mid, (subject, _) in _DEMO_MAIL.items()}
    # Only an explicit second search may look beyond the recent window.
    query = "newer_than:30d {flight itinerary rescheduled 航班 改签}"
    maximum = 6
    if older_trip:
        query = ("older_than:30d {subject:flight subject:itinerary subject:rescheduled subject:航班 "
                 "subject:改签 subject:机票 subject:trip subject:hotel subject:booking subject:行程 "
                 "subject:酒店 subject:旅程} -category:promotions -in:sent")
        maximum = 1
    # A partial response requesting only messages(id) can be HTTP 204 when
    # there are no matches. Never infer this from a blank 200 or a failed read.
    page = _mail_fetch(s, "list", empty_object_on_204=True, limit=16_384, params={
        "q": query, "maxResults": maximum, "fields": "messages(id)",
    })
    rows = page.get("messages", [])
    if not isinstance(rows, list):
        logging.getLogger(__name__).warning("gmail stage=list reason=shape")
        raise HTTPException(502, "google_unavailable")
    result = {}
    seen = set()
    for row in rows[:maximum]:
        mid = row.get("id") if isinstance(row, dict) else None
        if not isinstance(mid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", mid) or mid in seen:
            continue
        seen.add(mid)
        if s.read(key) != pending:  # A newer search already replaced this view.
            raise HTTPException(409, "google_changed")
        meta = _mail_fetch(s, "metadata", mid, params={"format": "metadata", "fields": "id,payload/headers",
                                                       "metadataHeaders": ["Subject", "From"]}, limit=65_536)
        if meta is None:
            continue
        if meta.get("id") != mid or not isinstance(meta.get("payload"), dict):
            raise HTTPException(409, "google_changed")
        result[mid] = summary(meta["payload"])
    if seen and not result:
        # Don't report an empty inbox when the entire snapshot went stale.
        s.read(key)  # Check for a revoked or replaced grant after the last 404.
        raise HTTPException(409, "google_changed")
    return result


def _mail_choice(db, grant, key, selected):
    listing = get(db, grant, key) or {}
    mid = listing.get("choices", {}).get(digest(selected))
    if not mid or listing["expires"] <= link.now():
        raise HTTPException(409, "google_changed")
    return mid, listing


def messages(ctx, body):
    from .google_mail import preview
    selected = body.message
    if body.older_trip and (selected or body.check):
        raise HTTPException(422, "google_changed")
    if selected and not re.fullmatch(r"[0-9a-f]{56}", selected):
        raise HTTPException(403, "google_inactive")
    if body.check and not selected:
        raise HTTPException(422, "google_changed")
    # Even an ongoing OAuth grant does not share selections between browser sessions.
    # The prefix routes a click back to its own tab's latest candidate list.
    requested_view = digest(ctx["csrf"] + ":" + body.view)[:24]
    view = selected[:24] if selected else requested_view
    if body.view and view != requested_view:
        raise HTTPException(409, "google_changed")
    key = "mail/" + digest(ctx["csrf"]) + "/" + view
    with get_db() as db:
        db.execute("BEGIN" if body.check else "BEGIN IMMEDIATE")
        grant = checked(db, ctx, "mail")
        if body.revision and body.revision != digest(grant["generation"])[:24]:
            raise HTTPException(409, "google_changed")
        if selected:
            mid, listing = _mail_choice(db, grant, key, selected)
            expires = listing["expires"]
            if body.check:  # Saving a local draft must not read mail again or refresh OAuth.
                if listing.get("opened") != digest(selected):
                    raise HTTPException(409, "google_changed")
                proof = {"valid": True, "expires": expires}
                if body.view:
                    # A selector rotates on every scan. Only after an explicit open,
                    # provide an account-bound, non-authorizing key for local dedup.
                    account = link.unseal(grant["account"], grant["demo"])
                    proof["source_key"] = digest(json.dumps(["mail", grant["uid"], account["sub"], mid]))
                return proof
            # Changing selection invalidates the previous open even if fetching
            # the next body fails. A slow read may not reclaim the selection.
            attempt = secrets.token_hex(16)
            listing.pop("opened", None)
            listing["reading"] = attempt
            put(db, grant, key, listing, max(1, expires - link.now()))
        else:
            pending = {"pending": secrets.token_hex(16)}
            put(db, grant, key, pending, 600)

    try:
        s = Scope(ctx, "mail", digest(grant["generation"])[:24])
    except link.GoogleUnavailable as error:
        logging.getLogger(__name__).warning("gmail stage=refresh reason=%s", error.reason)
        raise
    if s.grant["generation"] != grant["generation"]:
        raise HTTPException(409, "google_changed")
    if not selected:
        rows = _mail_candidates(s, key, pending, older_trip=body.older_trip)
        matches, choices = [], {}
        for mid, headers in rows.items():
            token = view + secrets.token_hex(16)
            matches.append({"id": token, **headers})
            choices[digest(token)] = mid
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = s.validate(db)
            if get(db, current, key) != pending:
                raise HTTPException(409, "google_changed")
            at = link.now()
            expires = min(at + 600, current["until"] or at + 600)
            if expires <= at:
                raise HTTPException(403, "google_inactive")
            put(db, current, key, {"choices": choices, "expires": expires}, expires - at)
        return {"matches": matches, "expires": expires}

    with get_db() as db:
        _, listing = _mail_choice(db, s.validate(db), key, selected)
        if listing.get("reading") != attempt:
            raise HTTPException(409, "google_changed")
    if s.demo:
        if mid not in _DEMO_MAIL:
            raise HTTPException(409, "google_changed")
        subject, change = _DEMO_MAIL[mid]
        result = {"text": f"{subject}\n{change}"}
    else:
        mail = _mail_fetch(s, "open", mid, params={"format": "full", "fields": "id,payload,snippet"}, limit=5_000_000)
        if mail is not None and mail.get("id") != mid:
            raise HTTPException(409, "google_changed")
        result = preview(mail) if mail is not None else None
        if mail is not None and not result:
            logging.getLogger(__name__).warning("gmail stage=open reason=preview")
            raise HTTPException(502, "google_unavailable")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        grant = s.validate(db)
        _, listing = _mail_choice(db, grant, key, selected)
        if listing.pop("reading", None) != attempt:
            raise HTTPException(409, "google_changed")
        if result is None:
            # Invalidate only this selection, and only if this read still owns it.
            del listing["choices"][digest(selected)]
        else:
            listing["opened"] = digest(selected)
        put(db, grant, key, listing, max(1, expires - link.now()))
    if result is None:
        raise HTTPException(409, "google_changed")
    return {**result, "expires": expires}


def install(app, auth):
    @app.post(PREFIX + "/day")
    def google_day(body: Day, ctx=Depends(auth)):
        try:
            zone = ZoneInfo(body.zone)
        except (ZoneInfoNotFoundError, ValueError):
            raise HTTPException(422, "google_date")
        if not 1970 <= body.day.year < 9999:
            raise HTTPException(422, "google_date")
        start = datetime.combine(body.day, datetime.min.time(), tzinfo=zone)
        end = start + timedelta(days=1)
        if body.details:
            return {"events": events(ctx, start, end, revision=body.revision, private_preview=body.private_preview)}
        return busy(Scope(ctx, "busy", body.revision), start, end)

    @app.post(PREFIX + "/event")
    def google_event(body: Event, ctx=Depends(auth)):
        if (not body.start.tzinfo or not body.end.tzinfo or not body.title.strip()
                or not timedelta() < body.end - body.start <= timedelta(days=7)):
            raise HTTPException(422, "google_date")
        return preview_event(ctx, body)

    @app.post(PREFIX + "/event/check")
    def google_event_check(body: ReceiptCheck, ctx=Depends(auth)):
        return check_event(ctx, body)

    @app.post(PREFIX + "/file")
    def google_file(body: FileRead, ctx=Depends(auth)):
        return file_preview(ctx, body)

    @app.post(PREFIX + "/cell")
    def google_cell(body: Cell, ctx=Depends(auth)):
        s = Scope(ctx, "files", body.revision)
        key = _selection_key(ctx, body.selection)
        selected = s.read(key)
        if (":" in body.area or not body.version or not body.value.strip() or not selected or selected.get("file_id") != body.file_id
                or selected["area"] != body.area or selected["version"] != body.version
                or body.old.startswith("=")
                or body.value == body.old or body.value.startswith("=")):
            raise HTTPException(409, "google_changed")
        payload = {**body.model_dump(exclude={"revision", "selection"}), "resolved_area": selected["resolved_area"], "name": selected["name"]}
        if "gid" in selected:
            payload["gid"] = selected["gid"]
        check_cell(s, payload, selected["source_hash"])
        if s.read(key) != selected:
            raise HTTPException(409, "google_changed")
        return s.preview(payload, source_hash=selected["source_hash"])

    @app.post(PREFIX + "/cell/check")
    def google_cell_check(body: ReceiptCheck, ctx=Depends(auth)):
        return check_cell_receipt(ctx, body)

    @app.post(PREFIX + "/confirm")
    def google_confirm(body: Confirmation, ctx=Depends(auth)):
        current = _receipt(ctx, body.kind, body.ticket)
        if current["status"] != "ready":
            return current
        return confirm(Scope(ctx, body.kind), body.ticket)

    @app.post(PREFIX + "/mail")
    def google_mail(body: Message, ctx=Depends(auth)):
        return messages(ctx, body)

    @app.get(PREFIX + "/picker", include_in_schema=False)
    def google_picker(ctx=Depends(auth)):
        # Consent may change between rendering the Orbit button and opening the popup.
        # Keep the HTTP error and offer a way back without loading the SDK or exposing config.
        status = 200
        if not link.ready() or link.picker_issues() or link.config.demo_enabled():
            status = 503
        else:
            try:
                with get_db() as db:
                    checked(db, ctx, "files")
            except HTTPException as exc:
                if exc.status_code != 403:
                    raise
                status = 403
        nonce = secrets.token_urlsafe(24)
        js_config = json.dumps({"client": link.env("CLIENT_ID"), "app": link.env("APP_ID"),
                                "key": link.env("PICKER_KEY")} if status == 200 else None).replace("<", "\\u003c")
        # The Picker receives its own short-lived drive.file token, never the server grant.
        csp = ("default-src 'none'; script-src 'nonce-" + nonce + "' https://accounts.google.com https://apis.google.com "
               "https://*.gstatic.com; connect-src https://accounts.google.com https://*.googleapis.com; "
               "style-src 'unsafe-inline' https://accounts.google.com; frame-src https://accounts.google.com "
               "https://docs.google.com https://*.google.com; img-src https://*.google.com https://*.gstatic.com data:; "
               "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        page = PICKER.replace("{{locale}}", "en" if ctx["user"]["locale"] == "en" else "zh")
        page = page.replace("{{theme}}", "dark" if ctx["user"]["theme"] == "dark" else "light")
        return HTMLResponse(page.replace("{{nonce}}", nonce).replace("{{config}}", js_config), status_code=status,
                            headers={"Content-Security-Policy": csp, "Referrer-Policy": "strict-origin"})

    @app.get(PREFIX + "/receipt/{kind}/{ticket}")
    def receipt(kind: Literal["calendar", "files"], ticket: str, ctx=Depends(auth)):
        if not re.fullmatch("[a-f0-9]{32}", ticket):
            raise HTTPException(422, "google_changed")
        return _receipt(ctx, kind, ticket)


PICKER = """<!doctype html><html lang="{{locale}}" data-theme="{{theme}}">
<meta charset=utf-8><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Orbit · Google Drive</title>
<style>
  :root { color-scheme:light; color:#1c3027; background:#f7f8f4; --accent:#2d6b58; --ink:#fff }
  :root[data-theme=dark] { color-scheme:dark; color:#eef4f0; background:#101114; --accent:#8abb9e; --ink:#101114 }
  body { margin:0; font:16px/1.55 system-ui,sans-serif }
  main { max-width:26rem; margin:clamp(1rem,23vh,11rem) auto 1rem; padding:0 1.5rem }
  h1 { margin:0; font-size:1.5rem }
  p { margin:.6rem 0 1.4rem }
  main nav { display:flex; flex-wrap:wrap; gap:8px }
  main button { border:1px solid var(--accent); padding:8px 16px; min-height:44px; font:inherit;
    color:var(--accent); background:transparent; border-radius:12px; cursor:pointer }
  #go { background:var(--accent); color:var(--ink) }
  main button:disabled { opacity:.65; cursor:wait }
</style>
<main><h1>Google Drive</h1><p role=status id=hint></p>
<nav><button id=go disabled></button><button id=back></button></nav></main>
<script nonce="{{nonce}}">
  const cfg={{config}}, lang=document.documentElement.lang;
  const t=(zh,en)=>lang==="zh"?zh:en;
  const btn=document.getElementById("go"), back=document.getElementById("back"), hint=document.getElementById("hint");
  const unavailable=t("无法加载文件选择器。请检查网络，或返回 Orbit 粘贴已授权文件的链接。",
                      "Couldn’t load the picker. Check your connection or paste an authorized file link in Orbit.");
  let done=false, picker, timer;
  function leave(message) {
    if(window.opener && !window.opener.closed)window.opener.postMessage(message,location.origin);
    window.close();
  }
  function finish(message) {
    if(done)return;
    done=true;
    clearTimeout(timer);
    leave(message);
  }
  function fail(message,cancelled=false) {
    if(done)return;
    done=true;
    clearTimeout(timer);
    hint.textContent=message;
    btn.textContent=t("重试","Retry");
    btn.disabled=false;
    btn.onclick=()=>location.reload();
    back.textContent=t("返回 Orbit","Back to Orbit");
    back.onclick=()=>leave(cancelled?{orbitDrive:null}:{orbitDriveError:true});
    picker?.dispose();
  }
  function authorize() {
    if(done)return;
    btn.disabled=true;
    hint.textContent=t("请在 Google 窗口中完成授权。","Continue in the Google authorization window.");
    timer=setTimeout(()=>fail(t("等待授权超时，请重试。","Authorization timed out. Try again.")),180000);
    try {
      google.accounts.oauth2.initTokenClient({
        client_id:cfg.client, scope:"https://www.googleapis.com/auth/drive.file", include_granted_scopes:false,
        error_callback:e=>e.type==="popup_closed"?cancelled():blocked(),
        callback:r=>{
          if(done)return;
          clearTimeout(timer);
          if(r.error==="access_denied")return cancelled();
          if(r.error||!r.access_token)return fail(t("Google 授权失败，请重试。","Google authorization failed. Try again."));
          try {
            const p=google.picker;
            picker=new p.PickerBuilder().setOrigin(location.origin).setAppId(cfg.app).setDeveloperKey(cfg.key)
              .setLocale(lang==="zh"?"zh-CN":"en").setOAuthToken(r.access_token).addView(p.ViewId.DOCS).setCallback(d=>{
                if(done)return;
                if(d.action===p.Action.CANCEL)return finish({orbitDrive:null});
                if(d.action===p.Action.ERROR)return fail(unavailable);
                if(d.action!==p.Action.PICKED)return;
                const id=d.docs?.[0]?.id;
                if(typeof id!=="string"||!/^[-_a-zA-Z0-9]{5,200}$/.test(id))return fail(unavailable);
                finish({orbitDrive:id});
              }).build();
            hint.textContent=t("请选择文件。","Select a file.");
            picker.setVisible(true);
          } catch { fail(unavailable); }
        }
      }).requestAccessToken();
    } catch { blocked(); }
  }
  const cancelled=()=>fail(t("授权已取消，未选择文件。","Authorization cancelled. No file selected."),true);
  const blocked=()=>fail(t("无法打开 Google 授权窗口。请允许弹出窗口后重试。",
                           "Couldn’t open Google authorization. Allow pop-ups and try again."));
  function load(src) {
    return new Promise((resolve,reject)=>{
      const tag=document.createElement("script");
      tag.onload=resolve;tag.onerror=reject;tag.src=src;document.head.append(tag);
    });
  }
  async function start() {
    btn.textContent=t("选择文件","Choose file");
    back.textContent=t("取消","Cancel");
    back.onclick=()=>finish({orbitDrive:null});
    if(!cfg)return fail(t("无法使用文件选择器。请返回 Orbit 检查 Google 连接。",
                           "Picker unavailable. Check your Google connection in Orbit."));
    hint.textContent=t("正在加载文件选择器…","Loading the file picker…");
    timer=setTimeout(()=>fail(unavailable),15000);
    try {
      await Promise.all([load("https://accounts.google.com/gsi/client"),load("https://apis.google.com/js/api.js")]);
      if(done)return;
      if(!window.google?.accounts?.oauth2?.initTokenClient)return fail(unavailable);
      gapi.load("picker",{
        onerror:()=>fail(unavailable),timeout:10000,ontimeout:()=>fail(unavailable),
        callback:()=>{
          if(done)return;
          clearTimeout(timer);
          hint.textContent=t("选择一个文件，在 Orbit 中核对内容。","Choose a file to review in Orbit.");
          btn.disabled=false;
          btn.onclick=authorize;
        }
      });
    } catch { fail(unavailable); }
  }
  start();
</script></html>"""

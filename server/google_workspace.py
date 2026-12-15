"""Bounded Workspace operations. Writes require an expiring preview tied to a grant."""
import base64
import json
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import Field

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


class Day(Input):
    day: date
    zone: str = Field(max_length=70)
    details: bool = False


class Event(Input):
    title: str = Field(min_length=1, max_length=150)
    start: datetime
    end: datetime


class File(Input):
    file_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{5,200}$")
    area: str = Field(default="A1:D12", pattern=r"^(?:[^!:?*\[\]/\\\r\n]{1,64}!)?[A-Za-z]{1,3}[1-9][0-9]{0,5}(?::[A-Za-z]{1,3}[1-9][0-9]{0,5})?$")


class Cell(File):
    version: str = Field(max_length=60)
    old: str = Field(max_length=1000)
    value: str = Field(min_length=1, max_length=1000)


class Confirmation(Input):
    kind: Literal["calendar", "files"]
    ticket: str = Field(pattern="^[a-f0-9]{32}$")
    confirm: Literal[True]


class Message(Input):
    message: str = Field(default="", pattern="^[A-Za-z0-9_-]{0,128}$")


class Scope:
    def __init__(self, ctx, kind):
        self.ctx = ctx
        self.kind = kind
        self.grant, self.token = access(ctx, kind)
        self.demo = self.grant["demo"]

    def validate(self, db):
        return checked(db, self.ctx, self.kind, self.grant["generation"])

    def fetch(self, url, method="GET", *, raw=False, **kw):
        if self.demo:
            raise HTTPException(403, "google_inactive")
        with get_db() as db:
            self.validate(db)
        data = link.request(method, url, headers={"Authorization": "Bearer " + self.token}, **kw)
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

    def preview(self, payload):
        key = secrets.token_hex(16)
        self.store("confirm/" + key, {"status": "ready", "payload": payload}, 300)
        return {"ticket": key, "preview": payload}


def moment(value):
    return int(datetime.fromisoformat(value).timestamp())


def busy(s, day, end):
    lo, hi = int(day.timestamp()), int(end.timestamp())
    if s.demo:
        intervals = [[int(day.replace(hour=19).timestamp()), int(day.replace(hour=19, minute=30).timestamp())]]
    else:
        data = s.fetch(CAL + "/freeBusy", "POST", json={"timeMin": day.isoformat(), "timeMax": end.isoformat(),
                                                       "items": [{"id": "primary"}]})
        own = data.get("calendars", {}).get("primary", {})
        if own.get("errors") or not isinstance(own.get("busy"), list):
            raise HTTPException(502, "google_unavailable")
        intervals = [[moment(r["start"]), moment(r["end"])] for r in own["busy"]]
    result = {"start": lo, "end": hi, "intervals": intervals, "checked": now()}
    s.store("window", result, 300)
    return result


def events(s, day, end):
    if s.demo:
        return [{"title": "Kyoto · review", "start": day.replace(hour=19).isoformat(),
                 "end": day.replace(hour=19, minute=30).isoformat()}]
    # One selected day only. Keep changed items inside the original window.
    key = "events/" + day.isoformat()
    initial = s.read(key) or {}
    for _ in range(2):
        params = {"singleEvents": "true", "showDeleted": "true", "maxResults": 250, "timeZone": str(day.tzinfo)}
        if initial.get("sync"):
            params["syncToken"] = initial["sync"]
        else:
            params.update(timeMin=day.isoformat(), timeMax=end.isoformat())
        items = initial.get("items", {})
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
                s.store(key, {"items": items, "sync": page.get("nextSyncToken")}, 1800)
                return sorted(items.values(), key=lambda x: x["start"])
            params["pageToken"] = page["nextPageToken"]
        else:
            raise HTTPException(413, "google_large")
    raise HTTPException(502, "google_unavailable")


def write_event(s, ticket, payload):
    if s.demo:
        return {"id": ticket}
    calendar = s.read("secondary")
    if not calendar:
        calendar = s.fetch(CAL + "/calendars", "POST", json={"summary": "Orbit"})["id"]
        s.store("secondary", calendar, 0)
    url = CAL + "/calendars/" + quote(calendar, safe="") + "/events"
    data = {"id": ticket, "summary": payload["title"], "start": {"dateTime": payload["start"]},
            "end": {"dateTime": payload["end"]}, "visibility": "private"}
    try:
        result = s.fetch(url, "POST", json=data, params={"sendUpdates": "none"})
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        result = s.fetch(url + "/" + ticket)
    return {"id": result["id"], "link": result.get("htmlLink", "")}


def metadata(s, file_id):
    if s.demo:
        if file_id not in SAMPLE:
            raise HTTPException(404, "google_file")
        name, kind = SAMPLE[file_id]
        return {"kind": kind, "name": name, "version": s.read("sample-version") or "1", "shared": False}
    item = s.fetch(DRIVE + file_id, params={"fields": "id,name,mimeType,trashed,version,shared,driveId"})
    kind = MIMES.get(item.get("mimeType"))
    if not kind or item.get("trashed") or item.get("id") != file_id:
        raise HTTPException(422, "google_file")
    return {"name": item["name"], "kind": kind, "version": str(item.get("version") or ""),
            "shared": item.get("shared", True) or bool(item.get("driveId"))}


def sheet(s, file_id, area):
    url = SHEETS + file_id + "/values/" + quote(area, safe="")
    if s.demo:
        rows = [["JPY", "Amount"], ["Bus", "1300"], ["Refund", "-300"]]
        cells = s.read("sample-cells") or {}
        for y, line in enumerate(rows):
            for x in range(len(line)):
                key = chr(65+x) + str(y+1)
                line[x] = cells.get(key, line[x])
                if area.upper() == key:
                    return [[line[x]]]
        if ":" not in area:
            return [[cells.get(area.upper(), "")]]
        return rows
    return s.fetch(url, params={"valueRenderOption": "FORMULA"}, limit=150_000).get("values", [])


def old_cell(s, file_id, area):
    rows = sheet(s, file_id, area)
    return str(rows[0][0]) if rows and rows[0] else ""


def check_cell(s, payload):
    item = metadata(s, payload["file_id"])
    if (item["kind"] != "sheet" or not item["version"] or item["version"] != payload["version"]
            or old_cell(s, payload["file_id"], payload["area"]) != payload["old"]):
        raise HTTPException(409, "google_changed")
    return item


def write_cell(s, payload):
    if check_cell(s, payload)["shared"]:
        raise HTTPException(403, "google_shared")
    if s.demo:
        values = s.read("sample-cells") or {}
        values[payload["area"].upper()] = payload["value"]
        s.store("sample-cells", values, 0)
        s.store("sample-version", str(int(payload["version"]) + 1), 0)
    else:
        url = SHEETS + payload["file_id"] + "/values/" + quote(payload["area"], safe="")
        s.fetch(url, "PUT", params={"valueInputOption": "RAW"}, json={"values": [[payload["value"]]]})
    return {"id": payload["area"]}


def confirm(s, ticket):
    key = "confirm/" + ticket
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        g = s.validate(db)
        pending = get(db, g, key)
        if not pending:
            raise HTTPException(409, "google_changed")
        if pending["status"] != "ready":
            return pending
        payload = pending["payload"]
        # Never blindly send a second mutation after an ambiguous transport failure.
        put(db, g, key, {"status": "unknown"}, 86400)
    result = write_event(s, ticket, payload) if s.kind == "calendar" else write_cell(s, payload)
    receipt = {"status": "done", **result}
    s.store(key, receipt, 86400)
    return receipt


def file_preview(s, body):
    fid = body.file_id
    info = metadata(s, fid)
    if info["kind"] == "sheet":
        info["rows"] = sheet(s, fid, body.area)
        if len(info["rows"]) > 100 or any(len(r) > 24 for r in info["rows"]):
            raise HTTPException(413, "google_large")
        s.store("sheet/" + fid, [info["version"], body.area])
    elif info["kind"] == "doc":
        data = (b"Kyoto review\nHotel: SAMPLE KYOTO HOTEL\nFlight: QA812\nCheck-in: 15:00" if s.demo else
                s.fetch(DRIVE + fid + "/export", params={"mimeType": "text/plain"}, raw=True, limit=500_000))
        info["text"] = data.decode("utf-8", "replace")[:12000]
    elif s.demo:
        info["text"] = "SAMPLE KYOTO HOTEL\nBooking QA-2026 · Check-in 15:00"
    else:
        data = s.fetch(DRIVE + fid, params={"alt": "media"}, raw=True, limit=12*1024*1024)
        if not data.startswith(b"%PDF-"):
            raise HTTPException(422, "google_file")
        info["pdf"] = base64.b64encode(data).decode()
    return info


def messages(s, selected):
    if not selected:
        if s.demo:
            result = [{"id": "sample", "subject": "QA812 · PVG → KIX", "from": "Example Air"}]
        else:
            page = s.fetch(MAIL, params={"q": "newer_than:30d {flight itinerary rescheduled 航班 改签}", "maxResults": 6})
            result = []
            for m in page.get("messages", []):
                mid = m["id"]
                meta = s.fetch(MAIL + "/" + quote(mid, safe=""), params={"format": "metadata",
                               "metadataHeaders": ["Subject", "From"]})
                headers = {v["name"].lower(): v["value"] for v in meta["payload"]["headers"]}
                result.append({"id": mid, "subject": headers.get("subject", "")[:200], "from": headers.get("from", "")[:128]})
        s.store("message-ids", [v["id"] for v in result])
        return {"matches": result}
    if selected not in (s.read("message-ids") or []):
        raise HTTPException(403, "google_inactive")
    if s.demo:
        return {"text": "QA812 · PVG → KIX\n15:40 → 17:10 · SAMPLE PASSENGER"}
    mail = s.fetch(MAIL + "/" + selected, params={"format": "full"}, limit=5_000_000)
    parts = [mail.get("payload", {})]
    for part in parts:
        if not part.get("filename") and part.get("mimeType") == "text/plain" and part.get("body", {}).get("data"):
            raw = part["body"]["data"]
            return {"text": base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8", "replace")[:12000]}
        parts.extend(part.get("parts", []))
    return {"text": mail.get("snippet", "")[:4096], "excerpt": True}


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
            return {"events": events(Scope(ctx, "events"), start, end)}
        return busy(Scope(ctx, "busy"), start, end)

    @app.post(PREFIX + "/event")
    def google_event(body: Event, ctx=Depends(auth)):
        if (not body.start.tzinfo or not body.end.tzinfo or not body.title.strip()
                or not timedelta() < body.end - body.start <= timedelta(days=7)):
            raise HTTPException(422, "google_date")
        return Scope(ctx, "calendar").preview(body.model_dump(mode="json"))

    @app.post(PREFIX + "/file")
    def google_file(body: File, ctx=Depends(auth)):
        return file_preview(Scope(ctx, "files"), body)

    @app.post(PREFIX + "/cell")
    def google_cell(body: Cell, ctx=Depends(auth)):
        s = Scope(ctx, "files")
        if (":" in body.area or not body.version or s.read("sheet/" + body.file_id) != [body.version, body.area]
                or body.old.startswith("=") or body.value == body.old or body.value.startswith("=")):
            raise HTTPException(409, "google_changed")
        payload = body.model_dump()
        data = check_cell(s, payload)
        if data["shared"]:
            raise HTTPException(403, "google_shared")
        return s.preview({**payload, "name": data["name"]})

    @app.post(PREFIX + "/confirm")
    def google_confirm(body: Confirmation, ctx=Depends(auth)):
        return confirm(Scope(ctx, body.kind), body.ticket)

    @app.post(PREFIX + "/mail")
    def google_mail(body: Message, ctx=Depends(auth)):
        return messages(Scope(ctx, "mail"), body.message)

    @app.get(PREFIX + "/picker", include_in_schema=False)
    def google_picker(ctx=Depends(auth)):
        if not link.ready() or link.picker_issues() or link.config.demo_enabled():
            raise HTTPException(503, "google_unconfigured")
        with get_db() as db:
            checked(db, ctx, "files")
        nonce = secrets.token_urlsafe(24)
        js_config = json.dumps({"client": link.env("CLIENT_ID"), "app": link.env("APP_ID"),
                                "key": link.env("PICKER_KEY")}).replace("<", "\\u003c")
        # The Picker receives its own short-lived drive.file token, never the server grant.
        csp = ("default-src 'none'; script-src 'nonce-" + nonce + "' https://accounts.google.com https://apis.google.com "
               "https://*.gstatic.com; connect-src https://accounts.google.com https://*.googleapis.com; "
               "style-src 'unsafe-inline' https://accounts.google.com; frame-src https://accounts.google.com "
               "https://docs.google.com https://*.google.com; img-src https://*.google.com https://*.gstatic.com data:; "
               "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        return HTMLResponse(PICKER.replace("{{nonce}}", nonce).replace("{{config}}", js_config),
                            headers={"Content-Security-Policy": csp, "Referrer-Policy": "strict-origin"})

    @app.get(PREFIX + "/receipt/{kind}/{ticket}")
    def receipt(kind: Literal["calendar", "files"], ticket: str, ctx=Depends(auth)):
        if not re.fullmatch("[a-f0-9]{32}", ticket):
            raise HTTPException(422, "google_changed")
        item = Scope(ctx, kind).read("confirm/" + ticket)
        if not item or item["status"] == "ready":
            raise HTTPException(409, "google_changed")
        return item


PICKER = """<!doctype html><meta charset=utf-8><title>Orbit · Google Drive</title>
<button style="margin:10vh 10vw;padding:16px" id=go disabled>Google Drive</button>
<script src="https://accounts.google.com/gsi/client"></script>
<script src="https://apis.google.com/js/api.js"></script>
<script nonce="{{nonce}}">
  const cfg={{config}}, btn=document.getElementById("go");
  const finish=id=>{if(window.opener)window.opener.postMessage({orbitDrive:id},location.origin);window.close()};
  const tokens=google.accounts.oauth2.initTokenClient({
    client_id:cfg.client, scope:'https://www.googleapis.com/auth/drive.file', include_granted_scopes:false,
    callback:r=>{
      if(r.error||!r.access_token)return finish(null);
      const p=google.picker;
      new p.PickerBuilder().setOrigin(location.origin).setAppId(cfg.app).setDeveloperKey(cfg.key)
        .setOAuthToken(r.access_token).addView(p.ViewId.DOCS).setCallback(d=>{
          if(d.action===p.Action.PICKED)finish(d.docs[0].id);
          if(d.action===p.Action.CANCEL)finish(null);
        }).build().setVisible(true);
    }
  });
  gapi.load("picker",()=>{btn.disabled=false;btn.onclick=()=>tokens.requestAccessToken()});
</script>"""

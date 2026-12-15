"""Deliver due itinerary reminders through the existing notification gateway."""

from __future__ import annotations

import json
import logging
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from zoneinfo import ZoneInfo

from . import notify, seed, timezones, travel, trip_changes, trip_status, webpush
from .db import get_db

logger = logging.getLogger(__name__)

CATCH_UP = timedelta(minutes=30)
_PUSH_TAG_PREFIX = "orbit-trip-v2-"
_FLIGHT_NUMBER = re.compile(r"(?<![A-Za-z0-9])(?:[A-Z][A-Z0-9]|[0-9][A-Z])\s?\d{1,4}[A-Z]?(?![A-Za-z0-9])")
_RAIL_NUMBER = re.compile(r"[GDZTK]\d+", re.I)
_FLIGHT = re.compile(r"航班|机票|飞机|\bflights?\b", re.I)
_GROUND_TRANSIT = re.compile(
    r"高铁|动车|新干线|火车|列车|地铁|巴士|大巴|公交|轮渡|打车|出租车|接送?机|送机|接驳|(?:机场|空港)快[线線]|"
    r"\b(?:rail|train|bus|ferry|shinkansen|subway|metro|taxi|cab|shuttle|airport (?:express|transfer|pick-?up))\b",
    re.I,
)

_COPY = {
    "departure": ("航班计划起飞时间已到", "Scheduled flight departure", "请打开 Orbit 查看行程与最新安排。",
                  "Open Orbit to check your itinerary and any updates."),
    "landing": ("航班计划落地时间已到", "Scheduled flight landing", "实际到达待确认。请打开 Orbit 查看行程。",
                "Actual arrival is unconfirmed. Open Orbit to check your itinerary."),
    "meetup": ("同行伙伴计划汇合时间已到", "Scheduled travel meetup", "请打开 Orbit 核对汇合安排和实际到达情况。",
               "Open Orbit to check the meetup plan and confirm arrivals."),
    "landing_meetup": ("航班计划落地与汇合时间已到", "Scheduled landing and travel meetup",
                       "实际到达待确认。请打开 Orbit 核对汇合安排。",
                       "Actual arrival is unconfirmed. Open Orbit to check the meetup plan."),
}


@dataclass(frozen=True)
class Leg:
    item_id: int
    day: int
    origin: str
    destination: str
    travelers: tuple[str, ...]
    departure: datetime | None
    arrival: datetime | None
    version: str

    def applies_to(self, username: str) -> bool:
        return not self.travelers or username in self.travelers


@dataclass(frozen=True)
class Reminder:
    project_id: int
    item_id: int
    kind: str
    due: datetime
    version: str
    until: datetime | None = None

    @property
    def expires(self) -> datetime:
        expiry = self.due.astimezone(UTC) + CATCH_UP
        return min(expiry, self.until) if self.until is not None else expiry

    @property
    def claim_key(self) -> tuple[int, str, int]:
        return self.item_id, self.kind, int(self.due.timestamp())

    @property
    def hold_topic(self) -> str:
        return f"trip:{self.project_id}:{self.item_id}:{self.kind}:{int(self.due.timestamp())}:{self.version}"


def _flight_leg(row) -> Leg | None:
    text = f"{row['title_zh']} {row['title_en']}"
    if travel.is_flight_estimate(row["code_badge"]) or _GROUND_TRANSIT.search(text):
        return None
    origin, destination = travel.infer_transit_codes(row["title_zh"], row["title_en"], row["meta_zh"])
    badge = row["code_badge"].strip().upper()
    airport_codes = set(re.findall(r"\b[A-Z]{3}\b", text))
    is_flight = (_FLIGHT.search(text) or badge == "FLIGHT"
                 or any(not _RAIL_NUMBER.fullmatch(code) for code in _FLIGHT_NUMBER.findall(text))
                 or (origin != destination and {origin, destination} <= airport_codes)
                 or (_FLIGHT_NUMBER.fullmatch(badge) and not _RAIL_NUMBER.fullmatch(badge)))
    if not is_flight:
        return None
    departure, arrival = trip_status.scheduled_transit(row, row)
    # Stable across trip day rebasing. The project and membership are checked separately.
    fields = {k: row[k] for k in row.keys() if k not in ("start_date", "timezone", "companions_json", "project_id")}
    return Leg(row["id"], row["day_index"], origin, destination,
               tuple(travel.parse_travelers_json(row["travelers_json"])), departure, arrival,
               trip_changes.transit_version(fields, row))


def _meetups(legs, travelers, username):
    by_destination = defaultdict(list)
    for traveler in travelers:
        itinerary = [leg for leg in legs if leg.applies_to(traveler)]
        for leg in itinerary:
            if not leg.destination or leg.arrival is None:
                continue
            # A later leg that day or a same-airport connection on arrival day supersedes this stop.
            if any(next_leg.departure is not None and next_leg.departure.astimezone(UTC) >= leg.arrival.astimezone(UTC)
                   and (next_leg.day == leg.day or (next_leg.origin == leg.destination and
                       next_leg.departure.astimezone(leg.arrival.tzinfo).date() == leg.arrival.date()))
                   for next_leg in itinerary if next_leg != leg):
                continue
            by_destination[leg.destination, leg.arrival.date()].append((traveler, leg))
    for group in by_destination.values():
        by_traveler = {}
        for traveler, leg in sorted(group, key=lambda member: member[1].arrival.astimezone(UTC)):
            by_traveler[traveler] = leg
        if username in by_traveler and len({leg.item_id for leg in by_traveler.values()}) > 1:
            last_arrival = max((leg.arrival for leg in by_traveler.values()), key=lambda moment: moment.timestamp())
            version = trip_changes.version(sorted((name, leg.version) for name, leg in by_traveler.items()))
            yield by_traveler[username], last_arrival, version


def _reported_arrivals(db, user_id, now):
    from .trip_watch import ESTIMATE_MAX_AGE

    now_ts = int(now.timestamp())
    arrivals = {}
    for watch in db.execute(
        "SELECT project_id,arrival_item_id,report_json FROM trip_watches WHERE user_id=? "
        "AND status IN ('active','paused') AND until_at>? AND report_json IS NOT NULL",
        (user_id, now_ts),
    ):
        project = db.execute("SELECT * FROM projects WHERE id=?", (watch["project_id"],)).fetchone()
        item = db.execute("SELECT * FROM trip_items WHERE id=? AND project_id=?",
                          (watch["arrival_item_id"], watch["project_id"])).fetchone()
        if item is None or project is None:
            continue
        try:
            report = json.loads(watch["report_json"])
            arrival = report["time"]["at"]
            if report["source_version"] != trip_changes.item_version(item, project):
                continue
            if report["kind"] == "estimate" and not report["recorded_at"] <= now_ts < min(
                report["recorded_at"] + ESTIMATE_MAX_AGE, arrival + 3600,
            ):
                continue
            if report["kind"] == "arrived" and arrival > now_ts:
                continue
            arrivals[item["id"]] = arrival
        except (KeyError, TypeError, ValueError):
            continue
    return arrivals


def _due_reminders(db, user, now):
    username = travel.normalize_traveler_id(user["username"])
    nearby_from = (now.date() - timedelta(days=2)).isoformat()
    nearby_to = (now.date() + timedelta(days=2)).isoformat()
    legs_by_project = defaultdict(list)
    external_by_project = {}
    for row in db.execute(
        "SELECT i.*,p.start_date,p.timezone,p.companions_json FROM trip_items i JOIN projects p ON p.id=i.project_id "
        "JOIN project_members m ON m.project_id=p.id AND m.user_id=? "
        "WHERE p.domain='trip' AND p.status NOT IN ('completed','archived','cancelled','canceled') "
        "AND i.kind='transit' AND i.day_index>0 AND "
        "(date(p.start_date, (i.day_index-1)||' days') BETWEEN ? AND ? OR "
        "date(p.start_date, (i.day_index-1+i.day_offset)||' days') BETWEEN ? AND ?) ORDER BY i.id",
        (user["id"], nearby_from, nearby_to, nearby_from, nearby_to),
    ):
        leg = _flight_leg(row)
        if leg is not None:
            legs_by_project[row["project_id"]].append(leg)
            external_by_project[row["project_id"]] = row["companions_json"]
    if not legs_by_project:
        return
    reported_arrivals = _reported_arrivals(db, user["id"], now)
    for pid, legs in legs_by_project.items():
        for leg in legs:
            if not leg.applies_to(username):
                continue
            for kind, due in (("departure", leg.departure), ("landing", leg.arrival)):
                if due is not None:
                    if kind == "landing" and reported_arrivals.get(leg.item_id, 0) > due.timestamp():
                        continue
                    event = Reminder(pid, leg.item_id, kind, due, leg.version, leg.arrival if kind == "departure" else None)
                    if due <= now < event.expires:
                        yield event

        if not any(leg.arrival is not None and now - CATCH_UP < leg.arrival <= now for leg in legs):
            continue
        members = [dict(row) for row in db.execute(
            "SELECT u.username FROM project_members m JOIN users u ON u.id=m.user_id "
            "WHERE m.project_id=? AND u.is_active=1", (pid,),
        )]
        travelers = [member["username"] for member in travel.merge_trip_travelers(members, external_by_project[pid])]
        for leg, due, version in _meetups(legs, travelers, username):
            if now - CATCH_UP < due <= now and reported_arrivals.get(leg.item_id, 0) <= due.timestamp():
                yield Reminder(pid, leg.item_id, "meetup", due, version)


def current_hold_topics(db, user, now_ts):
    return {event.hold_topic for event in _due_reminders(db, user, datetime.fromtimestamp(now_ts, UTC))}


def _meeting_overlap(db, user, reminder):
    tz = user["home_timezone"]
    if not timezones.valid_tz(tz):
        return False
    zone = ZoneInfo(tz)
    start = reminder.due.astimezone(UTC)
    end = reminder.until.astimezone(UTC) if reminder.until is not None else start + timedelta(seconds=1)
    rows = db.execute(
        "SELECT date,start_time,end_time FROM schedule_blocks WHERE user_id=? AND track='human' "
        "AND kind IN ('meeting','external_cal') AND date BETWEEN ? AND ?",
        (user["id"], start.astimezone(zone).date().isoformat(), end.astimezone(zone).date().isoformat()),
    )
    for row in rows:
        try:
            day = date.fromisoformat(row["date"])
        except ValueError:
            continue
        meeting_start = trip_status.scheduled_local(day, row["start_time"], tz)
        meeting_end = trip_status.scheduled_local(day, row["end_time"], tz)
        if meeting_start and meeting_end and meeting_start.astimezone(UTC) < end and start < meeting_end.astimezone(UTC):
            return True
    return False


def _claim(db, user_id, reminder):
    return db.execute(
        "INSERT INTO trip_notification_claims(user_id,item_id,kind,scheduled_at) VALUES(?,?,?,?) "
        "ON CONFLICT DO NOTHING",
        (user_id, *reminder.claim_key),
    ).rowcount == 1


def _push_tag(user_id, events):
    expiry = int(min(event.expires for event in events).timestamp())
    claims = sorted((event.claim_key, event.version) for event in events)
    digest = sha256(repr((user_id, expiry, claims)).encode()).hexdigest()[:32]
    return f"{_PUSH_TAG_PREFIX}{expiry}-{digest}"


def _groups(db, user, now):
    groups = defaultdict(list)
    for event in _due_reminders(db, user, now):
        groups[event.due.astimezone(UTC), event.project_id, event.item_id].append(event)
    return groups


def _tagged_events(user_id, groups):
    # A landing may have been claimed separately from a later-added meetup.
    tagged = {_push_tag(user_id, [event]): [event] for events in groups.values() for event in events}
    tagged.update({_push_tag(user_id, events): events for events in groups.values() if len(events) > 1})
    return tagged


def prune_direct_queue(db, user_id, client_id, now_ts):
    """Recheck time, itinerary revision, membership and subscription inside the pull transaction."""
    pending = db.execute(
        "SELECT id,tag,url FROM direct_notification_queue WHERE user_id=? AND client_id=? AND delivered_at IS NULL "
        "AND (tag LIKE 'orbit-trip-%' OR url LIKE '/?trip_reminder=%')",
        (user_id, client_id),
    ).fetchall()
    if not pending:
        return
    user = _active_user(db, user_id)
    endpoint = f"{webpush.DIRECT_ENDPOINT_PREFIX}{client_id}"
    target = next((key for key, _, row in notify.recipients(db, user_id)
                   if "endpoint" in row.keys() and row["endpoint"] == endpoint), None)
    # A fresh registration with the same client ID cannot inherit the former subscription's queue.
    sent = {row[0] for row in db.execute(
        "SELECT tag FROM trip_notification_targets WHERE user_id=? AND target=? AND status='attempted' AND expires_at>?",
        (user_id, target, now_ts),
    )}
    groups = _groups(db, user, datetime.fromtimestamp(now_ts, UTC)) if user and sent else {}
    valid = {(tag, f"/?trip_reminder={events[0].project_id}#trips")
             for tag, events in _tagged_events(user_id, groups).items() if tag in sent}
    db.executemany("DELETE FROM direct_notification_queue WHERE id=? AND delivered_at IS NULL",
                   [(r["id"],) for r in pending if (r["tag"], r["url"]) not in valid])


def _active_user(db, uid):
    row = db.execute(
        "SELECT id,username,locale,home_timezone,quiet_hours,focus_dnd FROM users WHERE id=? AND is_active=1",
        (uid,),
    ).fetchone()
    return dict(row) if row and timezones.valid_tz(row["home_timezone"]) else None


def deliver_due(user_id: int, now: datetime | None = None) -> int:
    """Snapshot the event and intended recipients once. Only untouched destinations can resume."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    started = time.monotonic()

    def current_time():
        return now + timedelta(seconds=time.monotonic() - started)

    with get_db() as db:
        user = _active_user(db, user_id)
        if not user:
            return 0
        pending = db.execute(
            "SELECT id,tag FROM direct_notification_queue WHERE user_id=? AND delivered_at IS NULL AND tag LIKE ? "
            "AND CAST(substr(tag, ?) AS INTEGER)>?",
            (user_id, _PUSH_TAG_PREFIX + "%", len(_PUSH_TAG_PREFIX) + 1, int(now.timestamp())),
        ).fetchall()
        previous = db.execute(
            "SELECT DISTINCT tag,project_id,expires_at FROM trip_notification_targets WHERE user_id=?", (user_id,),
        ).fetchall()
        if pending or previous:
            db.execute("BEGIN IMMEDIATE")
        groups = _groups(db, user, now)
        tagged = _tagged_events(user_id, groups)
        if pending:
            db.executemany("DELETE FROM direct_notification_queue WHERE id=? AND delivered_at IS NULL",
                           [(r["id"],) for r in pending if r["tag"] not in tagged])
        # Keep the event claim on expiry. A legacy claim with no target list must never replay.
        stale = [(user_id, r["tag"]) for r in previous if r["expires_at"] <= now.timestamp()
                 or r["tag"] not in tagged or tagged[r["tag"]][0].project_id != r["project_id"]]
        if stale:
            db.executemany("DELETE FROM trip_notification_targets WHERE user_id=? AND tag=?", stale)
        resume = {r[0] for r in db.execute(
            "SELECT DISTINCT tag FROM trip_notification_targets WHERE user_id=? AND status='pending'", (user_id,),
        )}
        groups = {
            key: [event for event in events if not db.execute(
                "SELECT 1 FROM trip_notification_claims WHERE user_id=? AND item_id=? AND kind=? AND scheduled_at=?",
                (user_id, *event.claim_key),
            ).fetchone()]
            for key, events in groups.items()
        }

    work = [events for tag, events in tagged.items() if tag in resume]
    for key in sorted(groups):
        if not groups[key]:
            continue
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            current_user = _active_user(db, user_id)
            recipients = list(notify.recipients(db, user_id))
            # The default channel list includes unconfigured placeholders. Keep the local
            # fallback only when no actual destination can receive this reminder.
            targets = [key for key, _, row in recipients if "endpoint" in row.keys()
                       or row["webhook_url"].startswith(("http://", "https://"))]
            if not targets and recipients:
                targets = [recipients[0][0]]
            if not current_user or not targets:
                continue
            current = {event.hold_topic: event for event in _due_reminders(db, current_user, current_time())}
            claimed = [current[event.hold_topic] for event in groups[key]
                       if event.hold_topic in current and _claim(db, user_id, event)]
            if not claimed:
                continue
            tag = _push_tag(user_id, claimed)
            expiry = int(min(event.expires for event in claimed).timestamp())
            db.executemany(
                "INSERT INTO trip_notification_targets(user_id,project_id,item_id,tag,target,expires_at) "
                "VALUES(?,?,?,?,?,?)",
                [(user_id, claimed[0].project_id, claimed[0].item_id, tag, target, expiry) for target in targets],
            )
            work.append(claimed)
    return sum(_deliver_claimed(user_id, events, current_time) for events in work)


def _current_delivery(db, uid, claimed, now):
    user = _active_user(db, uid)
    if user:
        current = {event.hold_topic: event for event in _due_reminders(db, user, now)}
        if all(event.hold_topic in current for event in claimed):
            return user
    return None


def _deliver_claimed(uid, claimed, current_time):
    tag = _push_tag(uid, claimed)
    kind = "landing_meetup" if len(claimed) > 1 else claimed[0].kind
    accepted = False
    while True:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            target = db.execute(
                "SELECT target FROM trip_notification_targets WHERE user_id=? AND tag=? AND status='pending' "
                "ORDER BY rowid LIMIT 1", (uid, tag),
            ).fetchone()
            if not target:
                return accepted
            target = target[0]
            now = current_time()
            user = _current_delivery(db, uid, claimed, now)
            if not user:
                if not db.execute(
                    "SELECT 1 FROM trip_notification_targets WHERE user_id=? AND tag=? AND status!='pending'",
                    (uid, tag),
                ).fetchone():
                    db.executemany(
                        "DELETE FROM trip_notification_claims WHERE user_id=? AND item_id=? AND kind=? AND scheduled_at=?",
                        [(uid, *event.claim_key) for event in claimed],
                    )
                db.execute("DELETE FROM trip_notification_targets WHERE user_id=? AND tag=?", (uid, tag))
                return accepted
            label = next((name for key, name, _ in notify.recipients(db, uid) if key == target), None)
            if label is None:
                db.execute("DELETE FROM trip_notification_targets WHERE user_id=? AND tag=? AND target=?",
                           (uid, tag, target))
                continue
            db.execute("UPDATE trip_notification_targets SET status='attempted' WHERE user_id=? AND tag=? AND target=?",
                       (uid, tag, target))
            title = _COPY[kind][int(user["locale"] == "en")]
            receipt = notify.unknown_receipt(db, uid, label, title, int(now.timestamp()))
        # Commit before any external I/O. An interruption here leaves only this destination uncertain.
        sent = _send_target(uid, claimed, kind, current_time, tag, target, receipt)
        accepted = sent or accepted


def _send_target(uid, events, kind, current_time, tag, target, receipt):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        user = _current_delivery(db, uid, events, current_time())
        if not user:
            db.execute("DELETE FROM notification_logs WHERE id=?", (receipt,))
            return False
        event = events[0]
        title_zh, title_en, body_zh, body_en = _COPY[kind]
        english = user["locale"] == "en"
        title, body = (title_en, body_en) if english else (title_zh, body_zh)
        local_time = event.due.strftime("%m-%d %H:%M UTC%z")
        body = f"{local_time} · {body}"
        if _meeting_overlap(db, user, event):
            body += " This overlaps a calendar commitment." if english else " 此时间与日程安排重叠。"

        db.execute("SAVEPOINT trip_dispatch")
        try:
            result = notify.dispatch_notification(
                db, user, title, body, tier="action", url=f"/?trip_reminder={event.project_id}#trips",
                tag=tag, now=current_time(), only_target=target,
                trip_hold=(event.hold_topic, int(min(e.expires for e in events).timestamp())),
            )
        except Exception:
            db.execute("ROLLBACK TO trip_dispatch")
            logger.error("Could not deliver scheduled trip reminder")
            result = {"dispatched": 0}
        else:
            db.execute("DELETE FROM notification_logs WHERE id=?", (receipt,))
        db.execute("RELEASE trip_dispatch")
        statuses = [r["status"] for r in result.get("results", [])]
        if not result.get("cancelled") and not result.get("held") and (
            (not result["dispatched"] and (not statuses or any(status != "expired" for status in statuses)))
            or any(status.endswith("_error") or status in ("failed", "delivery_unknown") for status in statuses)
        ):
            if not db.execute("SELECT 1 FROM trip_notification_targets WHERE user_id=? AND tag=? AND status='failed'",
                              (uid, tag)).fetchone():
                _failed_delivery(db, uid, event.project_id, title_zh, title_en, local_time)
            db.execute("UPDATE trip_notification_targets SET status='failed' WHERE user_id=? AND tag=? AND target=?",
                       (uid, tag, target))
        return any(status in ("accepted", "delivered_webhook", "delivered_webpush", "delivered_direct")
                   for status in statuses) if statuses else bool(result["dispatched"])


def _failed_delivery(db, uid, project_id, zh, en, local_time):
    # An external timeout does not prove non-delivery. Leave one in-app receipt instead of repeating fan-out.
    if db.execute("SELECT 1 FROM project_members WHERE user_id=? AND project_id=?", (uid, project_id)).fetchone():
        seed.add_triage(db, uid, "briefing", "roam", "trip_delivery",
                        f"{zh} · {local_time} 部分通知未确认送达，请检查通知渠道。",
                        f"{en} · {local_time}. Delivery unconfirmed. Check notification channels.", pid=project_id)

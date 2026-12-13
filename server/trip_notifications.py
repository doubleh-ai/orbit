"""Deliver due itinerary reminders through the existing notification gateway."""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from . import notify, seed, timezones, travel, trip_status
from .db import get_db

logger = logging.getLogger(__name__)

CATCH_UP = timedelta(minutes=30)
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

    def applies_to(self, username: str) -> bool:
        return not self.travelers or username in self.travelers


@dataclass(frozen=True)
class Reminder:
    project_id: int
    item_id: int
    kind: str
    due: datetime
    until: datetime | None = None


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
    return Leg(row["id"], row["day_index"], origin, destination,
               tuple(travel.parse_travelers_json(row["travelers_json"])), departure, arrival)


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
            yield by_traveler[username], last_arrival


def _due_reminders(db, user, now):
    username = travel.normalize_traveler_id(user["username"])
    nearby_from = (now.date() - timedelta(days=2)).isoformat()
    nearby_to = (now.date() + timedelta(days=2)).isoformat()
    legs_by_project = defaultdict(list)
    external_by_project = {}
    for row in db.execute(
        "SELECT i.*,p.start_date,p.companions_json FROM trip_items i JOIN projects p ON p.id=i.project_id "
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
    for pid, legs in legs_by_project.items():
        for leg in legs:
            if not leg.applies_to(username):
                continue
            for kind, due in (("departure", leg.departure), ("landing", leg.arrival)):
                if due is not None and now - CATCH_UP <= due <= now:
                    yield Reminder(pid, leg.item_id, kind, due, leg.arrival if kind == "departure" else None)

        if not any(leg.arrival is not None and now - CATCH_UP <= leg.arrival <= now for leg in legs):
            continue
        members = [dict(row) for row in db.execute(
            "SELECT u.username FROM project_members m JOIN users u ON u.id=m.user_id "
            "WHERE m.project_id=? AND u.is_active=1", (pid,),
        )]
        travelers = [member["username"] for member in travel.merge_trip_travelers(members, external_by_project[pid])]
        for leg, due in _meetups(legs, travelers, username):
            if now - CATCH_UP <= due <= now:
                yield Reminder(pid, leg.item_id, "meetup", due)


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
        (user_id, reminder.item_id, reminder.kind, int(reminder.due.timestamp())),
    ).rowcount == 1


def deliver_due(user_id: int, now: datetime | None = None) -> int:
    """Claim currently due events before fan-out. External channels do not support safe replay."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        user_row = db.execute(
            "SELECT * FROM users WHERE id=? AND is_active=1 AND "
            "(EXISTS (SELECT 1 FROM notification_channels WHERE user_id=users.id AND enabled=1) "
            "OR EXISTS (SELECT 1 FROM push_subscriptions WHERE user_id=users.id))", (user_id,),
        ).fetchone()
        if user_row is None:
            return 0
        user = dict(user_row)
        if not timezones.valid_tz(user["home_timezone"]):
            return 0
        claimed = sorted((event for event in _due_reminders(db, user, now) if _claim(db, user_id, event)),
                         key=lambda event: (event.due.astimezone(UTC), event.project_id, event.item_id, event.kind))
    if not claimed:
        return 0

    with get_db() as db:
        # Skip claims whose itinerary changed before notification delivery began.
        current = set(_due_reminders(db, user, now))
    claimed = [event for event in claimed if event in current]

    meetups = {(event.project_id, event.item_id, event.due.astimezone(UTC))
               for event in claimed if event.kind == "meetup"}
    landings = {(event.project_id, event.item_id, event.due.astimezone(UTC))
                for event in claimed if event.kind == "landing"}
    dispatched = 0
    for event in claimed:
        key = (event.project_id, event.item_id, event.due.astimezone(UTC))
        if event.kind == "landing" and key in meetups:
            continue
        kind = "landing_meetup" if event.kind == "meetup" and key in landings else event.kind
        title_zh, title_en, body_zh, body_en = _COPY[kind]
        english = user["locale"] == "en"
        title, body = (title_en, body_en) if english else (title_zh, body_zh)
        local_time = event.due.strftime("%m-%d %H:%M UTC%z")
        body = f"{local_time} · {body}"
        try:
            with get_db() as db:
                if not db.execute(
                    "SELECT 1 FROM project_members m JOIN users u ON u.id=m.user_id "
                    "WHERE m.project_id=? AND u.id=? AND u.is_active=1", (event.project_id, user_id),
                ).fetchone():
                    continue
                if _meeting_overlap(db, user, event):
                    body += " This overlaps a calendar commitment." if english else " 此时间与日程安排重叠。"
                result = notify.dispatch_notification(db, user, title, body, tier="action", url=f"/?trip_reminder={event.project_id}#trips",
                                                      tag=f"orbit-trip-{uuid4().hex}")
                results = result.get("results", [])
                if not result.get("held") and (not result["dispatched"] or any(
                    r["status"].endswith("_error") or r["status"] in ("failed", "delivery_unknown") for r in results
                )):
                    _failed_delivery(db, user_id, event.project_id, title_zh, title_en, local_time)
                dispatched += any(r["status"] in ("accepted", "delivered_webhook", "delivered_webpush", "delivered_direct") for r in results) if results else bool(result["dispatched"])
        except Exception:
            logger.exception("Could not deliver scheduled trip reminder")
            with get_db() as db:
                _failed_delivery(db, user_id, event.project_id, title_zh, title_en, local_time)
    return dispatched


def _failed_delivery(db, uid, project_id, zh, en, local_time):
    # An external timeout does not prove non-delivery. Leave one in-app receipt instead of repeating fan-out.
    if db.execute("SELECT 1 FROM project_members WHERE user_id=? AND project_id=?", (uid, project_id)).fetchone():
        seed.add_triage(db, uid, "briefing", "roam", "trip_delivery",
                        f"{zh} · {local_time} 部分通知未确认送达，请检查通知渠道。",
                        f"{en} · {local_time}. Delivery unconfirmed. Check notification channels.", pid=project_id)

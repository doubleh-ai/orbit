"""Deliver due itinerary reminders through the existing notification gateway."""

from __future__ import annotations

import json
import logging
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from zoneinfo import ZoneInfo

from . import notify, schedule, seed, timezones, travel, trip_changes, trip_status, webpush
from .db import get_db

logger = logging.getLogger(__name__)

CATCH_UP = timedelta(minutes=30)
_PUSH_TAG_PREFIX = "orbit-trip-v2-"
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
    endpoints = travel.booked_flight_codes(row)
    if endpoints is None:
        return None
    origin, destination = endpoints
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
            if any(travel.supersedes_arrival(leg.departure, leg.arrival, leg.destination, next_leg.departure,
                                             next_leg.origin, same_trip_day=next_leg.day == leg.day)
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


def _reported_arrivals(db, user_id, now, *, confirmed=None):
    from .trip_watch import ESTIMATE_MAX_AGE, _trip_end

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
        if item is None or project is None or project["status"].lower() in trip_status.INACTIVE_STATUSES:
            continue
        # Match the watch's effective deadline even before its next periodic status update.
        deadline = _trip_end(project)
        if deadline is not None and now_ts >= deadline:
            continue
        try:
            report = json.loads(watch["report_json"])
            arrival = report["time"]["at"]
            if not trip_changes.matches_transit_version(report["source_version"], item, project):
                continue
            if report["kind"] == "estimate" and not report["recorded_at"] <= now_ts < min(
                report["recorded_at"] + ESTIMATE_MAX_AGE, arrival + 3600,
            ):
                continue
            if report["kind"] == "arrived":
                if arrival > now_ts:
                    continue
                if confirmed is not None:
                    confirmed.add(item["id"])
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
        "WHERE p.domain='trip' AND lower(p.status) NOT IN ('completed','archived','cancelled','canceled') "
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
    confirmed = set()
    reported_arrivals = _reported_arrivals(db, user["id"], now, confirmed=confirmed)
    for pid, legs in legs_by_project.items():
        for leg in legs:
            # A private arrival confirms this leg, not another traveler's arrival or the meetup.
            if not leg.applies_to(username) or leg.item_id in confirmed:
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


def reconcile_notices(db, uid, *, project_id=None):
    """Recheck the underlying events before resurfacing a receipt or a released digest."""
    changed = trip_changes.reconcile_changes(db, uid, project_id=project_id)
    notices = db.execute(
        "SELECT id,project_id,kind,payload_json,bullets_json FROM triage_items WHERE user_id=? "
        "AND status IN ('pending','snoozed') AND (kind='trip_delivery' OR "
        "(kind='notification_digest' AND json_valid(payload_json) AND json_type(payload_json,'$.trip_topics')='array'))",
        (uid,),
    ).fetchall()
    holds = db.execute("SELECT id,topic FROM notification_holds WHERE user_id=? AND project_id=?",
                       (uid, project_id)).fetchall() if project_id is not None else []
    if not notices and not holds:
        return changed
    user = _active_user(db, uid)
    current = current_hold_topics(db, user, int(time.time())) if user else set()
    db.executemany("DELETE FROM notification_holds WHERE id=?",
                   [(r["id"],) for r in holds if r["topic"] not in current])
    for row in notices:
        payload = json.loads(row["payload_json"])
        topics = set(payload.get("trip_topics", ()))
        if (project_id is not None and row["project_id"] != project_id
                and not any(topic.startswith(f"trip:{project_id}:") for topic in topics)):
            continue
        if topics and topics <= current:
            continue
        # A combined landing/meetup receipt must still be true as a whole.
        # A digest can retain its other trips and the independent calendar line.
        if row["kind"] == "notification_digest":
            live = topics & current
            bullets = json.loads(row["bullets_json"])
            line = notify.trip_digest(live) if live else None
            if line:
                payload["trip_topics"] = sorted(live)
            else:
                payload.pop("trip_topics", None)
            for lang in ("zh", "en"):
                bullets[lang][:1] = [line[lang]] if line else []
            if bullets["zh"]:
                changed += db.execute(
                    "UPDATE triage_items SET bullets_json=?,payload_json=? WHERE id=? AND status IN ('pending','snoozed')",
                    (json.dumps(bullets, ensure_ascii=False), json.dumps(payload), row["id"]),
                ).rowcount
                continue
        # Older unversioned flight receipts cannot be verified. Preserve the delivery audit.
        changed += db.execute(
            "UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL,missed=0 "
            "WHERE id=? AND status IN ('pending','snoozed')", (row["id"],),
        ).rowcount
    return changed


def itinerary_changed(db, pid, item_id):
    """A change to one traveler can also invalidate another member's meetup."""
    from . import trip_watch

    trip_watch.refresh_leg(db, pid, item_id)
    users = db.execute(
        "SELECT user_id FROM notification_holds WHERE project_id=? UNION "
        "SELECT user_id FROM triage_items WHERE status IN ('pending','snoozed') "
        "AND ((project_id=? AND kind IN ('trip_delivery','trip_change')) OR (kind='notification_digest' AND json_valid(payload_json) "
        "AND EXISTS(SELECT 1 FROM json_each(payload_json,'$.trip_topics') WHERE value GLOB ?)))",
        (pid, pid, f"trip:{pid}:*"),
    ).fetchall()
    for row in users:
        reconcile_notices(db, row["user_id"], project_id=pid)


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
        meeting_end = schedule.block_end(day, row["end_time"], tz)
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


def _notice_copy(db, user, event, kind):
    title_zh, title_en, body_zh, body_en = _COPY[kind]
    english = user["locale"] == "en"
    title, body = (title_en, body_en) if english else (title_zh, body_zh)
    local_time = event.due.strftime("%m-%d %H:%M UTC%z")
    body = f"{local_time} · {body}"
    if _meeting_overlap(db, user, event):
        body += " This overlaps a calendar commitment." if english else " 此时间与日程安排重叠。"
    return title, body, local_time


def _unknown_web_push(db, uid, subscription, tag, project_id):
    # A gateway timeout can leave a real wake-up in flight. Require both the
    # original opaque envelope and its own inconclusive transport receipt.
    return db.execute(
        "SELECT 1 FROM direct_notification_queue q JOIN notification_logs l "
        "ON l.queue_id=q.id AND l.user_id=q.user_id WHERE q.user_id=? AND q.subscription_id=? "
        "AND q.tag=? AND q.url=? AND q.delivered_at IS NULL AND q.client_id LIKE 'wp.%' "
        "AND l.provider='PWA Push' AND l.status='delivery_unknown' LIMIT 1",
        (uid, subscription, tag, f"/?trip_reminder={project_id}#trips"),
    ).fetchone() is not None


def confirm_push(db, uid, row, events):
    """Resolve only this device's unknown attempt after authenticated pickup, never resend."""
    key = next((key for key, _, sub in notify.recipients(db, uid)
                if "endpoint" in sub.keys() and sub["id"] == row["subscription_id"]), None)
    if not key or not db.execute(
        "UPDATE trip_notification_targets SET status='attempted' "
        "WHERE user_id=? AND target=? AND tag=? AND status='failed'", (uid, key, row["tag"]),
    ).rowcount:
        return False
    if db.execute("SELECT 1 FROM trip_notification_targets WHERE user_id=? AND tag=? AND status='failed'",
                  (uid, row["tag"])).fetchone():
        return False  # A different channel still needs attention.
    topics = {event.hold_topic for event in events}
    notices = db.execute(
        "SELECT id,payload_json FROM triage_items WHERE user_id=? AND project_id=? "
        "AND kind='trip_delivery' AND status IN ('pending','snoozed') AND json_valid(payload_json)",
        (uid, events[0].project_id),
    ).fetchall()
    return db.executemany(
        "UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL,missed=0 WHERE id=?",
        [(r["id"],) for r in notices if set(json.loads(r["payload_json"]).get("trip_topics", ())) == topics],
    ).rowcount > 0


def _narrow_pairs(db, user, tagged, now_ts):
    """Shrink a combined alert in place. Never create a claim, recipient or transport attempt."""
    uid = user["id"]
    pairs = db.execute(
        "SELECT rowid, * FROM trip_notification_targets WHERE user_id=? AND part_tags!='' "
        "AND expires_at>?", (uid, now_ts),
    ).fetchall()
    subscriptions = None
    for pair in pairs:
        if pair["tag"] in tagged or pair["tag"] in pair["part_tags"].split():
            continue
        # A stable tag includes the exact revision and instant. The same trip or airport alone
        # cannot identify a surviving event. Legacy deliveries have no such proof.
        live = [tag for tag in pair["part_tags"].split() if tag in tagged]
        if len(live) != 1:
            continue
        tag = live[0]
        event, = tagged[tag]
        if event.project_id != pair["project_id"] or event.item_id != pair["item_id"]:
            continue
        if pair["status"] != "pending":
            # Only update an existing, unread envelope. Do not initiate another send.
            if subscriptions is None:
                subscriptions = {key: sub["id"] for key, _, sub in notify.recipients(db, uid)
                                 if "endpoint" in sub.keys()}
            sub_id = subscriptions.get(pair["target"])
            if sub_id is None or (pair["status"] == "failed" and not _unknown_web_push(
                    db, uid, sub_id, pair["tag"], pair["project_id"])):
                continue
            title, body, _ = _notice_copy(db, user, event, event.kind)
            if not db.execute(
                "UPDATE direct_notification_queue SET tag=?,title=?,body=? WHERE user_id=? AND tag=? "
                "AND subscription_id=? AND delivered_at IS NULL AND url=?",
                (tag, title, body, uid, pair["tag"], sub_id, f"/?trip_reminder={event.project_id}#trips"),
            ).rowcount:
                continue
        # Preserve provenance. A reduced target must never release the original
        # claim, even if an already served sibling has since been pruned.
        db.execute("UPDATE trip_notification_targets SET tag=? WHERE rowid=?", (tag, pair["rowid"]))


def refresh_pairs(db, uid, now_ts):
    if db.execute("SELECT 1 FROM trip_notification_targets WHERE user_id=? AND part_tags!='' "
                  "AND expires_at>?", (uid, now_ts)).fetchone():
        user = _active_user(db, uid)
        if user:
            groups = _groups(db, user, datetime.fromtimestamp(now_ts, UTC))
            _narrow_pairs(db, user, _tagged_events(uid, groups), now_ts)


def current_push_events(db, user, stamp):
    """Index the live events once, even when several displayed copies need checking."""
    uid = user["id"]
    targets = {key: sub["id"] for key, _, sub in notify.recipients(db, uid) if "endpoint" in sub.keys()}
    sent = db.execute("SELECT target,tag,project_id,status FROM trip_notification_targets "
                      "WHERE user_id=? AND status!='pending' AND expires_at>?", (uid, stamp)).fetchall()
    if not sent or not targets:
        return {}
    events = _tagged_events(uid, _groups(db, user, datetime.fromtimestamp(stamp, UTC)))
    return {(targets[r["target"]], r["tag"], f"/?trip_reminder={r['project_id']}#trips"): events[r["tag"]]
            for r in sent if r["target"] in targets and r["tag"] in events
            and r["project_id"] == events[r["tag"]][0].project_id
            and (r["status"] == "attempted" or _unknown_web_push(
                db, uid, targets[r["target"]], r["tag"], r["project_id"]))}


def prune_direct_queue(db, user_id, client_id, now_ts):
    """Recheck time, itinerary revision, membership and subscription inside the pull transaction."""
    # A subscription can move its fallback queue to another device without being deleted.
    db.execute("""
        DELETE FROM direct_notification_queue AS q WHERE user_id=? AND client_id=? AND delivered_at IS NULL
        AND subscription_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM push_subscriptions s WHERE s.id=q.subscription_id AND s.user_id=q.user_id
            AND (s.endpoint=? OR s.direct_client_id=q.client_id))
    """, (user_id, client_id, f"{webpush.DIRECT_ENDPOINT_PREFIX}{client_id}"))
    refresh_pairs(db, user_id, now_ts)
    pending = db.execute(
        "SELECT id,subscription_id,tag,url FROM direct_notification_queue WHERE user_id=? AND client_id=? AND delivered_at IS NULL "
        "AND (tag LIKE 'orbit-trip-%' OR url LIKE '/?trip_reminder=%')",
        (user_id, client_id),
    ).fetchall()
    if not pending:
        return
    user = _active_user(db, user_id)
    valid = current_push_events(db, user, now_ts) if user else {}
    db.executemany("DELETE FROM direct_notification_queue WHERE id=? AND delivered_at IS NULL",
                   [(r["id"],) for r in pending if (r["subscription_id"], r["tag"], r["url"]) not in valid])
    return valid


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
        if previous:
            _narrow_pairs(db, user, tagged, int(now.timestamp()))
        if pending:
            db.executemany("DELETE FROM direct_notification_queue WHERE id=? AND tag=? AND delivered_at IS NULL",
                           [(r["id"], r["tag"]) for r in pending if r["tag"] not in tagged])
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
            parts = " ".join(_push_tag(user_id, [event]) for event in claimed) if len(claimed) > 1 else ""
            db.executemany(
                "INSERT INTO trip_notification_targets(user_id,project_id,item_id,tag,target,expires_at,part_tags) "
                "VALUES(?,?,?,?,?,?,?)",
                [(user_id, claimed[0].project_id, claimed[0].item_id, tag, target, expiry, parts) for target in targets],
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
        result = _send_target(uid, claimed, kind, current_time, tag)
        if result is None:
            return accepted
        accepted = result or accepted


def _send_target(uid, events, kind, current_time, tag):
    """Process one destination. Stop this tick on an empty queue or a rolled-back claim."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        target = db.execute(
            "SELECT target FROM trip_notification_targets WHERE user_id=? AND tag=? AND status='pending' "
            "ORDER BY rowid LIMIT 1", (uid, tag),
        ).fetchone()
        if not target:
            return None
        target = target[0]
        now = current_time()
        user = _current_delivery(db, uid, events, now)
        if not user:
            if len(events) > 1:
                # A different destination may still have an unconsumed push.
                refresh_pairs(db, uid, int(now.timestamp()))
            if len(events) == 1 and not db.execute(
                "SELECT 1 FROM trip_notification_targets WHERE user_id=? AND tag=? "
                "AND (status!='pending' OR part_tags!='')",
                (uid, tag),
            ).fetchone():
                db.executemany(
                    "DELETE FROM trip_notification_claims WHERE user_id=? AND item_id=? AND kind=? AND scheduled_at=?",
                    [(uid, *event.claim_key) for event in events],
                )
            db.execute("DELETE FROM trip_notification_targets WHERE user_id=? AND tag=?", (uid, tag))
            return None
        label = next((name for key, name, _ in notify.recipients(db, uid) if key == target), None)
        if label is None:
            db.execute("DELETE FROM trip_notification_targets WHERE user_id=? AND tag=? AND target=?",
                       (uid, tag, target))
            return False
        db.execute("UPDATE trip_notification_targets SET status='attempted' WHERE user_id=? AND tag=? AND target=?",
                   (uid, tag, target))
        title = _COPY[kind][int(user["locale"] == "en")]
        receipt = notify.unknown_receipt(db, uid, label, title, int(now.timestamp()))
        event = events[0]
        title_zh, title_en, *_ = _COPY[kind]
        title, body, local_time = _notice_copy(db, user, event, kind)

        def still_current():
            return _current_delivery(db, uid, events, current_time()) and db.execute(
                "SELECT 1 FROM trip_notification_targets WHERE user_id=? AND tag=? AND target=? AND status='attempted'",
                (uid, tag, target),
            ).fetchone()

        try:
            result = notify.dispatch_notification(
                db, user, title, body, tier="action", url=f"/?trip_reminder={event.project_id}#trips",
                tag=tag, now=current_time(), only_target=target, reserved_receipt=receipt,
                trip_hold=(event.hold_topic, int(min(e.expires for e in events).timestamp())),
                revalidate=still_current,
            )
            if result.get("held") and len(events) > 1:
                # A quiet-hours digest also needs independent proof for each part.
                prefs = notify.policy(db, uid)
                for other in events[1:]:
                    notify._hold(db, uid, user["home_timezone"], other.project_id, prefs["summary_only"],
                                 int(current_time().timestamp()), (other.hold_topic, int(other.expires.timestamp())))
        except Exception:
            # Only provider_window commits before external I/O. If preparation or
            # local enqueue failed, rollback restores the pending target. Do not
            # spin on it or report an external failure that never occurred.
            # Any committed external attempt already has its unknown receipt.
            # A concurrent worker may own the target as soon as rollback releases it.
            db.rollback()
            logger.error("Could not deliver scheduled trip reminder")
            return None
        db.execute("DELETE FROM notification_logs WHERE id=?", (receipt,))
        statuses = [r["status"] for r in result.get("results", [])]
        if not result.get("cancelled") and not result.get("held") and (
            (not result["dispatched"] and (not statuses or any(status != "expired" for status in statuses)))
            or any(status.endswith("_error") or status in ("failed", "delivery_unknown") for status in statuses)
        ) and still_current():
            if not db.execute("SELECT 1 FROM trip_notification_targets WHERE user_id=? AND tag=? AND status='failed'",
                              (uid, tag)).fetchone():
                _failed_delivery(db, uid, events, title_zh, title_en, local_time)
            db.execute("UPDATE trip_notification_targets SET status='failed' WHERE user_id=? AND tag=? AND target=?",
                       (uid, tag, target))
        return any(status in ("accepted", "delivered_webhook", "delivered_webpush", "delivered_direct", "device_fetched")
                   for status in statuses) if statuses else bool(result["dispatched"])


def _failed_delivery(db, uid, events, zh, en, local_time):
    # An external timeout does not prove non-delivery. Leave one in-app receipt instead of repeating fan-out.
    project_id = events[0].project_id
    if db.execute("SELECT 1 FROM project_members WHERE user_id=? AND project_id=?", (uid, project_id)).fetchone():
        seed.add_triage(db, uid, "briefing", "roam", "trip_delivery",
                        f"{zh} · {local_time} 部分通知未确认送达，请检查通知渠道。",
                        f"{en} · {local_time}. Delivery unconfirmed. Check notification channels.",
                        payload={"trip_topics": [event.hold_topic for event in events]}, pid=project_id)

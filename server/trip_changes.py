"""Optimistic trip editing and private, per-traveler checks after a booking changes."""

import hashlib
import json
import time
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import ledger, schedule, seed, travel, trip_status


def version(*fields):
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def project_version(row):
    return version(
        *(
            row[k]
            for k in (
                "id",
                "name_zh",
                "name_en",
                "destination_zh",
                "destination_en",
                "start_date",
                "end_date",
                "timezone",
                "status",
            )
        )
    )


def item_version(item, project):
    return version(dict(item), project["start_date"], project["timezone"])


def transit_version(item, project):
    """Keep a leg's revision stable when an earlier booking shifts the trip's day numbers."""
    fields = dict(item)
    day = fields.pop("day_index")
    start = project["start_date"]
    try:
        departure = (date.fromisoformat(start) + timedelta(days=day - 1)).isoformat() if start and day > 0 else (start, day)
    except (ValueError, OverflowError):
        departure = (start, day)
    return version(fields, departure, project["timezone"])


def matches_transit_version(revision, item, project):
    """Accept stored watch revisions from before transit_version, never a different departure date."""
    if not revision or item is None:
        return False
    if revision in (transit_version(item, project), item_version(item, project)):
        return True
    # Older receipts hashed the relative day and project start. Try the previous anchors
    # of an expanded trip, keeping all ticket fields and its absolute date unchanged.
    fields = dict(item)
    day = fields["day_index"]
    try:
        start = date.fromisoformat(project["start_date"])
        for previous in range(1, min(day, 61)):
            fields["day_index"] = previous
            if item["end_day"] > 0:
                fields["end_day"] = item["end_day"] - (day - previous)
            anchor = (start + timedelta(days=day - previous)).isoformat()
            if revision == version(fields, anchor, project["timezone"]):
                return True
    except (ValueError, OverflowError):
        return False
    return False


def _onward_items(db, project, item_id, departure):
    """Compare actual instants. Crossing the date line can mean an earlier local day."""
    if not departure:
        return []
    upcoming = []
    first_day = date.fromisoformat(project["start_date"])
    for leg in db.execute(
        "SELECT * FROM trip_items WHERE project_id=? AND id!=? AND kind IN "
        "('activity','transit') AND day_index>0 ORDER BY id", (project["id"], item_id),
    ):
        day = first_day + timedelta(days=leg["day_index"] - 1)
        origin = trip_status.transit_zones(leg)[0] if leg["kind"] == "transit" else leg["origin_tz"]
        when = trip_status.scheduled_local(day, leg["start_time"], origin or leg["dest_tz"] or project["timezone"])
        if when and when.astimezone(UTC) > departure.astimezone(UTC):
            upcoming.append((when.astimezone(UTC), dict(leg)))
    return sorted(upcoming, key=lambda pair: pair[0])


def supersede_alerts(db, pid, item_id):
    db.execute(
        "UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL,missed=0 "
        "WHERE project_id=? AND kind='trip_change' "
        "AND status IN ('pending','snoozed') AND json_extract(payload_json,'$.item_id')=?",
        (pid, item_id),
    )


def _expiry(project, item, arrival):
    """Keep a change through the last local travel day, even across the date line."""
    if arrival:
        end = arrival
    else:
        origin, destination = trip_status.transit_zones(item)
        try:
            day = (date.fromisoformat(project["start_date"]) + timedelta(days=item["day_index"] - 1 + item["day_offset"])
                   if item["day_index"] > 0 else date.fromisoformat(project["end_date"]))
        except (ValueError, TypeError, OverflowError):
            return None
        end = trip_status.scheduled_local(day, "12:00", destination or origin or project["timezone"])
        if not end:
            return None
    return int((end.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp())


def after_delete(db, item):
    """Use the same invalidation for a trip editor, a confirmed chat action and its undo."""
    from . import trip_notifications

    if item["kind"] == "transit":
        supersede_alerts(db, item["project_id"], item["id"])
        trip_notifications.itinerary_changed(db, item["project_id"], item["id"])
    elif item["kind"] == "activity":
        reconcile_changes(db, project_id=item["project_id"])


def after_edit(db, previous, project):
    """Do not send external messages or disclose one person's conflicts to another."""
    from . import trip_notifications

    if previous["kind"] == "activity":
        reconcile_changes(db, project_id=project["id"])
    if previous["kind"] != "transit":
        return
    pid = project["id"]
    trip_notifications.itinerary_changed(db, pid, previous["id"])
    item = db.execute("SELECT * FROM trip_items WHERE id=?", (previous["id"],)).fetchone()
    current = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    old_departure, old_arrival = trip_status.scheduled_transit(project, previous)
    departure, arrival = trip_status.scheduled_transit(current, item)
    old_people, people = [set(travel.parse_travelers_json(row["travelers_json"])) for row in (previous, item)]
    def route(row):
        # A change of station matters even if the train number and times stayed the same.
        route_id = (("rail", row["title_zh"], row["title_en"]) if trip_status.is_rail(row)
                    else travel.infer_transit_codes(row["title_zh"], row["title_en"], row["meta_zh"], row["code_badge"]))
        return row["code_badge"], trip_status.transit_zones(row), route_id

    if (old_departure, old_arrival, old_people, route(previous)) == (departure, arrival, people, route(item)):
        return
    supersede_alerts(db, pid, item["id"])
    if current["status"].lower() in trip_status.INACTIVE_STATUSES:
        return
    now = time.time()
    previous_expiry = _expiry(project, previous, old_arrival)
    expiry = _expiry(current, item, arrival)
    upcoming = _onward_items(db, current, item["id"], departure)
    settlements = {}
    for member in db.execute(
        "SELECT u.id,u.username,u.home_timezone FROM users u JOIN project_members p ON "
        "u.id=p.user_id WHERE p.project_id=? AND u.is_active=1",
        (pid,),
    ):
        user, uid = travel.normalize_traveler_id(member["username"]), member["id"]
        if people and old_people and user not in people | old_people:
            continue
        removed = bool(people and user not in people)
        until = previous_expiry if removed else expiry
        if until is not None and until <= now:
            continue
        payload = {"item_id": item["id"]}
        if removed:
            # Do not disclose the replacement passenger's new booking (including its date and code).
            badge = previous["code_badge"]
            payload.update(removed=True, expires_at=until)
            zh = ["此段已移出你的行程，请核对新的安排。"]
            en = ["This leg is no longer on your track. Check your revised plans."]
        else:
            badge = item["code_badge"]
            payload["show_arrival"] = arrival != old_arrival
            zh, en = _details(db, current, item, member, departure, arrival, upcoming, payload, settlements)
        seed.add_triage(
            db,
            uid,
            "briefing",
            "roam",
            "trip_change",
            f"交通变更 · {badge}",
            f"Transit change · {badge}",
            zh,
            en,
            payload=payload,
            pid=pid,
        )


def _calendar_overlap(db, uid, home, departure, arrival):
    if not (departure and arrival):
        return False
    zone = ZoneInfo(home)
    start_day = departure.astimezone(zone).date().isoformat()
    end_day = arrival.astimezone(zone).date().isoformat()
    for block in db.execute(
        "SELECT date,start_time,end_time FROM schedule_blocks WHERE user_id=? AND track='human' AND date BETWEEN ? AND ?",
        (uid, start_day, end_day),
    ):
        day = date.fromisoformat(block["date"])
        start = trip_status.scheduled_local(day, block["start_time"], home)
        end = schedule.block_end(day, block["end_time"], home)
        if (start and end and start.astimezone(UTC) < arrival.astimezone(UTC)
                and end.astimezone(UTC) > departure.astimezone(UTC)):
            return True
    return False


def _document_expiring(db, uid, current, user, home):
    expiry = db.execute(
        "SELECT min(expiry_date) FROM life_vault WHERE user_id=? AND kind='document' AND expiry_date!=''", (uid,),
    ).fetchone()[0]
    if not expiry:
        return False
    window = trip_status.personal_window(db, current, user, home)
    end = window.last_date.isoformat() if window else current["end_date"]
    return bool(end and expiry <= end)


def _unsettled_members(db, book, uid):
    members = ledger.active_participants(db, book["id"])
    entries = list(db.execute("SELECT * FROM ledger_entries WHERE ledger_id=? ORDER BY spent_date DESC,id DESC",
                              (book["id"],)))
    summary = ledger.summarize_ledger(book, members, entries, viewer_uid=uid, preview_limit=0)
    keys = {key for pair in summary["settlements"] for key in (pair["from_key"], pair["to_key"])}
    return {p["user_id"] for p in members if p["member_key"] in keys}


def _details(db, current, item, member, departure, arrival, upcoming, payload, settlements):
    pid, uid = current["id"], member["id"]
    user = travel.normalize_traveler_id(member["username"])
    onward = [(when, leg) for when, leg in upcoming if travel.item_applies_to_traveler(leg, user)]
    home = member["home_timezone"]
    overlap = _calendar_overlap(db, uid, home, departure, arrival)
    expiring = _document_expiring(db, uid, current, user, home)
    book = db.execute("SELECT * FROM ledgers WHERE project_id=?", (pid,)).fetchone()
    # Entry edits, undo and roster changes all stamp the ledger within the same transaction.
    # Keep private fields out of the receipt and only read the entry history when a check changes.
    stamp = (book["id"], book["history_stamp"], book["members_version"],
             book["base_currency"], book["purpose"]) if book else None
    revision = version(transit_version(item, current), home, current["end_date"], overlap, expiring, stamp,
                       [(when.isoformat(), leg["kind"], leg["title_zh"], leg["title_en"]) for when, leg in onward])
    if payload.get("itinerary") == revision:
        return None
    payload["itinerary"] = revision
    show_arrival = payload.get("show_arrival", True)
    zh, en = [], []
    if departure:
        zh.append(f"计划出发 {departure:%Y-%m-%d %H:%M %Z}，请核对出发及接驳时间。")
        en.append(f"Scheduled for {departure:%Y-%m-%d %H:%M %Z}. Recheck your transfers.")
    if arrival:
        if show_arrival:
            zh.append(f"计划到达 {arrival:%Y-%m-%d %H:%M %Z}。")
            en.append(f"Scheduled arrival {arrival:%Y-%m-%d %H:%M %Z}.")
        if onward and onward[0][0] < arrival.astimezone(UTC) + timedelta(hours=1):
            next_leg = onward[0][1]
            zh.append(f"与「{next_leg['title_zh']}」间隔不足一小时或冲突，请重新确认。")
            en.append(
                f"Your next stop ({next_leg['title_en']}) overlaps or is less than an hour after arrival."
            )
    if overlap:
        zh.append("与你的日程冲突，尚未移动日程或通知他人。")
        en.append("Your calendar overlaps. No appointments were moved or messages sent.")
    if expiring:
        zh.append("个人证照库中有证件将在行程结束前到期，请核对有效期。")
        en.append("A document in your private vault expires before the trip ends. Check its validity.")
    if departure and not any(leg["kind"] == "transit" for _, leg in onward):
        zh.append("这是你最后一段已登记的交通，请确认返程是否完整。")
        en.append("This is your last recorded leg. Check your return journey.")
    if book:
        if pid not in settlements:
            settlements[pid] = _unsettled_members(db, book, uid)
        if uid in settlements[pid]:
            zh.append("同行账本有与你相关的待结算款项，请核对改签费用和退款。")
            en.append("You have unsettled trip expenses. Check change fees and refunds.")
    if not zh:
        zh.append("时间待核实，请核对订单。")
        en.append("Time unconfirmed. Check your booking.")
    return zh, en


def reconcile_changes(db, uid=None, *, project_id=None):
    """Refresh still-actionable personal changes in place, preserving snoozes and past decisions."""
    filters, params = [], []
    if uid is not None:
        filters.append("t.user_id=?")
        params.append(uid)
    if project_id is not None:
        filters.append("t.project_id=?")
        params.append(project_id)
    if not filters:
        return 0
    rows = db.execute(
        "SELECT t.id,t.user_id,t.project_id,t.payload_json,u.username,u.home_timezone,m.user_id AS member_id "
        "FROM triage_items t JOIN users u ON u.id=t.user_id LEFT JOIN project_members m "
        "ON m.project_id=t.project_id AND m.user_id=t.user_id AND u.is_active=1 "
        "WHERE t.kind='trip_change' AND t.status IN ('pending','snoozed') AND " + " AND ".join(filters),
        params,
    ).fetchall()
    now, changed = time.time(), 0
    settlements = {}
    for row in rows:
        payload = json.loads(row["payload_json"])
        project = db.execute("SELECT * FROM projects WHERE id=?", (row["project_id"],)).fetchone()
        item = db.execute("SELECT * FROM trip_items WHERE id=? AND project_id=? AND kind='transit'",
                          (payload.get("item_id"), row["project_id"])).fetchone()
        active = row["member_id"] and item and project and project["status"].lower() not in trip_status.INACTIVE_STATUSES
        if active:
            assigned = travel.item_applies_to_traveler(dict(item), row["username"])
            if payload.get("removed"):
                # A removal only concerns the original leg. Never use the new passenger's schedule.
                if not assigned and (payload.get("expires_at") is None or payload["expires_at"] > now):
                    continue
                active = False
            elif assigned:
                departure, arrival = trip_status.scheduled_transit(project, item)
                expiry = _expiry(project, item, arrival)
                active = expiry is None or expiry > now
            else:
                active = False
        if active:
            upcoming = _onward_items(db, project, item["id"], departure)
            member = {"id": row["user_id"], "username": row["username"], "home_timezone": row["home_timezone"]}
            details = _details(db, project, item, member, departure, arrival, upcoming, payload, settlements)
            if details:
                badge = item["code_badge"]
                changed += db.execute(
                    "UPDATE triage_items SET title_zh=?,title_en=?,bullets_json=?,payload_json=? "
                    "WHERE id=? AND status IN ('pending','snoozed')",
                    (f"交通变更 · {badge}", f"Transit change · {badge}",
                     json.dumps({"zh": details[0], "en": details[1]}, ensure_ascii=False),
                     json.dumps(payload), row["id"]),
                ).rowcount
            continue
        changed += db.execute("UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL,missed=0 "
                              "WHERE id=? AND status IN ('pending','snoozed')", (row["id"],)).rowcount
    return changed

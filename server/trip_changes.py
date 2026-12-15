"""Optimistic trip editing and private, per-traveler checks after a booking changes."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import ledger, seed, travel, trip_status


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


def supersede_alerts(db, pid, item_id):
    db.execute(
        "UPDATE triage_items SET status='dismissed' WHERE project_id=? AND kind='trip_change' "
        "AND status IN ('pending','snoozed') AND json_extract(payload_json,'$.item_id')=?",
        (pid, item_id),
    )


def after_edit(db, previous, project):
    """Do not send external messages or disclose one person's conflicts to another."""
    if previous["kind"] != "transit":
        return
    pid = project["id"]
    item = db.execute("SELECT * FROM trip_items WHERE id=?", (previous["id"],)).fetchone()
    current = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    old_departure, old_arrival = trip_status.scheduled_transit(project, previous)
    departure, arrival = trip_status.scheduled_transit(current, item)
    old_people, people = [set(travel.parse_travelers_json(row["travelers_json"])) for row in (previous, item)]
    if (old_departure, old_arrival, old_people, previous["code_badge"]) == (
        departure,
        arrival,
        people,
        item["code_badge"],
    ):
        return
    supersede_alerts(db, pid, item["id"])
    for member in db.execute(
        "SELECT u.id,u.username,u.home_timezone FROM users u JOIN project_members p ON "
        "u.id=p.user_id WHERE p.project_id=?",
        (pid,),
    ):
        user, uid = member["username"], member["id"]
        if people and old_people and user not in people | old_people:
            continue
        removed = bool(people and user not in people)
        zh, en = [], []
        if removed:
            zh.append("此段已移出你的行程，请核对新的安排。")
            en.append("This leg is no longer on your track. Check your revised plans.")
        else:
            if departure:
                zh.append(f"计划出发 {departure:%Y-%m-%d %H:%M %Z}，请核对出发及接驳时间。")
                en.append(f"Scheduled for {departure:%Y-%m-%d %H:%M %Z}. Recheck your transfers.")
            if arrival:
                if arrival != old_arrival:
                    zh.append(f"计划到达 {arrival:%Y-%m-%d %H:%M %Z}。")
                    en.append(f"Scheduled arrival {arrival:%Y-%m-%d %H:%M %Z}.")
                upcoming = db.execute(
                    "SELECT * FROM trip_items WHERE project_id=? AND id!=? AND kind IN "
                    "('activity','transit') AND day_index>=? ORDER BY day_index,start_time",
                    (pid, item["id"], item["day_index"]),
                )
                for next_leg in upcoming:
                    names = travel.parse_travelers_json(next_leg["travelers_json"])
                    if names and user not in names:
                        continue
                    day = date.fromisoformat(current["start_date"]) + timedelta(days=next_leg["day_index"] - 1)
                    next_at = trip_status.scheduled_local(
                        day,
                        next_leg["start_time"],
                        next_leg["origin_tz"] or next_leg["dest_tz"] or current["timezone"],
                    )
                    if next_at and departure and departure < next_at < arrival + timedelta(hours=1):
                        zh.append(f"与「{next_leg['title_zh']}」间隔不足一小时或冲突，请重新确认。")
                        en.append(
                            f"Your next stop ({next_leg['title_en']}) overlaps or is less than an hour after arrival."
                        )
                        break
            if departure and arrival:
                zone = ZoneInfo(member["home_timezone"])
                start, end = departure.astimezone(zone), arrival.astimezone(zone)
                blocks = db.execute(
                    "SELECT * FROM schedule_blocks WHERE user_id=? AND track='human' AND date BETWEEN ? AND ?",
                    (uid, start.date().isoformat(), end.date().isoformat()),
                )
                for block in blocks:
                    day = date.fromisoformat(block["date"])
                    a, b = [
                        trip_status.scheduled_local(day, block[field], zone.key)
                        for field in ("start_time", "end_time")
                    ]
                    if (
                        a
                        and b
                        and a.astimezone(UTC) < end.astimezone(UTC)
                        and b.astimezone(UTC) > start.astimezone(UTC)
                    ):
                        zh.append("与你的日程冲突，尚未移动日程或通知他人。")
                        en.append("Your calendar overlaps. No appointments were moved or messages sent.")
                        break
            home = member["home_timezone"]
            window = trip_status.personal_window(db, current, user, home)
            end = window.last_date.isoformat() if window else current["end_date"]
            if (
                end
                and db.execute(
                    "SELECT 1 FROM life_vault WHERE user_id=? AND kind='document' AND expiry_date!='' AND expiry_date<=?",
                    (uid, end),
                ).fetchone()
            ):
                zh.append("个人证照库中有证件将在行程结束前到期，请核对有效期。")
                en.append("A document in your private vault expires before the trip ends. Check its validity.")
            if departure and not any(
                (next_time := trip_status.scheduled_transit(current, r)[0]) and next_time > departure
                for r in db.execute(
                    "SELECT * FROM trip_items WHERE project_id=? AND kind='transit' AND id!=?",
                    (pid, item["id"]),
                )
                if travel.item_applies_to_traveler(dict(r), user)
            ):
                zh.append("这是你最后一段已登记的交通，请确认返程是否完整。")
                en.append("This is your last recorded leg. Check your return journey.")
            book = db.execute("SELECT * FROM ledgers WHERE project_id=?", (pid,)).fetchone()
            if book:
                members = list(db.execute("SELECT * FROM ledger_participants WHERE ledger_id=?", (book["id"],)))
                entries = list(db.execute("SELECT * FROM ledger_entries WHERE ledger_id=?", (book["id"],)))
                summary = ledger.summarize_ledger(
                    book,
                    members,
                    entries,
                    viewer_uid=uid,
                    today_str=datetime.now(ZoneInfo(home)).date().isoformat(),
                )
                if any(user in (pair["from_key"], pair["to_key"]) for pair in summary["settlements"]):
                    zh.append("同行账本有与你相关的待结算款项，请核对改签费用和退款。")
                    en.append("You have unsettled trip expenses. Check change fees and refunds.")
        if not zh:
            zh.append("时间待核实，请核对订单。")
            en.append("Time unconfirmed. Check your booking.")
        seed.add_triage(
            db,
            uid,
            "briefing",
            "roam",
            "trip_change",
            f"交通变更 · {item['code_badge']}",
            f"Transit change · {item['code_badge']}",
            zh,
            en,
            payload={"item_id": item["id"]},
            pid=pid,
        )

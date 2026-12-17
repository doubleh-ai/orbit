"""Member-only replies. A sender can never read the host's card or private calendar."""
from datetime import UTC, date, datetime
import hmac
import json
import secrets
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from . import followups, google_link, life_calendar, schedule, seed, triage_schedule


def record(db, grant, tid, proposal, message_id):
    if proposal.kind != "schedule" or not grant["allow_view_schedule"]:
        return
    # Only called for a new, authenticated member proposal, never on replay or a public link.
    db.execute(
        "INSERT INTO meeting_receipts(triage_id,ref,sender_id,message_id,grant_version,title,sender_zone) "
        "VALUES (?,?,?,?,?,?,?)",
        (tid, secrets.token_hex(16), grant["grantee_user_id"], message_id, life_calendar.delegation_version(grant),
         proposal.title, proposal.proposer_tz),
    )


_QUERY = """
SELECT r.*, g.*, t.status AS decision, t.payload_json,
       h.username, h.display_name, h.home_timezone AS host_zone, u.username AS sender, u.display_name AS sender_name, u.home_timezone AS current_zone,
       m.meta_json, m.project_id,
       b.date AS confirmed_day, b.start_time AS confirmed_start, b.end_time AS confirmed_end,
       mine.date AS mine_day, mine.start_time AS mine_start, mine.end_time AS mine_end
FROM meeting_receipts r
JOIN triage_items t ON t.id=r.triage_id AND t.kind='delegated_schedule'
JOIN users h ON h.id=t.user_id AND h.is_active=1
JOIN users u ON u.id=r.sender_id AND u.is_active=1
JOIN user_delegation_grants g ON g.host_user_id=h.id AND g.grantee_user_id=u.id
LEFT JOIN agent_messages m ON m.id=r.message_id AND m.user_id=u.id AND m.sender_kind='agent'
LEFT JOIN schedule_blocks b ON b.id=r.host_block AND b.user_id=h.id
LEFT JOIN schedule_blocks mine ON mine.id=r.own_block AND mine.user_id=u.id
WHERE r.superseded_by IS NULL AND g.allow_propose=1 AND g.allow_view_schedule=1
"""


def _visible(db, row):
    if not row or life_calendar.delegation_version(row) != row["grant_version"]:
        return False
    return not row["message_id"] or bool(row["meta_json"] and followups.readable_chat(db, row["sender_id"], row))


def incoming(db, host_id):
    cards = {}
    for row in db.execute(_QUERY + " AND h.id=? AND t.status='pending'", (host_id,)):
        if not _visible(db, row):
            continue
        payload = json.loads(row["payload_json"])
        card = {key: payload[key] for key in ("date", "start", "end", "timezone", "note")}
        card.update(ref=row["decision_ref"] or row["ref"], username=row["sender"], title=row["title"])
        if card["timezone"] != row["sender_zone"] and (times := _time(row)):
            day, start, end = times[2]
            card["peer"] = dict(date=day, start=start, end=end, timezone=row["sender_zone"])
        cards[row["triage_id"]] = card
    return cards


def check_reply(db, host_id, item_id, ref):
    row = db.execute(_QUERY + " AND h.id=? AND r.triage_id=? AND COALESCE(r.decision_ref,r.ref)=?", (host_id, item_id, ref)).fetchone()
    if not _visible(db, row):
        raise HTTPException(409, "delegation_changed")


def _time(row):
    payload = json.loads(row["payload_json"])
    host = (payload["date"], payload["start"], payload["end"])
    zone = payload["timezone"]
    window = schedule.shared_time_window(date.fromisoformat(host[0]), host[1], host[2], zone, row["sender_zone"])
    if not window:
        return None
    return host, zone, (window[0].isoformat(), window[1], window[2])


def _receipt(row, local_now):
    times = _time(row)
    if not times:
        return None
    host, zone, own = times
    day, start, end = own
    item = dict(ref=row["ref"], username=row["username"], title=row["title"], message_id=row["message_id"],
                date=day, start=start, end=end, timezone=row["sender_zone"],
                peer=dict(date=host[0], start=host[1], end=host[2], timezone=zone))
    if row["mine_day"]:
        item["mine"] = {"id": row["own_block"], "date": row["mine_day"]}
        item["moved"] = own != (row["mine_day"], row["mine_start"], row["mine_end"])
    elif row["own_block"]:
        item["removed"] = True

    # Snooze, dismissal, a private-only approval and no response are indistinguishable.
    # No replacement time, reason, block id or other host detail leaves this boundary.
    if row["reply"] == "withdrawn":
        status = "withdrawn"
    elif row["reply"] == "declined" and row["decision"] == "dismissed":
        status = "reschedule" if row["request_change"] else "declined"
    elif row["reply"] == "accepted" and row["decision"] == "approved":
        status = "accepted" if (zone == row["host_zone"] and host == (
            row["confirmed_day"], row["confirmed_start"], row["confirmed_end"])) else "changed"
    else:
        status = "waiting"
    original_now = local_now.astimezone(ZoneInfo(row["sender_zone"]))
    if status in ("accepted", "waiting") and (day, start) <= (original_now.date().isoformat(), original_now.strftime("%H:%M")):
        status = "past"
    elif status == "accepted" and not row["own_block"] and row["current_zone"] != row["sender_zone"]:
        status = "zone_changed"
    if status in ("waiting", "reschedule") and zone == row["host_zone"] and row["current_zone"] == row["sender_zone"]:
        item["can_replace"] = True
    return {**item, "status": status}


def outgoing(db, uid, local_now):
    rows = db.execute(_QUERY + " AND r.sender_id=? ORDER BY r.triage_id DESC LIMIT 60", (uid,))
    return [item for r in rows if _visible(db, r) and (item := _receipt(r, local_now))]


def _for_sender(db, uid, ref):
    row = db.execute(_QUERY + " AND r.sender_id=? AND r.ref=?", (uid, ref)).fetchone()
    if not _visible(db, row):
        raise HTTPException(404, "meeting_unavailable")
    return row


def reply_result(db, uid, tid, ref, action, change):
    """A read after a broken connection must never retry the original decision."""
    row = db.execute(_QUERY + " AND h.id=? AND t.id=?", (uid, tid)).fetchone()
    if not _visible(db, row):
        raise HTTPException(404, "meeting_unavailable")
    if (row["decision_ref"] or row["ref"]) != ref or change != bool(row["request_change"]):
        raise HTTPException(409, "meeting_changed")
    if action == "approve" and row["reply"] == "accepted" and row["confirmed_day"]:
        return dict(status="approved", block_id=row["host_block"], date=row["confirmed_day"],
                    start=row["confirmed_start"], end=row["confirmed_end"])
    if action == "dismiss" and row["reply"] == "declined" and row["decision"] == "dismissed":
        archived = db.execute("SELECT MAX(id) FROM trash_items WHERE user_id=? AND entity_kind='triage_item' "
                              "AND original_id=?", (uid, str(tid))).fetchone()[0]
        return dict(status="dismissed", trash_id=archived)
    raise HTTPException(409, "meeting_changed")


def _reschedulable(row, now):
    if row["reply"] and not (row["reply"] == "declined" and row["request_change"]):
        raise HTTPException(409, "meeting_changed")
    payload = json.loads(row["payload_json"])
    if row["current_zone"] != row["sender_zone"] or payload["timezone"] != row["host_zone"]:
        raise HTTPException(409, "calendar_changed")
    if not (_receipt(row, now) or {}).get("can_replace"):
        raise HTTPException(409, "meeting_changed")
    return payload


def _version(db, row, day, utc_start):
    # Only public responses invalidate a selection. Ignore private deferrals/undo.
    revision = [row["ref"], day, utc_start, row["display_name"], row["grant_version"],
                row["request_change"], row["decision_ref"] if row["request_change"] else None,
                google_link.busy_revision(db, row["sender_id"])]
    key = db.execute("SELECT value FROM system_settings WHERE key='meeting_option_secret'").fetchone()[0]
    return hmac.digest(key.encode(), json.dumps(revision).encode(), "sha256").hex()


def options(db, uid, ref, day=None):
    """Offer only shared windows. Never inspect the recipient's unshared calendars."""
    row = _for_sender(db, uid, ref)
    now = datetime.now(UTC)
    payload = _reschedulable(row, now)
    host_zone, home = row["host_zone"], row["current_zone"]
    today = now.astimezone(ZoneInfo(host_zone)).date().isoformat()
    day = day if day is not None else max(today, payload["date"])
    if not triage_schedule.valid_day(day):
        raise HTTPException(422, "invalid_day")
    user = {"id": uid, "home_timezone": home}
    host = {"id": row["host_user_id"], "home_timezone": host_zone}
    start, end = schedule.minutes(payload["start"]), schedule.minutes(payload["end"])
    length = end - start
    if length <= 0:
        raise HTTPException(409, "meeting_changed")
    slots, unchecked = [], set()
    # Keep the recipient's local time for a new date. On the original day skip
    # the entire old interval, even if the recipient privately dismissed it.
    pivot = end if day == payload["date"] else start
    for lo, hi in ((pivot, max(end, 20 * 60 + 30)), (min(8 * 60, start), start)):
        if hi - lo < length or len(slots) >= 3:
            continue
        fresh = life_calendar.candidates(
            db, user, host, row, date.fromisoformat(day), host_zone,
            schedule.clock(lo), schedule.clock(hi), length, now, unchecked_days=unchecked,
        )
        if fresh is None:
            raise HTTPException(409, "delegation_changed")
        slots.extend(life_calendar.proposal_slot(slot, home, host_zone) for slot in fresh[:3-len(slots)])
    for slot in slots:
        slot["version"] = _version(db, row, day, slot["utc_start"])
    return dict(day=day, today=today, home_zone=home, peer_zone=host_zone,
                slots=slots, unchecked=sorted(d.isoformat() for d in unchecked))


def replace(db, uid, ref, body, create):
    """Within one write transaction, rotate the card as well as its reference."""
    prior = db.execute("SELECT superseded_by, replacement_key FROM meeting_receipts WHERE sender_id=? AND ref=?",
                       (uid, ref)).fetchone()
    key = f"{body.version}:{body.utc_start}:{body.day}"
    if prior and prior["superseded_by"]:
        current = db.execute(_QUERY + " AND r.sender_id=? AND t.id=?", (uid, prior["superseded_by"])).fetchone()
        if not _visible(db, current) or key != prior["replacement_key"]:
            raise HTTPException(409, "meeting_changed")
        return {"ref": current["ref"]}

    row = _for_sender(db, uid, ref)
    now = datetime.now(UTC)
    payload = _reschedulable(row, now)
    if not hmac.compare_digest(_version(db, row, body.day, body.utc_start), body.version):
        raise HTTPException(409, "meeting_changed")
    # Neighbouring edits can reorder suggestions. Only recheck the signed interval.
    host_zone, home = row["host_zone"], row["current_zone"]
    start = datetime.fromtimestamp(body.utc_start, ZoneInfo(host_zone)).strftime("%H:%M")
    length = schedule.minutes(payload["end"]) - schedule.minutes(payload["start"])
    selected = life_calendar.candidates(
        db, {"id": uid, "home_timezone": home}, {"id": row["host_user_id"], "home_timezone": host_zone},
        row, date.fromisoformat(body.day), host_zone, start, schedule.clock(schedule.minutes(start) + length), length, now,
    )
    if not selected or selected[0][0].timestamp() != body.utc_start:
        raise HTTPException(409, "slot_changed")
    slot = life_calendar.proposal_slot(selected[0], home, host_zone)

    # Bind the new card to the original chat. Old clients must not be able to
    # approve the new time with an old triage id, or revive a superseded card.
    db.execute("UPDATE meeting_receipts SET message_id=NULL WHERE triage_id=?", (row["triage_id"],))
    tid = create(row, payload, slot)
    db.execute("UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL,missed=0 "
               "WHERE id=? AND status IN ('pending','snoozed')", (row["triage_id"],))
    db.execute("UPDATE meeting_receipts SET reply='withdrawn',superseded_by=?,replacement_key=? WHERE triage_id=?",
               (tid, key, row["triage_id"]))
    return {"ref": db.execute("SELECT ref FROM meeting_receipts WHERE triage_id=?", (tid,)).fetchone()[0]}


def withdraw(db, uid, ref):
    row = _for_sender(db, uid, ref)
    if row["reply"] == "withdrawn":
        return
    if row["reply"] in ("accepted", "declined") and not row["request_change"]:
        raise HTTPException(409, "meeting_changed")
    # A private save, if any, belongs to the recipient. Only retire the open request.
    db.execute("UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL,missed=0 "
               "WHERE id=? AND user_id=? AND status IN ('pending','snoozed')",
               (row["triage_id"], row["host_user_id"]))
    db.execute("UPDATE meeting_receipts SET reply='withdrawn' WHERE ref=?", (ref,))


def add_to_calendar(db, uid, ref):
    """Inside BEGIN IMMEDIATE. Only a sender's explicit second action writes their calendar."""
    row = _for_sender(db, uid, ref)
    now = schedule._local_now(db, uid)
    item = _receipt(row, now)
    if not item:
        raise HTTPException(409, "meeting_changed")
    if item.get("mine"):
        return item["mine"]
    # Deleting a copy is intentional. A late retry must never resurrect it.
    if item.get("removed") or item["status"] != "accepted":
        raise HTTPException(409, "meeting_changed")
    day, start, end = item["date"], item["start"], item["end"]
    user = {"id": uid, "home_timezone": item["timezone"]}
    problem = (triage_schedule.window_problem(db, user, day, start, end)
               or schedule.placement_error(db, uid, day, start, end, focus=False, local_now=now))
    if problem:
        raise HTTPException(409, problem)
    title = item["title"]
    bid = seed.add_block(db, uid, day, start, end, title, title, "human", "meeting", source="meeting")
    schedule.recompute_conflicts(db, uid, day)
    db.execute("UPDATE meeting_receipts SET own_block=? WHERE ref=?", (bid, ref))
    return {"id": bid, "date": day}

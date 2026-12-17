"""On-demand recovery of multi-leg legacy bookings; no external OCR, credentials, or network."""

import hashlib
import json
import re
from collections import defaultdict
from datetime import date, timedelta

from . import agent_brain, trip_document_links as links, trip_hub, trip_status

_DATE = re.compile(r"(?<!\d)(?:(\d{4})[-/.年])?(\d{1,2})[-/.月](\d{1,2})(?!\d)")
_HEADER = re.compile(r"\s*(?:departure(?: date)?|出发(?:日期)?|起飞(?:日期)?)?\s*[:：]?\s*[\d年月日号/ .-]+\s*", re.I)


def _dates_in_text(text, codes, trip_start):
    """Only associate a date on its segment line or under an explicit date heading."""
    dates = defaultdict(set)
    carried = None
    for line in text[:16000].splitlines():
        found = trip_hub._flight_numbers(line) & codes
        explicit = set()
        for year, month, day in _DATE.findall(line):
            try:
                explicit.add(date(int(year or trip_start.year), int(month), int(day)).isoformat())
            except ValueError:
                explicit.add("invalid")
        if not found:
            carried = explicit if explicit and _HEADER.fullmatch(line) else None
        elif explicit or carried:
            for code in found:
                dates[code].update(explicit or carried)
    return dates


def _own_single_turn(db, doc, pid):
    rows = db.execute(
        "SELECT a.* FROM chat_attachments a JOIN agent_messages m ON m.id=a.message_id AND m.user_id=a.user_id "
        "WHERE a.sha256=? AND a.user_id=? AND a.purged_at IS NULL AND m.sender_kind='user' "
        "AND (m.project_id IS NULL OR m.project_id=?) AND "
        "(SELECT count(*) FROM chat_attachments b WHERE b.message_id=m.id)=1 "
        "AND NOT EXISTS(SELECT 1 FROM chat_trip_archives ar WHERE ar.attachment_id=a.id AND "
        "(ar.project_id<>? OR ar.document_id<>?)) ORDER BY a.created_at DESC LIMIT 2",
        (doc["sha256"], doc["uploader_user_id"], pid, pid, doc["id"]),
    ).fetchall()
    # An identical file sent in two separate chats could have different instructions or travelers.
    if len(rows) != 1:
        return None, []
    att = rows[0]
    replies = db.execute(
        "SELECT substr(content_zh,1,6000),substr(content_en,1,6000),action_state FROM agent_messages "
        "WHERE user_id=? AND sender_kind='agent' AND id>? AND (project_id IS NULL OR project_id=?) "
        "AND id<COALESCE((SELECT min(id) FROM agent_messages WHERE user_id=? AND sender_kind='user' AND id>?),"
        "9223372036854775807) ORDER BY id LIMIT 4",
        (att["user_id"], att["message_id"], pid, att["user_id"], att["message_id"]),
    ).fetchall()
    return att, [r[0] + "\n" + r[1] for r in replies if r[2] != "undone"]


def _choose_segments(by_code, codes, username, legacy_owner):
    result = {}
    for code in sorted(codes):
        candidates = []
        for item in by_code[code]:
            try:
                pax = json.loads(item["travelers_json"])
            except (TypeError, ValueError):
                return None
            if not isinstance(pax, list):
                return None
            if pax == [username] or (not pax and item["assignee"] == username):
                candidates.append(item)
            elif (not pax and not item["assignee"] and legacy_owner and len(by_code[code]) == 1):
                candidates.append(item)
        if len(candidates) != 1:
            return None
        result[code] = candidates[0]
    return result


def _candidate(db, trip, doc, by_code, verified):
    att, replies = _own_single_turn(db, doc, trip["id"])
    if not att:
        return "no_unique_original_turn", []
    # All of the segment codes must occur together in a single response in this upload's own turn.
    matches = {frozenset(trip_hub._flight_numbers(text)) for text in replies}
    matches = [codes for codes in matches if 2 <= len(codes) <= 12 and codes <= by_code.keys()]
    if len(matches) != 1:
        return "no_unique_multileg_reply", []
    codes = matches[0]
    if not (trip_hub._attachment_still_present(att) and 0 < doc["byte_size"] <= trip_hub.MAX_PDF_BYTES):
        return "original_unavailable", []
    try:
        raw, _ = trip_hub.read_vault_document_bytes(doc)
        if (len(raw) != doc["byte_size"] or hashlib.sha256(raw).hexdigest() != doc["sha256"]
                or raw != agent_brain.read_chat_attachment(att)):
            return "original_mismatch", []
    except OSError:
        return "original_unavailable", []
    username = doc["username"]
    prior = set(links.item_ids(db, trip["id"], doc["id"]))
    items = _choose_segments(by_code, codes, username, doc["uploader_user_id"] == trip["owner_id"])
    if not items:
        return "ambiguous_passenger_or_segment", []
    ids = [i["id"] for i in sorted(items.values(), key=lambda row: (row["day_index"], row["start_time"], row["id"]))]
    if prior - set(ids):
        return "unrelated_existing_link", []
    if prior == set(ids):
        return "already_linked", ids
    try:
        start = date.fromisoformat(trip["start_date"])
        expected = {code: (start + timedelta(days=r["day_index"] - 1)).isoformat() for code, r in items.items()}
    except (OverflowError, TypeError, ValueError):
        return "invalid_trip_date", ids
    if any(r["day_index"] < 1 for r in items.values()):
        return "invalid_trip_date", ids
    source_text = doc["extracted_text"]
    if doc["mime_type"] == "application/pdf":
        source_text += "\n" + trip_hub.extract_pdf_text(raw)
    if (trip_hub._flight_numbers(source_text) & by_code.keys()) - codes:
        return "original_contains_additional_legs", ids
    source = _dates_in_text(source_text, codes, start)
    if verified:
        if not isinstance(verified, dict) or verified.keys() != codes or verified != expected:
            return "departure_date_conflict", ids
        for code, value in verified.items():
            source[code].add(value)
    for text in [source_text, *replies]:
        observations = _dates_in_text(text, codes, start)
        if any(days != {expected[code]} for code, days in observations.items()):
            return "departure_date_conflict", ids
    if any(source.get(code) != {day} for code, day in expected.items()):
        return "original_dates_need_review", ids
    # Rows without any passenger designation were historically shown to everyone. Require a
    # matching existing link or explicit verification of this original to extend such a booking.
    if not prior and not verified and any(not json.loads(i["travelers_json"]) and not i["assignee"] for i in items.values()):
        return "legacy_passenger_needs_review", ids
    return "eligible", ids


def review_links(db, project_id, *, uid, apply, verified_dates):
    report = {"project_id": project_id, "apply": apply, "eligible": 0, "applied": 0, "documents": []}
    if apply and not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    trip = db.execute("SELECT id,owner_id,start_date FROM projects WHERE id=? AND domain='trip'", (project_id,)).fetchone()
    if not trip:
        raise ValueError("trip not found")
    by_code = defaultdict(list)
    for item in db.execute("SELECT * FROM trip_items WHERE project_id=? AND kind='transit'", (project_id,)):
        badge = trip_hub._FLIGHT_NUMBER.fullmatch(item["code_badge"].strip())
        if badge and not trip_status.is_rail(item):
            by_code["".join(badge.groups()).upper()].append(item)
    for doc in db.execute(
            "SELECT d.*,u.username FROM trip_documents d JOIN users u ON u.id=d.uploader_user_id AND u.is_active=1 "
            "JOIN project_members m ON m.user_id=u.id AND m.project_id=d.project_id AND m.role IN ('owner','editor') "
            "WHERE d.project_id=? AND (? IS NULL OR d.uploader_user_id=?) AND d.sha256<>'' ORDER BY d.id",
            (project_id, uid, uid)):
        status, ids = _candidate(db, trip, doc, by_code, verified_dates.get(doc["id"]))
        if status == "eligible":
            report["eligible"] += 1
            if apply:
                links.append_items(db, project_id, doc["id"], ids)
                report["applied"] += 1
        report["documents"].append({"document_id": doc["id"], "trip_item_ids": ids, "status": status})
    return report

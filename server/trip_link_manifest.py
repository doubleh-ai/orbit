"""Import an administrator-verified list of original vouchers during the legacy database upgrade."""

import hashlib
import json
import logging
import os
import stat
import re
import sqlite3
from collections import Counter
from datetime import date

from . import config, trip_document_links as links, trip_hub


def _flight(value):
    if isinstance(value, str) and (match := trip_hub._FLIGHT_NUMBER.fullmatch(value.strip())):
        return "".join(match.groups()).upper()
    return None


def _matches(db, spec):
    if not isinstance(spec, dict):
        return []
    pid, did, username = (spec.get(key) for key in ("project_id", "document_id", "uploader_username"))
    digest = spec.get("sha256")
    legs = spec.get("legs")
    if (type(pid) is not int or not 0 < pid < 2**63 or not isinstance(did, str) or not isinstance(username, str)
            or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)
            or not isinstance(legs, list) or not legs):
        return []
    doc = db.execute(
        "SELECT d.*,p.start_date FROM trip_documents d JOIN projects p ON p.id=d.project_id AND p.domain='trip' "
        "JOIN users u ON u.id=d.uploader_user_id AND u.is_active=1 "
        "JOIN project_members m ON m.user_id=u.id AND m.project_id=d.project_id "
        "WHERE d.id=? AND d.project_id=? AND u.username=? AND d.sha256=?", (did, pid, username, digest),
    ).fetchone()
    if not doc or not 0 < doc["byte_size"] <= trip_hub.MAX_PDF_BYTES:
        return []
    root = config.data_dir().resolve()
    original = (root / doc["local_rel_path"]).resolve()
    if root not in original.parents:
        return []
    fd = os.open(original, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size != doc["byte_size"]:
            return []
        raw = handle.read(info.st_size + 1)
    if len(raw) != doc["byte_size"] or hashlib.sha256(raw).hexdigest() != digest:
        return []
    trip_start = date.fromisoformat(doc["start_date"])
    items = db.execute(
        "SELECT id,day_index,start_time,code_badge,travelers_json,assignee FROM trip_items "
        "WHERE project_id=? AND kind='transit' AND day_index>0", (pid,),
    ).fetchall()
    indexed = {}
    for row in items:
        pax = json.loads(row["travelers_json"] or "[]")
        if pax == [username] or (pax == [] and row["assignee"] == username):
            key = (_flight(row["code_badge"]), row["day_index"], row["start_time"])
            indexed.setdefault(key, []).append(row["id"])
    selected = []
    for leg in legs:
        if not isinstance(leg, dict):
            return []
        flight, iso, start = _flight(leg.get("flight")), leg.get("date"), leg.get("start_time")
        if not flight or not isinstance(iso, str) or not isinstance(start, str):
            return []
        day = date.fromisoformat(iso)
        if day.isoformat() != iso or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", start, re.ASCII):
            return []
        matches = indexed.get((flight, (day - trip_start).days + 1, start), [])
        if len(matches) != 1 or matches[0] in selected:
            return []
        selected.append(matches[0])
    return selected


def import_verified_manifest(db):
    """Run once from init_db's existing migration transaction. A bad document cannot partially apply."""
    file = config.data_dir() / "trip-voucher-links.json"
    logger = logging.getLogger(__name__)
    try:
        if not file.is_file():
            return
        with file.open("rb") as handle:
            raw = handle.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError
        manifest = json.loads(raw)
        if not isinstance(manifest, dict) or type(manifest.get("version")) is not int or manifest["version"] != 1:
            raise ValueError
        docs = manifest.get("documents")
        if not isinstance(docs, list):
            raise ValueError
    except (OSError, ValueError, UnicodeError, RecursionError):
        logger.warning("Skipped invalid trip voucher link manifest.")
        return

    doc_counts = Counter(s["document_id"] for s in docs if isinstance(s, dict) and isinstance(s.get("document_id"), str))
    applied = 0
    for spec in docs:
        if not isinstance(spec, dict) or not isinstance(spec.get("document_id"), str) or doc_counts[spec["document_id"]] != 1:
            continue
        db.execute("SAVEPOINT import_voucher_links")
        try:
            ids = _matches(db, spec)
            if ids:
                links.append_items(db, spec["project_id"], spec["document_id"], ids)
                applied += 1
        except (OSError, ValueError, OverflowError, RuntimeError, sqlite3.IntegrityError):
            db.execute("ROLLBACK TO import_voucher_links")
        finally:
            db.execute("RELEASE import_voucher_links")
    logger.info("Verified trip voucher links applied for %d of %d configured documents.", applied, len(docs))
    if applied != len(docs):
        logger.warning("Skipped %d trip voucher definitions without a unique verified match.", len(docs) - applied)

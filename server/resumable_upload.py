"""Private, same-origin staging for chat attachments and trip vault originals."""

import hashlib
import logging
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from fcntl import LOCK_EX, LOCK_NB, LOCK_SH, flock

from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool

from . import config
from .db import get_db

CHUNK_BYTES = 1024 * 1024
STAGING_TTL_SECONDS = 24 * 60 * 60
MAX_USER_STAGING_BYTES = 64 * CHUNK_BYTES
MAX_STAGING_BYTES = 256 * CHUNK_BYTES
logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS stages (
    user_id INTEGER NOT NULL,
    scope_id INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    size INTEGER NOT NULL,
    received INTEGER NOT NULL DEFAULT 0,
    visibility TEXT,
    expires_at INTEGER NOT NULL,
    PRIMARY KEY(user_id, scope_id, request_id)
);
CREATE INDEX IF NOT EXISTS stages_expiry ON stages(expires_at);
CREATE TABLE IF NOT EXISTS booking_reviews (
    user_id INTEGER NOT NULL, scope_id INTEGER NOT NULL, request_id TEXT NOT NULL,
    stage_id TEXT NOT NULL UNIQUE, filename TEXT NOT NULL, mime TEXT NOT NULL, trip_version TEXT NOT NULL,
    PRIMARY KEY(user_id, scope_id, request_id),
    FOREIGN KEY(user_id, scope_id, request_id) REFERENCES stages ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS chunks (
    user_id INTEGER NOT NULL,
    scope_id INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    offset INTEGER NOT NULL,
    bytes BLOB NOT NULL,
    PRIMARY KEY(user_id, scope_id, request_id, offset),
    FOREIGN KEY(user_id, scope_id, request_id) REFERENCES stages(user_id, scope_id, request_id) ON DELETE CASCADE
);
"""


@dataclass(frozen=True)
class UploadBinding:
    request_id: str
    size: int
    sha256: str
    fingerprint: str

    @classmethod
    def from_metadata(cls, request_id, size, sha256, metadata):
        fingerprint = hashlib.sha256(f"{size}:{sha256}:{metadata}".encode()).hexdigest()
        return cls(request_id, size, sha256, fingerprint)

    @classmethod
    def from_bytes(cls, request_id, raw, metadata):
        return cls.from_metadata(request_id, len(raw), hashlib.sha256(raw).hexdigest(), metadata)

    @classmethod
    def from_request(cls, request, request_id, metadata, size_limit, *, min_size=CHUNK_BYTES + 1):
        size = _number_header(request, "X-Orbit-Upload-Size")
        sha256 = request.headers.get("X-Orbit-Upload-SHA256", "")
        if size < min_size or not re.fullmatch(r"[0-9a-f]{64}", sha256):
            raise HTTPException(422, "invalid upload size or digest")
        if size > size_limit:
            raise HTTPException(413, "file exceeds upload limit")
        return cls.from_metadata(request_id, size, sha256, metadata)


def _number_header(request, name):
    value = request.headers.get(name, "")
    if not re.fullmatch(r"[0-9]{1,10}", value):
        raise HTTPException(422, "invalid upload size or offset")
    return int(value)


async def read_binary(request, size_limit):
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "expected a binary file")
    raw = bytearray()
    async for part in request.stream():
        if len(raw) + len(part) > size_limit:
            raise HTTPException(413, "file exceeds upload limit")
        raw.extend(part)
    return bytes(raw)


def verify_prefix(raw, expected_mime, size, pdf_limit, image_limit):
    """Reject mismatched magic bytes before staging. The full file is validated at completion."""
    head = raw.lstrip()[:5]
    if head == b"%PDF-":
        mime = "application/pdf"
    elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif raw.startswith(b"\xff\xd8"):
        mime = "image/jpeg"
    elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        mime = "image/webp"
    elif expected_mime in ("", "application/pdf") and (not head or b"%PDF-".startswith(head)):
        return  # The PDF header can follow leading whitespace or cross a chunk boundary.
    else:
        raise HTTPException(422, "unsupported file format")

    if expected_mime and mime != expected_mime:
        raise HTTPException(422, "file format does not match declared MIME type")
    if size > (pdf_limit if mime == "application/pdf" else image_limit):
        raise HTTPException(413, "file exceeds upload limit")


def _staging_dir():
    # Keep partial originals out of the main SQLite database and its backup/export path.
    return config.data_dir() / ".resumable-uploads"


@contextmanager
def _staging_db(root):
    db = sqlite3.connect(root / "staging.sqlite3", timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA auto_vacuum=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        with db:
            db.executescript(_SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            yield db
    finally:
        db.close()


def expire_staging(*, now=None):
    root = _staging_dir()
    if not (root / "staging.sqlite3").is_file():
        return
    with _staging_db(root) as db:
        db.execute("DELETE FROM stages WHERE expires_at<=?", (int(time.time()) if now is None else now,))


def _stage(db, key, binding, now):
    row = db.execute(
        "SELECT * FROM stages WHERE user_id=? AND scope_id=? AND request_id=? AND expires_at>?",
        (*key, now),
    ).fetchone()
    if row and row["fingerprint"] != binding.fingerprint:
        raise HTTPException(409, "upload ID already used for a different file or options")
    return row


def _open_stage(db, key, binding, visibility, now):
    db.execute("DELETE FROM stages WHERE expires_at<=?", (now,))
    row = _stage(db, key, binding, now)
    if row:
        return row["received"]
    total, user_total = db.execute(
        "SELECT COALESCE(SUM(size),0),COALESCE(SUM(CASE WHEN user_id=? THEN size ELSE 0 END),0) FROM stages",
        (key[0],),
    ).fetchone()
    if total + binding.size > MAX_STAGING_BYTES or user_total + binding.size > MAX_USER_STAGING_BYTES:
        raise HTTPException(429, "too many pending uploads", headers={"Retry-After": "60"})
    db.execute(
        "INSERT INTO stages(user_id,scope_id,request_id,fingerprint,size,visibility,expires_at) VALUES(?,?,?,?,?,?,?)",
        (*key, binding.fingerprint, binding.size, visibility, now + STAGING_TTL_SECONDS),
    )
    return 0


def _append_chunk(db, row, key, offset, raw, now):
    received = row["received"]
    if offset < received:
        prior = db.execute(
            "SELECT bytes FROM chunks WHERE user_id=? AND scope_id=? AND request_id=? AND offset=?",
            (*key, offset),
        ).fetchone()
        if prior is None or prior[0] != raw:
            raise HTTPException(409, "chunk does not match the acknowledged bytes")
        return received
    if offset != received:
        raise HTTPException(409, "chunk does not start at the acknowledged offset")
    db.execute("INSERT INTO chunks VALUES(?,?,?,?,?)", (*key, offset, raw))
    received += len(raw)
    db.execute(
        "UPDATE stages SET received=?,expires_at=? WHERE user_id=? AND scope_id=? AND request_id=?",
        (received, now + STAGING_TTL_SECONDS, *key),
    )
    return received


def check_receipt(db, uid, scope_id, binding):
    row = db.execute(
        "SELECT fingerprint FROM resumable_upload_receipts WHERE user_id=? AND scope_id=? AND request_id=?",
        (uid, scope_id, binding.request_id),
    ).fetchone()
    if row and row[0] != binding.fingerprint:
        raise HTTPException(409, "upload ID already used for a different file or options")
    return row is not None


def record_receipt(db, uid, scope_id, binding):
    db.execute(
        "INSERT OR IGNORE INTO resumable_upload_receipts VALUES(?,?,?,?)",
        (uid, scope_id, binding.request_id, binding.fingerprint),
    )


def _forget_stage(root, key):
    try:
        with _staging_db(root) as db:
            db.execute("DELETE FROM stages WHERE user_id=? AND scope_id=? AND request_id=?", key)
    except sqlite3.Error:
        # Do not mask the original validation error or a durable receipt. Expiry can retry.
        logger.warning("Could not remove upload staging", exc_info=True)


def _lock_path(key):
    # Fixed-size lock set serializes a transfer across server threads and processes without
    # adding per-request lock files or holding a SQLite writer lock during final processing.
    stripe = hashlib.sha256(repr(key).encode()).digest()[0]
    return _staging_dir() / f"lock-{stripe:02x}"


@contextmanager
def upload_lock(key):
    root = _staging_dir()
    root.mkdir(mode=0o700, exist_ok=True)
    with _lock_path(key).open("ab") as lock:
        flock(lock.fileno(), LOCK_EX)
        yield root


def direct_receipt(key, lookup):
    """A writer may still be recognising the file. Don't tie up a worker or request another PUT."""
    try:
        handle = _lock_path(key).open("rb")
    except FileNotFoundError:
        return {"result": lookup()}
    with handle:
        try:
            flock(handle.fileno(), LOCK_SH | LOCK_NB)
        except BlockingIOError:
            return {"result": None, "processing": True}
        return {"result": lookup()}


def direct_upload(uid, scope_id, binding, save):
    key = (uid, scope_id, binding.request_id)
    with upload_lock(key) as root:
        if (root / "staging.sqlite3").is_file():
            with _staging_db(root) as db:
                pending = _stage(db, key, binding, int(time.time()))
            if pending:
                with get_db() as db:
                    completed = check_receipt(db, uid, scope_id, binding)
                if not completed:
                    raise HTTPException(409, "continue this upload through the resumable endpoint")
                _forget_stage(root, key)
        return save()


def _transfer(key, binding, action, offset, raw, lookup, save, validate_prefix, keep=False):
    with upload_lock(key) as root:
        result, visibility = lookup()
        if result is not None:
            if not keep:
                _forget_stage(root, key)
            return {"offset": binding.size, "result": result}

        try:
            now = int(time.time())
            with _staging_db(root) as db:
                if action == "open":
                    return {"offset": _open_stage(db, key, binding, visibility, now)}
                row = _stage(db, key, binding, now)
                if row is None:
                    raise HTTPException(404, "upload staging not found")
                if action == "append":
                    if offset == 0 and row["received"] == 0:
                        validate_prefix(raw)
                    return {"offset": _append_chunk(db, row, key, offset, raw, now)}
                if row["received"] != binding.size:
                    raise HTTPException(409, "upload is incomplete")
                raw = b"".join(part[0] for part in db.execute(
                    "SELECT bytes FROM chunks WHERE user_id=? AND scope_id=? AND request_id=? ORDER BY offset",
                    key,
                ))
            if len(raw) != binding.size or hashlib.sha256(raw).hexdigest() != binding.sha256:
                raise HTTPException(422, "file digest does not match staged bytes")
            result = save(raw, row["visibility"])
        except HTTPException as exc:
            # Invalid contents cannot be repaired by resuming at the last offset.
            # Retain valid bytes on conflicts, interruptions and temporary failures.
            if exc.status_code in (413, 415, 422):
                _forget_stage(root, key)
            raise
        if not keep:
            _forget_stage(root, key)
        return {"offset": binding.size, "result": result}


async def transfer(request, uid, scope_id, binding, lookup, save, validate_prefix, *, keep=False):
    offset = None
    raw = None
    if request.method == "PUT":
        action = "append"
        offset = _number_header(request, "X-Orbit-Upload-Offset")
        if offset % CHUNK_BYTES or offset >= binding.size:
            raise HTTPException(409, "invalid chunk offset")
        expected = min(CHUNK_BYTES, binding.size - offset)
        raw = await read_binary(request, expected)
        if len(raw) != expected:
            raise HTTPException(422, "incomplete chunk")
    else:
        action = "complete" if request.url.path.endswith("/complete") else "open"
    return await run_in_threadpool(
        _transfer, (uid, scope_id, binding.request_id), binding, action, offset, raw, lookup, save, validate_prefix, keep,
    )


# Negative trip IDs isolate unconfirmed bookings from vault uploads and chat.
# Metadata and bytes share the same quota, expiration and cascading deletion.
def booking_status(key, binding):
    root = _staging_dir()
    if not (root / "staging.sqlite3").is_file():
        return None
    with _staging_db(root) as db:
        if not _stage(db, key, binding, int(time.time())):
            return None
        review = db.execute("SELECT stage_id FROM booking_reviews WHERE user_id=? AND scope_id=? AND request_id=?",
                            key).fetchone()
        return {"stage_id": review[0]} if review else None


def stage_booking(key, binding, filename, mime, visibility, trip_version, raw=None):
    now = int(time.time())
    with _staging_db(_staging_dir()) as db:
        if raw is not None:
            # Direct retry supplied all the verified bytes. An interrupted
            # resumable upload hasn't necessarily passed its final digest yet.
            if _stage(db, key, binding, now):
                db.execute("DELETE FROM stages WHERE user_id=? AND scope_id=? AND request_id=?", key)
            _open_stage(db, key, binding, visibility, now)
        row = _stage(db, key, binding, now)
        if not row:
            raise HTTPException(410, "booking upload expired")
        if raw is not None:
            _append_chunk(db, row, key, 0, raw, now)
        elif row["received"] != binding.size:
            raise HTTPException(409, "resume the incomplete upload")
        stage_id = secrets.token_hex(16)
        db.execute("INSERT INTO booking_reviews VALUES(?,?,?,?,?,?,?)",
                   (*key, stage_id, filename, mime, trip_version))
    return {"stage_id": stage_id}


def booking_review(uid, pid, stage_id, *, include_bytes=False):
    if not (_staging_dir() / "staging.sqlite3").is_file():
        raise HTTPException(410, "booking upload unavailable")
    with _staging_db(_staging_dir()) as db:
        row = db.execute(
            "SELECT r.*,s.visibility,s.fingerprint FROM booking_reviews r JOIN stages s USING(user_id,scope_id,request_id) "
            "WHERE r.user_id=? AND r.scope_id=? AND r.stage_id=? AND s.expires_at>?",
            (uid, -pid, stage_id, int(time.time())),
        ).fetchone()
        if not row:
            raise HTTPException(410, "booking upload unavailable")
        result = dict(row)
        if include_bytes:
            result["raw"] = b"".join(part[0] for part in db.execute(
                "SELECT bytes FROM chunks WHERE user_id=? AND scope_id=? AND request_id=? ORDER BY offset",
                (uid, -pid, row["request_id"]),
            ))
        return result


def discard_booking(uid, pid, stage_id):
    with _staging_db(_staging_dir()) as db:
        db.execute("DELETE FROM stages WHERE user_id=? AND scope_id=? AND request_id IN "
                   "(SELECT request_id FROM booking_reviews WHERE user_id=? AND scope_id=? AND stage_id=?)",
                   (uid, -pid, uid, -pid, stage_id))

"""Durable progress for an in-flight chat. Only the normal chat transaction writes results."""

import asyncio
import logging
import secrets
import sqlite3

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from . import followups
from .db import get_db


STAGES = {"understanding", "checking_records", "workspace_read", "web_searching", "responding"}
_STALE = 600
_RETAIN = 7 * 86400
_PENDING = 120
logger = logging.getLogger(__name__)


def prune(db):
    # A crashed process cannot resume a model invocation. Never retry it automatically.
    # Avoid taking SQLite's writer lock on each Today poll.
    stale = "status='running' AND updated_at <= unixepoch()-?"
    expired = """(status='pending' AND updated_at <= unixepoch()-?)
                 OR (status IN ('done','cancelled','failed') AND updated_at <= unixepoch()-?)"""
    if db.execute(f"SELECT 1 FROM chat_jobs WHERE {stale} OR {expired} LIMIT 1",
                  (_STALE, _PENDING, _RETAIN)).fetchone():
        db.execute(f"""UPDATE chat_jobs SET status='failed', background=1, worker=NULL, updated_at=unixepoch()
                       WHERE {stale}""", (_STALE,))
        db.execute(f"DELETE FROM chat_jobs WHERE {expired}", (_PENDING, _RETAIN))


def check(db, uid, rid, digest, worker=None):
    """Check both before planning and under the final write lock to fence late workers."""
    row = db.execute("SELECT status,digest,worker FROM chat_jobs WHERE user_id=? AND request_id=?",
                     (uid, rid)).fetchone()
    if worker:
        if not row or row["status"] != "running" or row["worker"] != worker:
            raise HTTPException(409, "chat job no longer active")
    elif row and row["status"] == "running":
        raise HTTPException(409, "chat request in progress")
    if row and row["digest"] and row["digest"] != digest:
        raise HTTPException(409, "chat request id already used")


def start(db, uid, rid, digest, cabin):
    # Caller holds BEGIN IMMEDIATE and has already checked chat_requests (including stop).
    prune(db)
    check(db, uid, rid, digest)
    worker = secrets.token_hex(16)
    db.execute(
        """INSERT INTO chat_jobs(user_id,request_id,digest,cabin,worker,status,stage)
           VALUES(?,?,?,?,?,'running','seat_thinking')
           ON CONFLICT(user_id,request_id) DO UPDATE SET
             status='running',stage=excluded.stage,worker=excluded.worker,cabin=excluded.cabin,
             digest=excluded.digest,acknowledged=0,created_at=unixepoch(),updated_at=unixepoch()""",
        (uid, rid, digest, cabin, worker),
    )
    return worker


def progress(uid, rid, worker, stage):
    if not worker or stage not in STAGES:
        return
    try:
        with get_db() as db:
            db.execute("""UPDATE chat_jobs SET stage=?,updated_at=unixepoch()
                          WHERE user_id=? AND request_id=? AND worker=? AND status='running'""",
                       (stage, uid, rid, worker))
    except sqlite3.Error:
        # Progress reporting must never break a model stream or trigger an automatic retry.
        logger.warning("Could not persist chat progress")


def finish(db, uid, rid, status):
    # Called with the same write lock that inserts the immutable receipt or cancellation.
    db.execute("""UPDATE chat_jobs SET status=?,worker=NULL,updated_at=unixepoch()
                  WHERE user_id=? AND request_id=? AND status IN ('running','failed')""",
               (status, uid, rid))
    # A stop or synchronous fallback may beat the initial stream. Never synthesize
    # a Today job (or a null cabin) from a close signal alone.
    db.execute("DELETE FROM chat_jobs WHERE user_id=? AND request_id=? AND status='pending'", (uid, rid))


def failed(uid, rid, worker):
    if not worker:
        return
    try:
        with get_db() as db:
            db.execute("""UPDATE chat_jobs SET status='failed',worker=NULL,updated_at=unixepoch()
                          WHERE user_id=? AND request_id=? AND worker=? AND status='running'""",
                       (uid, rid, worker))
    except sqlite3.Error:
        # Do not strand the SSE reader when the database itself caused the failure.
        # The same stale-job cleanup as for a crashed process handles this row.
        logger.warning("Could not mark chat job failed")


def background(uid, rid):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        prune(db)
        # Closing the chat can beat the stream POST or follow its final commit. Neither
        # case should lose a result, reset an acknowledgement or extend a worker lease.
        row = db.execute("SELECT status FROM chat_jobs WHERE user_id=? AND request_id=?",
                         (uid, rid)).fetchone()
        if row:
            # A foreground stop aborts the SSE socket after the cancellation commits.
            # Do not turn that transport shutdown into an unread background alert.
            if row["status"] != "cancelled":
                db.execute("UPDATE chat_jobs SET background=1 WHERE user_id=? AND request_id=?", (uid, rid))
            return {"status": row["status"]}
        receipt = db.execute("SELECT message_id FROM chat_requests WHERE user_id=? AND request_id=?",
                             (uid, rid)).fetchone()
        if receipt:
            return {"status": "done" if receipt["message_id"] is not None else "cancelled"}
        db.execute("INSERT INTO chat_jobs(user_id,request_id,background) VALUES(?,?,1)", (uid, rid))
        return {"status": "pending"}


def acknowledge(db, uid, rid):
    db.execute("""UPDATE chat_jobs SET acknowledged=1 WHERE user_id=? AND request_id=?
                  AND status IN ('done','failed','cancelled')""", (uid, rid))
    return {"status": "acknowledged"}


def listing(db, uid):
    prune(db)
    jobs = []
    rows = db.execute(
        """SELECT j.request_id,j.status,j.stage,j.cabin,j.background,j.created_at,j.updated_at,
                  r.last_id AS message_id
           FROM chat_jobs j LEFT JOIN chat_requests r USING(user_id,request_id)
           WHERE j.user_id=? AND (j.status='running' OR
               (j.status IN ('done','failed','cancelled') AND j.background=1 AND j.acknowledged=0))
           ORDER BY j.status='running' DESC,j.updated_at DESC,j.rowid DESC""", (uid,))
    for row in rows:
        if row["status"] == "done":
            message = db.execute("SELECT * FROM agent_messages WHERE user_id=? AND id=? AND sender_kind='agent'",
                                 (uid, row["message_id"])).fetchone()
            if not message or not followups.readable_chat(db, uid, message):
                continue
        jobs.append(dict(row, background=bool(row["background"]),
                         stage=row["stage"] if row["status"] == "running" else row["status"]))
    return {"jobs": jobs}


class JobStream(StreamingResponse):
    """A network disconnect can arrive before the first SSE yield, even on page reload."""

    def __init__(self, uid, rid, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.uid, self.rid = uid, rid

    async def __call__(self, scope, receive, send):
        delivered = False

        async def track(message):
            nonlocal delivered
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                delivered = True

        try:
            await super().__call__(scope, receive, track)
        finally:
            if not delivered:
                await asyncio.to_thread(background, self.uid, self.rid)

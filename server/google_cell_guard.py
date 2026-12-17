"""Durable single-cell write protection across connections and device sessions.

A receipt belongs to the originating login and may include the selected address.
The cross-session guard contains only an opaque ticket, version and salted proof.
Only a stable read of the same private cell can settle an interrupted write.
"""
import json
import secrets

from fastapi import HTTPException

from .db import get_db
from .google_link import digest, get, now, put, reserve_dispatch, seal, settle_dispatch

WINDOW = 24 * 3600


def key(file_id, target):
    return "cell-write/" + digest(json.dumps([file_id, *target]))


def _proof(ticket, name, value):
    return digest(json.dumps([ticket, name, value]))


def reserve(db, grant, payload, ticket, address):
    if get(db, grant, address):
        raise HTTPException(409, "google_cell_pending")
    reserve_dispatch(db, grant, address, ticket, 600, "google_cell_pending")
    marker = {"ticket": ticket, "version": payload["version"], "sending": now() + 600,
              "proof": _proof(ticket, payload["name"], payload["value"])}
    if "gid" in payload:
        marker["gid"] = payload["gid"]
    put(db, grant, address, marker, WINDOW)
    return {field: payload[field] for field in ("file_id", "area", "resolved_area")}


def released(marker):
    # A server restart must not leave an in-flight flag forever. This timeout
    # only enables readback. It never authorizes a new PUT.
    return marker.get("sending", 0) <= now()


def end_request(db, grant, address, ticket):
    marker = get(db, grant, address)
    if marker and marker["ticket"] == ticket and marker.pop("sending", None):
        db.execute("UPDATE google_cache SET value=? WHERE generation=? AND name=?",
                   (seal(marker, grant["demo"]), grant["generation"], address))


class WriteDeclined(HTTPException):
    """The PUT itself was declined, before any readback."""


def reject_limited(scope, address, ticket):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        grant = scope.validate(db)
        marker = get(db, grant, address)
        ref = "confirm/" + ticket
        receipt = get(db, grant, ref)
        if (not marker or marker["ticket"] != ticket or not receipt or receipt["status"] != "unknown"
                or receipt.get("session") != digest(scope.ctx["csrf"])):
            raise HTTPException(409, "google_changed")
        settle_dispatch(db, grant, ticket)
        put(db, grant, ref, {"status": "rejected", "session": receipt["session"], "reason": "google_limited"}, WINDOW)
        db.execute("DELETE FROM google_cache WHERE generation=? AND name=?", (grant["generation"], address))
    raise WriteDeclined(429, "google_limited")


def disallow_recovery(scope, address, ticket):
    # A contradictory provider receipt (e.g. a multi-cell change) cannot be
    # explained by a later match in just the requested cell. Keep the expiry.
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        grant = scope.validate(db)
        marker = get(db, grant, address)
        if marker and marker["ticket"] == ticket:
            db.execute("UPDATE google_cache SET value=? WHERE generation=? AND name=?",
                       (seal({"ticket": ticket}, grant["demo"]), grant["generation"], address))


def reconcile(scope, address, marker, info, rows, *, dispatch=False):
    """Consume exactly the marker observed *before* checking the current cell."""
    if not dispatch and not released(marker):
        return False
    if (not marker.get("proof") or info["kind"] != "sheet" or info["shared"]
            or not info["version"] or int(info["version"]) <= int(marker["version"])
            or len(rows) != 1 or len(rows[0]) != 1 or not isinstance(rows[0][0], str)
            or not secrets.compare_digest(marker["proof"], _proof(marker["ticket"], info["name"], rows[0][0]))):
        return False
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        grant = scope.validate(db)
        if get(db, grant, address) != marker:
            return False
        settle_dispatch(db, grant, marker["ticket"])
        # A pause/reconnect drops the old ticket. Never recreate it or give
        # another device a copy of this receipt.
        ref = "confirm/" + marker["ticket"]
        receipt = get(db, grant, ref)
        if receipt and receipt.get("cell") and receipt["status"] == "unknown":
            saved = {"status": "done", "id": receipt["cell"]["area"], "session": receipt["session"]}
            db.execute("UPDATE google_cache SET value=? WHERE generation=? AND name=?",
                       (seal(saved, grant["demo"]), grant["generation"], ref))
        db.execute("DELETE FROM google_cache WHERE generation=? AND name=?", (grant["generation"], address))
    return True

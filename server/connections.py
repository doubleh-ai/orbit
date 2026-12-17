"""Connections Cabin (联络舱): Bidirectional Platform Friends, Friend Invite Links, and External Relationship Network."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from datetime import UTC, datetime
from typing import Any

from . import ops, seed, timezones

CIRCLES = ("inner", "friend", "travel", "work", "external")


def _now() -> int:
    return int(time.time())


def clean_handle(raw: str) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    return ("@" + val.lstrip("@").strip())[:48] if val.startswith("@") else val[:48]


def clean_username_lookup(raw: str) -> str:
    return (raw or "").strip().lstrip("@").strip().lower()


def ensure_friend_link(db, user_id: int) -> dict[str, Any]:
    row = db.execute("SELECT * FROM user_friend_links WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        tok = secrets.token_urlsafe(16)
        now = _now()
        db.execute(
            "INSERT INTO user_friend_links(user_id,token,enabled,updated_at) VALUES(?,?,1,?)",
            (user_id, tok, now),
        )
        row = db.execute("SELECT * FROM user_friend_links WHERE user_id=?", (user_id,)).fetchone()
    return {
        "enabled": bool(row["enabled"]),
        "token": row["token"],
        "path": f"/?friend={row['token']}",
    }


def update_friend_link(
    db,
    user_id: int,
    *,
    enabled: bool | None = None,
    rotate_token: bool = False,
) -> dict[str, Any]:
    ensure_friend_link(db, user_id)
    cur = db.execute("SELECT * FROM user_friend_links WHERE user_id=?", (user_id,)).fetchone()
    next_en = int(enabled) if enabled is not None else int(cur["enabled"])
    invalidate = rotate_token or next_en != cur["enabled"]
    if invalidate:
        expire_signup_invites(db, user_id)
        db.execute("DELETE FROM friend_link_exclusions WHERE host_id=?", (user_id,))
        db.execute("DELETE FROM friend_contact_invites WHERE contact_id IN "
                   "(SELECT id FROM network_contacts WHERE owner_id=?)", (user_id,))
    next_tok = secrets.token_urlsafe(16) if invalidate else cur["token"]
    db.execute(
        "UPDATE user_friend_links SET enabled=?, token=?, updated_at=? WHERE user_id=?",
        (next_en, next_tok, _now(), user_id),
    )
    return ensure_friend_link(db, user_id)


def expire_signup_invites(db, owner_id: int, contact_id: int | None = None) -> None:
    db.execute(
        "UPDATE invite_codes SET expires_at=MIN(expires_at, ?) WHERE used_count=0 AND id IN ("
        "SELECT invite_id FROM friend_signup_invites WHERE owner_id=? AND (? IS NULL OR contact_id=?))",
        (_now(), owner_id, contact_id, contact_id),
    )


def create_signup_invite_for_friend(db, owner_user: dict, label: str = "Connections invite", *, contact_id=None) -> str:
    """Create a 1-use, 14-day registration invite code when an instance owner invites an external friend."""
    if not bool(owner_user.get("is_owner")):
        raise PermissionError("only instance owners can issue signup invite codes")
    now = _now()
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    code = "ORB-" + "".join(secrets.choice(alphabet) for _ in range(8))
    cur = db.execute(
        "INSERT INTO invite_codes(code,label,max_uses,used_count,expires_at,created_at) VALUES(?,?,1,0,?,?)",
        (code, (label or "Connections invite").strip()[:80], now + 14 * 86400, now),
    )
    db.execute("INSERT INTO friend_signup_invites(invite_id,owner_id,contact_id) VALUES(?,?,?)",
               (cur.lastrowid, owner_user["id"], contact_id))
    ops.log_ops_action(db, "invite_create", target=label[:40], detail="connections_friend_bundle")
    return code


def contact_invite_token(db, contact):
    """Distinguish a newly sent invitation from one predating a disconnect.

    Use one alias per contact and generation. Copying it twice isn't a fresh
    invitation, and no new private profile version or pending request is needed.
    """
    generation = db.execute("SELECT MAX(id) FROM friend_link_exclusions WHERE host_id=?",
                            (contact["owner_id"],)).fetchone()[0]
    if generation is None:
        return contact["bind_token"]
    db.execute("INSERT INTO friend_contact_invites(contact_id,generation,token) VALUES(?,?,?) "
               "ON CONFLICT(contact_id,generation) DO NOTHING",
               (contact["id"], generation, "inv_" + secrets.token_urlsafe(16)))
    return db.execute("SELECT token FROM friend_contact_invites WHERE contact_id=? AND generation=?",
                      (contact["id"], generation)).fetchone()[0]


def _binding_for_link(db, host_id, token):
    if token.startswith("inv_"):
        alias = db.execute(
            "SELECT c.bind_token, i.generation FROM friend_contact_invites i "
            "JOIN network_contacts c ON c.id=i.contact_id WHERE i.token=? AND c.owner_id=? AND c.linked_user_id IS NULL",
            (token, host_id),
        ).fetchone()
        if not alias:
            raise LookupError("contact invitation expired")
        return alias["bind_token"], alias["generation"]
    return token, 0


def _resolve_binding(db, owner_id, token):
    candidate = db.execute(
        "SELECT * FROM network_contacts WHERE owner_id=? AND linked_user_id IS NULL AND bind_token=?",
        (owner_id, token),
    ).fetchone()
    if not candidate or not token:
        raise LookupError("contact invitation expired")
    return candidate


def _check_named_binding(db, owner_id, token, friend_id):
    # A pending invitation already addressed to a specific account cannot
    # be claimed by a different account via a second request or old link.
    if db.execute(
        "SELECT 1 FROM friendships WHERE requester_id=? AND request_bind=? "
        "AND status='pending' AND addressee_id<>?",
        (owner_id, token, friend_id),
    ).fetchone():
        raise ValueError("contact pending for another account")


def _link_profile(db, owner_id, friend_id, *, token="", circle="friend", explicit=False):
    # A free-form handle can be a phone number or a nickname on another service.
    # Only a binding explicitly chosen by this owner can move private notes.
    if token:
        try:
            candidate = _resolve_binding(db, owner_id, token)
            _check_named_binding(db, owner_id, token, friend_id)
        except (LookupError, ValueError):
            if explicit:
                raise
            return  # Contact was removed after a request was sent.
        if db.execute("SELECT 1 FROM network_contacts WHERE owner_id=? AND linked_user_id=?",
                      (owner_id, friend_id)).fetchone():
            if explicit:
                raise ValueError("friend already has a saved profile")
            return
        expire_signup_invites(db, owner_id, candidate["id"])
        db.execute("DELETE FROM friend_contact_invites WHERE contact_id=?", (candidate["id"],))
        db.execute("UPDATE network_contacts SET linked_user_id=?, bind_token='', updated_at=? WHERE id=?",
                   (friend_id, _now(), candidate["id"]))
    elif circle != "friend":
        upsert_friend_meta(db, owner_id, friend_id, circle=circle)


def _find_friendship_pair(db, uid_a: int, uid_b: int):
    return db.execute(
        "SELECT * FROM friendships WHERE (requester_id=? AND addressee_id=?) OR (requester_id=? AND addressee_id=?) LIMIT 1",
        (uid_a, uid_b, uid_b, uid_a),
    ).fetchone()


def send_friend_request(
    db,
    requester_user: dict,
    target_username_raw: str,
    *,
    note: str = "",
    circle: str = "friend",
    bind_token: str = "",
) -> dict[str, Any]:
    uid = int(requester_user["id"])
    uname = clean_username_lookup(target_username_raw)
    if not uname:
        raise ValueError("username required")
    target = db.execute(
        "SELECT id, username, display_name, home_timezone FROM users WHERE username=? AND is_active=1",
        (uname,),
    ).fetchone()
    if not target:
        raise LookupError("user_not_found")
    target_id = int(target["id"])
    if target_id == uid:
        raise ValueError("cannot add yourself")

    clean_note = (note or "").strip()[:200]
    eff_circle = circle if circle in CIRCLES else "friend"
    now = _now()

    pair = _find_friendship_pair(db, uid, target_id)
    if pair:
        if pair["status"] == "accepted":
            if bind_token:
                _link_profile(db, uid, target_id, token=bind_token, explicit=True)
            return {"status": "already_friends", "friendship_id": int(pair["id"])}
        if int(pair["requester_id"]) == target_id:
            accept_friend_request(db, uid, int(pair["id"]))
            _link_profile(db, uid, target_id, token=bind_token, circle=eff_circle, explicit=True)
            return {"status": "accepted", "friendship_id": int(pair["id"])}
        if bind_token:
            if pair["request_bind"] and pair["request_bind"] != bind_token:
                raise ValueError("request already bound to a different contact")
            db.execute("UPDATE friendships SET request_bind=? WHERE id=?", (bind_token, pair["id"]))
        return {"status": "already_pending", "friendship_id": int(pair["id"])}

    cur = db.execute(
        "INSERT INTO friendships(requester_id,addressee_id,status,note,created_at,updated_at) VALUES(?,?,'pending',?,?,?)",
        (uid, target_id, clean_note, now, now),
    )
    fid = int(cur.lastrowid)
    req_name = requester_user.get("display_name") or requester_user["username"]
    req_uname = requester_user["username"]
    bullets_zh = [f"来自平台成员 @{req_uname}（{requester_user['home_timezone']}）的好友连接邀请。"]
    bullets_en = [f"Friend request from @{req_uname} ({requester_user['home_timezone']})."]
    if clean_note:
        bullets_zh.append(f"附言：{clean_note}")
        bullets_en.append(f"Note: {clean_note}")

    tid = seed.add_triage(
        db,
        target_id,
        "action",
        "navi",
        "friend_request",
        f"{req_name}（@{req_uname}）请求与你在联络舱建立好友连接",
        f"{req_name} (@{req_uname}) sent you a Connections request",
        bullets_zh,
        bullets_en,
        payload={
            "friendship_id": fid,
            "requester_id": uid,
            "requester_username": req_uname,
            "requester_name": req_name,
        },
    )
    db.execute("UPDATE friendships SET triage_id=?,request_bind=?,request_circle=? WHERE id=?",
               (tid, bind_token, eff_circle, fid))
    return {"status": "pending", "friendship_id": fid}


def accept_friend_request(db, actor_uid: int, friendship_id: int) -> dict[str, Any]:
    row = db.execute("SELECT * FROM friendships WHERE id=?", (friendship_id,)).fetchone()
    if not row:
        raise LookupError("friend request not found")
    if int(row["addressee_id"]) != int(actor_uid):
        raise PermissionError("not authorized to accept this request")
    if row["status"] == "accepted":
        return {"status": "accepted", "friendship_id": friendship_id}
    db.execute("UPDATE friendships SET status='accepted',request_bind='',updated_at=? WHERE id=?", (_now(), friendship_id))
    if row["triage_id"]:
        db.execute(
            "UPDATE triage_items SET status='approved' WHERE id=? AND status IN ('pending','snoozed')",
            (row["triage_id"],),
        )
    _link_profile(db, row["requester_id"], row["addressee_id"],
                  token=row["request_bind"], circle=row["request_circle"])
    return {"status": "accepted", "friendship_id": friendship_id}


def decline_friend_request(db, actor_uid: int, friendship_id: int) -> dict[str, Any]:
    row = db.execute("SELECT * FROM friendships WHERE id=?", (friendship_id,)).fetchone()
    if not row:
        raise LookupError("friend request not found")
    if int(row["addressee_id"]) != int(actor_uid) and int(row["requester_id"]) != int(actor_uid):
        raise PermissionError("not authorized")
    if row["status"] != "pending":
        raise LookupError("request already resolved")
    if row["triage_id"]:
        db.execute(
            "UPDATE triage_items SET status='dismissed' WHERE id=? AND status IN ('pending','snoozed')",
            (row["triage_id"],),
        )
    db.execute("DELETE FROM friendships WHERE id=?", (friendship_id,))
    return {"status": "declined", "friendship_id": friendship_id}


def retire_contact_invitations(db, contact):
    """A changed identity must not inherit another person's outstanding consent."""
    expire_signup_invites(db, contact["owner_id"], contact["id"])
    db.execute("DELETE FROM friend_contact_invites WHERE contact_id=?", (contact["id"],))
    if contact["bind_token"]:
        pending = db.execute(
            "SELECT id FROM friendships WHERE requester_id=? AND status='pending' AND request_bind=?",
            (contact["owner_id"], contact["bind_token"]),
        ).fetchall()
        for row in pending:
            decline_friend_request(db, contact["owner_id"], row["id"])


def remove_friendship(db, actor_uid: int, friendship_id: int, *, revoke_calendar=False,
                      expected_calendar: bool | None = None) -> None:
    row = db.execute("SELECT * FROM friendships WHERE id=?", (friendship_id,)).fetchone()
    if not row:
        raise LookupError("friendship not found")
    if actor_uid not in (int(row["requester_id"]), int(row["addressee_id"])):
        raise PermissionError("not authorized")
    if row["status"] != "accepted":
        raise LookupError("friendship not accepted")
    peer = row["addressee_id"] if actor_uid == row["requester_id"] else row["requester_id"]
    if expected_calendar is not None:
        grant = db.execute("SELECT 1 FROM user_delegation_grants WHERE host_user_id=? AND grantee_user_id=?",
                           (actor_uid, peer)).fetchone()
        if bool(grant) != expected_calendar:
            raise ValueError("calendar grant changed")
    if revoke_calendar:
        db.execute("DELETE FROM user_delegation_grants WHERE host_user_id=? AND grantee_user_id=?",
                   (actor_uid, peer))
    for owner, friend in ((actor_uid, peer), (peer, actor_uid)):
        # Removing a friend revokes both existing shortcuts for this pair only.
        # New direct requests and a newly issued general link remain usable.
        db.execute("INSERT OR REPLACE INTO friend_link_exclusions(host_id,peer_id) "
                   "SELECT user_id,? FROM user_friend_links WHERE user_id=? AND enabled=1", (friend, owner))
        db.execute("UPDATE network_contacts SET linked_user_id=NULL,bind_token=?,updated_at=? "
                   "WHERE owner_id=? AND linked_user_id=?",
                   ("bnd_" + secrets.token_urlsafe(12), _now(), owner, friend))
    db.execute("DELETE FROM friendships WHERE id=?", (friendship_id,))


def connect_via_friend_token(
    db,
    viewer_user: dict,
    token: str,
    *,
    bind_token: str = "",
) -> dict[str, Any]:
    tok = (token or "").strip()
    link = db.execute(
        "SELECT l.*, u.id AS host_id, u.username AS host_username, u.display_name AS host_name "
        "FROM user_friend_links l JOIN users u ON u.id=l.user_id "
        "WHERE l.token=? AND l.enabled=1 AND u.is_active=1",
        (tok,),
    ).fetchone()
    if not link:
        raise LookupError("friend link invalid or disabled")
    host_id = int(link["host_id"])
    viewer_id = int(viewer_user["id"])
    if host_id == viewer_id:
        raise ValueError("cannot connect to your own friend link")
    bind_token, generation = _binding_for_link(db, host_id, bind_token)
    if db.execute("SELECT 1 FROM friend_link_exclusions WHERE host_id=? AND peer_id=? AND id>?",
                  (host_id, viewer_id, generation)).fetchone():
        raise LookupError("friend link invalid or disabled")

    now = _now()
    pair = _find_friendship_pair(db, host_id, viewer_id)
    if bind_token:
        if pair and pair["requester_id"] == host_id and pair["request_bind"] and pair["request_bind"] != bind_token:
            raise ValueError("request already bound to a different contact")
        _link_profile(db, host_id, viewer_id, token=bind_token, explicit=True)
    if pair:
        fid = int(pair["id"])
        if pair["status"] != "accepted":
            if bind_token and pair["requester_id"] == host_id:
                db.execute("UPDATE friendships SET request_bind='',request_circle='friend' WHERE id=?", (fid,))
            accept_friend_request(db, pair["addressee_id"], fid)
    else:
        cur = db.execute(
            "INSERT INTO friendships(requester_id,addressee_id,status,note,created_at,updated_at) VALUES(?,?,'accepted','',?,?)",
            (viewer_id, host_id, now, now),
        )
        fid = int(cur.lastrowid)

    return {
        "status": "accepted",
        "friendship_id": fid,
        "friend": {"username": link["host_username"], "display_name": link["host_name"]},
    }


def get_public_friend_link_info(db, token: str, *, bind_token: str = "") -> dict[str, Any]:
    tok = (token or "").strip()
    link = db.execute(
        "SELECT l.*, u.id AS host_id, u.username, u.display_name, u.home_timezone "
        "FROM user_friend_links l JOIN users u ON u.id=l.user_id "
        "WHERE l.token=? AND l.enabled=1 AND u.is_active=1",
        (tok,),
    ).fetchone()
    if not link:
        raise LookupError("friend link not found or disabled")
    bind_name = ""
    if bind_token:
        bind_token, _ = _binding_for_link(db, link["host_id"], bind_token)
        bind_name = _resolve_binding(db, link["host_id"], bind_token)["display_name"]
    mode, _ = ops.effective_registration_mode(db)
    tz = link["home_timezone"]
    return {
        "host": {
            "username": link["username"],
            "display_name": link["display_name"],
            "timezone": tz,
            "city": timezones.city_code(tz),
            "city_name": timezones.city_name(tz),
            "offset": timezones.offset_label(tz),
        },
        "bind_contact_name": bind_name,
        "registration_mode": mode,
    }


def upsert_friend_meta(
    db,
    owner_id: int,
    friend_user_id: int,
    *,
    alias: str | None = None,
    circle: str | None = None,
    role_title: str | None = None,
    contact_hint: str | None = None,
    important_date: str | None = None,
    preferences: str | None = None,
    notes: str | None = None,
) -> None:
    row = db.execute(
        "SELECT * FROM network_contacts WHERE owner_id=? AND linked_user_id=?",
        (owner_id, friend_user_id),
    ).fetchone()
    friend_u = db.execute("SELECT display_name, home_timezone FROM users WHERE id=?", (friend_user_id,)).fetchone()
    default_name = friend_u["display_name"] if friend_u else ""
    default_tz = friend_u["home_timezone"] if friend_u else "Asia/Shanghai"
    now = _now()
    if not row:
        db.execute(
            "INSERT INTO network_contacts("
            "owner_id,linked_user_id,display_name,handle,circle,role_title,timezone,"
            "contact_hint,important_date,preferences,notes,bind_token,created_at,updated_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,'',?,?)",
            (
                owner_id,
                friend_user_id,
                (alias if alias is not None else "").strip()[:80] or default_name,
                "",
                circle if circle in CIRCLES else "friend",
                (role_title or "").strip()[:80],
                default_tz,
                (contact_hint or "").strip()[:120],
                (important_date or "").strip()[:20],
                (preferences or "").strip()[:240],
                (notes or "").strip()[:1000],
                now,
                now,
            ),
        )
        return

    next_alias = (alias.strip()[:80] if alias is not None else row["display_name"]) or default_name
    next_circle = circle if (circle is not None and circle in CIRCLES) else row["circle"]
    next_role = role_title.strip()[:80] if role_title is not None else row["role_title"]
    next_hint = contact_hint.strip()[:120] if contact_hint is not None else row["contact_hint"]
    next_date = important_date.strip()[:20] if important_date is not None else row["important_date"]
    next_pref = preferences.strip()[:240] if preferences is not None else row["preferences"]
    next_notes = notes.strip()[:1000] if notes is not None else row["notes"]
    db.execute(
        "UPDATE network_contacts SET display_name=?, circle=?, role_title=?, contact_hint=?, "
        "important_date=?, preferences=?, notes=?, updated_at=? WHERE id=?",
        (next_alias, next_circle, next_role, next_hint, next_date, next_pref, next_notes, now, row["id"]),
    )


def create_external_contact(
    db,
    owner_id: int,
    *,
    display_name: str,
    handle: str = "",
    circle: str = "friend",
    role_title: str = "",
    timezone: str = "Asia/Shanghai",
    contact_hint: str = "",
    important_date: str = "",
    preferences: str = "",
    notes: str = "",
) -> dict[str, Any]:
    name = (display_name or "").strip()[:80]
    if not name:
        raise ValueError("display_name required")
    tz = timezone if timezones.valid_tz(timezone) else "Asia/Shanghai"
    eff_circle = circle if circle in CIRCLES else "friend"
    bind_tok = "bnd_" + secrets.token_urlsafe(12)
    now = _now()
    cur = db.execute(
        "INSERT INTO network_contacts("
        "owner_id,linked_user_id,display_name,handle,circle,role_title,timezone,"
        "contact_hint,important_date,preferences,notes,bind_token,created_at,updated_at"
        ") VALUES(?,NULL,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            owner_id,
            name,
            clean_handle(handle),
            eff_circle,
            (role_title or "").strip()[:80],
            tz,
            (contact_hint or "").strip()[:120],
            (important_date or "").strip()[:20],
            (preferences or "").strip()[:240],
            (notes or "").strip()[:1000],
            bind_tok,
            now,
            now,
        ),
    )
    row = db.execute("SELECT * FROM network_contacts WHERE id=?", (cur.lastrowid,)).fetchone()
    return serialize_external_contact(row, datetime.now(UTC))


def update_external_contact(
    db,
    owner_id: int,
    contact_id: int,
    changes: dict[str, Any],
) -> dict[str, Any]:
    row = db.execute(
        "SELECT * FROM network_contacts WHERE id=? AND owner_id=? AND linked_user_id IS NULL",
        (contact_id, owner_id),
    ).fetchone()
    if not row:
        raise LookupError("external contact not found")
    updates: dict[str, Any] = {}
    if "display_name" in changes and changes["display_name"] is not None:
        nm = str(changes["display_name"]).strip()[:80]
        if not nm:
            raise ValueError("display_name cannot be empty")
        updates["display_name"] = nm
    if "handle" in changes and changes["handle"] is not None:
        updates["handle"] = clean_handle(str(changes["handle"]))
    if "circle" in changes and changes["circle"] in CIRCLES:
        updates["circle"] = changes["circle"]
    if "role_title" in changes and changes["role_title"] is not None:
        updates["role_title"] = str(changes["role_title"]).strip()[:80]
    if "timezone" in changes and changes["timezone"] is not None:
        if not timezones.valid_tz(str(changes["timezone"])):
            raise ValueError("invalid timezone")
        updates["timezone"] = str(changes["timezone"])
    for key, max_len in (("contact_hint", 120), ("important_date", 20), ("preferences", 240), ("notes", 1000)):
        if key in changes and changes[key] is not None:
            updates[key] = str(changes[key]).strip()[:max_len]
    if updates:
        if any(key in updates and updates[key] != row[key] for key in ("display_name", "handle")):
            retire_contact_invitations(db, row)
            updates["bind_token"] = "bnd_" + secrets.token_urlsafe(12)
        updates["updated_at"] = _now()
        cols = ", ".join(f"{k}=?" for k in updates)
        db.execute(f"UPDATE network_contacts SET {cols} WHERE id=? AND owner_id=?", (*updates.values(), contact_id, owner_id))
        row = db.execute("SELECT * FROM network_contacts WHERE id=?", (contact_id,)).fetchone()
    return serialize_external_contact(row, datetime.now(UTC))


def bind_external_contact_to_user(
    db,
    owner_user: dict,
    contact_id: int,
    username_raw: str,
) -> dict[str, Any]:
    owner_id = int(owner_user["id"])
    contact = db.execute(
        "SELECT * FROM network_contacts WHERE id=? AND owner_id=? AND linked_user_id IS NULL",
        (contact_id, owner_id),
    ).fetchone()
    if not contact:
        raise LookupError("external contact not found")
    uname = clean_username_lookup(username_raw)
    target = db.execute("SELECT id, username FROM users WHERE username=? AND is_active=1", (uname,)).fetchone()
    if not target:
        raise LookupError("user_not_found")
    target_id = int(target["id"])
    if target_id == owner_id:
        raise ValueError("cannot bind contact to yourself")

    if not contact["bind_token"]:
        raise LookupError("contact invitation expired")
    _check_named_binding(db, owner_id, contact["bind_token"], target_id)
    req_res = send_friend_request(db, owner_user, target["username"], circle=contact["circle"],
                                  bind_token=contact["bind_token"])
    if req_res["status"] in ("already_friends", "accepted"):
        return {"status": "merged", "username": target["username"]}
    return {"status": "request_sent", "username": target["username"], "friendship_id": req_res["friendship_id"]}


def _contact_zone(name: str, now_utc: datetime, snapshots: dict | None = None) -> dict[str, Any]:
    if snapshots is not None and name in snapshots:
        return snapshots[name]
    snap = timezones.tz_snapshot(name if timezones.valid_tz(name) else "Asia/Shanghai", now_utc)
    if snapshots is not None:
        snapshots[name] = snap
    return snap


def profile_version(row, friendship_id=None):
    # updated_at uses whole seconds. Include the private row and the relationship
    # identity, never the continuously changing local clock in the UI snapshot.
    payload = json.dumps([friendship_id, dict(row) if row else None], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def serialize_external_contact(row, now_utc: datetime, snapshots: dict | None = None) -> dict[str, Any]:
    bind_tok = row["bind_token"] or ""
    return {
        "id": int(row["id"]),
        "display_name": row["display_name"],
        "handle": row["handle"] or "",
        "circle": row["circle"] if row["circle"] in CIRCLES else "friend",
        "role_title": row["role_title"] or "",
        "timezone": _contact_zone(row["timezone"], now_utc, snapshots),
        "contact_hint": row["contact_hint"] or "",
        "important_date": row["important_date"] or "",
        "preferences": row["preferences"] or "",
        "notes": row["notes"] or "",
        "bind_token": bind_tok,
        "version": profile_version(row),
        "created_at": int(row["created_at"] or 0),
        "updated_at": int(row["updated_at"] or 0),
    }


def build_connections_state(db, user_row, now_utc: datetime) -> dict[str, Any]:
    uid = int(user_row["id"])
    friend_link = ensure_friend_link(db, uid)

    snapshots = {}  # One clock reading per timezone in this response only.
    meta_by_linked: dict[int, Any] = {}
    external_contacts: list[dict[str, Any]] = []
    for c in db.execute(
        "SELECT * FROM network_contacts WHERE owner_id=? ORDER BY updated_at DESC, id DESC",
        (uid,),
    ).fetchall():
        if c["linked_user_id"] is not None:
            meta_by_linked[int(c["linked_user_id"])] = c
        else:
            external_contacts.append(serialize_external_contact(c, now_utc, snapshots))

    friends: list[dict[str, Any]] = []
    incoming: list[dict[str, Any]] = []
    outgoing: list[dict[str, Any]] = []

    f_rows = db.execute(
        "SELECT f.*, "
        "u_req.username AS req_username, u_req.display_name AS req_name, u_req.home_timezone AS req_tz, u_req.is_active AS req_active, "
        "u_add.username AS add_username, u_add.display_name AS add_name, u_add.home_timezone AS add_tz, u_add.is_active AS add_active "
        "FROM friendships f "
        "JOIN users u_req ON u_req.id=f.requester_id "
        "JOIN users u_add ON u_add.id=f.addressee_id "
        "WHERE f.requester_id=? OR f.addressee_id=? "
        "ORDER BY f.updated_at DESC, f.id DESC",
        (uid, uid),
    ).fetchall()

    for r in f_rows:
        is_req = int(r["requester_id"]) == uid
        peer_uid = int(r["addressee_id"] if is_req else r["requester_id"])
        peer_active = bool(r["add_active"] if is_req else r["req_active"])
        if not peer_active:
            continue
        peer_uname = r["add_username"] if is_req else r["req_username"]
        peer_name = r["add_name"] if is_req else r["req_name"]
        peer_tz = r["add_tz"] if is_req else r["req_tz"]
        snap = _contact_zone(peer_tz, now_utc, snapshots)

        if r["status"] == "accepted":
            meta = meta_by_linked.get(peer_uid)
            alias = ""
            if meta and meta["display_name"] and meta["display_name"] != peer_name:
                alias = meta["display_name"]
            friends.append({
                "friendship_id": int(r["id"]),
                "version": profile_version(meta, int(r["id"])),
                "contact_id": int(meta["id"]) if meta else None,
                "user_id": peer_uid,
                "username": peer_uname,
                "display_name": peer_name,
                "alias": alias,
                "circle": (meta["circle"] if (meta and meta["circle"] in CIRCLES) else "friend"),
                "role_title": meta["role_title"] if meta else "",
                "timezone": snap,
                "contact_hint": meta["contact_hint"] if meta else "",
                "important_date": meta["important_date"] if meta else "",
                "preferences": meta["preferences"] if meta else "",
                "notes": meta["notes"] if meta else "",
                "connected_at": int(r["updated_at"] or r["created_at"] or 0),
            })
        elif is_req:
            outgoing.append({
                "id": int(r["id"]),
                "to_user_id": peer_uid,
                "username": peer_uname,
                "display_name": peer_name,
                "timezone": snap,
                "note": r["note"] or "",
                "created_at": int(r["created_at"] or 0),
            })
        else:
            incoming.append({
                "id": int(r["id"]),
                "from_user_id": peer_uid,
                "username": peer_uname,
                "display_name": peer_name,
                "timezone": snap,
                "note": r["note"] or "",
                "created_at": int(r["created_at"] or 0),
            })

    return {
        "friends": friends,
        "external_contacts": external_contacts,
        "incoming_requests": incoming,
        "outgoing_requests": outgoing,
        "friend_link": friend_link,
        "can_issue_signup_invite": bool(user_row["is_owner"]),
    }

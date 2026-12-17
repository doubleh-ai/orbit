"""Preserve personal itinerary assignments across roster changes and restores."""

import json
import secrets

from . import travel, trip_notifications


# This prefix cannot belong to a registered account. Keep it out of new guest handles too.
FORMER_PREFIX = "已移除_"
PENDING_PREFIX = "待确认_"


def _restorable_tracks(db, project_id):
    # Read only references, never message bodies. A chat can affect several
    # trips, so check each snapshot's own project rather than the chat cabin.
    for row in db.execute("""
        SELECT id,entity_kind,payload_json FROM trash_items
        WHERE entity_kind IN ('trip_item','trip_item_version') AND CASE WHEN json_valid(payload_json) THEN
          COALESCE(json_extract(payload_json,'$.trip_item.project_id'),json_extract(payload_json,'$.project_id')) END=?
    """, (project_id,)).fetchall():
        key = "trip_item" if row["entity_kind"] == "trip_item" else "fields"
        fields = json.loads(row["payload_json"]).get(key)
        if isinstance(fields, dict):
            yield "trash_items", "payload_json", row["id"], f"$.{key}.travelers_json", fields.get("travelers_json")

    for table, column, status in (("autopilot_runs", "undo_payload", "status='completed'"),
                                  ("agent_messages", "applied_refs_json", "action_state='applied'")):
        rows = db.execute(f"""
            SELECT id,{column} FROM {table} WHERE {status}
            AND instr({column},'trip_item') AND EXISTS (
                SELECT 1 FROM json_tree(CASE WHEN json_valid({column}) THEN {column} END)
                WHERE key='project_id' AND value=?
            )
        """, (project_id,)).fetchall()
        for row in rows:
            data = json.loads(row[column])
            refs = data if table == "agent_messages" else [{"undo": data}]
            if not isinstance(refs, list):
                continue
            for index, ref in enumerate(refs):
                undo = ref.get("undo") if isinstance(ref, dict) else None
                if not isinstance(undo, dict):
                    continue
                if undo.get("kind") not in ("restore_deleted_trip_item", "restore_trip_item"):
                    continue
                key = "snapshot" if undo["kind"] == "restore_deleted_trip_item" else "prev"
                fields = undo.get(key)
                if isinstance(fields, dict) and fields.get("project_id") == project_id:
                    path = f"$[{index}].undo" if table == "agent_messages" else "$"
                    yield table, column, row["id"], f"{path}.{key}.travelers_json", fields.get("travelers_json")


def _reassigned(raw, replacements):
    keys = travel.parse_travelers_json(raw)
    if not any(key in replacements for key in keys):
        return None
    return json.dumps(list(dict.fromkeys(replacements.get(key, key) for key in keys)), ensure_ascii=False)


def _rewrite_tracks(db, project_id, replacements):
    """Change active and restorable assignments together. [] always means everyone."""
    rows = db.execute("SELECT id,kind,travelers_json FROM trip_items WHERE project_id=? "
                      "AND travelers_json NOT IN ('','[]')", (project_id,)).fetchall()
    for row in rows:
        replacement = _reassigned(row["travelers_json"], replacements)
        if replacement:
            db.execute("UPDATE trip_items SET travelers_json=? WHERE id=?", (replacement, row["id"]))
            if row["kind"] == "transit":
                trip_notifications.itinerary_changed(db, project_id, row["id"])
    for table, column, row_id, path, raw in _restorable_tracks(db, project_id):
        replacement = _reassigned(raw, replacements)
        if replacement:
            db.execute(f"UPDATE {table} SET {column}=json_set({column}, ?, ?) WHERE id=?",
                       (path, replacement, row_id))


def retire_companion(db, project_id, target):
    _rewrite_tracks(db, project_id, {target: FORMER_PREFIX + secrets.token_hex(8)})


def _old_aliases(accounts, companions):
    # Previous versions stripped punctuation at BOTH ends. Empty lists cannot
    # be disambiguated from a genuine group booking and must be left alone.
    owners = {}
    for account in accounts:
        if key := account.strip("._-"):
            owners.setdefault(key, set()).add(account)
    guests = {guest["username"] for guest in travel.parse_companions_json(companions)}
    replacements = {}
    for key, possible in owners.items():
        if possible == {key}:
            continue
        # A shortened key shared with an account or guest has lost its owner.
        # Keep the booking in the overview until an editor chooses a passenger.
        replacements[key] = (next(iter(possible)) if len(possible) == 1 and key not in guests
                             else PENDING_PREFIX + secrets.token_hex(8))
    return replacements


def migrate_account_tracks(db):
    """Once per database, repair provable legacy assignments without granting access."""
    names = dict(db.execute("SELECT id,username FROM users"))
    if all(name == name.strip("._-") for name in names.values()):
        return
    by_trip = {}
    for pid, uid in db.execute("""
        SELECT project_id,user_id FROM project_members
        UNION SELECT l.project_id,p.user_id FROM ledger_participants p JOIN ledgers l ON p.ledger_id=l.id
        UNION SELECT l.project_id,r.user_id FROM ledger_retired_keys r JOIN ledgers l ON r.ledger_id=l.id
    """):
        if pid is not None and uid in names:
            by_trip.setdefault(pid, set()).add(names[uid])
    for project in db.execute("SELECT id,companions_json FROM projects WHERE domain='trip'").fetchall():
        pid = project["id"]
        replacements = _old_aliases(by_trip.get(pid, ()), project["companions_json"])
        if not replacements:
            continue
        db.execute("UPDATE projects SET members_version=hex(randomblob(16)) WHERE id=?", (pid,))
        # A watch is scoped to a user ID. Its booking still has to pass the
        # usual per-person and revision checks before any notification.
        db.execute("""UPDATE trip_watches SET traveler=(SELECT username FROM users WHERE id=trip_watches.user_id)
                      WHERE project_id=? AND user_id IN (SELECT id FROM users WHERE trim(username,'._-')=trip_watches.traveler)
                      AND status IN ('active','paused')""", (pid,))
        _rewrite_tracks(db, pid, replacements)

    # Deleted trips are restored privately. Their account evidence is in
    # the ledger snapshot, never in the current membership of a different trip.
    for row in db.execute("SELECT id,payload_json FROM trash_items WHERE entity_kind='trip' "
                          "AND json_valid(payload_json)").fetchall():
        payload = json.loads(row["payload_json"])
        project = payload.get("project") or {}
        book = payload.get("trip_ledger") or {}
        ids = {project.get("owner_id"), *(book.get("retired_keys") or {}).values()}
        ids.update(p.get("user_id") for p in book.get("participants", []))
        ids.update(m.get("user_id") for m in payload.get("members", []))
        replacements = _old_aliases({names[uid] for uid in ids if uid in names}, project.get("companions_json"))
        if not replacements or not project.get("id"):
            continue
        if db.execute("SELECT 1 FROM projects WHERE id=?", (project["id"],)).fetchone():
            continue
        _rewrite_tracks(db, project["id"], replacements)
        changed = False
        for item in payload.get("trip_items") or []:
            if replacement := _reassigned(item.get("travelers_json"), replacements):
                item["travelers_json"] = replacement
                changed = True
        if changed:
            db.execute("UPDATE trash_items SET payload_json=? WHERE id=?",
                       (json.dumps(payload, ensure_ascii=False), row["id"]))

"""Private, versioned work left over from a turn. Never dispatch an external side effect."""

import hashlib
import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import product
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from . import expense_split, ledger, personal_requests, schedule, seed, skill_privacy, travel
from .assistant_queries import both, departure_times, after_arrival, needs_departure


def choice(value, zh, en):
    return {"value": value, "label": both(zh, en)}


def scope(body, turn):
    return json.dumps(
        [
            body.mode,
            turn.lead if body.mode == "direct" else "",
            body.cabin,
            body.project_id or turn.page.get("project_id"),
            turn.page.get("ledger_id"),
        ]
    )


def create(db, uid, origin, channel, kind, agent, payload, check_at=None):
    now = int(time.time())
    fid = db.execute(
        "INSERT INTO assistant_followups(user_id,origin,scope,kind,agent,payload,check_at,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (uid, origin, channel, kind, agent, json.dumps(payload), check_at, now, now),
    ).lastrowid
    if kind == "check" and not db.execute(
        "SELECT 1 FROM assistant_followups WHERE id=? AND user_id=? AND origin IS ? AND scope=? "
        "AND kind='check' AND status='waiting' AND check_at IS ? AND payload=?",
        (fid, uid, origin, channel, check_at, json.dumps(payload)),
    ).fetchone():
        raise HTTPException(409, "Could not verify follow-up creation.")
    return fid


def visible(db, uid, p):
    if (
        p.get("project")
        and not db.execute(
            "SELECT 1 FROM project_members WHERE project_id=? AND user_id=?", (p["project"], uid)
        ).fetchone()
    ):
        return False
    if (
        p.get("vault_id")
        and not db.execute(
            "SELECT 1 FROM life_vault WHERE id=? AND user_id=? AND expiry_date=?",
            (p["vault_id"], uid, p["expiry"]),
        ).fetchone()
    ):
        return False
    if p.get('vault_kind') and not db.execute(
        "SELECT 1 FROM life_vault WHERE id=? AND user_id=? AND kind=? AND title_zh=? AND title_en=?",
        (p['vault_id'], uid, p['vault_kind'], p['vault_title']['zh'], p['vault_title']['en']),
    ).fetchone():
        return False
    if p.get("ledger") and not ledger.member_book(db, p["ledger"], uid):
        return False
    return True


def update(db, row, p, *, status="waiting", at=None):
    if row["notified"]:
        db.execute(
            "UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL,missed=0 "
            "WHERE id=? AND user_id=? AND status IN ('pending','snoozed')",
            (row["notified"], row["user_id"]),
        )
    db.execute(
        "UPDATE assistant_followups SET status=?,version=version+1,updated_at=unixepoch(),check_at=?,notified=NULL,"
        "payload=? WHERE id=? AND user_id=?",
        (status, at, json.dumps(p), row["id"], row["user_id"]),
    )
    if row["kind"] == "check" and not db.execute(
        "SELECT 1 FROM assistant_followups WHERE id=? AND user_id=? AND kind='check' AND version=? "
        "AND status=? AND check_at IS ? AND notified IS NULL AND payload=?",
        (row["id"], row["user_id"], row["version"] + 1, status, at, json.dumps(p)),
    ).fetchone():
        raise HTTPException(409, "Could not verify the follow-up change.")


def revise_expense(db, row, payload):
    """An expense edit must not dismiss its independent Today check or reset a snooze."""
    if not db.execute(
        "UPDATE assistant_followups SET payload=?,updated_at=unixepoch(),version=version+1 "
        "WHERE id=? AND user_id=? AND version=? AND kind='expense' AND status='waiting'",
        (json.dumps(payload), row["id"], row["user_id"], row["version"]),
    ).rowcount:
        raise HTTPException(409, "Review the current expense.")
    if row["notified"]:
        db.execute(
            "UPDATE triage_items SET title_zh=?,title_en=?,bullets_json=? WHERE id=? AND user_id=? "
            "AND kind='followup' AND json_extract(payload_json,'$.followup_id')=? AND status IN ('pending','snoozed')",
            ("跟进 · " + payload["title"]["zh"], "Follow up · " + payload["title"]["en"],
             json.dumps({lang: [payload["detail"][lang]] for lang in ("zh", "en")}),
             row["notified"], row["user_id"], row["id"]),
        )


def _source_outcome(db, uid, p):
    """Resolve against the original source, including the owner of unassigned tasks."""
    if not visible(db, uid, p):
        return "cancelled"
    if p.get("task"):
        task = db.execute(
            "SELECT status FROM tasks WHERE id=? AND project_id IS ? AND (project_id IS NOT NULL OR owner_id=?)",
            (p["task"], p.get("project"), uid),
        ).fetchone()
        if not task:
            return "cancelled"
        if task["status"] == "done":
            return "done"
    return None


def reconcile_notices(db, uid=None):
    """Only the current notice can be woken or counted, even after a trash restore."""
    # Keep the all-account timer on triage_user_kind too, skipping historical cards.
    recipients = "t.user_id=?" if uid is not None else "t.user_id IN (SELECT id FROM users)"
    rows = db.execute(
        "SELECT t.id AS notice_id,t.user_id AS recipient,f.* FROM triage_items t "
        "LEFT JOIN assistant_followups f ON f.id=CASE WHEN json_valid(t.payload_json) "
        "THEN json_extract(t.payload_json,'$.followup_id') END AND f.user_id=t.user_id "
        f"WHERE {recipients} AND t.kind='followup' AND t.status IN ('pending','snoozed') "
        "AND CASE WHEN json_valid(t.payload_json) THEN json_type(t.payload_json,'$.followup_id') END='integer'",
        (uid,) if uid is not None else (),
    ).fetchall()
    retired = 0
    for row in rows:
        outcome = None
        if row["notified"] == row["notice_id"] and row["status"] == "waiting" and row["check_at"] is None:
            payload = json.loads(row["payload"])
            outcome = _source_outcome(db, row["recipient"], payload)
            if not outcome and not payload.get("summary_only"):
                continue
        if not db.in_transaction:
            # The background pass can race a reschedule. Recheck under lock only when a write is needed.
            db.execute("BEGIN IMMEDIATE")
            return reconcile_notices(db, uid)
        if outcome:
            update(db, row, payload, status=outcome)
        else:
            db.execute(
                "UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL,missed=0 "
                "WHERE id=? AND user_id=? AND status IN ('pending','snoozed')",
                (row["notice_id"], row["recipient"]),
            )
        retired += 1
    return retired


def due(db, uid=None, *, now=None):
    now = int(now.timestamp() if now is not None else time.time())
    changed = bool(reconcile_notices(db, uid))
    rows = db.execute(
        "SELECT * FROM assistant_followups WHERE status='waiting' AND check_at<=? AND (? IS NULL OR user_id=?)",
        (now, uid, uid),
    ).fetchall()
    for row in rows:
        p = json.loads(row["payload"])
        if not db.execute(
            "UPDATE assistant_followups SET check_at=NULL WHERE id=? AND check_at<=? "
            "AND status='waiting' AND version=?",
            (row["id"], now, row["version"]),
        ).rowcount:
            continue
        changed = True
        outcome = _source_outcome(db, row["user_id"], p)
        if outcome:
            update(db, row, p, status=outcome)
            continue
        if p.get('summary_only'):
            db.execute("UPDATE assistant_followups SET updated_at=?,version=version+1 WHERE id=?", (now, row['id']))
            continue
        reminder = seed.add_triage(
            db,
            row["user_id"],
            "action",
            row["agent"],
            "followup",
            "跟进 · " + p["title"]["zh"],
            "Follow up · " + p["title"]["en"],
            [p["detail"]["zh"]],
            [p["detail"]["en"]],
            payload={"followup_id": row["id"]},
            pid=p.get("project"),
        )
        db.execute(
            "UPDATE assistant_followups SET notified=?,updated_at=?,version=version+1 WHERE id=?",
            (reminder, now, row["id"]),
        )
    return changed


def flight_item(db, uid, reference):
    """Resolve an inferred leg by its identity and the current passenger, not an old number."""
    item = db.execute(
        "SELECT t.*,p.start_date,p.timezone,date(p.start_date,printf('%+d days',t.day_index-1)) AS service_day,"
        "u.username FROM trip_items t JOIN projects p ON p.id=t.project_id AND p.domain='trip' "
        "JOIN project_members m ON m.project_id=t.project_id JOIN users u ON u.id=m.user_id "
        "WHERE t.id=? AND t.project_id=? AND t.kind='transit' AND u.id=?",
        (reference.get("item_id"), reference.get("trip_id"), uid),
    ).fetchone()
    return item if item and travel.item_applies_to_traveler(dict(item), item["username"]) else None


def readable_flight(db, uid, reference):
    """An inferred itinerary can belong to a different project than the open chat."""
    if not reference or ("trip_id" not in reference and "item_id" not in reference):
        return True
    return flight_item(db, uid, reference) is not None


def readable_chat(db, uid, row, *, member_projects=None):
    meta = json.loads(row["meta_json"])
    project = meta.get("scope_project") or row["project_id"]
    # State has already selected this user's memberships in the same transaction.
    # Keep checking ledger and individual passenger visibility independently.
    if member_projects is not None and type(project) is int and project in member_projects:
        project = None
    return visible(db, uid, {"project": project, "ledger": meta.get("ledger_id")}) and readable_flight(
        db, uid, meta.get("flight_lookup")
    )


def _plan_key(row, plan, meta):
    """A chat may repeat generic copy. Match only a replay of the same proposed actions in one request."""
    origin = plan.get("user_message_id")
    if plan.get("kind") != "structured_plan" or type(origin) is not int or origin <= 0:
        return None
    return (origin, row["mode"], row["speaker_slug"], row["project_id"], meta.get("scope_project"),
            meta.get("ledger_id"), meta.get("cabin"), meta.get("direct_target"),
            json.dumps(plan.get("queued"), sort_keys=True))


def _plan_replays(db, uid, message, plan):
    key = _plan_key(message, plan, json.loads(message["meta_json"]))
    if key is None:
        return
    candidates = db.execute("""
        SELECT id,project_id,mode,speaker_slug,sender_kind,action_state,action_json,meta_json,
               applied_task_id,applied_refs_json
        FROM agent_messages WHERE user_id=? AND sender_kind='agent' AND id>? AND id!=?
        AND CASE WHEN json_valid(action_json) THEN json_extract(action_json,'$.user_message_id') END=?
    """, (uid, plan["user_message_id"], message["id"], plan["user_message_id"])).fetchall()
    for other in candidates:
        copy = json.loads(other["action_json"])
        if _plan_key(other, copy, json.loads(other["meta_json"])) != key:
            continue
        if other["action_state"]:
            raise HTTPException(409, "this proposal has already been handled")
        yield other, copy


def retire_plan_replays(db, uid, message, plan):
    """Called in the approval transaction, before applying or clearing the queued actions."""
    for other, copy in _plan_replays(db, uid, message, plan):
        # Keep the message, original proposal and its link to the reviewed copy.
        # Even an all-skipped approval must not resurrect a second approval button.
        copy["replayed_by"] = message["id"]
        copy["replayed_queue"], copy["queued"] = copy["queued"], []
        db.execute("UPDATE agent_messages SET action_json=? WHERE user_id=? AND id=?",
                   (json.dumps(copy, ensure_ascii=False), uid, other["id"]))


def plan_origin(db, message, plan):
    """Link only to an earlier, readable request by this user in the same conversation."""
    origin = plan.get("user_message_id")
    if db is None or type(origin) is not int or not 0 < origin < message["id"]:
        return None
    row = db.execute(
        "SELECT project_id,meta_json FROM agent_messages WHERE id=? AND user_id=? AND sender_kind='user' AND mode=?",
        (origin, message["user_id"], message["mode"]),
    ).fetchone()
    if row and readable_chat(db, message["user_id"], row):
        return origin
    return None


def can_discard(message, plan):
    # Autopilot can commit part of a plan before review. Its outer state
    # remains empty and the only receipt may be in the individual steps.
    if (not plan or message["sender_kind"] != "agent" or message["action_state"]
            or message["applied_task_id"] is not None or json.loads(message["applied_refs_json"] or "[]")
            or plan.get("_runs") or plan.get("scheduled_by")):
        return False
    if plan.get("kind") != "structured_plan":
        return bool(plan.get("steps")) if plan.get("kind") == "manifest" else bool(plan.get("kind"))
    return bool(plan.get("queued")) and all(
        step.get("status") in ("queued", "pending", "skipped") for step in plan.get("results", [])
    )


def discard_plan(db, uid, message, plan):
    """Retire only an untouched draft and its exact replays under the caller's write lock.

    Clearing the action takes it out of the legacy pending index and prevents
    older clients from applying or undoing it. No business record is touched.
    """
    for row, draft in [(message, plan), *_plan_replays(db, uid, message, plan)]:
        if not can_discard(row, draft) or not readable_chat(db, uid, row):
            raise HTTPException(409, "proposal no longer pending")
        meta = json.loads(row["meta_json"])
        meta.update(discarded=True, ui_intents=[], reply_kind="grounded_qa", bullets=[])
        db.execute(
            "UPDATE agent_messages SET action_json='',meta_json=?,content_zh=?,content_en=? "
            "WHERE id=? AND user_id=? AND action_state=''",
            (json.dumps(meta, ensure_ascii=False), "已放弃这份提案，未执行任何操作。",
             "Proposal discarded. Nothing was applied.", row["id"], uid),
        )


_PLAN_LABELS = {
    "create_task": ("新建任务", "Create task"), "update_task": ("更新任务", "Update task"),
    "move_task": ("移动任务", "Move task"), "create_block": ("新建日程", "Schedule"),
    "move_block": ("调整日程", "Reschedule"), "delete_block": ("删除日程", "Delete event"),
    "create_trip": ("新建行程", "Create trip"), "create_trip_item": ("添加行程项", "Add trip item"),
    "create_booking": ("添加预订", "Add booking"), "update_trip_item": ("调整行程项", "Update trip item"),
    "delete_trip_item": ("删除行程项", "Delete trip item"), "create_trip_todo": ("添加行程待办", "Add trip task"),
    "add_trip_expense": ("记录行程开销", "Record trip expense"), "add_ledger_expense": ("记账", "Record expense"),
    "update_trip_memo": ("更新行程备注", "Update trip notes"), "create_contact": ("新增联系人", "Add contact"),
    "toggle_habit": ("更新习惯", "Update habit"), "save_memory": ("保存记忆", "Save memory"),
    "create_vault_item": ("新增生活存档", "Add vault item"), "update_vault_item": ("更新生活存档", "Update vault item"),
}


def _plan_summary(plan, projects):
    """Use the queued operation, never the raw request, findings or private record contents."""
    if plan["kind"] == "structured_plan":
        steps = [q["action"] for q in plan["queued"]]
    else:
        steps = plan["steps"] if plan["kind"] == "manifest" else [plan]
    labels = []
    when = ""
    for step in steps[:2]:
        kind = step.get("type") or step.get("kind")
        zh, en = _PLAN_LABELS.get(kind, ("聊天提案", "Chat proposal"))
        # A target can differ from the chat's own project. Avoid previewing
        # details after access changes. Private data stays inside the chat.
        readable = all(not step.get(key) or step[key] in projects
                       for key in ("project_id", "source_project_id", "destination_project_id"))
        if readable and kind in ("create_task", "update_task", "move_task", "create_block", "move_block", "delete_block"):
            title = " ".join(skill_privacy.redact(step.get("title") or "").split())
            if title:
                short = title if len(title) <= 48 else title[:47] + "…"
                zh, en = f"{zh} · {short}", f"{en} · {short}"
            day = step.get("date") if kind in ("create_block", "move_block") else step.get("due_date")
            if not labels and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or ""):
                when = f" · {day}"
                start = step.get("start_time") or step.get("start")
                if re.fullmatch(r"\d{2}:\d{2}", start or ""):
                    when += " " + start
        labels.append((zh, en))
    title = both(*(labels[0] if labels else ("聊天提案", "Chat proposal")))
    zh, en = f"待确认 {len(steps)} 项{when}", f"{len(steps)} awaiting confirmation{when}"
    if len(labels) > 1:
        zh, en = f"{zh} · {labels[1][0]}", f"{en} · {labels[1][1]}"
    return title, both(zh, en)


def pending_plans(db, uid):
    """Expose only a summary. A handled copy takes precedence over an older pending replay."""
    pending, origins = [], []
    for row in db.execute(
        "SELECT * FROM agent_messages WHERE user_id=? AND sender_kind='agent' "
        "AND action_state='' AND action_json!='' ORDER BY id DESC", (uid,),
    ):
        if not readable_chat(db, uid, row):
            continue
        plan = json.loads(row["action_json"])
        if plan.get("kind") == "structured_plan" and not plan.get("queued"):
            continue
        meta = json.loads(row["meta_json"])
        key = _plan_key(row, plan, meta)
        if key is not None:
            origins.append(plan["user_message_id"])
        pending.append((row, meta, key, plan))

    # Replies always follow their originating user message. Only inspect handled
    # replies that could be siblings of a still-open proposal, never the entire history.
    seen = set()
    if origins:
        for row in db.execute(
            "SELECT project_id,mode,speaker_slug,action_json,meta_json FROM agent_messages "
            "WHERE user_id=? AND id>? AND sender_kind='agent' AND action_state!='' AND action_json!=''",
            (uid, min(origins)),
        ):
            seen.add(_plan_key(row, json.loads(row["action_json"]), json.loads(row["meta_json"])))
    if not pending:
        return
    projects = {p[0] for p in db.execute("SELECT project_id FROM project_members WHERE user_id=?", (uid,))}
    displayed = Counter()
    for row, meta, key, plan in pending:
        if key is not None:
            if key in seen:
                continue
            seen.add(key)
        title, detail = _plan_summary(plan, projects)
        # Different requests must not be merged, even if both their visible
        # contents and the minute shown in Today are identical.
        label = (title["zh"], detail["zh"], row["created_at"] // 60)
        displayed[label] += 1
        if (n := displayed[label]) > 1:
            detail = both(f"{detail['zh']} · 同名第 {n} 份", f"{detail['en']} · Same title ({n})")
        yield {
            "id": -row["id"],
            "message_id": row["id"],
            "mode": row["mode"],
            "target": meta.get("direct_target", row["speaker_slug"]),
            "cabin": meta.get("cabin", "triage"),
            "version": 1,
            "agent": row["speaker_slug"],
            "kind": "plan",
            "status": "waiting",
            "check_at": None,
            "choices": [],
            "updated_at": row["created_at"],
            "title": title,
            "detail": detail,
            "can_discard": can_discard(row, plan),
        }


def for_today(db, uid, *, reviewed_items=None):
    # State already reconciles stale follow-ups in its writable transaction.
    if reviewed_items is None:
        reviewed_items = list_items(db, uid)
    items = [*reviewed_items, *pending_plans(db, uid)]
    priority = {"waiting": 0, "failed": 0, "paused": 1}
    return sorted(items, key=lambda row: (priority.get(row["status"], 2), -row["updated_at"]))


def list_items(db, uid, *, channel=None):
    items = []
    zone = None
    for row in db.execute(
        "SELECT f.*,t.status AS reminder_status,t.wake_at,t.focus_after FROM assistant_followups f "
        "LEFT JOIN triage_items t ON t.id=f.notified AND t.user_id=f.user_id "
        "WHERE f.user_id=? AND (? IS NULL OR f.scope=?) "
        "ORDER BY f.status IN ('waiting','failed') DESC,f.updated_at DESC,f.id DESC",
        (uid, channel, channel),
    ):
        p = json.loads(row["payload"])
        outcome = _source_outcome(db, uid, p)
        if row["status"] == "waiting" and row["reminder_status"] == "approved" and row["kind"] == "check":
            outcome = outcome or "done"
        if outcome and row["status"] in ("waiting", "paused", "failed"):
            update(db, row, p, status=outcome)
            if outcome == "done":
                # Return the same history item now that the next refresh would see.
                row = db.execute("SELECT * FROM assistant_followups WHERE id=?", (row["id"],)).fetchone()
        if outcome == "cancelled":
            continue
        if row["status"] == "waiting" and row["kind"] == "relief":
            zone = zone or ZoneInfo(db.execute("SELECT home_timezone FROM users WHERE id=?", (uid,)).fetchone()[0])
            if p["day"] != datetime.now(zone).date().isoformat():
                update(db, row, p, status="cancelled")
                continue
        choices = p.get("choices", []) if row["status"] in ("waiting", "failed") else []
        if choices and p.get("books"):
            allowed = {
                k
                for k, (_, members, name) in p["books"].items()
                if ledger.can_write(book := ledger.member_book(db, int(k), uid))
                and book["name_zh"] == name
                and not ledger.debt.is_debt(book)
                and members == [m[0] for m in _expense_people(db, p, k)]
            }
            choices = [c for c in choices if c["value"].split("-")[-1] in allowed
                       and current_expense_selection(db, p, c['value'])]
        detail = p.get("result", p["detail"]).copy()
        if row["kind"] == "expense" and row["status"] == "cancelled":
            detail = both("这笔费用已取消，未入账。", "Draft cancelled. No expense was recorded.")
        if row["kind"] == "expense" and row["status"] == "waiting" and not choices and not p.get("needs_members"):
            detail = both(
                "可写账本或分摊人已经改变。请取消后按最新名单重新提出。",
                "Book access or membership changed. Cancel and start again.",
            )
        if row["kind"] == "expense" and row["status"] == "waiting" and not 0 < p.get("amount", 0) < 100_000_000:
            choices = []
            detail = both("金额超出范围，请先更正金额。", "The amount is out of range. Correct it before recording.")
        if row["kind"] == "check" and row["status"] != "waiting":
            if row["status"] == "paused":
                detail = both("暂停期间不会提醒。恢复时再选时间。", "No reminders while paused. Choose a time when you resume.")
            elif row["status"] == "cancelled":
                detail = both("已停止跟进，不再提醒。", "Follow-up stopped. No further reminders.")
            elif row["status"] == "done" and not p.get("result"):
                detail = both("已完成跟进。", "Follow-up completed.")
        # Keep the complete text for chat and old clients. Today renders the fields separately.
        description = detail.copy()
        if p.get("note"):
            detail = {k: v + " · " + p["note"] for k, v in detail.items()}
        if row['status'] == 'waiting' and p.get('summary_only'):
            detail['zh'] += " · 此项只在「今天」汇总"
            detail['en'] += " · This item appears in Today only"
        if row["status"] == "waiting" and row["kind"] == "check":
            snoozed = row["reminder_status"] == "snoozed"
            stamp = row["wake_at"] if snoozed else row["check_at"]
            if snoozed and row["focus_after"] is not None:
                detail["zh"] += " · 下次专注结束时提醒"
                detail["en"] += " · After your next focus session"
            elif stamp:
                zone = zone or ZoneInfo(db.execute("SELECT home_timezone FROM users WHERE id=?", (uid,)).fetchone()[0])
                when = datetime.fromtimestamp(stamp, zone).strftime("%Y-%m-%d %H:%M") + " · " + zone.key
                detail["zh"] += (" · 稍后提醒 " if snoozed else " · 下次核对 ") + when
                detail["en"] += (" · Snoozed until " if snoozed else " · Next check ") + when
            elif snoozed or p.get("summary_only"):
                detail["zh"] += " · 可在今天核对"
                detail["en"] += " · Ready to review in Today"
        items.append(
            {
                **{k: row[k] for k in ("id", "agent", "kind", "status", "version", "check_at")},
                "choices": choices,
                "title": p["title"],
                "detail": detail,
                "description": description,
                "note": p.get("note", ""),
                "summary_only": bool(p.get("summary_only")),
                **({"notice_id": row["notified"]} if row["kind"] == "check" and row["notified"] else {}),
                "ledger_id": p.get("ledger"),
                **({'vault_id': p['vault_id']} if p.get('vault_id') else {}),
                "updated_at": row["updated_at"],
            }
        )
        if row["kind"] == "expense":
            mode, target, cabin, project, book = json.loads(row["scope"])
            items[-1]["expense_scope"] = {"mode": mode, "target": target, "cabin": cabin,
                                         "project_id": project, "ledger_id": book}
            if "amount" in p and "currency" in p:
                items[-1]["expense"] = _expense_receipt(db, row, p)
                if row["status"] == "done" and p.get("entry") and p.get("ledger"):
                    items[-1]["expense"]["entry_id"] = p["entry"]
    return items


def _expense_receipt(db, row, p):
    """Only expose the user's draft fields, never the internal account or participant snapshots."""
    result = {
        "origin": row["origin"], "last_message_id": p.get("last_message_id", row["origin"]),
        "label": p.get("label", p["title"]["zh"]), "amount": p["amount"], "currency": p["currency"],
        "can_split": can_resize_split(p), "needs_members": bool(p.get("needs_members")),
        **{key: p[key] for key in ("headcount", "participant_names") if key in p},
    }
    if p.get("reminder") and p["reminder"][1] > time.time():
        rid, wake, title = p["reminder"]
        reminder = db.execute(
            "SELECT u.home_timezone FROM triage_items t JOIN users u ON t.user_id=u.id "
            "WHERE t.user_id=? AND t.id=? AND t.kind='personal_reminder' AND t.status='snoozed' "
            "AND t.wake_at=? AND t.wake_at>unixepoch() AND t.title_zh=? "
            "AND json_extract(t.payload_json,'$.channel')=? AND json_extract(t.payload_json,'$.origin')=? "
            "AND json_extract(t.payload_json,'$.timezone')=u.home_timezone",
            (row["user_id"], rid, wake, title, row["scope"], row["origin"]),
        ).fetchone()
        if reminder:
            at = datetime.fromtimestamp(wake, ZoneInfo(reminder[0])).strftime("%Y-%m-%dT%H:%M")
            result["reminder"] = {"title": title, "at": at, "timezone": reminder[0]}
    return result


_UNITS = {
    "日元": "JPY", "日币": "JPY", "円": "JPY", "人民币": "CNY", "元": "CNY", "美元": "USD",
    "泰铢": "THB", "欧元": "EUR", "港币": "HKD", "新台币": "TWD", "英镑": "GBP", "韩元": "KRW",
}
_UNIT = r"(?:" + "|".join(_UNITS) + r"|(?:" + "|".join(ledger.SUPPORTED_CURRENCIES) + r")(?![A-Za-z]))"
_EXPENSE_AMOUNT = r"(?:\d{1,3}(?:[,，]\d{3}){1,2}|\d{1,8})(?:[.．]\d{1,2})?"
_MONEY = re.compile(rf"(?<![\d.．])({_EXPENSE_AMOUNT})\s*({_UNIT})", re.I)
_DRAFT = re.compile(r"待记|待确认|先记在草稿|先存草稿|暂存|\bdraft\b", re.I)
_PRICE_CHANGE = r"(?:改成|改为|应为|更正为|实际(?:车费|金额|费用)?(?:是|为)?|车费实际(?:是|为)?)"
# Keep the complete token for parse_number and the 2–30 check. Matching the last
# two digits alone would turn e.g. "102个人分" into a valid two-person proposal.
_COUNT_DIGIT = r"[\d零一二两三四五六七八九十百千万亿]"
_COUNT = re.compile(rf"((?:[负負−－-]\s*)?{_COUNT_DIGIT}(?:[.．\s]*{_COUNT_DIGIT}){{0,30}})"
                    r"\s*个?人(?:平摊|均摊|分摊|分)")
_REFUND = re.compile(r"退款|退回|\b(?:refund|refunded)\b", re.I)
_SELF_PAYS = re.compile(r"我(?:自己|先)?(?:垫|付)|我来付|\bI paid\b", re.I)
_NAMED_PAYER = re.compile(
    rf"(?:^|[，。,；;]\s*|{_UNIT}\s+|由|是)"
    r"\s*(@?[\w.-]{1,32}(?: [A-Za-z][\w.-]*){0,2}?)\s*(?:垫付|垫了|付款|付了|付的|\bpaid\b)", re.I,
)
_SPLIT_WITH = re.compile(
    r"(?:我\s*)?(?:和|与)\s*([^，。！!；;\n]{1,60}?)\s*(?:平摊|均摊|分摊|分(?=[，。！!；;\s]|$))|"
    r"\bsplit (?:it )?with\s+([^，。,;!\n]{1,60})", re.I,
)
_SPLIT_BETWEEN = re.compile(r"由\s*([^，。！!；;\n]{1,60}?)\s*(?:平摊|均摊|分摊)|"
                            r"\bsplit (?:it )?between\s+([^，。,;!\n]{1,60})", re.I)
_TWO_WAYS = re.compile(r"(?<![\d十])(?:两|二|2)个?人(?:均摊|平摊|分)|split (?:it )?two ways", re.I)


def expense_parties(text):
    payer = _NAMED_PAYER.search(text)
    between = _SPLIT_BETWEEN.search(text)
    split = between or _SPLIT_WITH.search(text)
    people = [name.strip().rstrip('.') for name in re.split(r"\s*(?:和|与|、|\band\b|&)\s*", split[1] or split[2], flags=re.I)] if split else []
    if split and re.match(r'我\s*(?:和|与)', split[0]):
        people.insert(0, '我')
    name = payer[1].strip() if payer else ''
    return (name if name.casefold() not in ('', '我', '我先', '我自己', 'i') else None), people, bool(between)


def participant_matches(people, alias):
    # Never treat a generated key as someone's display name. Only @handles select by key.
    alias = alias.casefold()
    return [key for key, _, name in people if (f"@{key}" if alias.startswith("@") else name).casefold() == alias]


def _expense_roster(db, book_id, base_currency=None):
    # Match the active roster used for allocation, including virtual guests but not former project members.
    return [list(row) for row in db.execute(
        "SELECT p.member_key,p.user_id,p.display_name,p.id,b.name_en FROM ledger_participants p "
        "JOIN ledgers b ON b.id=p.ledger_id WHERE b.id=? AND (? IS NULL OR b.base_currency=?) "
        "AND (b.project_id IS NULL OR p.user_id IS NULL OR EXISTS (SELECT 1 FROM project_members m "
        "WHERE m.project_id=b.project_id AND m.user_id=p.user_id)) ORDER BY p.id",
        (book_id, base_currency, base_currency),
    )]


def _roster_version(rows):
    # Include immutable participant IDs: a removed guest's key and name can be reused.
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def _expense_people(db, p, key):
    # Older drafts predate the currency snapshot. Keep their original identity hashes valid.
    rows = _expense_roster(db, int(key), p.get("book_currencies", {}).get(key))
    if "roster_versions" in p and p["roster_versions"].get(key) != _roster_version(rows):
        return []
    return [r[:3] for r in rows]


def _member_labels(people):
    counts = Counter(p[2].casefold() for p in people)
    labels = {k: f'{name} (@{k})' if counts[name.casefold()] > 1 else name for k, _, name in people}
    # A display name may itself look like someone else's qualified name.
    if len({label.casefold() for label in labels.values()}) != len(labels):
        return {k: f"@{k} · {name}" for k, _, name in people}
    return labels


def _expense_book_label(book, numbered):
    suffix = f" · {book['base_currency']} #{book['id']}" if numbered else ""
    return both(book["name_zh"] + suffix, book["name_en"] + suffix)


def can_resize_split(p):
    # Don't silently replace a custom payer or shares from an older proposal.
    return not p.get("selections") or bool(p.get("headcount"))


def _split_size(db, p, count, participant_names=None):
    """Keep an explicit headcount private until the user confirms identified people."""
    p["headcount"] = count
    p["choices"] = []
    p["selections"] = {}
    p.pop("needs_members", None)
    if participant_names:
        p["participant_names"] = participant_names
    # Numeric or time corrections never erase an earlier named constraint.
    names = p.get("participant_names", [])
    for key, (me, keys, name) in p["books"].items():
        book = db.execute("SELECT name_zh,name_en,id,base_currency FROM ledgers WHERE id=?", (int(key),)).fetchone()
        people = _expense_people(db, p, key)
        if not book or book[0] != name or [u[0] for u in people] != keys or me not in keys:
            continue
        if names:
            matches = [participant_matches(people, n) for n in names]
            if len(names) + 1 != count or any(len(group) != 1 for group in matches):
                continue
            members = {me, *(group[0] for group in matches)}
            if len(members) != count:
                continue
            groups = [("all" if len(keys) == count else "named", [k for k in keys if k in members])]
        elif len(keys) == count:
            groups = [("all", keys)]
        elif count == 2:
            groups = [(f"pair{i}", [me, k]) for i, k in enumerate(keys) if k != me]
        else:
            continue
        for token, bens in groups:
            value = f"{token}-{key}"
            selection = {"payer": me, "beneficiaries": bens, "people": people,
                         "book": _expense_book_label(book, p.get("number_books"))}
            p["selections"][value] = selection
            p["choices"].append(expense_choice(value, selection, p["amount"], p["currency"]))
    p["detail"] = both(f"{count} 人分摊。请核对付款人和分摊对象，确认后才会入账。",
                       f"Split {count} ways. Check the payer and participants before recording.")
    if not p["choices"]:
        p["needs_members"] = True
        hint = f"（{'、'.join(names)}）" if names else ""
        p["detail"] = both(f"已记下 {count} 人分摊。未能唯一匹配完整分摊名单{hint}，未入账。请核对账本成员。",
                           f"Saved a {count}-way split. No unique matching member list{hint}. Check the book before recording.")


def expense_amount(raw: str) -> float | None:
    """Accept a complete amount with optional Chinese or ASCII thousands separators."""
    if not re.fullmatch(_EXPENSE_AMOUNT, raw):
        return None
    amount = float(raw.translate(str.maketrans("．", ".", ",，")))
    return amount if 0 < amount < 100_000_000 else None


def propose_expense(db, user, text, turn, day):
    amounts = list(_MONEY.finditer(text))
    # Speech transcripts can split a number, prefix a sign, or continue with fractional
    # units. Never keep only the part that happens to match the currency marker.
    for m in amounts:
        left = text[:m.start()].rstrip().rstrip(",，.．").rstrip()
        if (re.search(r"(?:[\d\-−－负負]|\bminus|\bnegative)$", left, re.I) or
                re.match(r"\s*[零一二两三四五六七八九\d]+(?:角|毛|分(?!摊))", text[m.end():])):
            return None, both("请核对完整金额和币种。", "Check the full amount and currency.")
    if len(amounts) == 2 and re.search(r"[，。；,;\s]\s*" + _PRICE_CHANGE + r"\s*$", text[:amounts[1].start()]):
        if _UNITS.get(amounts[0][2], amounts[0][2].upper()) == _UNITS.get(amounts[1][2], amounts[1][2].upper()):
            text = (text[:amounts[0].start()] + amounts[1][0] + text[amounts[0].end():amounts[1].start()]
                    + text[amounts[1].end():])
            amounts = list(_MONEY.finditer(text))
    if len(amounts) != 1:
        if amounts:
            return None, both("请确认要记的一笔金额。", "Which single amount should I record?")
        return None, both("请补充金额和币种，例如 1300 JPY。", "Include the amount and currency, such as 1300 JPY.")
    money = amounts[0]
    cur = _UNITS.get(money[2], money[2].upper())
    amount = expense_amount(money[1])
    if amount is None:
        return None, both("请确认金额大于 0 且小于 1 亿。", "Enter a positive amount below 100 million.")
    payer_name, named_split, exact_split = expense_parties(text)
    counts = list(_COUNT.finditer(text))
    if len(counts) == 2 and re.search(r"(?:改成|改为)\s*$", text[:counts[1].start()]):
        counts = counts[1:]
    count = personal_requests.parse_number(counts[0][1]) if counts else None
    if len(counts) > 1 or (count is not None and not 2 <= count <= 30):
        return None, both("请核对分摊人数。", "Confirm the number of participants.")
    if re.search(r"转发|他说|她说|对方说|\bforwarded\b", text, re.I) or (payer_name and _SELF_PAYS.search(text)):
        return None, both("请确认这笔实际由谁支付。", "Who actually paid this expense?")
    # A bare fare can be saved as a private draft. Don't infer who advanced a
    # named or shared payment, or post the draft from a book name alone.
    needs_payer = not payer_name and not _SELF_PAYS.search(text)
    count_only = count and not payer_name and not named_split
    if needs_payer and not (count_only and _DRAFT.search(text)) and (
        named_split or count or _TWO_WAYS.search(text) or re.search(r"平摊|均摊|分摊|\bsplit\b", text, re.I)
    ):
        return None, both("请确认这笔实际由谁支付。", "Who actually paid this expense?")
    if (payer_name or exact_split) and (len(named_split) == 1 or (not named_split and _TWO_WAYS.search(text))):
        return None, both("请列出两位分摊人，可用 @账号 指定。", "Name both participants in the split. You can use @handles.")
    label = ledger.expense_label(re.split(r"[,，。！;；\n]", text[: money.start()])[-1])
    label = re.sub(r"^.*?(?:记一笔|记账|垫付|paid for)\s*", "", label, flags=re.I).strip()[:60]
    label = re.sub(r"^我(?:先)?垫(?:了)?\s*", "", label)
    label = label or "费用 / Expense"
    return expense_draft(db, user, turn, day, label, amount, cur, count=count, needs_payer=needs_payer,
                         payer_name=payer_name, named_split=named_split, exact_split=exact_split,
                         two_ways=bool(_TWO_WAYS.search(text)),
                         everyone=bool(re.search(r"大家|所有人|\beveryone\b", text, re.I)))


def expense_draft(db, user, turn, day, label, amount, cur, *, count=None, participant_names=None, needs_payer=True,
                  payer_name=None, named_split=(), exact_split=False, two_ways=False, everyone=False):
    """Build private choices from the current writable roster, never from model-supplied IDs."""
    count_only = count and not payer_name and not named_split
    pid = turn.page.get("project_id") if turn.domain == "trip" else None
    selected_book = turn.page.get('ledger_id')
    uid = user["id"]
    choices = []
    books = {}
    book_currencies = {}
    roster_versions = {}
    selections = {}
    targeted = bool(payer_name or named_split or (two_ways and not count_only))
    unresolved_payer = bool(payer_name)
    writable = [b for b in db.execute(
        f"SELECT l.* FROM ledgers l WHERE ({ledger.MEMBER_ROLE_SQL}) IN ('owner','editor') ORDER BY id",
        {"uid": uid},
    ) if not ledger.debt.is_debt(b) and (not pid or b["project_id"] in (pid, None))
        and (not selected_book or selected_book == b["id"])]
    number_books = any(len({b[field].strip().casefold() for b in writable}) < len(writable)
                       for field in ("name_zh", "name_en"))
    for b in writable:
        rows = _expense_roster(db, b["id"])
        people = [r[:3] for r in rows]
        me = next((u[0] for u in people if u[1] == uid), None)
        if not me:
            continue
        key = str(b["id"])
        book_label = _expense_book_label(b, number_books)
        book_currencies[key] = b["base_currency"]
        roster_versions[key] = _roster_version(rows)
        keys = [u[0] for u in people]
        books[key] = [me, keys, b["name_zh"]]
        if targeted:
            payers = participant_matches(people, payer_name) if payer_name else [me]
            if not payers or len(payers) > 6:
                continue
            unresolved_payer = False
            if named_split:
                groups = [[me] if name.casefold() in ('我', '我自己', 'me', 'myself') else participant_matches(people, name)
                          for name in named_split]
                if any(not group or len(group) > 6 for group in groups) or sum(len(group) > 1 for group in groups) > 1:
                    continue
            elif two_ways:
                splits = [[me, other] for other in keys if other != me]
            elif everyone:
                splits = [keys]
            else:
                splits = [[me], keys] if len(keys) > 1 else [[me]]
            for payer in payers:
                if named_split:
                    # "Lin paid, split between Lin and Mo" refers to one Lin in both roles.
                    bound = [[payer] if payer_name and name.casefold() == payer_name.casefold() else group
                             for name, group in zip(named_split, groups)]
                    splits = [list(dict.fromkeys(group if (payer_name or exact_split) else (me, *group)))
                              for group in product(*bound)]
                for bens in splits:
                    if len(bens) > 30 or (named_split and len(bens) < 2) or (count and len(bens) != count):
                        continue
                    value = f"custom{len(selections)}-{key}"
                    selections[value] = {'payer': payer, 'beneficiaries': bens, 'people': people,
                                         'book': book_label}
                    choices.append(expense_choice(value, selections[value], amount, cur))
            continue
        choices.append(
            choice("me-" + key, book_label["zh"] + " · 我付我承担", book_label["en"] + " · I pay for myself")
        )
        if 1 < len(keys) <= 30:
            choices.append(
                choice(
                    "all-" + key,
                    book_label["zh"] + f" · 我付，{len(keys)} 人均摊",
                    book_label["en"] + f" · I pay, split {len(keys)} ways",
                )
            )
            if len(keys) > 2:
                labels = _member_labels(people)
                for i, u in enumerate(people):
                    if u[0] != me:
                        choices.append(
                            choice(
                                f"pair{i}-" + key,
                                book_label["zh"] + " · 我付，与 " + labels[u[0]] + " 平摊",
                                book_label["en"] + " · I pay, split with " + labels[u[0]],
                            )
                        )
    if not choices:
        if unresolved_payer:
            return None, both("可写账本里没有匹配的付款人，请提供付款账号。", "Which payer account in a writable book should I use?")
        if named_split:
            return None, both("请确认同一个可写账本里的分摊对象，可用 @账号 指定。",
                              "Confirm who should split this in the same writable book. You can specify an @handle.")
        return None, both("请选中一个有权限的账本，并核对分摊人数。", "Select a writable book and confirm the split size.")
    title = expense_title(label, amount, cur)
    payload = {
        "title": both(title, title),
        "detail": both(
            "待你选择账本与分摊。选择后立即记账，共享账本成员可见。",
            "Choose to record now. Shared entries are visible to book members.",
        ),
        "choices": choices,
        "books": books,
        "book_currencies": book_currencies,
        "number_books": number_books,
        "roster_versions": roster_versions,
        "amount": amount,
        "currency": cur,
        "label": label,
        "date": day,
        "project": pid,
    }
    if needs_payer:
        payload["needs_payer"] = True
        payload["detail"] = both("谁付的？如果是你，请确认账本和分摊方式。共享账本成员可见。",
                                 "Who paid? If it was you, confirm the book and split. Shared entries are visible to members.")
    if selections:
        payload['selections'] = selections
        payload['detail'] = both("确认付款人、分摊对象和账本后记账。共享账本成员可见。",
                                 "Confirm the payer, split and book to record. Shared entries are visible to book members.")
    if selected_book:
        payload['ledger'] = selected_book
    if count_only:
        _split_size(db, payload, count, participant_names)
    return payload, None


def expense_title(label, amount, currency):
    amount_text = f"{amount:.2f}".rstrip("0").rstrip(".")
    return f"{label} · {currency} {amount_text}"


def update_expense_price(p, amount, cur):
    label = expense_title(p["label"], amount, cur)
    p.update(title=both(label, label), amount=amount, currency=cur)
    if p.get("selections"):
        p["choices"] = [expense_choice(value, selection, amount, cur) for value, selection in p["selections"].items()]
    return label


def expense_choice(value, selection, amount, currency):
    payer, bens = selection['payer'], selection['beneficiaries']
    labels = _member_labels(selection['people'])
    owed = expense_split.allocate(amount, bens, {})
    if len(set(owed.values())) > 1:
        parts = " / ".join(f"{labels[key]} {currency} {share:.2f}" for key, share in owed.items())
        return choice(value, f"{selection['book']['zh']} · {labels[payer]} 付款 · 分摊 {parts}",
                      f"{selection['book']['en']} · Paid by {labels[payer]} · Split: {parts}")
    shares = ' / '.join(f'{labels[b]} → {labels[payer]}' for b in bens if b != payer)
    each = f'{currency} {owed[bens[0]]:.2f}'
    return choice(value,
                  f"{selection['book']['zh']} · {labels[payer]} 付款 · " + (f"{shares}，各 {each}" if shares else "自己承担"),
                  f"{selection['book']['en']} · Paid by {labels[payer]} · " + (f"{shares} ({each} each)" if shares else "self only"))


def current_expense_selection(db, p, value):
    selected = p.get('selections', {}).get(value)
    if not selected:
        # Old generic multi-person choices recorded keys alone, never identities.
        return "roster_versions" in p or value.startswith("me-")
    # New drafts check the whole roster once per book. Keep comparing the
    # original visible details for named selections from earlier versions.
    if "roster_versions" in p:
        return True
    key = value.rsplit('-', 1)[-1]
    names = db.execute('SELECT name_zh,name_en FROM ledgers WHERE id=?', (int(key),)).fetchone()
    return names and both(*names) == selected['book'] and selected['people'] == _expense_people(db, p, key)


def expense_entry(db, user, p, selected, insert):
    uid = user["id"]
    split, key = selected.split("-")
    me, keys, name = p["books"][key]
    book = ledger.member_book(db, int(key), uid)
    people = _expense_people(db, p, key)
    if (
        not ledger.can_write(book)
        or book["name_zh"] != name
        or ledger.debt.is_debt(book)
        or [x[0] for x in people] != keys
        or not current_expense_selection(db, p, selected)
        or not any(person[0] == me and person[1] == uid for person in people)
    ):
        raise HTTPException(409, "The book or its members changed. Review the expense again.")
    if selected in p.get('selections', {}):
        selection = p['selections'][selected]
        payer, bens = selection['payer'], selection['beneficiaries']
    else:
        payer = me
        bens = [me] if split == "me" else keys if split == "all" else [me, keys[int(split[4:])]]
    if (type(p["amount"]) not in (float, int) or not 0 < p["amount"] < 100_000_000
            or p["amount"] != round(p["amount"], 2) or p["currency"] not in ledger.SUPPORTED_CURRENCIES):
        raise HTTPException(409, "Review the expense amount before recording.")
    entry = insert(
        db,
        book,
        {
            "amount": p["amount"],
            "currency": p["currency"],
            "title": p["label"],
            "payer_key": payer,
            "beneficiaries": bens,
            "spent_date": p["date"],
        },
    )
    # The writer returns its locked quote. Recompute the converted cents and check both
    # languages and the allocation actually persisted, before completing the draft.
    rate = entry["fx_rate_to_base"]
    saved = db.execute(
        "SELECT beneficiaries_json,splits_json FROM ledger_entries WHERE id=? AND ledger_id=? AND created_by_user_id=? "
        "AND entry_type='expense' AND stage='posted' AND allocation_pending=0 AND split_mode='equal' "
        "AND amount=? AND currency=? AND payer_key=? AND spent_date=? AND title_zh=? AND title_en=? "
        "AND fx_rate_to_base=? AND amount_base=? AND json_valid(splits_json) AND json_valid(beneficiaries_json)",
        (entry["id"], int(key), uid, p["amount"], p["currency"], payer, p["date"], p["label"], p["label"],
         rate, ledger.converted_amount(p["amount"], rate)),
    ).fetchone()
    if not saved or json.loads(saved["beneficiaries_json"]) != bens or json.loads(saved["splits_json"]) != {}:
        raise HTTPException(409, "Could not verify the recorded expense and split. No entry was saved.")
    p["ledger"] = int(key)
    p["entry"] = entry["id"]
    book_label = _expense_book_label(book, p.get("number_books"))
    p["result"] = both(
        f"已记录到 {book_label['zh']} · #{entry['id']}，可到账本核对或撤销。",
        f"Recorded in {book_label['en']} · #{entry['id']}. Review or remove it in Ledger.",
    )


def relief(db, user, day, now, flight_needed=False):
    uid = user["id"]
    later = list(
        db.execute(
            """SELECT b.* FROM schedule_blocks b LEFT JOIN tasks t ON b.task_id=t.id
        LEFT JOIN projects p ON p.id=t.project_id WHERE b.user_id=? AND date=? AND start_time>?
        AND b.track='human' AND b.kind='focus' AND (b.task_id IS NULL OR
        (p.owner_id=? AND p.visibility='private' AND t.status!='done' AND NOT EXISTS
         (SELECT 1 FROM project_members m WHERE m.project_id=p.id AND m.user_id!=?))) ORDER BY start_time""",
            (uid, day, now.strftime("%H:%M"), uid, uid),
        )
    )
    choices = [] if db.execute('SELECT 1 FROM assistant_pauses WHERE user_id=? AND day=?', (uid, day)).fetchone() else [
        choice("pause", "今天暂停习惯提醒", "Pause habit reminders today")
    ]
    p = {
        "title": both("今天减负", "Lighten today"),
        "detail": both(
            "仅影响今天的私人安排。共享会议保持不变。", "Private plans only. Shared meetings stay unchanged."
        ),
        "choices": choices,
        "day": day,
        "flight_needed": flight_needed,
    }
    if later:
        block = later[0]
        length = schedule.minutes(block["end_time"]) - schedule.minutes(block["start_time"])
        for offset in range(1, 8):
            d = (now.date() + timedelta(days=offset)).isoformat()
            trips = departure_times(
                db,
                schedule.blocks_for_day(db, uid, d, user["home_timezone"]),
                now.tzinfo,
                flight_needed and offset == 1,
            )
            if offset == 1 and flight_needed and (not trips or trips[0][0]["start"] >= "12:00"):
                break
            slots = schedule.upcoming_slots(db, uid, d, length, capacity=user["daily_capacity_hours"], private_calendar=True)
            if trips:
                slots = after_arrival(slots, trips, d)
            if not slots:
                continue
            target = slots[0]
            p.update(block=dict(block), target=target, date=d)
            choices.append(
                choice(
                    "move",
                    f"顺延「{block['title_zh']}」至 {d} {target['start']}",
                    f"Move {block['title_en']} to {d} {target['start']}",
                )
            )
            break
    return p


def pause_habits(db, uid, day):
    db.execute("INSERT OR REPLACE INTO assistant_pauses(user_id,day) VALUES(?,?)", (uid, day))
    db.execute(
        "UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL "
        "WHERE user_id=? AND kind='duty_reminder' AND status IN ('pending','snoozed') AND "
        "CASE WHEN json_valid(payload_json) THEN json_extract(payload_json,'$.duty_key') END GLOB ?",
        (uid, f'habit_evening:*:{day}'),
    )


def notice_decided(db, uid, notice_id, status):
    """A decision on the inbox card also invalidates open editors on other devices."""
    row = db.execute(
        "SELECT * FROM assistant_followups WHERE user_id=? AND notified=? AND status='waiting'",
        (uid, notice_id),
    ).fetchone()
    if not row:
        return
    if row["kind"] == "check" and status == "approved":
        update(db, row, json.loads(row["payload"]), status="done")
    else:
        db.execute("UPDATE assistant_followups SET version=version+1,updated_at=unixepoch() WHERE id=?", (row["id"],))


def postpone(db, row, p, at):
    if row['kind'] == 'check':
        p['snoozes'] = p.get('snoozes', 0) + 1
        if p['snoozes'] == 2 and not p.get('summary_only'):
            p['choices'].append(choice('summary-only', '此项只在「今天」汇总', 'Keep this item in Today only'))
    update(db, row, p, at=at)


def decide(db, user, fid, body, insert):
    uid = user["id"]
    row = db.execute("SELECT * FROM assistant_followups WHERE user_id=? AND id=?", (uid, fid)).fetchone()
    if not row:
        raise HTTPException(404, "follow-up not found")
    p = json.loads(row["payload"])
    pick = body.choice
    is_check = row["kind"] == "check"
    paused = is_check and row["status"] == "paused"
    if (row["version"] != body.version or _source_outcome(db, uid, p)
            or (paused and pick not in ("cancel", "resume"))
            or (not paused and (row["status"] not in ("waiting", "failed") or pick == "resume"))):
        raise HTTPException(409, "Refresh to review the latest version.")
    if is_check and getattr(body, "message_id", None):
        p["last_change"] = body.message_id
    if pick == "cancel":
        if row["kind"] == "expense" and getattr(body, "message_id", None):
            p["last_message_id"] = body.message_id
        update(db, row, p, status="cancelled")
        if row["kind"] == "expense" and not db.execute(
            "SELECT 1 FROM assistant_followups WHERE id=? AND user_id=? AND status='cancelled' AND version=?",
            (fid, uid, row["version"] + 1),
        ).fetchone():
            raise HTTPException(409, "Could not verify draft cancellation.")
        return p
    if pick == "pause" and is_check:
        update(db, row, p, status="paused")
        return p
    if pick in ("edit", "resume"):
        at = body.check_at
        if at is not None and not time.time() < at < time.time() + 366 * 86400:
            raise HTTPException(422, "Choose a future date within a year.")
        if (paused or body.note is None) and at is None:
            raise HTTPException(422, "A new check time is required.")
        if body.note is not None:
            p["note"] = body.note.strip()
        if at is None or at == row["check_at"]:
            # Updating only a note must not silently dismiss a due or snoozed notice.
            db.execute(
                "UPDATE assistant_followups SET payload=?,updated_at=unixepoch(),version=version+1 "
                "WHERE id=? AND user_id=?", (json.dumps(p), fid, uid),
            )
            if is_check and not db.execute(
                "SELECT 1 FROM assistant_followups WHERE id=? AND user_id=? AND version=? AND payload=? "
                "AND status=? AND check_at IS ? AND notified IS ?",
                (fid, uid, row["version"] + 1, json.dumps(p), row["status"], row["check_at"], row["notified"]),
            ).fetchone():
                raise HTTPException(409, "Could not verify the follow-up change.")
        elif row["notified"] or (row["check_at"] and at > row["check_at"]):
            postpone(db, row, p, at)
        else:
            update(db, row, p, at=at)
        return p
    if pick not in [c["value"] for c in p["choices"]]:
        raise HTTPException(422, "Unknown choice")
    now = datetime.now(ZoneInfo(user["home_timezone"]))
    day = now.date().isoformat()
    if row["kind"] == "expense":
        expense_entry(db, user, p, pick, insert)
    elif row["kind"] == "relief":
        if p["day"] != day:
            raise HTTPException(409, "Today's plan expired.")
        if pick == "pause":
            pause_habits(db, uid, day)
            p["result"] = both("今天暂停习惯提醒，明天自动恢复。", "Habit prompts paused until tomorrow.")
        else:
            fresh = relief(db, user, day, now, p.get("flight_needed", False))
            if any(fresh.get(k) != p.get(k) for k in ("block", "date", "target")):
                raise HTTPException(409, "Your schedule changed. Review the plan again.")
            db.execute(
                "UPDATE schedule_blocks SET date=?,start_time=?,end_time=? WHERE id=? AND user_id=?",
                (p["date"], p["target"]["start"], p["target"]["end"], p["block"]["id"], uid),
            )
            for d in (day, p["date"]):
                schedule.recompute_conflicts(db, uid, d)
            p["result"] = both("已移动私人专注时段。", "Private focus block moved.")
    elif pick == "tomorrow":
        postpone(db, row, p, int((now + timedelta(days=1)).timestamp()))
        return p
    elif pick == 'summary-only':
        p['summary_only'] = True
        p['choices'] = [c for c in p['choices'] if c['value'] != pick]
        update(db, row, p, at=row['check_at'])
        return p
    else:
        p["result"] = both("已完成跟进。", "Follow-up completed.")
    update(db, row, p, status="done")
    if row["kind"] == "expense" and not db.execute(
        "SELECT 1 FROM assistant_followups WHERE id=? AND user_id=? AND kind='expense' "
        "AND status='done' AND version=? AND payload=?", (fid, uid, row["version"] + 1, json.dumps(p)),
    ).fetchone():
        # A posted row with a still-actionable draft would be charged again on retry.
        raise HTTPException(409, "Could not verify the completed draft. No entry was saved.")
    return p


def track(title, reason):
    return {
        "title": title,
        "detail": reason,
        "choices": [
            choice("complete", "已办好", "Complete"),
            choice("tomorrow", "明天再跟进", "Check tomorrow"),
        ],
    }


def vault_check(db, user, text, now):
    if not re.search(r"跟进|盯一下|续费提醒|\bfollow up\b", text, re.I):
        return None
    uid = user["id"]
    docs = personal_requests.vault_matches(db, uid, text)
    if docs is None:
        return None
    if not docs:
        return None, both("生活金库没有匹配记录，请核对名称。", "No matching Life Vault record. Check its name.")
    if len(docs) != 1:
        names = [" / ".join(f"{r['title_' + lang]} {r['expiry_date']}".strip() for r in docs[:5]) for lang in ('zh', 'en')]
        return None, both("请指定要办理的记录和到期日。" + names[0], "Which record and expiry date? " + names[1])
    doc = docs[0]
    detail = personal_requests.vault_action(doc, now.date())
    if not doc['expiry_date']:
        return None, detail
    p = track(both("办理 · " + doc['title_zh'], "Renew · " + doc['title_en']), detail)
    p.update(vault_id=doc['id'], expiry=doc['expiry_date'], vault_kind=doc['kind'],
             vault_title=both(doc['title_zh'], doc['title_en']))
    return p, detail


_FOLLOW = re.compile(r"跟进|盯一下|续费提醒|\bfollow up\b", re.I)
_STOP_CHECK = re.compile(
    r"(?:暂停|取消|停止)[^，。；\n]{1,40}跟进|"
    r"(?:暂停|取消|停止|别再?|不用|不要|无需|先不|暂(?:时)?不)(?:再|帮我|给我|明天|继续|这个|这次|这项|的|\s)*"
    r"(?:跟进|查了|核对|盯|执行|操作)|跟进(?:先)?(?:算了|取消|暂停|停止)|"
    r"\b(?:stop|pause|cancel|do not|don't) (?:this )?follow", re.I
)
_THIS_CHECK = re.compile(r"(?:这[个条项]|上一条|刚才的|那项)跟进|^(?:请|先|暂停|取消|停止|别再|不用|不要|继续)*跟进(?:了|吧|算了)?[。！!\s]*$")
_NO_SOURCE = both("没有能核实退款到账的来源，不能按是否到账自动通知。未创建跟进。"
                  "可以明确告诉我何时提醒你自己核对。",
                  "I have no source to verify the refund. No conditional alert or follow-up was created. "
                  "Give me a time for a private reminder to check it yourself.")


def check_requests(db, uid, text, turn):
    match = re.fullmatch(r"(?:请|帮我|请帮我)?(?:持续)?(?:跟进|盯一下|follow up on)\s*(.{1,120})", text, re.I)
    if not match:
        return None
    subject = match[1].strip(" 。.！!")
    if not subject:
        return None
    p = track(both(subject, subject),
              both("请自行核对进展，仅应用内提醒一次。", "Check progress yourself. One in-app reminder only."))
    # An open work page proves neither relevance nor permission to monitor a separate subject.
    task = db.execute(
        "SELECT t.* FROM tasks t JOIN project_members m ON m.project_id=t.project_id WHERE t.id=? AND m.user_id=?",
        (turn.page.get("task_id"), uid),
    ).fetchone()
    selected = re.fullmatch(r"这个任务|当前任务|这项任务|它|this task|the selected task", subject, re.I)
    if selected and not task:
        return None
    if task and (selected or subject.casefold() in (task["title_zh"].casefold(), task["title_en"].casefold())):
        p.update(task=task["id"], project=task["project_id"], title=both(task["title_zh"], task["title_en"]),
                 detail=both("到时核对任务状态，仍未完成时在应用内提醒一次。",
                             "Check the task once and remind you in-app only if unfinished."))
    elif _REFUND.search(subject):
        p["detail"] = both("请自行核对退款。没有可查询的到账记录，仅应用内提醒一次。",
                           "Check the refund yourself. No payment feed is connected. One in-app reminder only.")
    return p


def _checks(db, uid, channel):
    for row in db.execute(
        "SELECT f.* FROM assistant_followups f LEFT JOIN triage_items t ON t.id=f.notified AND t.user_id=f.user_id "
        "WHERE f.user_id=? AND f.scope=? AND f.kind='check' AND f.status IN ('waiting','paused') "
        "AND t.status IS NOT 'approved'", (uid, channel),
    ):
        p = json.loads(row["payload"])
        if visible(db, uid, p):
            yield row, p


_UNCLEAR_CHECK = both("没有更改。请在「今天」选中具体事项，或说明一项跟进的完整名称和操作。",
                      "Nothing changed. Select the item in Today, or specify one full follow-up name and action.")
_MULTIPLE = re.compile(r"[；;、\n]|(?:以及|或者|还是|同时|顺便)|\b(?:and|or)\b", re.I)
_CHECK_VERB = re.compile(r"暂停|取消|停止|恢复|算了|\b(?:pause|cancel|stop|resume)\b", re.I)
_VETO = re.compile(r"不|别|勿|禁止|无需|没|被|\b(?:not|never|don['’]t)\b", re.I)
# Only grammatical connectors may be left when all quoted spans are removed.
# Unknown nouns, time zones and conditions should never silently disappear.
_EDIT_JOINERS = re.compile(
    r"""(?:[\s「」“”"'，,]|请|帮我|把|将|从|先|的|暂时|可以|一下|了|吧|这|那|条|项|件事|跟进|"""
    r"\b(?:please|on|the|my|follow[ -]up|for|at|to)\b)*", re.I)
_STOP_VERB = re.compile(r"停止|停掉|取消|结束|算了|\b(?:stop|cancel|end)\b", re.I)
_INTRO = re.compile(r"^(?:请|帮我|先|把|将|please\s+|\s)*", re.I)
_REFERENCE_TAIL = re.compile(r"(?:[这那](?:件事|[条项个]跟进)|的跟进)$")
_QUIET = re.compile(r"(?:暂时|先|目前)?(?:不用|无需|别|不要)再?(?:催|提醒|打扰)我?了?")


def _command(text):
    # Keep only a direct correction plus an optional trailing confirmation of the stop.
    clauses = re.split(r"[，,]", text.strip(" 。！.!"))
    if len(clauses) > 1 and clauses[-2].endswith("算了") and _STOP_CHECK.fullmatch(clauses[-1]):
        clauses.pop()
    if len(clauses) > 1 and clauses[0].strip() == "等一下":
        clauses.pop(0)
    return "，".join(clauses)


def _local_edit(text, move):
    """Offline grammar extracts the *whole* subject. Never search for stored titles in a sentence."""
    subject = _command(text)
    subject = _INTRO.sub("", subject)
    clock, op = "", "move"
    if move:
        clock = move[1]
        subject = subject.removesuffix(move[0]).rstrip(" ，,")
    verbs = list(_CHECK_VERB.finditer(subject))
    if verbs:
        if len(verbs) != 1:
            return None
        verb = verbs[0][0]
        op = {"暂停": "pause", "pause": "pause", "恢复": "resume", "resume": "resume"}.get(verb.lower(), "cancel")
        if subject.startswith(verb):
            subject = subject[len(verb):].strip()
        elif subject.endswith(verb):
            subject = subject[:-len(verb)].rstrip().removesuffix("先")
        else:
            return None
    elif not move:
        return None
    if _THIS_CHECK.fullmatch(subject) or re.fullmatch(r"this follow[ -]up", subject, re.I):
        return {"operation": op, "previous": True, "time_quote": clock}
    named = re.fullmatch(r"(.+?)(?:的)?跟进|(?:跟进|follow[ -]up on)\s*(.+)", subject, re.I)
    if named:
        return {"operation": op, "target": (named[1] or named[2]).strip(' 「」“”"'), "time_quote": clock}
    return None


def _verified_wording(text, intent, explicit):
    """Do not let model extraction drop a qualifier, a veto or a second operation."""
    evidence = intent.get("operation_quote", "")
    target = intent.get("target", "")
    command = _command(text)
    if explicit:
        # _local_edit parsed the whole command and its fields already matched the model.
        return not _VETO.search(command.replace(target, "", 1))
    op = intent["operation"]
    if not evidence.strip() or command.count(evidence) != 1 or re.search(r"[，,。；;]", evidence):
        return False
    # Permanent cancellation always needs independent stop authority. In particular
    # a model cannot interpret a temporary pause as a permanent cancellation.
    if bool(_STOP_VERB.search(evidence)) != (op == "cancel"):
        return False
    if (_CHECK_VERB.search(evidence) and
            (bool(re.search(r"暂停|\bpause\b", evidence, re.I)) != (op == "pause")
             or bool(re.search(r"恢复|\bresume\b", evidence, re.I)) != (op == "resume"))):
        return False
    # A negative *notification* constraint can reinforce an explicit pause. Require a
    # separate trailing clause with no object, time, operation or additional instruction.
    main, _, suffix = command.rpartition("，")
    if (intent.get("operation") == "pause" and evidence.strip() and evidence in main
            and target and target in main and _QUIET.fullmatch(suffix)):
        command = main
    if _VETO.search(command):
        return False
    rest = command
    for span in (target, evidence, intent.get("time_quote")):
        if span:
            if rest.count(span) != 1:
                return False
            rest = rest.replace(span, " ", 1)
    if not target:
        # A pronoun must be explicit. Even a well-formed time change is not
        # permission to move the last-mentioned record for an unrelated subject.
        reference = _THIS_CHECK.search(rest) or re.search(r"\bthis follow[ -]up\b", rest, re.I)
        if not reference and not (op == "move" and _INTRO.fullmatch(rest)):
            return False
        if reference:
            rest = rest[:reference.start()] + rest[reference.end():]
    return bool(_EDIT_JOINERS.fullmatch(rest))


@dataclass(frozen=True)
class EditSnapshot:
    latest_user: int | None
    checks: dict[int, tuple[int, frozenset[str]]]
    reminders: frozenset[tuple[int, int, str]]


def edit_snapshot(db, uid, body, turn):
    """Pin eligible identities before inference. Never send this local state to a model."""
    channel = scope(body, turn)
    latest = db.execute(
        "SELECT max(id) FROM agent_messages WHERE user_id=? AND sender_kind='user'", (uid,),
    ).fetchone()[0]
    checks = {r["id"]: (r["version"], frozenset(t.casefold() for t in p["title"].values()))
              for r, p in _checks(db, uid, channel)}
    reminders = frozenset()
    if personal_requests.TIME_CHANGE.search(turn.text):
        origin = latest
        if body.expense_ref:
            entry = _pending_expense(db, uid, channel, body.expense_ref)
            origin = entry["origin"] if entry else None
        reminders = frozenset(tuple(r) for r in _pending_reminders(db, uid, channel, origin))
    return EditSnapshot(latest, checks, reminders)


def _pending_reminders(db, uid, channel, origin):
    return db.execute(
        "SELECT id,wake_at,payload_json FROM triage_items WHERE user_id=? AND kind='personal_reminder' "
        "AND status='snoozed' AND wake_at>unixepoch() AND json_extract(payload_json,'$.channel')=? "
        "AND json_extract(payload_json,'$.origin')=?", (uid, channel, origin),
    )


_STALE_CHECK = both("这期间跟进或提醒有了变化，未修改。请在「今天」核对后重试。",
                    "The follow-up or reminder changed. Nothing was updated. Review it in Today and try again.")


def _change_request(db, user, channel, text, body, intent=None, *, before=None, snapshot=None):
    """Semantic and offline edits have identical scope, authority and time checks."""
    from . import delegation

    uid, ref = user["id"], body.expense_ref
    move = personal_requests.TIME_CHANGE.search(text)
    following = _FOLLOW.search(text)
    if not intent:
        if following and (move or _STOP_CHECK.search(text) or _CHECK_VERB.search(text)):
            intent = _local_edit(text, move)
            if not intent:
                return {}, _UNCLEAR_CHECK
        elif not move or re.search(r"提醒我|\bremind me\b", text, re.I) or not re.fullmatch(
                r"(?:请|把|这个|刚才|那个|的|时间|提醒|\s)*", text[:move.start()]):
            return None
    unclear = _UNCLEAR_CHECK
    op = intent.get("operation") if intent else "move"
    target = intent.get("target", "") if intent else ""
    clock = intent.get("time_quote", "") if intent else move[1]
    if intent:
        explicit = _local_edit(text, move)
        if op == "resume" and not re.search(r"今|明|后天|周|星期", clock):
            return {}, both("请在「今天」选择恢复跟进的日期和时间。", "Choose a resume date and time in Today.")
        if (op not in ("move", "pause", "resume", "cancel")
                or bool(target) == bool(intent.get("previous"))
                or (op in ("move", "resume")) != bool(clock)
                or (target and (not target.strip() or text.count(target) != 1))
                or (clock and text.count(clock) != 1)
                or (explicit and any(explicit.get(k, "") != intent.get(k, "")
                                     for k in ("operation", "target", "time_quote")))
                or delegation.conditional(text) or _MULTIPLE.search(text)
                or not _verified_wording(text, intent, explicit)
                or len(_CHECK_VERB.findall(text)) > 1):
            return {}, unclear
    if clock and (not personal_requests.TIME_CHANGE.fullmatch("改到" + clock)
                  or len(list(personal_requests.TIME_CHANGE.finditer(text))) > 1
                  or re.search(r"或|还是|不改|别改|不要改", text)):
        return {}, unclear
    checks = list(_checks(db, uid, channel))
    candidates = []
    if intent:
        remainder = text.replace(target, " ", 1) if target else text
        if any(t and (t.casefold() in remainder.casefold()
                      or (target and target in t and target != t and t in text))
               for _, p in checks for t in p["title"].values()):
            return {}, unclear
    if target:
        # The classifier may include a grammatical reference in the quoted title.
        # Consider both readings together. If both are real entries the user must choose.
        names = {target.casefold(), _REFERENCE_TAIL.sub("", target).rstrip().casefold()} - {""}
        matching = [(r, p) for r, p in checks if names.intersection(t.casefold() for t in p["title"].values())]
        if body.reply_to_id and any(max(r["origin"] or 0, p.get("last_change") or 0) >= body.reply_to_id
                                    for r, p in matching):
            return {}, _STALE_CHECK
        if snapshot is not None:
            initial = {(fid, version) for fid, (version, titles) in snapshot.checks.items() if names & titles}
            if initial != {(r["id"], r["version"]) for r, _ in matching}:
                return {}, _STALE_CHECK
        candidates = [(r, "check", r["check_at"], None) for r, _ in matching]
    else:
        if body.reply_to_id is None and "reply_to_id" in body.model_fields_set:
            return {}, unclear
        latest = db.execute("SELECT id FROM agent_messages WHERE user_id=? AND sender_kind='user' "
                            "AND (? IS NULL OR id<?) ORDER BY id DESC LIMIT 1", (uid, before, before)).fetchone()
        if not latest:
            return {}, unclear
        origin = latest[0]
        if snapshot is not None and not ref and origin != snapshot.latest_user:
            return {}, _STALE_CHECK
        if body.reply_to_id and not db.execute(
            "SELECT 1 FROM agent_messages WHERE id=? AND user_id=? AND sender_kind='agent' AND id>?",
            (body.reply_to_id, uid, origin),
        ).fetchone():
            return {}, unclear
        if ref and not intent:
            entry = _pending_expense(db, uid, channel, ref)
            if not entry:
                return {}, unclear
            origin = entry["origin"]
        if intent or not ref:
            candidates.extend((r, "check", r["check_at"], None) for r, p in checks
                              if origin in (r["origin"], p.get("last_change")))
        if not intent:
            candidates.extend((r, "reminder", r["wake_at"], json.loads(r["payload_json"])["timezone"])
                              for r in _pending_reminders(db, uid, channel, origin))
    if len(candidates) != 1:
        return {}, unclear
    row, kind, stamp, zone = candidates[0]
    if snapshot is not None:
        if kind == "reminder" and tuple(row) not in snapshot.reminders:
            return {}, _STALE_CHECK
        if kind == "check" and (row["id"] not in snapshot.checks or snapshot.checks[row["id"]][0] != row["version"]):
            return {}, _STALE_CHECK
    if kind == "check":
        if (not intent and text[move.end():].strip(" 。！.!")) or (op != "cancel" and
                (row["status"] == "paused") != (op == "resume")):
            return {}, unclear
        if op in ("cancel", "pause"):
            return {"change_check": (row["id"], row["version"], op, None)}, unclear
    original = datetime.fromtimestamp(stamp or time.time(), ZoneInfo(zone or user["home_timezone"]))
    when = personal_requests.changed_time(clock, original)
    if not when:
        return {}, unclear
    if kind == "check":
        return {"change_check": (row["id"], row["version"], op, int(when.timestamp()))}, unclear
    actions = {"move_reminder": (dict(row), when)}
    if counts := list(_COUNT.finditer(text)):
        count = personal_requests.parse_number(counts[0][1])
        if not ref or len(counts) != 1 or not 2 <= count <= 30 or not can_resize_split(json.loads(entry["payload"])):
            return {}, unclear
        actions["split"] = count
    return actions, unclear


def _pending_expense(db, uid, channel, ref):
    """A delayed reply can only act on the single draft reviewed on that device."""
    if not ref:
        return None
    rows = db.execute(
        "SELECT * FROM assistant_followups WHERE user_id=? AND scope=? AND kind='expense' AND status='waiting' LIMIT 2",
        (uid, channel),
    ).fetchall()
    if len(rows) != 1 or rows[0]["id"] != ref.id or rows[0]["version"] != ref.version:
        return None
    if visible(db, uid, json.loads(rows[0]["payload"])):
        return rows[0]
    return None


def chat_context(db, user, body, turn, readonly, reported, expense, reminder, *, check_intent=None):
    """Plan without writing. commit() runs after cancellation and deduplication checks."""
    from .assistant_queries import answer
    from . import agent_brain, delegation

    text = turn.text
    uid = user["id"]
    is_question = agent_brain.is_read_only_question(text)
    can_propose = not (readonly or is_question)
    selected_trip = (body.project_id or turn.page.get("project_id")) if turn.domain == "trip" else None
    channel = scope(body, turn)
    snapshot = getattr(turn, "edit_snapshot", None)
    held = agent_brain.instruction_on_hold(text)
    if check_intent is not None:
        actions, note = {}, _UNCLEAR_CHECK
        if can_propose and not held and body.mode != "roundtable":
            actions, note = _change_request(db, user, channel, text, body, check_intent, snapshot=snapshot)
        return {"channel": channel, "reply": ("navi", note, ["Today"]), "suppress_reminder": True,
                "check_intent": check_intent, **actions}
    result = answer(db, user, turn, trip_id=selected_trip)
    plan = {"reply": result, "channel": channel}
    following = _FOLLOW.search(text)
    if following or (_REFUND.search(text) and (reminder or re.search(r"到账|没退|核对|提醒我|通知我", text))):
        conditional = delegation.conditional(text)
        if conditional or held or re.search(r"自动(?:查询|核对|跟进)|每天|每周|定期", text):
            note = (_NO_SOURCE if _REFUND.search(text) and conditional else
                    both("未安排跟进。请指定一次核对的事项和时间。", "No follow-up scheduled. Specify one check and time."))
            plan["suppress_reminder"] = True
            plan["reply"] = ("navi", note, ["Today"])
            return plan
        if reminder:
            if following and (_CHECK_VERB.search(text) or _STOP_CHECK.search(text)):
                plan["suppress_reminder"] = True
                plan["reply"] = ("navi", _UNCLEAR_CHECK, ["Today"])
                return plan
            note = both("仅提醒你自行核对，不会查询到账或联系他人。", "Private reminder only. No payment check or messages.") if _REFUND.search(text) else both("", "")
            plan["reply"] = ("navi", note, ["Today"])
            return plan
    if can_propose and not held and (change := _change_request(db, user, channel, text, body, snapshot=snapshot)):
        actions, note = change
        plan.update(actions)
        plan["reply"] = ("navi", note, ["Today"])
        return plan
    if following and (_STOP_CHECK.search(text) or readonly or re.search(r"不要|不用|先别|先不|暂不|别再|算了|别明天|明天别|不许", text)):
        plan["reply"] = ("navi", both("未安排新的跟进。", "No new follow-up scheduled."), ["Today"])
        return plan
    if following and not is_question and (
            _MULTIPLE.search(text) or len(_FOLLOW.findall(text)) > 1
            or re.search(r"[，,]|[零一二三四五六七八九十两\d](?:点|[:：]\d{2})|跟进.+[和与].+", text)):
        plan["reply"] = ("navi", _UNCLEAR_CHECK, ["Today"])
        return plan
    if not is_question and personal_requests.habit_refusal(text):
        plan['pause_habits'] = True
        plan['relief'] = personal_requests.fatigued(text)
        plan['reply'] = ('iggy', both('', ''), ['Today'])
        return plan
    correction = re.fullmatch(
        rf"(?:把)?(?:刚才|刚刚|上一笔|那笔|这笔)(?:的|那笔|这笔|费用|车费|金额|账单|账|支出|\s)*(?:改成|改到|改为|应为|是)\s*({_EXPENSE_AMOUNT})\s*({_UNIT})?[。!]?",
        text, re.I,
    )
    # A short reply must include a currency. Reuse the same scoped,
    # single-pending-item and version checks as an explicit correction.
    if not correction:
        correction = re.fullmatch(
            rf"{_PRICE_CHANGE}\s*({_EXPENSE_AMOUNT})\s*({_UNIT})"
            r"(?:[，,。!！\s]*(?:别发消息|只保留自己的提醒|记到个人账本|先待记|先放待记))*[。!！]?",
            text, re.I,
        )
    split = re.fullmatch(rf"(?:车费|这笔|那笔)?(?:改成|改为)?\s*{_COUNT.pattern}[。!！]?", text)
    cancel = re.fullmatch(
        r"(?:取消|撤回|先不记|不要记)(?:刚才|刚刚|的|这笔|那笔|上笔|上一笔|车费|费用|支出|账单|记账|账|吧|了|\s)+[。!]?",
        text,
    )
    if (correction or cancel or split) and not is_question:
        plan["reply"] = (
            "navi",
            both(
                "请在这里或「今天」选一笔待记费用，再修改或取消。已入账的记录没有改变。",
                "Choose a draft here or in Today to edit or cancel. No posted entries have changed.",
            ),
            ["Today"],
        )
        if entry := _pending_expense(db, uid, channel, body.expense_ref):
            if correction and can_propose and (corrected := expense_amount(correction[1])) is not None:
                plan["correct"] = (entry["id"], entry["version"], corrected, correction[2])
            elif split and can_propose and can_resize_split(json.loads(entry["payload"])):
                count = personal_requests.parse_number(split[1])
                if 2 <= count <= 30:
                    plan["split"] = count
            elif cancel:
                plan["cancel"] = (entry["id"], entry["version"])
    elif can_propose and re.fullmatch(
        r"(?:请|帮我|就|记到|记在|放到|放在|确认|选择|\s)*(?:个人账本|个人账|私人账本|同行账本|同行账|行程账本)(?:[，, ]*(?:我付|我自己付|我自己承担|我承担|大家均摊|两人均摊|均摊|平摊|自己付))*[。!！]?",
        text,
    ):
        if entry := _pending_expense(db, uid, channel, body.expense_ref):
            p = json.loads(entry["payload"])
            if not p.get("needs_payer") or _SELF_PAYS.search(text):
                own = bool(re.search(r"个人|私人", text))
                opts = []
                for k, (me, keys, name) in p["books"].items():
                    b = ledger.member_book(db, int(k), uid)
                    if not b:
                        continue
                    if (
                        own
                        and b["kind"] == "personal"
                        and b["owner_id"] == uid
                        and len(keys) == 1
                        and not re.search("均摊|平摊", text)
                    ):
                        opts.append("me-" + k)
                    if not own and b["kind"] == "trip" and re.search("均摊|平摊", text) and len(keys) > 1:
                        if "两人" not in text or len(keys) == 2:
                            opts.append("all-" + k)
                if len(opts) == 1 and any(c["value"] == opts[0] for c in p["choices"]):
                    plan["resume"] = (entry["id"], entry["version"], opts[0])
        plan["reply"] = (
            "navi",
            both(
                "请在「今天」选择对应的待记费用及分摊方式，尚未记账。",
                "Review the expense and split in Today. Not recorded yet.",
            ),
            ["Today"],
        )
    elif expense and _REFUND.search(text) and (can_propose or re.search(r"记|加|关联|\b(?:record|add|log|link)\b", text, re.I)):
        plan['reply'] = ('navi', both("请在账本打开原支出并选择退款，保留原付款人和分摊。",
                                     "Open the original expense in Ledger and choose Refund to keep its payer and split."), ['Ledger'])
    elif can_propose and (
        (expense or _MONEY.search(text))
        and (
            reported is not None
            or reminder
            or (_MONEY.search(text) and (_DRAFT.search(text) or re.search(r"记一笔|记一下|记账|\b(?:log|record)\b", text, re.I)))
            or any(pattern.search(text) for pattern in (_SELF_PAYS, _NAMED_PAYER, _SPLIT_WITH, _SPLIT_BETWEEN, _TWO_WAYS))
        )
    ):
        plan["expense"] = True
        plan["reply"] = (
            "roam" if reported is not None else "navi",
            both(
                (f"你在聊天中报备已抵达{reported}。" if reported is not None else "") + "费用尚未录入。",
                (f"You reported arriving at {reported}. " if reported is not None else "")
                + "No expense recorded.",
            ),
            ["Today"],
        )
    elif can_propose and re.search(
        r"非紧急.*只汇总|通知只汇总|summarize all notifications", text, re.I
    ):
        plan["summary"] = True
        plan["reply"] = (
            "navi",
            both("可在通知偏好里更改。", "Adjust this in notification settings."),
            ["Notifications"],
        )
    elif not is_question and (not readonly or re.search(r"别给我排满|不要排满", text)) and personal_requests.fatigued(text):
        plan["relief"] = True
    elif can_propose and (vault := vault_check(db, user, text, datetime.now(ZoneInfo(user['home_timezone'])))):
        check, detail = vault
        if check:
            plan['check'] = check
        plan['reply'] = ('iggy', detail, ['Life Vault'])
    elif can_propose and (check := check_requests(db, uid, text, turn)):
        plan["check"] = check
        plan["reply"] = ("navi", check["detail"], ["Today"])
    if not plan["reply"] and re.search(r"委托|在跟进什么|还没办完|pending follow.up", text, re.I):
        rows = [r for r in list_items(db, uid, channel=channel) if r["status"] in ("waiting", "paused")]
        plan["reply"] = (
            "navi",
            {
                k: "\n".join(r["title"][k] + " · " + r["detail"][k] for r in rows[:5])
                or ("此会话没有待跟进事项。" if k == "zh" else "No open requests here.")
                for k in ("zh", "en")
            },
            ["Today"],
        )
    return plan if plan["reply"] else None


def commit(db, user, body, turn, plan, origin, gear, reply, insert):
    from . import notify
    from types import SimpleNamespace

    if not plan:
        return
    uid = user["id"]
    if gear == "shadow":
        if any(k != 'reply' and k != 'channel' for k in plan):
            reply.zh += " 观察模式下没有执行改动。"
            reply.en += " Observation only. No changes made."
        return
    channel = plan["channel"]
    if any(key in plan for key in ("cancel", "correct", "resume", "split")) or (
            "move_reminder" in plan and body.expense_ref):
        # Recheck under the chat write lock in case another device changed the
        # draft or added a second expense while the reply was being prepared.
        if not (entry := _pending_expense(db, uid, channel, body.expense_ref)):
            raise HTTPException(409, "Review the pending expense again.")
    now = datetime.now(ZoneInfo(user["home_timezone"]))
    day = now.date().isoformat()
    if "move_reminder" in plan or plan.get("check") or ("change_check" in plan and plan["change_check"][3]):
        if db.execute("SELECT home_timezone FROM users WHERE id=?", (uid,)).fetchone()[0] != user["home_timezone"]:
            raise HTTPException(409, "Your time zone changed. Review the new time.")
    if "move_reminder" in plan:
        item, when = plan["move_reminder"]
        fresh = _change_request(db, user, channel, turn.text, body, before=origin,
                                snapshot=getattr(turn, "edit_snapshot", None))
        if not fresh or fresh[0].get("move_reminder") != plan["move_reminder"]:
            raise HTTPException(409, "Review the reminder again.")
        label = personal_requests.move_reminder(db, user, item, when)
        if not label or not db.execute(
            "SELECT 1 FROM triage_items WHERE user_id=? AND id=? AND kind='personal_reminder' "
            "AND status='snoozed' AND wake_at=? AND payload_json=?",
            (uid, item["id"], int(when.timestamp()), item["payload_json"]),
        ).fetchone():
            raise HTTPException(409, "Review the reminder again.")
        reply.zh, reply.en = f"私人提醒已改到 {label}。", f"Private reminder moved to {label}."
    if "change_check" in plan:
        # Another device may have changed the referent while this turn was in flight.
        fresh = _change_request(db, user, channel, turn.text, body, plan.get("check_intent"), before=origin,
                                snapshot=getattr(turn, "edit_snapshot", None))
        if not fresh or fresh[0].get("change_check") != plan["change_check"]:
            raise HTTPException(409, "Review the follow-up again.")
        fid, version, op, at = plan["change_check"]
        edit = SimpleNamespace(choice="edit" if op == "move" else op, version=version, check_at=at,
                               note=None, message_id=origin)
        p = decide(db, user, fid, edit, insert)
        if op == "pause":
            reply.zh = f"已暂停跟进「{p['title']['zh']}」。可在「今天」选择恢复时间。"
            reply.en = f"Paused {p['title']['en']}. Choose when to resume in Today."
        elif op == "resume":
            label = personal_requests.reminder_label(user, datetime.fromtimestamp(at, now.tzinfo))
            reply.zh, reply.en = f"已恢复跟进「{p['title']['zh']}」，下次 {label}。", f"Resumed {p['title']['en']} for {label}."
        elif at:
            label = personal_requests.reminder_label(user, datetime.fromtimestamp(at, now.tzinfo))
            reply.zh, reply.en = f"「{p['title']['zh']}」已改到 {label}。", f"Moved {p['title']['en']} to {label}."
        else:
            reply.zh, reply.en = f"已停止跟进「{p['title']['zh']}」。", f"Stopped following up on {p['title']['en']}."
    if "split" in plan or ("move_reminder" in plan and body.expense_ref):
        p = json.loads(entry["payload"])
        p["last_message_id"] = origin
        if "move_reminder" in plan and p.get("reminder"):
            item, when = plan["move_reminder"]
            if p["reminder"][:2] != [item["id"], item["wake_at"]]:
                raise HTTPException(409, "Review the reminder again.")
            p["reminder"][1] = int(when.timestamp())
        if "split" in plan:
            _split_size(db, p, plan["split"])
        revise_expense(db, entry, p)
    if "split" in plan:
        if "move_reminder" in plan:
            reply.zh += p["detail"]["zh"]
            reply.en += " " + p["detail"]["en"]
        else:
            reply.zh, reply.en = p["detail"]["zh"], p["detail"]["en"]
    if "cancel" in plan:
        fid, version = plan["cancel"]
        decide(db, user, fid, SimpleNamespace(choice="cancel", version=version, message_id=origin), insert)
        reply.zh, reply.en = "已取消这笔待记费用，没有入账。", "Pending expense cancelled. No entry posted."
    if "correct" in plan:
        fid, version, amount, currency = plan["correct"]
        row = db.execute(
            "SELECT * FROM assistant_followups WHERE user_id=? AND id=? AND version=? AND status='waiting'",
            (uid, fid, version),
        ).fetchone()
        if not row or not visible(db, uid, p := json.loads(row["payload"])):
            raise HTTPException(409, "Review the pending expense again.")
        cur = _UNITS.get(currency, (currency or p["currency"]).upper())
        p["last_message_id"] = origin
        label = update_expense_price(p, amount, cur)
        revise_expense(db, row, p)
        reply.zh, reply.en = (
            f"待确认费用改为 {label}，还没有入账。",
            f"Pending expense updated to {label}. Not posted yet.",
        )
    if "resume" in plan:
        fid, v, pick = plan["resume"]
        p = decide(db, user, fid, SimpleNamespace(choice=pick, version=v), insert)
        reply.zh, reply.en = p["result"]["zh"], p["result"]["en"]
    if plan.get("expense"):
        ledger.ensure_ledgers_synced(db, user)
        p, issue = propose_expense(db, user, turn.text, turn, day)
        if p:
            create(db, uid, origin, channel, "expense", "navi", p)
            if p.get("headcount"):
                total = f"{p['currency']} {p['amount']:.2f}".rstrip("0").rstrip(".")
                reply.zh += f"已保留待记费用 {total}。" + p["detail"]["zh"]
                reply.en += f" Saved a draft for {total}. " + p["detail"]["en"]
            elif p.get("needs_payer"):
                reply.zh += "已保留待记费用。请在「今天」核对付款人和分摊。如果是你付的，也可回复「记到个人账本，我付」。"
                reply.en += " Saved a draft. Check the payer and split in Today before recording."
            elif p.get('selections'):
                reply.zh += "请在「今天」核对付款人和分摊后确认。"
                reply.en += " Review the payer and split in Today."
            else:
                reply.zh += "请在「今天」确认账本和分摊方式，或回复「记到个人账本」。"
                reply.en += " Select the book and split in Today."
        else:
            reply.zh += issue['zh']
            reply.en += " " + issue['en']
    if plan.get('pause_habits'):
        pause_habits(db, uid, day)
        reply.zh += "今天的习惯提醒已暂停，明天恢复。"
        reply.en += "Habit reminders are paused for today and resume tomorrow."
    if plan.get("relief"):
        flight = needs_departure(turn.text)
        existing = db.execute(
            "SELECT * FROM assistant_followups WHERE user_id=? AND kind='relief' AND status IN ('waiting','done') "
            "AND json_extract(payload,'$.day')=? AND json_extract(payload,'$.energy')=1 "
            "AND json_extract(payload,'$.flight_needed')=? ORDER BY id DESC LIMIT 1", (uid, day, flight),
        ).fetchone()
        if not existing:
            p = relief(db, user, day, now, flight)
            p['energy'] = True
            fid = create(db, uid, origin, channel, 'relief', 'iggy', p)
            if not p['choices']:
                db.execute("UPDATE assistant_followups SET status='done' WHERE id=?", (fid,))
            if p['choices'] and not plan.get('pause_habits'):
                option = p['choices'][-1]['label']
                reply.zh += f"\n今天可确认「{option['zh']}」。"
                reply.en += f"\nIn Today, confirm “{option['en']}”."
    if plan.get("check"):
        p = plan["check"]
        if any(all(p.get(key) == old.get(key) for key in ("title", "project", "task", "vault_id", "expiry"))
               for _, old in _checks(db, uid, channel)):
            reply.zh += "「今天」已有这项跟进，未重复安排。"
            reply.en += " This follow-up is already in Today. No duplicate scheduled."
        elif p.get("task") and not db.execute(
            "SELECT 1 FROM tasks t JOIN project_members m ON m.project_id=t.project_id WHERE t.id=? "
            "AND t.project_id=? AND t.status!='done' AND m.user_id=?", (p["task"], p["project"], uid),
        ).fetchone():
            reply.zh, reply.en = "任务已完成或不可用，未安排跟进。", "Task complete or unavailable. Nothing scheduled."
        else:
            create(db, uid, origin, channel, "check", "navi", p, int((now + timedelta(days=1)).timestamp()))
            reply.zh += "已在「今天」安排明天同一时间应用内跟进。"
            reply.en += " In-app follow-up scheduled for tomorrow at this time."
    if plan.get("summary"):
        notify.set_policy(db, uid, summary_only=True)
        reply.zh += "已将全部非紧急通知改为汇总。"
        reply.en += " All non-urgent notices will be summarized."
    if re.search(r"别发|不要发|不外发|don't send", turn.text, re.I):
        reply.zh += "未向他人发送消息。"
        reply.en += " No messages were sent."

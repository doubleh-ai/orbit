"""Private, versioned work left over from a turn. Never dispatch an external side effect."""

import json
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from . import ledger, schedule, seed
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
    return db.execute(
        "INSERT INTO assistant_followups(user_id,origin,scope,kind,agent,payload,check_at,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (uid, origin, channel, kind, agent, json.dumps(payload), check_at, now, now),
    ).lastrowid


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
    if p.get("ledger") and not ledger.member_book(db, p["ledger"], uid):
        return False
    return True


def update(db, row, p, *, status="waiting", at=None):
    if row["notified"]:
        db.execute(
            "UPDATE triage_items SET status='dismissed' WHERE id=? AND user_id=? AND status IN ('pending','snoozed')",
            (row["notified"], row["user_id"]),
        )
    db.execute(
        "UPDATE assistant_followups SET status=?,version=version+1,updated_at=unixepoch(),check_at=?,notified=NULL,"
        "payload=? WHERE id=? AND user_id=?",
        (status, at, json.dumps(p), row["id"], row["user_id"]),
    )


def due(db, uid=None):
    now = int(time.time())
    rows = db.execute(
        "SELECT * FROM assistant_followups WHERE status='waiting' AND check_at<=? AND (? IS NULL OR user_id=?)",
        (now, uid, uid),
    ).fetchall()
    changed = False
    for row in rows:
        p = json.loads(row["payload"])
        if not db.execute(
            "UPDATE assistant_followups SET check_at=NULL WHERE id=? AND check_at<=? "
            "AND status='waiting' AND version=?",
            (row["id"], now, row["version"]),
        ).rowcount:
            continue
        changed = True
        if not visible(db, row["user_id"], p):
            update(db, row, p, status="cancelled")
            continue
        if p.get("task"):
            task = db.execute(
                "SELECT status FROM tasks WHERE id=? AND project_id IS ?", (p["task"], p["project"])
            ).fetchone()
            if not task or task[0] == "done":
                update(db, row, p, status="done")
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


def readable_chat(db, uid, row):
    meta = json.loads(row["meta_json"])
    project = meta.get("scope_project") or row["project_id"]
    return visible(db, uid, {"project": project, "ledger": meta.get("ledger_id")})


def pending_plans(db, uid):
    """Expose only a summary. Re-open the original approval rather than copying its actions."""
    for row in db.execute(
        "SELECT * FROM agent_messages WHERE user_id=? AND sender_kind='agent' "
        "AND action_state='' AND action_json!='' ORDER BY id DESC",
        (uid,),
    ):
        if not readable_chat(db, uid, row):
            continue
        plan = json.loads(row["action_json"])
        if plan.get("kind") == "structured_plan" and not plan.get("queued"):
            continue
        meta = json.loads(row["meta_json"])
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
            "title": both("等你核对聊天提案", "Review a chat proposal"),
            "detail": both(row["content_zh"][:150], row["content_en"][:150]),
        }


def for_today(db, uid):
    items = [*list_items(db, uid), *pending_plans(db, uid)]
    return sorted(items, key=lambda row: (row["status"] not in ("waiting", "failed"), -row["updated_at"]))


def list_items(db, uid):
    items = []
    for row in db.execute(
        "SELECT f.*,t.status AS reminder_status FROM assistant_followups f "
        "LEFT JOIN triage_items t ON t.id=f.notified AND t.user_id=f.user_id "
        "WHERE f.user_id=? ORDER BY f.status IN ('waiting','failed') DESC,f.updated_at DESC,f.id DESC",
        (uid,),
    ):
        p = json.loads(row["payload"])
        if not visible(db, uid, p):
            if row["status"] == "waiting":
                update(db, row, p, status="cancelled")
            continue
        if row["status"] == "waiting" and p.get("task"):
            current = db.execute(
                "SELECT status FROM tasks WHERE id=? AND project_id IS ?", (p["task"], p["project"])
            ).fetchone()
            if not current or current["status"] == "done":
                update(db, row, p, status="done" if current else "cancelled")
                continue
        if row["status"] == "waiting" and row["kind"] == "relief":
            zone = db.execute("SELECT home_timezone FROM users WHERE id=?", (uid,)).fetchone()[0]
            if p["day"] != datetime.now(ZoneInfo(zone)).date().isoformat():
                update(db, row, p, status="cancelled")
                continue
        if row["status"] == "waiting" and row["reminder_status"] == "approved" and row["kind"] == "check":
            update(db, row, p, status="done")
            continue
        choices = p.get("choices", []) if row["status"] in ("waiting", "failed") else []
        if choices and p.get("books"):
            allowed = {
                k
                for k, (_, members, name) in p["books"].items()
                if ledger.can_write(book := ledger.member_book(db, int(k), uid))
                and book["name_zh"] == name
                and not ledger.debt.is_debt(book)
                and members
                == [
                    m[0]
                    for m in db.execute(
                        "SELECT member_key FROM ledger_participants WHERE ledger_id=? ORDER BY id", (int(k),)
                    )
                ]
            }
            choices = [c for c in choices if c["value"].split("-")[-1] in allowed]
        detail = p.get("result", p["detail"]).copy()
        if row["kind"] == "expense" and row["status"] == "waiting" and not choices:
            detail = both(
                "可写账本或分摊人已经改变。请取消后按最新名单重新提出。",
                "Book access or membership changed. Cancel and start again.",
            )
        if p.get("note"):
            detail = {k: v + " · " + p["note"] for k, v in detail.items()}
        items.append(
            {
                **{k: row[k] for k in ("id", "agent", "kind", "status", "version", "check_at")},
                "choices": choices,
                "title": p["title"],
                "detail": detail,
                "ledger_id": p.get("ledger"),
                "updated_at": row["updated_at"],
            }
        )
    return items


def propose_expense(db, user, text, turn, day):
    money = re.search(
        r"(?<![\d.,-])(\d{1,3}(?:,\d{3})+|\d{1,8})(\.\d{1,2})?\s*(日元|日币|人民币|元|美元|JPY|USD|CNY|EUR)",
        text,
        re.I,
    )
    if not money:
        return None
    cur = {"日元": "JPY", "日币": "JPY", "人民币": "CNY", "元": "CNY", "美元": "USD"}.get(
        money[3], money[3].upper()
    )
    amount = float(money[1].replace(",", "") + (money[2] or ""))
    if amount <= 0:
        return None
    pid = turn.page.get("project_id") if turn.domain == "trip" else None
    uid = user["id"]
    label = re.split(r"[,，。！;；\n]", text[: money.start()])[-1].strip()
    label = re.sub(r"^.*?(?:记一笔|记账|垫付|paid for)\s*", "", label, flags=re.I).strip()[:60]
    label = label or "费用 / Expense"
    choices = []
    books = {}
    for b in db.execute(
        f"SELECT l.* FROM ledgers l WHERE ({ledger.MEMBER_ROLE_SQL}) IN ('owner','editor') ORDER BY id",
        {"uid": uid},
    ):
        if ledger.debt.is_debt(b) or (pid and b["project_id"] not in (pid, None)):
            continue
        people = list(
            db.execute(
                "SELECT member_key,user_id,display_name FROM ledger_participants WHERE ledger_id=? ORDER BY id",
                (b["id"],),
            )
        )
        me = next((u[0] for u in people if u[1] == uid), None)
        if not me:
            continue
        key = str(b["id"])
        keys = [u[0] for u in people]
        books[key] = [me, keys, b["name_zh"]]
        choices.append(
            choice("me-" + key, b["name_zh"] + " · 我付我承担", b["name_en"] + " · I pay for myself")
        )
        if 1 < len(keys) <= 30:
            choices.append(
                choice(
                    "all-" + key,
                    b["name_zh"] + f" · 我付，{len(keys)} 人均摊",
                    b["name_en"] + f" · I pay, split {len(keys)} ways",
                )
            )
            if len(keys) > 2:
                for i, u in enumerate(people):
                    if u[0] != me:
                        choices.append(
                            choice(
                                f"pair{i}-" + key,
                                b["name_zh"] + " · 我付，与 " + u[2] + " 平摊",
                                b["name_en"] + " · I pay, split with " + u[2],
                            )
                        )
    if not choices:
        return None
    return {
        "title": both(f"{label} · {cur} {amount:g}", f"{label} · {cur} {amount:g}"),
        "detail": both(
            "待你选择账本与分摊。选择后立即记账，共享账本成员可见。",
            "Choose to record now. Shared entries are visible to book members.",
        ),
        "choices": choices,
        "books": books,
        "amount": amount,
        "currency": cur,
        "label": label,
        "date": day,
        "project": pid,
    }


def expense_entry(db, user, p, selected, insert):
    uid = user["id"]
    split, key = selected.split("-")
    me, keys, name = p["books"][key]
    book = ledger.member_book(db, int(key), uid)
    people = db.execute(
        "SELECT member_key,user_id FROM ledger_participants WHERE ledger_id=? ORDER BY id", (int(key),)
    ).fetchall()
    if (
        not ledger.can_write(book)
        or book["name_zh"] != name
        or ledger.debt.is_debt(book)
        or [x[0] for x in people] != keys
        or (me, uid) not in map(tuple, people)
    ):
        raise HTTPException(409, "The book or its members changed. Review the expense again.")
    bens = [me] if split == "me" else keys if split == "all" else [me, keys[int(split[4:])]]
    entry = insert(
        db,
        book,
        {
            "amount": p["amount"],
            "currency": p["currency"],
            "title": p["label"],
            "payer_key": me,
            "beneficiaries": bens,
            "spent_date": p["date"],
        },
    )
    p["ledger"] = int(key)
    p["entry"] = entry["id"]
    p["result"] = both(
        f"已记录到 {book['name_zh']} · #{entry['id']}，可到账本核对或撤销。",
        f"Recorded in {book['name_en']} · #{entry['id']}. Review or remove it in Ledger.",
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
    choices = [choice("pause", "今天暂停习惯提醒", "Pause habit reminders today")]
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
            slots = schedule.upcoming_slots(db, uid, d, length, capacity=user["daily_capacity_hours"])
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


def decide(db, user, fid, body, insert):
    uid = user["id"]
    row = db.execute("SELECT * FROM assistant_followups WHERE user_id=? AND id=?", (uid, fid)).fetchone()
    if not row:
        raise HTTPException(404, "follow-up not found")
    p = json.loads(row["payload"])
    if row["version"] != body.version or row["status"] not in ("waiting", "failed") or not visible(db, uid, p):
        raise HTTPException(409, "Refresh to review the latest version.")
    pick = body.choice
    if pick == "cancel":
        update(db, row, p, status="cancelled")
        return p
    if pick == "edit":
        if body.note is not None:
            p["note"] = body.note.strip()
        if body.check_at is not None and not time.time() < body.check_at < time.time() + 366 * 86400:
            raise HTTPException(422, "Choose a future date within a year.")
        update(db, row, p, at=body.check_at or row["check_at"])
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
            db.execute("INSERT OR REPLACE INTO assistant_pauses(user_id,day) VALUES(?,?)", (uid, day))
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
        update(db, row, p, at=int((now + timedelta(days=1)).timestamp()))
        return p
    else:
        p["result"] = both("已完成跟进。", "Follow-up completed.")
    update(db, row, p, status="done")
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


def check_requests(db, user, text, turn):
    uid = user["id"]
    if re.search(r"证照|证件|续费|护照到期|renewal|expiring", text, re.I) and re.search(
        r"跟进|办理|续费提醒|follow up", text, re.I
    ):
        kind = "subscription" if re.search("续费|subscription", text, re.I) else "document"
        doc = db.execute(
            "SELECT * FROM life_vault WHERE user_id=? AND kind=? AND expiry_date!='' ORDER BY expiry_date LIMIT 1",
            (uid, kind),
        ).fetchone()
        if doc:
            p = track(
                both("办理 · " + doc["title_zh"], "Renew · " + doc["title_en"]),
                both("个人证照库 · " + doc["expiry_date"], "Life vault · " + doc["expiry_date"]),
            )
            p.update(vault_id=doc["id"], expiry=doc["expiry_date"])
            return p
    m = re.match(r"(?:请|帮我|请帮我)?(?:持续)?(?:跟进|盯一下|follow up on)\s*(.{1,120})$", text, re.I)
    if m:
        p = track(
            both(m[1], m[1]),
            both("等待进展，明天在应用内核对。", "Waiting for an update. Check in tomorrow in the app."),
        )
        if task_id := turn.page.get("task_id"):
            task = db.execute("SELECT project_id FROM tasks WHERE id=?", (task_id,)).fetchone()
            if task:
                p.update(task=task_id, project=task[0])
        return p
    return None


def chat_context(db, user, body, turn, readonly, reported, expense, reminder):
    """Plan without writing. commit() runs after cancellation and deduplication checks."""
    from .assistant_queries import answer
    from . import agent_brain

    text = turn.text
    uid = user["id"]
    is_question = agent_brain.is_read_only_question(text)
    can_propose = not (readonly or is_question)
    result = answer(db, user, turn)
    channel = scope(body, turn)
    plan = {"reply": result, "channel": channel}
    correction = re.fullmatch(
        r"(?:把)?(?:刚才|刚刚|上一笔|那笔|这笔)(?:的|那笔|这笔|费用|车费|金额|账单|账|支出|\s)*(?:改成|改到|改为|应为|是)\s*(\d{1,8}(?:\.\d{1,2})?)\s*(日元|元|人民币|美元|CNY|JPY|USD)?[。!]?",
        text,
    )
    cancel = re.fullmatch(
        r"(?:取消|撤回|先不记|不要记)(?:刚才|刚刚|的|这笔|那笔|上笔|上一笔|车费|费用|支出|账单|记账|账|吧|了|\s)+[。!]?",
        text,
    )
    if (correction or cancel) and not is_question:
        pending = db.execute(
            "SELECT * FROM assistant_followups WHERE user_id=? AND scope=? AND kind='expense' AND status='waiting' ORDER BY id DESC LIMIT 2",
            (uid, channel),
        ).fetchall()
        plan["reply"] = (
            "navi",
            both(
                "请在「今天」选中具体的待记费用。已入账的记录没有改变。",
                "Select the pending expense in Today. No posted entries have changed.",
            ),
            ["Today"],
        )
        if len(pending) == 1 and visible(db, uid, json.loads(pending[0]["payload"])):
            entry = pending[0]
            if correction and float(correction[1]) > 0 and can_propose:
                plan["correct"] = (entry["id"], entry["version"], float(correction[1]), correction[2])
            elif cancel:
                plan["cancel"] = (entry["id"], entry["version"])
    elif can_propose and re.fullmatch(
        r"(?:请|帮我|就|记到|记在|放到|放在|确认|选择|\s)*(?:个人账本|个人账|私人账本|同行账本|同行账|行程账本)(?:[，, ]*(?:我付|我自己付|我自己承担|我承担|大家均摊|两人均摊|均摊|平摊|自己付))*[。!！]?",
        text,
    ):
        rows = db.execute(
            "SELECT * FROM assistant_followups WHERE user_id=? AND scope=? AND kind='expense' AND status='waiting' ORDER BY id DESC LIMIT 2",
            (uid, channel),
        ).fetchall()
        if rows:
            p = json.loads(rows[0]["payload"])
            if len(rows) == 1 and visible(db, uid, p):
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
                    plan["resume"] = (rows[0]["id"], rows[0]["version"], opts[0])
            plan["reply"] = (
                "navi",
                both(
                    "请在「今天」选择对应的待记费用及分摊方式，尚未记账。",
                    "Review the expense and split in Today. Not recorded yet.",
                ),
                ["Today"],
            )
    elif can_propose and (
        expense
        and (
            reported is not None
            or reminder
            or re.search(r"我先垫|我垫|我自己付|我付.*(?:平摊|分)|自己付|我先付|我和.+分摊|两人分", text)
        )
    ):
        plan["expense"] = True
        plan["reply"] = (
            "roam" if reported is not None else "navi",
            both(
                (f"你在聊天中报备已抵达{reported}。" if reported is not None else "") + "费用尚未录入。",
                (f"You reported arriving at {reported}. " if reported is not None else "")
                + "No expense recorded. ",
            ),
            ["Today"],
        )
    elif can_propose and re.search(
        r"这类事以后汇总|非紧急.*只汇总|通知只汇总|summarize all notifications", text, re.I
    ):
        plan["summary"] = True
        plan["reply"] = (
            "navi",
            both("可在通知偏好里更改。", "Adjust this in notification settings."),
            ["Notifications"],
        )
    elif (can_propose or (not is_question and re.search(r"别给我排满|不要排满", text))) and re.search(
        r"有点累|太累|累了|生病|不舒服|暂停打卡|加班了|就做到这里|疲劳|tired|exhausted|feeling sick", text, re.I
    ):
        plan["relief"] = True
    elif can_propose and (check := check_requests(db, user, text, turn)):
        plan["check"] = check
        plan["reply"] = ("navi", both("跟进事项已识别。", "Follow-up identified."), ["Today"])
    if not plan["reply"] and re.search(r"委托|在跟进什么|还没办完|pending follow.up", text, re.I):
        rows = [
            r
            for r in list_items(db, uid)
            if r["status"] == "waiting"
            and db.execute("SELECT scope FROM assistant_followups WHERE id=?", (r["id"],)).fetchone()[0]
            == channel
        ]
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
        reply.zh += " 观察模式下没有执行改动。"
        reply.en += " Observation only. No changes made."
        return
    channel = plan["channel"]
    now = datetime.now(ZoneInfo(user["home_timezone"]))
    day = now.date().isoformat()
    if "cancel" in plan:
        fid, version = plan["cancel"]
        decide(db, user, fid, SimpleNamespace(choice="cancel", version=version), insert)
        reply.zh, reply.en = "已取消这笔待记费用，没有入账。", "Pending expense cancelled. No entry posted."
    if "correct" in plan:
        fid, version, amount, currency = plan["correct"]
        row = db.execute(
            "SELECT * FROM assistant_followups WHERE user_id=? AND id=? AND version=? AND status='waiting'",
            (uid, fid, version),
        ).fetchone()
        if not row or not visible(db, uid, p := json.loads(row["payload"])):
            raise HTTPException(409, "Review the pending expense again.")
        cur = {"日元": "JPY", "元": "CNY", "人民币": "CNY", "美元": "USD"}.get(
            currency, currency or p["currency"]
        )
        label = f"{p['label']} · {cur} {amount:g}"
        p.update(title=both(label, label), amount=amount, currency=cur)
        update(db, row, p, at=row["check_at"])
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
        p = propose_expense(db, user, turn.text, turn, day)
        if p:
            create(db, uid, origin, channel, "expense", "navi", p)
            reply.zh += "请在「今天」确认账本和分摊方式，或回复「记到个人账本」。"
            reply.en += "Select the book and split in Today."
        else:
            reply.zh += "请核对金额、币种及可写账本。"
            reply.en += "Check the amount, currency and book access."
    if plan.get("relief"):
        p = relief(db, user, day, now, needs_departure(turn.text))
        create(db, uid, origin, channel, "relief", "iggy", p)
        reply.zh += "\n可在「今天」选择" + "或".join(c["label"]["zh"] for c in p["choices"]) + "。"
        reply.en += "\nIn Today: " + " or ".join(c["label"]["en"] for c in p["choices"]) + "."
    if plan.get("check"):
        create(
            db, uid, origin, channel, "check", "navi", plan["check"], int((now + timedelta(days=1)).timestamp())
        )
        reply.zh += "已在「今天」安排明天同一时间应用内跟进。"
        reply.en += " In-app follow-up scheduled for tomorrow at this time."
    if plan.get("summary"):
        notify.set_policy(db, uid, summary_only=True)
        reply.zh += "已将全部非紧急通知改为汇总。"
        reply.en += " All non-urgent notices will be summarized."
    if re.search(r"别发|不要发|不外发|don't send", turn.text, re.I):
        reply.zh += "未向他人发送消息。"
        reply.en += " No messages were sent."

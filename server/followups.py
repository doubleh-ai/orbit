"""Private, versioned work left over from a turn. Never dispatch an external side effect."""

import json
import re
import time
from datetime import datetime, timedelta
from itertools import product
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from . import ledger, personal_requests, schedule, seed, travel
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


def readable_flight(db, uid, reference):
    """An inferred itinerary can belong to a different project than the open chat."""
    if not reference or ("trip_id" not in reference and "item_id" not in reference):
        return True
    item = db.execute(
        "SELECT t.travelers_json,u.username FROM trip_items t "
        "JOIN project_members m ON m.project_id=t.project_id JOIN users u ON u.id=m.user_id "
        "WHERE t.id=? AND t.project_id=? AND t.kind='transit' AND u.id=?",
        (reference.get("item_id"), reference.get("trip_id"), uid),
    ).fetchone()
    return bool(item and travel.item_applies_to_traveler(dict(item), item["username"]))


def readable_chat(db, uid, row):
    meta = json.loads(row["meta_json"])
    project = meta.get("scope_project") or row["project_id"]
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


def retire_plan_replays(db, uid, message, plan):
    """Called in the approval transaction, before applying or clearing the queued actions."""
    key = _plan_key(message, plan, json.loads(message["meta_json"]))
    if key is None:
        return
    candidates = db.execute("""
        SELECT id,project_id,mode,speaker_slug,action_state,action_json,meta_json
        FROM agent_messages WHERE user_id=? AND sender_kind='agent' AND id>? AND id!=?
        AND CASE WHEN json_valid(action_json) THEN json_extract(action_json,'$.user_message_id') END=?
    """, (uid, plan["user_message_id"], message["id"], plan["user_message_id"])).fetchall()
    for other in candidates:
        copy = json.loads(other["action_json"])
        if _plan_key(other, copy, json.loads(other["meta_json"])) != key:
            continue
        if other["action_state"]:
            raise HTTPException(409, "this proposal has already been handled")
        # Keep the message, original proposal and its link to the reviewed copy.
        # Even an all-skipped approval must not resurrect a second approval button.
        copy["replayed_by"] = message["id"]
        copy["replayed_queue"], copy["queued"] = copy["queued"], []
        db.execute("UPDATE agent_messages SET action_json=? WHERE user_id=? AND id=?",
                   (json.dumps(copy, ensure_ascii=False), uid, other["id"]))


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
        pending.append((row, meta, key))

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
    for row, meta, key in pending:
        if key is not None:
            if key in seen:
                continue
            seen.add(key)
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
            choices = [c for c in choices if c["value"].split("-")[-1] in allowed
                       and current_expense_selection(db, p, c['value'])]
        detail = p.get("result", p["detail"]).copy()
        if row["kind"] == "expense" and row["status"] == "waiting" and not choices:
            detail = both(
                "可写账本或分摊人已经改变。请取消后按最新名单重新提出。",
                "Book access or membership changed. Cancel and start again.",
            )
        if p.get("note"):
            detail = {k: v + " · " + p["note"] for k, v in detail.items()}
        if row['status'] == 'waiting' and p.get('summary_only'):
            detail['zh'] += " · 此项只在「今天」汇总"
            detail['en'] += " · This item appears in Today only"
        if row['status'] == 'waiting' and row['kind'] == 'check' and row['check_at']:
            tz = db.execute('SELECT home_timezone FROM users WHERE id=?', (uid,)).fetchone()[0]
            when = datetime.fromtimestamp(row['check_at'], ZoneInfo(tz)).strftime('%Y-%m-%d %H:%M %Z')
            detail['zh'] += f" · 下次核对 {when}"
            detail['en'] += f" · Next check {when}"
        elif row['status'] == 'waiting' and p.get('summary_only'):
            detail['zh'] += " · 可在今天核对"
            detail['en'] += " · Ready to review in Today"
        items.append(
            {
                **{k: row[k] for k in ("id", "agent", "kind", "status", "version", "check_at")},
                "choices": choices,
                "title": p["title"],
                "detail": detail,
                "ledger_id": p.get("ledger"),
                **({'vault_id': p['vault_id']} if p.get('vault_id') else {}),
                "updated_at": row["updated_at"],
            }
        )
        if row["kind"] == "expense" and row["status"] == "waiting":
            mode, target, cabin, project, book = json.loads(row["scope"])
            items[-1]["expense_scope"] = {"mode": mode, "target": target, "cabin": cabin,
                                         "project_id": project, "ledger_id": book}
    return items


_MONEY = re.compile(
    r"(?<![\d.,-])(\d{1,3}(?:,\d{3})+|\d{1,8})(\.\d{1,2})?\s*(日元|日币|人民币|元|美元|(?:JPY|USD|CNY|EUR)\b)", re.I,
)
_REFUND = re.compile(r"退款|退回|\b(?:refund|refunded)\b", re.I)
_SELF_PAYS = re.compile(r"我(?:自己|先)?(?:垫|付)|我来付|\bI paid\b", re.I)
_NAMED_PAYER = re.compile(
    r"(?:^|[，。,；;]\s*|(?:日元|人民币|美元|JPY|USD|CNY|EUR)\s+|由|是)"
    r"\s*(@?[\w.-]{1,32}(?: [A-Za-z][\w.-]*){0,2}?)\s*(?:垫付|垫了|付款|付了|付的|\bpaid\b)", re.I,
)
_SPLIT_WITH = re.compile(
    r"(?:我\s*)?(?:和|与)\s*([^，。！!；;\n]{1,60}?)\s*(?:平摊|均摊|分摊|分(?=[，。！!；;\s]|$))|"
    r"\bsplit (?:it )?with\s+([^，。,;!\n]{1,60})", re.I,
)
_SPLIT_BETWEEN = re.compile(r"由\s*([^，。！!；;\n]{1,60}?)\s*(?:平摊|均摊|分摊)|"
                            r"\bsplit (?:it )?between\s+([^，。,;!\n]{1,60})", re.I)
_TWO_WAYS = re.compile(r"两人(?:均摊|平摊|分)|split (?:it )?two ways", re.I)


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
    alias = alias.casefold()
    return [key for key, _, name in people if alias.lstrip('@') == key.casefold()
            or (not alias.startswith('@') and alias == name.casefold())]


def propose_expense(db, user, text, turn, day):
    amounts = list(_MONEY.finditer(text))
    if len(amounts) != 1:
        if amounts:
            return None, both("请确认要记的一笔金额。", "Which single amount should I record?")
        return None, both("请补充金额和币种，例如 1300 JPY。", "Include the amount and currency, such as 1300 JPY.")
    money = amounts[0]
    cur = {"日元": "JPY", "日币": "JPY", "人民币": "CNY", "元": "CNY", "美元": "USD"}.get(
        money[3], money[3].upper()
    )
    amount = float(money[1].replace(",", "") + (money[2] or ""))
    if amount <= 0:
        return None, both("请确认正数金额。", "Enter a positive amount.")
    payer_name, named_split, exact_split = expense_parties(text)
    if re.search(r"转发|他说|她说|对方说|\bforwarded\b", text, re.I) or (payer_name and _SELF_PAYS.search(text)):
        return None, both("请确认这笔实际由谁支付。", "Who actually paid this expense?")
    # A bare fare can be saved as a private draft. Don't infer who advanced a
    # named or shared payment, or post the draft from a book name alone.
    needs_payer = not payer_name and not _SELF_PAYS.search(text)
    if needs_payer and (named_split or _TWO_WAYS.search(text) or re.search(r"平摊|均摊|分摊|\bsplit\b", text, re.I)):
        return None, both("请确认这笔实际由谁支付。", "Who actually paid this expense?")
    if (payer_name or exact_split) and (len(named_split) == 1 or (not named_split and _TWO_WAYS.search(text))):
        return None, both("请列出两位分摊人，可用 @账号 指定。", "Name both participants in the split. You can use @handles.")
    pid = turn.page.get("project_id") if turn.domain == "trip" else None
    selected_book = turn.page.get('ledger_id')
    uid = user["id"]
    label = re.split(r"[,，。！;；\n]", text[: money.start()])[-1].strip()
    label = re.sub(r"^.*?(?:记一笔|记账|垫付|paid for)\s*", "", label, flags=re.I).strip()[:60]
    label = re.sub(r"^我(?:先)?垫(?:了)?\s*", "", label)
    label = label or "费用 / Expense"
    choices = []
    books = {}
    selections = {}
    targeted = bool(payer_name or named_split or _TWO_WAYS.search(text))
    unresolved_payer = bool(payer_name)
    for b in db.execute(
        f"SELECT l.* FROM ledgers l WHERE ({ledger.MEMBER_ROLE_SQL}) IN ('owner','editor') ORDER BY id",
        {"uid": uid},
    ):
        if ledger.debt.is_debt(b) or (pid and b["project_id"] not in (pid, None)) or (selected_book and selected_book != b['id']):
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
                splits = [list(dict.fromkeys(group if (payer_name or exact_split) else (me, *group))) for group in product(*groups)]
            elif _TWO_WAYS.search(text):
                splits = [[me, other] for other in keys if other != me]
            elif re.search(r"大家|所有人|\beveryone\b", text, re.I):
                splits = [keys]
            else:
                splits = [[me], keys] if len(keys) > 1 else [[me]]
            for payer in payers:
                for bens in splits:
                    if len(bens) > 30 or (named_split and len(bens) < 2):
                        continue
                    value = f"custom{len(selections)}-{key}"
                    selections[value] = {'payer': payer, 'beneficiaries': bens, 'people': [list(u) for u in people],
                                         'book': both(b['name_zh'], b['name_en'])}
                    choices.append(expense_choice(value, selections[value], amount, cur))
            continue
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
        if unresolved_payer:
            return None, both("可写账本里没有匹配的付款人，请提供付款账号。", "Which payer account in a writable book should I use?")
        if named_split:
            return None, both("请确认同一个可写账本里的分摊对象，可用 @账号 指定。",
                              "Confirm who should split this in the same writable book. You can specify an @handle.")
        return None, both("请选中一个有权限的账本，并核对分摊人数。", "Select a writable book and confirm the split size.")
    payload = {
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
    return payload, None


def expense_choice(value, selection, amount, currency):
    payer, bens = selection['payer'], selection['beneficiaries']
    labels = {k: f'{name} (@{k})' if sum(p[2] == name for p in selection['people']) > 1 else name
              for k, _, name in selection['people']}
    shares = ' / '.join(f'{labels[b]} → {labels[payer]}' for b in bens if b != payer)
    each = f'{currency} {amount / len(bens):.2f}'
    return choice(value,
                  f"{selection['book']['zh']} · {labels[payer]} 付款 · " + (f"{shares}，各 {each}" if shares else "自己承担"),
                  f"{selection['book']['en']} · Paid by {labels[payer]} · " + (f"{shares} ({each} each)" if shares else "self only"))


def current_expense_selection(db, p, value):
    selected = p.get('selections', {}).get(value)
    if not selected:
        return True
    key = int(value.rsplit('-', 1)[-1])
    names = db.execute('SELECT name_zh,name_en FROM ledgers WHERE id=?', (key,)).fetchone()
    people = db.execute(
        'SELECT member_key,user_id,display_name FROM ledger_participants WHERE ledger_id=? ORDER BY id', (key,),
    )
    return names and both(*names) == selected['book'] and selected['people'] == [list(person) for person in people]


def expense_entry(db, user, p, selected, insert):
    uid = user["id"]
    split, key = selected.split("-")
    me, keys, name = p["books"][key]
    book = ledger.member_book(db, int(key), uid)
    people = db.execute(
        "SELECT member_key,user_id,display_name FROM ledger_participants WHERE ledger_id=? ORDER BY id", (int(key),)
    ).fetchall()
    if (
        not ledger.can_write(book)
        or book["name_zh"] != name
        or ledger.debt.is_debt(book)
        or [x[0] for x in people] != keys
        or not any(person[0] == me and person[1] == uid for person in people)
    ):
        raise HTTPException(409, "The book or its members changed. Review the expense again.")
    if selected in p.get('selections', {}):
        selection = p['selections'][selected]
        if selection['people'] != [list(person) for person in people] or book['name_en'] != selection['book']['en']:
            raise HTTPException(409, 'The book or its members changed. Review the expense again.')
        payer, bens = selection['payer'], selection['beneficiaries']
    else:
        payer = me
        bens = [me] if split == "me" else keys if split == "all" else [me, keys[int(split[4:])]]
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


def pause_habits(db, uid, day):
    db.execute("INSERT OR REPLACE INTO assistant_pauses(user_id,day) VALUES(?,?)", (uid, day))
    db.execute(
        "UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL "
        "WHERE user_id=? AND kind='duty_reminder' AND status IN ('pending','snoozed') AND "
        "CASE WHEN json_valid(payload_json) THEN json_extract(payload_json,'$.duty_key') END GLOB ?",
        (uid, f'habit_evening:*:{day}'),
    )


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
        if body.check_at and (row['notified'] or (row['check_at'] and body.check_at > row['check_at'])):
            postpone(db, row, p, body.check_at)
        else:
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


def check_requests(db, user, text, turn):
    uid = user['id']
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


def chat_context(db, user, body, turn, readonly, reported, expense, reminder):
    """Plan without writing. commit() runs after cancellation and deduplication checks."""
    from .assistant_queries import answer
    from . import agent_brain

    text = turn.text
    uid = user["id"]
    is_question = agent_brain.is_read_only_question(text)
    can_propose = not (readonly or is_question)
    selected_trip = (body.project_id or turn.page.get("project_id")) if turn.domain == "trip" else None
    result = answer(db, user, turn, trip_id=selected_trip)
    channel = scope(body, turn)
    plan = {"reply": result, "channel": channel}
    if not is_question and personal_requests.habit_refusal(text):
        plan['pause_habits'] = True
        plan['relief'] = personal_requests.fatigued(text)
        plan['reply'] = ('iggy', both('', ''), ['Today'])
        return plan
    correction = re.fullmatch(
        r"(?:把)?(?:刚才|刚刚|上一笔|那笔|这笔)(?:的|那笔|这笔|费用|车费|金额|账单|账|支出|\s)*(?:改成|改到|改为|应为|是)\s*(\d{1,8}(?:\.\d{1,2})?)\s*(日元|元|人民币|美元|CNY|JPY|USD)?[。!]?",
        text,
    )
    # A short reply must include a currency. Reuse the same scoped,
    # single-pending-item and version checks as an explicit correction.
    if not correction:
        correction = re.fullmatch(
            r"(?:改成|改为|应为)\s*(\d{1,8}(?:\.\d{1,2})?)\s*(日元|元|人民币|美元|CNY|JPY|USD)[。!！]?",
            text,
        )
    cancel = re.fullmatch(
        r"(?:取消|撤回|先不记|不要记)(?:刚才|刚刚|的|这笔|那笔|上笔|上一笔|车费|费用|支出|账单|记账|账|吧|了|\s)+[。!]?",
        text,
    )
    if (correction or cancel) and not is_question:
        plan["reply"] = (
            "navi",
            both(
                "请在「今天」选中具体的待记费用。已入账的记录没有改变。",
                "Select the pending expense in Today. No posted entries have changed.",
            ),
            ["Today"],
        )
        if entry := _pending_expense(db, uid, channel, body.expense_ref):
            if correction and float(correction[1]) > 0 and can_propose:
                plan["correct"] = (entry["id"], entry["version"], float(correction[1]), correction[2])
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
        expense
        and (
            reported is not None
            or reminder
            or (_MONEY.search(text) and re.search(r"记一笔|记一下|记账|\b(?:log|record)\b", text, re.I))
            or any(pattern.search(text) for pattern in (_SELF_PAYS, _NAMED_PAYER, _SPLIT_WITH, _SPLIT_BETWEEN, _TWO_WAYS))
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
        if any(k != 'reply' and k != 'channel' for k in plan):
            reply.zh += " 观察模式下没有执行改动。"
            reply.en += " Observation only. No changes made."
        return
    channel = plan["channel"]
    if any(key in plan for key in ("cancel", "correct", "resume")):
        # Recheck under the chat write lock in case another device changed the
        # draft or added a second expense while the reply was being prepared.
        if not _pending_expense(db, uid, channel, body.expense_ref):
            raise HTTPException(409, "Review the pending expense again.")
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
        if p.get('selections'):
            p['choices'] = [expense_choice(value, selection, amount, cur) for value, selection in p['selections'].items()]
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
        p, issue = propose_expense(db, user, turn.text, turn, day)
        if p:
            create(db, uid, origin, channel, "expense", "navi", p)
            if p.get("needs_payer"):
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

"""Bilingual starter workspaces: five mascot seats plus Work / Trips / Life areas."""

import json
import secrets
import time
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from .schedule import add_focus_session, recompute_conflicts, utc_stamp
from .security import hash_password
from .timezones import convert_hhmm, today_in
from .trip_calendar import ensure_trip_date

# slug, name, animal, role_zh, role_en, gear, primary, fallback, connectors, cost, budget, charter_zh, charter_en
AGENTS = [
    ("navi", "Navi", "devon", "总管秘书", "Chief of Staff", "copilot", "deepseek-v4-flash", "minimax-m4",
     ["Calendar", "Router", "Briefings"], 0.04, 15,
     "跨舱查资料、排日程、跟进事项，按你的授权执行并回报结果。", "Looks up records, schedules tasks and follows up across Orbit within your permissions."),
    ("tempo", "Tempo", "bluegold", "日程与时区官", "Time & Timezone Steward", "copilot", "deepseek-v4-flash", "minimax-m4",
     ["Calendar ICS", "Timezones", "Reflow"], 0.02, 10,
     "守护每日容量，计算跨国黄金重叠窗，冲突时重排日程。", "Guards daily capacity, finds cross-border overlap windows and reflows conflicts."),
    ("forge", "Forge", "cheetahcub", "项目与研发官", "Work & Dev Architect", "copilot", "deepseek-v4-flash", "gemini-flash",
     ["GitHub", "Tasks", "Codex"], 0.07, 10,
     "专管工作舱：推进看板、追踪里程碑、拆解子任务与生成周报。", "Owns the Work area: board, milestones, task breakdown and weekly reports."),
    ("roam", "Roam", "bengal", "出行与差旅管家", "Voyage & Trip Concierge", "copilot", "gemini-flash", "deepseek-v4-flash",
     ["Itinerary", "Packing", "Travel Shield"], 0.05, 10,
     "专管出行舱：行程排线、双时区票务、天气打包清单与分享通行证。", "Owns Trips: itineraries, dual-timezone tickets, smart packing and shareable trip passes."),
    ("iggy", "Iggy", "iggy", "节律与习惯陪跑官", "Rhythm & Habit Coach", "copilot", "deepseek-v4-flash", "minimax-m4",
     ["Focus HUD", "14d Habits", "Daily Rituals"], 0.03, 10,
     "专管生活舱：守护专注计时 HUD、14 天习惯连续打卡、早晚仪式与证照随笔。", "Owns Life: Focus Timer HUD, 14-day habit streaks, daily rituals, vault and journal."),
    ("scout", "Scout", "aby", "深度调研与攻略官", "Deep Research & Intel", "shadow", "gemini-flash", "gpt-mini",
     ["Web", "Docs"], 0.11, 15,
     "只提供调研建议：技术方案、签证交通、餐厅避雷，结论附到卡片。", "Suggests research only: tech options, visas, transit, dining; attaches findings to cards."),
]
CHANNELS = [("wecom", "WeCom", 1, "action"), ("bark", "Bark", 1, "action"), ("feishu", "Feishu", 0, "briefing"),
            ("telegram", "Telegram", 0, "action"), ("ntfy", "ntfy", 0, "action"), ("webpush", "Web Push", 1, "briefing")]


def _now() -> int:
    return int(time.time())


def new_user(db, username: str, display_name: str, password: str | None, locale: str = "zh",
             home_tz: str = "Asia/Shanghai") -> int:
    pw_hash = hash_password(password) if password else "!"
    cur = db.execute(
        "INSERT INTO users(username,display_name,password_hash,locale,home_timezone,ics_token,created_at) VALUES(?,?,?,?,?,?,?)",
        (username, display_name, pw_hash, locale, home_tz, secrets.token_urlsafe(24), _now()),
    )
    return cur.lastrowid


def _agents_and_channels(db, uid: int) -> None:
    for slug, name, animal, rz, re_, gear, pm, fm, conn, cost, budget, cz, ce in AGENTS:
        db.execute(
            "INSERT INTO personal_agents(user_id,slug,name,animal_id,role_zh,role_en,charter_zh,charter_en,autonomy_gear,"
            "primary_model,fallback_model,connectors_json,today_cost_cny,monthly_budget_cny) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (uid, slug, name, animal, rz, re_, cz, ce, gear, pm, fm, json.dumps(conn), cost, budget),
        )
    for provider, label, enabled, tier in CHANNELS:
        db.execute(
            "INSERT INTO notification_channels(user_id,provider,label,enabled,min_tier) VALUES(?,?,?,?,?)",
            (uid, provider, label, enabled, tier),
        )


def add_project(db, owner: int, slug: str, zh: str, en: str, dzh: str, den: str, cycle: str, members=(),
                domain: str = "work", tz: str = "Asia/Shanghai", start: str = "", end: str = "",
                dest_zh: str = "", dest_en: str = "") -> int:
    now = _now()
    cur = db.execute(
        "INSERT INTO projects(owner_id,slug,name_zh,name_en,description_zh,description_en,visibility,cycle_label,domain,timezone,"
        "start_date,end_date,destination_zh,destination_en,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (owner, slug, zh, en, dzh, den, "shared" if members else "private", cycle, domain, tz, start, end, dest_zh, dest_en, now, now),
    )
    pid = cur.lastrowid
    db.execute("INSERT INTO project_members VALUES(?,?,?,?)", (pid, owner, "owner", now))
    for uid, role in members:
        db.execute("INSERT INTO project_members VALUES(?,?,?,?)", (pid, uid, role, now))
    return pid


def add_task(db, pid, zh, en, status="backlog", prio="P2", kind="human", who="", appetite=1, due="",
             art=("", ""), milestone=0) -> int:
    now = _now()
    cur = db.execute(
        "INSERT INTO tasks(project_id,title_zh,title_en,status,priority,assignee_kind,assignee,appetite_blocks,due_date,"
        "artifact_label_zh,artifact_label_en,is_milestone,created_at,updated_at,owner_id) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,(SELECT owner_id FROM projects WHERE id=?))",
        (pid, zh, en, status, prio, kind, who, appetite, due, art[0], art[1], milestone, now, now, pid),
    )
    return cur.lastrowid


def add_trip_item(db, pid, kind, zh, en, day=1, start="", end="", origin_tz="", dest_tz="", offset=0, badge="",
                  mz="", me="", checked=0, who="", travelers_json="[]", end_day=0, packing_scope="personal",
                  *, departure_date="", address=None) -> int:
    if address is None:
        from .trip_locations import legacy_address
        address = legacy_address(mz, me) if kind in ("stay", "activity") else ""
    if departure_date and kind != "checklist":
        nights = max(0, end_day - day) if end_day and kind == "stay" else 0
        day = ensure_trip_date(db, pid, departure_date, duration_days=nights if kind == "stay" else offset)
        if end_day:
            end_day = day + nights
    cur = db.execute(
        "INSERT INTO trip_items(project_id,day_index,kind,start_time,end_time,origin_tz,dest_tz,day_offset,code_badge,title_zh,title_en,"
        "meta_zh,meta_en,checked,assignee,travelers_json,end_day,packing_scope,address,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (pid, day, kind, start, end, origin_tz, dest_tz, offset, badge, zh, en, mz, me, checked, who,
         travelers_json or "[]", int(end_day or 0), packing_scope or "personal", address, _now()),
    )
    return cur.lastrowid


def add_block(db, uid, day, start, end, zh, en, track, kind, source="", agent="", task_id=None) -> int:
    cur = db.execute(
        "INSERT INTO schedule_blocks(user_id,task_id,date,start_time,end_time,title_zh,title_en,track,kind,source,agent_slug,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (uid, task_id, day, start, end, zh, en, track, kind, source, agent, _now()),
    )
    return cur.lastrowid


def add_triage(db, uid, tier, agent, kind, zh, en, bz=(), be=(), payload=None, pid=None, repeat=1) -> int:
    if kind in ("schedule_proposal", "meeting_proposal", "delegated_schedule"):
        # Keep the original wall-clock context through snoozes, changes of home
        # timezone and ON DELETE SET NULL on the project foreign key.
        payload = dict(payload or {})
        payload.setdefault("timezone", db.execute("SELECT home_timezone FROM users WHERE id=?", (uid,)).fetchone()[0])
        if pid is not None:
            payload["project_id"] = pid
    cur = db.execute(
        "INSERT INTO triage_items(user_id,project_id,tier,source_agent,kind,title_zh,title_en,bullets_json,payload_json,repeat_count,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (uid, pid, tier, agent, kind, zh, en, json.dumps({"zh": list(bz), "en": list(be)}, ensure_ascii=False),
         json.dumps(payload or {}, ensure_ascii=False), repeat, _now()),
    )
    return cur.lastrowid


def add_vault_item(db, uid, kind, zh, en, expiry_date, cadence_days=0, note_zh="", note_en="") -> int:
    now = _now()
    cur = db.execute(
        "INSERT INTO life_vault(user_id,kind,title_zh,title_en,expiry_date,cadence_days,note_zh,note_en,created_at,updated_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (uid, kind, zh, en, expiry_date, cadence_days, note_zh, note_en, now, now),
    )
    return cur.lastrowid


def add_trip_expense(db, pid, payer, amount, currency, category, zh, en, *, user_id=None) -> int:
    if user_id is None:
        user_id = db.execute(
            "SELECT COALESCE((SELECT m.user_id FROM project_members m JOIN users u ON u.id=m.user_id "
            "WHERE m.project_id=p.id AND u.username=?), p.owner_id) FROM projects p WHERE p.id=?", (payer, pid),
        ).fetchone()[0]
    cur = db.execute(
        "INSERT INTO trip_expenses(project_id,payer,amount,currency,category,title_zh,title_en,created_at,user_id)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (pid, payer, float(amount), currency.upper(), category, zh, en, _now(), user_id),
    )
    return cur.lastrowid


def _seed_demo_reflection(db, owner: int, lang: str, today: date) -> None:
    seeded = db.execute(
        "INSERT INTO system_settings(key,value,updated_at) VALUES(?,'1',?) ON CONFLICT(key) DO NOTHING",
        (f"demo_reflection_seeded:{owner}", _now()),
    )
    if not seeded.rowcount:
        return
    stamp = utc_stamp(datetime.now(UTC))
    if not db.execute("SELECT 1 FROM habits WHERE user_id=? LIMIT 1", (owner,)).fetchone():
        habits = [
            ("晨间 20 分钟阅读", "Read for 20 minutes in the morning", "daily", 7, {3, 8}),
            ("30 分钟有氧运动", "Do 30 minutes of cardio", "weekdays", 4, {1, 5, 10}),
            ("晚间 23:00 前放下屏幕", "Put screens away by 11 pm", "daily", 6, {0, 4, 9}),
        ]
        for zh, en, cadence, target, missed in habits:
            hid = uuid4().hex
            db.execute(
                "INSERT INTO habits(id,user_id,title,cadence,target_per_week,created_at) VALUES(?,?,?,?,?,?)",
                (hid, owner, zh if lang == "zh" else en, cadence, target, stamp),
            )
            days = [(offset, today - timedelta(days=offset)) for offset in range(13, -1, -1)]
            db.executemany(
                "INSERT INTO habit_logs(id,habit_id,user_id,log_date,done,created_at) VALUES(?,?,?,?,?,?)",
                [(uuid4().hex, hid, owner, day.isoformat(), int(offset not in missed), stamp)
                 for offset, day in days if cadence == "daily" or day.weekday() < 5],
            )
    if not db.execute("SELECT 1 FROM journal_entries WHERE user_id=? LIMIT 1", (owner,)).fetchone():
        entries = [
            (2, "focused", "manual", "把上午留给最难的一件事", "Save the morning for the hardest task",
             "关掉消息提醒后，终于把草稿写完。明天继续留一个完整的专注时段。",
             "I finished the draft after muting notifications. Tomorrow I’ll set aside another uninterrupted block."),
            (1, "calm", "shutdown", "收工前的一件小事", "One small win before signing off",
             "散步回来把明早第一步写在纸上。今晚可以安心把电脑合上。",
             "After the evening walk I wrote down tomorrow’s first step. It felt good to close the laptop."),
        ]
        db.executemany(
            "INSERT INTO journal_entries(id,user_id,entry_date,mood,title,body,source,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            [(uuid4().hex, owner, (today - timedelta(days=offset)).isoformat(), mood,
              zh_title if lang == "zh" else en_title, zh if lang == "zh" else en, source, stamp, stamp)
             for offset, mood, source, zh_title, en_title, zh, en in entries],
        )


def ensure_phase2_demo(db, owner: int) -> None:
    """Idempotently backfill the demo workspace."""
    from .agent_brain import create_memory
    from .heartbeat import record_autopilot_run

    today = date.fromisoformat(today_in("Asia/Shanghai"))
    if not db.execute("SELECT 1 FROM companion_memories WHERE user_id=? LIMIT 1", (owner,)).fetchone():
        create_memory(db, owner, "tempo", "schedule_rule", "周五下午不排会，保留深度复盘时间", importance=4)
        create_memory(db, owner, "roam", "preference", "差旅优先选择靠窗座位与近地铁酒店")
    if not db.execute("SELECT 1 FROM autopilot_runs WHERE user_id=? LIMIT 1", (owner,)).fetchone():
        title_zh, title_en = "演示巡检：周五下午", "Demo duty · Friday afternoons"
        summary_zh = "周五下午的日程规则启用时，建议时段会避开这段时间。"
        summary_en = "Suggested slots avoid Friday afternoons when that schedule rule is active."
        record_autopilot_run(
            db, owner, "tempo", "shadow", "observe", title_zh, summary_zh,
            title_zh=title_zh, title_en=title_en, summary_zh=summary_zh, summary_en=summary_en,
        )
    if db.execute("SELECT COUNT(*) FROM life_vault WHERE user_id=?", (owner,)).fetchone()[0] == 0:
        add_vault_item(
            db, owner, "document", "中国普通护照", "Passport (PRC)",
            (today + timedelta(days=142)).isoformat(), 0,
            "国际出行通常要求剩余有效期 ≥ 6 个月", "Most international trips require 6+ months validity",
        )
        add_vault_item(
            db, owner, "document", "日本三年多次签证", "Japan 3-Year Multi-Entry Visa",
            (today + timedelta(days=410)).isoformat(), 0,
            "贴纸签在旧页，出境随护照同带", "Carry sticker visa page alongside passport",
        )
        add_vault_item(
            db, owner, "subscription", "example.org 域名与通配证书", "example.org Domain & Wildcard TLS",
            (today + timedelta(days=24)).isoformat(), 365,
            "Cloudflare 续期与 DNS 健康巡检", "Cloudflare auto-renewal & DNS check",
        )
        add_vault_item(
            db, owner, "routine", "年度全身体检与牙科洁牙", "Annual Health & Dental Check",
            (today + timedelta(days=18)).isoformat(), 365,
            "协和国际部 / 瑞尔齿科预约", "Preventive health & dental screening",
        )
    trip = db.execute("SELECT id FROM projects WHERE owner_id=? AND slug='kyoto-winter'", (owner,)).fetchone()
    if trip and db.execute("SELECT COUNT(*) FROM trip_expenses WHERE project_id=?", (trip["id"],)).fetchone()[0] == 0:
        add_trip_expense(db, trip["id"], "avery", 56000, "JPY", "stay", "柊家旅馆首晚定金", "Hiiragiya Ryokan deposit")
        add_trip_expense(db, trip["id"], "lin", 16800, "JPY", "dining", "岚山祐斋亭怀石午宴", "Arashiyama Yusaitei lunch")
        add_trip_expense(db, trip["id"], "avery", 3580, "CNY", "transit", "去程双人机票 NH960", "Outbound flights NH960 (x2)")

    user = db.execute("SELECT locale, home_timezone FROM users WHERE id=?", (owner,)).fetchone()
    lang = user["locale"]
    _seed_demo_reflection(db, owner, lang, date.fromisoformat(today_in(user["home_timezone"])))
    if not db.execute("SELECT 1 FROM task_subtasks WHERE user_id=? LIMIT 1", (owner,)).fetchone():
        examples = {
            "zh": [
                ("## 验收目标\n同一标的在 `60 秒` 内仅播报一次。\n- 保留首次播报\n- 收盘后生成重复事件清单",
                 ["提取一组重复触发样本", "实现按标的和时间窗口去重", "重放历史数据验证漏报和误报"]),
                ("## 评测范围\n加入业务规则冲突和缺失数据。\n- 记录推理成本与延迟\n- 人工复核关键样本",
                 ["收集有歧义的典型样本", "为样本定义评分标准", "对比通过率与单次成本"]),
            ],
            "en": [
                ("## Acceptance criteria\nNotify once per instrument in a `60-second` window.\n- Keep the first alert\n- Review duplicate events after close",
                 ["Collect representative duplicate alerts", "Deduplicate by instrument and time window", "Replay historical data to check missed and false alerts"]),
                ("## Evaluation scope\nInclude conflicting business rules and missing data.\n- Record inference cost and latency\n- Review critical samples manually",
                 ["Collect representative ambiguous examples", "Define a rubric for each example", "Compare pass rates and per-run cost"]),
            ],
        }
        tasks = db.execute(
            "SELECT t.id FROM tasks t JOIN projects p ON p.id=t.project_id "
            "WHERE p.owner_id=? AND p.slug='prism-v2' ORDER BY t.id LIMIT 2", (owner,),
        ).fetchall()
        stamp = utc_stamp(datetime.now(UTC))
        for index, (task, (notes, titles)) in enumerate(zip(tasks, examples[lang])):
            db.execute("UPDATE tasks SET notes_md=? WHERE id=? AND notes_md=''", (notes, task["id"]))
            db.executemany(
                "INSERT INTO task_subtasks(id,task_id,user_id,title,done,sort_order,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                [(str(uuid4()), task["id"], owner, title, int(index == order == 0), order, stamp, stamp)
                 for order, title in enumerate(titles)],
            )
    if not db.execute("SELECT 1 FROM focus_sessions WHERE user_id=? LIMIT 1", (owner,)).fetchone():
        now = datetime.now(UTC)
        first_title = "回放盘中异动数据" if lang == "zh" else "Replay intraday mover data"
        add_focus_session(db, owner, first_title, 25, 25, "completed", now - timedelta(minutes=25), now)
        local_now = now.astimezone(ZoneInfo(user["home_timezone"]))
        if local_now.hour >= 2:
            earlier = now - timedelta(minutes=50)
            second_title = "整理模型评测样本" if lang == "zh" else "Organize model evaluation samples"
            add_focus_session(db, owner, second_title, 25, 20, "completed", earlier - timedelta(minutes=20), earlier,
                              created_at=earlier)
    if not db.execute("SELECT 1 FROM friendships WHERE requester_id=? OR addressee_id=? LIMIT 1", (owner, owner)).fetchone():
        now_ts = _now()
        for uname, circle_tag, role_lbl, pref_txt in (
            ("lin", "travel", "设计协作 · 东京", "靠窗座位 · 清淡日料"),
            ("alex", "work", "后端架构 · 伦敦", "偏好伦敦上午重叠窗同步"),
        ):
            peer_row = db.execute("SELECT id, display_name, home_timezone FROM users WHERE username=?", (uname,)).fetchone()
            if peer_row:
                db.execute(
                    "INSERT OR IGNORE INTO friendships(requester_id,addressee_id,status,note,created_at,updated_at) VALUES(?,?,'accepted','',?,?)",
                    (owner, peer_row["id"], now_ts, now_ts),
                )
                db.execute(
                    "INSERT OR IGNORE INTO network_contacts(owner_id,linked_user_id,display_name,handle,circle,role_title,timezone,preferences,created_at,updated_at) "
                    "VALUES(?,?,?,'',?,?,?,?,?,?)",
                    (owner, peer_row["id"], peer_row["display_name"], circle_tag, role_lbl, peer_row["home_timezone"], pref_txt, now_ts, now_ts),
                )
    if not db.execute("SELECT 1 FROM network_contacts WHERE owner_id=? AND linked_user_id IS NULL LIMIT 1", (owner,)).fetchone():
        now_ts = _now()
        for d_name, hdl, c_tag, r_title, tz_n, hint, pref in (
            ("陈静", "@jing", "inner", "家人 · 上海", "Asia/Shanghai", "微信已置顶", "海鲜不过敏 · 偏爱直飞午后航班"),
            ("Kenji Sato", "@kenji", "external", "北海道当地向导", "Asia/Tokyo", "LINE: kenji_sapporo", "熟悉札幌与小樽包车接送"),
        ):
            db.execute(
                "INSERT INTO network_contacts(owner_id,linked_user_id,display_name,handle,circle,role_title,timezone,contact_hint,preferences,bind_token,created_at,updated_at) "
                "VALUES(?,NULL,?,?,?,?,?,?,?,?,?,?)",
                (owner, d_name, hdl, c_tag, r_title, tz_n, hint, pref, "bnd_" + secrets.token_urlsafe(12), now_ts, now_ts),
            )


def agent_duty(db, uid: int, day: str) -> None:
    for start, end, zh, en, slug in [
        ("08:30", "09:00", "晨间排程仪式", "Morning ritual", "navi"),
        ("12:00", "12:15", "项目进度巡检", "Project progress check", "forge"),
        ("14:00", "14:20", "任务看板与里程碑巡检", "Board & milestone check", "forge"),
        ("16:00", "16:30", "跨时区重叠窗核对", "Timezone overlap check", "tempo"),
        ("20:00", "20:20", "习惯打卡与生活巡检", "Habit streak & life review", "iggy"),
        ("21:30", "22:00", "晚间复盘归档", "Daily review & archive", "navi"),
    ]:
        add_block(db, uid, day, start, end, zh, en, "agent", "agent_duty", agent=slug)


def seed_starter(db, uid: int, home_tz: str = "Asia/Shanghai") -> None:
    """Minimal private workspace for a newly registered user."""
    today = today_in(home_tz)
    row = db.execute("SELECT username FROM users WHERE id=?", (uid,)).fetchone()
    uname = row["username"] if row else "owner"
    _agents_and_channels(db, uid)
    pid = add_project(db, uid, "first-project", "我的第一个项目", "My First Project",
                      "在这里记录目标与任务。", "Track your goals and tasks here.", "C1", tz=home_tz)
    add_task(db, pid, "写下本周最重要的一件事", "Write down this week's one thing", "in_progress", "P0", "human", uname, 2)
    add_task(db, pid, "让 Navi 帮我拆解一个想法", "Ask Navi to break down an idea", "backlog", "P2", "agent", "navi", 1)
    life = add_project(db, uid, "life-rhythm", "生活与日常", "Life & Routine", "常青事务与周期目标。",
                       "Evergreen routines and goals.", "", domain="life", tz=home_tz)
    add_task(db, life, "安排一次年度体检", "Book an annual health check", "backlog", "P2", "agent", "iggy", 1)
    add_triage(db, uid, "briefing", "navi", "welcome", "欢迎使用 Orbit：这是你的私有空间。",
               "Welcome to Orbit: this is your private space.", pid=pid)
    db.execute("UPDATE tasks SET is_sample=1 WHERE project_id IN (?,?)", (pid, life))
    db.execute("UPDATE triage_items SET is_sample=1 WHERE user_id=? AND kind='welcome'", (uid,))


def seed_demo(db) -> int:
    """Demo owner `avery` (Shanghai) with collaborators alex (London) and lin (Tokyo)."""
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT id FROM users WHERE username='avery'").fetchone()
    if row:
        ensure_phase2_demo(db, row["id"])
        return row["id"]
    day = today_in("Asia/Shanghai")
    today = date.fromisoformat(day)
    owner = new_user(db, "avery", "Avery", secrets.token_urlsafe(18))
    db.execute("UPDATE users SET is_owner=1 WHERE id=?", (owner,))
    alex = new_user(db, "alex", "Alex", None, "en", "Europe/London")
    lin = new_user(db, "lin", "Lin", None, "zh", "Asia/Tokyo")
    _agents_and_channels(db, owner)

    prism = add_project(db, owner, "prism-v2", "Prism V2 核心", "Prism V2 Core",
                        "投研平台的持续迭代（仅自己可见）。", "Ongoing iteration of the research platform (private).", "C12")
    add_task(db, prism, "盘中异动播报去重", "De-duplicate intraday mover bursts", "in_progress", "P1", "human", "avery", 2)
    add_task(db, prism, "模型选型评测加难度", "Harder model-selection benchmark", "backlog", "P1", "agent", "forge", 3)
    add_task(db, prism, "圆桌会诊接入大模型", "Wire roundtable to an LLM", "review", "P2", "cowork", "avery + navi", 2)
    add_task(db, prism, "手机端分栏修复 v2.4", "Mobile split fix v2.4", "done", "P2", "human", "avery", 1)

    launch = add_project(db, owner, "orbit-launch", "Orbit 跨国协同发布", "Orbit Global Launch",
                         "上海、伦敦、东京三地协同的首版发布（可协作）。",
                         "First release coordinated across Shanghai, London and Tokyo (collaborative).", "C12",
                         members=[(alex, "editor"), (lin, "editor")])
    add_task(db, launch, "设计 Triage 三级分诊", "Design 3-tier Triage", "in_progress", "P0", "human", "avery", 2)
    add_task(db, launch, "日历 ICS 同步调研", "Calendar ICS sync research", "review", "P1", "agent", "scout", 1,
             art=("调研报告 5 页", "Report, 5 pp"))
    add_task(db, launch, "接入 GitHub 连接器", "GitHub connector", "backlog", "P2", "agent", "forge", 3)
    add_task(db, launch, "中英双语字典骨架", "i18n dictionary skeleton", "done", "P1", "human", "alex", 1)
    beta = add_task(db, launch, "Beta 上线", "Beta launch", "backlog", "P0", "human", "alex", 2,
                    due=(today + timedelta(days=5)).isoformat(), milestone=1)

    trip = add_project(db, owner, "kyoto-winter", "京都冬日五日行", "Kyoto Winter 5-Day Escape",
                       "与 Lin 同行的京都深度游。", "A deep Kyoto escape with Lin.", "", members=[(lin, "editor")],
                       domain="trip", tz="Asia/Tokyo", start=(today + timedelta(days=5)).isoformat(),
                       end=(today + timedelta(days=9)).isoformat(), dest_zh="京都 · 关西", dest_en="Kyoto · Kansai")
    add_trip_item(db, trip, "transit", "上海浦东 PVG → 大阪关西 KIX", "Shanghai PVG → Osaka KIX", 1, "09:15", "12:50",
                  "Asia/Shanghai", "Asia/Tokyo", 0, "NH960", "经济舱 · 23A / 23B · 行李 23kg", "Economy · 23A / 23B · 23kg bag")
    add_trip_item(db, trip, "transit", "JR 关西机场 KIX → 京都站", "JR train · Kansai Airport KIX → Kyoto Station",
                  1, "13:55", "15:15", "Asia/Tokyo", "Asia/Tokyo", 0, "Haruka",
                  "示例接驳 · 待订票", "Sample transfer · not booked")
    add_trip_item(db, trip, "stay", "柊家旅馆", "Hiiragiya Ryokan", 1, "15:00", "11:00", "", "Asia/Tokyo", 0, "#KY-409",
                  "入住 15:00 · 退房 11:00（日本当地时间）", "Check-in 15:00 · check-out 11:00 (Japan local time)")
    add_trip_item(db, trip, "activity", "祇园傍晚散步", "Evening stroll in Gion", 1, "17:30", "18:30", dest_tz="Asia/Tokyo")
    add_trip_item(db, trip, "activity", "哲学之道晨间散步", "Philosopher's Path morning walk", 2, "07:30", "09:00", dest_tz="Asia/Tokyo")
    add_trip_item(db, trip, "activity", "岚山 祐斋亭 午餐预约", "Arashiyama Yusaitei lunch reservation", 2, "11:30", "13:00",
                  dest_tz="Asia/Tokyo", mz="已预约 · 2 位", me="Booked · party of 2")
    add_trip_item(db, trip, "activity", "先斗町 怀石晚餐", "Kaiseki dinner in Pontocho", 2, "19:00", "21:00", dest_tz="Asia/Tokyo")
    add_trip_item(db, trip, "checklist", "护照与日本签证页核对", "Check passport and Japan visa page", 0, who="avery")
    add_trip_item(db, trip, "checklist", "eSIM 与西瓜卡充值", "eSIM and Suica top-up", 0, who="lin")
    add_trip_item(db, trip, "checklist", "相机电池与多口充电器", "Camera battery and multi-port charger", 0, checked=1, who="avery")
    add_trip_item(db, trip, "checklist", "预约关西机场 Haruka 特急票", "Reserve Haruka express from Kansai airport", 0, who="roam")

    life = add_project(db, owner, "life-rhythm", "身心与常青日常", "Wellness & Life Rhythm", "常青事务与周期目标（仅自己可见）。",
                       "Evergreen routines and goals (private).", "", domain="life")
    add_task(db, life, "每周三次力量训练", "Strength training three times a week", "in_progress", "P1", "human", "avery", 1)
    add_task(db, life, "年度全身体检预约", "Book the annual health check", "backlog", "P2", "agent", "iggy", 1)
    add_task(db, life, "家庭药箱与证照效期巡检", "Review medicine cabinet and document expiry", "backlog", "P2", "human", "avery", 1)
    add_task(db, life, "阅读：本月一本书", "Reading: one book this month", "done", "P2", "human", "avery", 1)

    add_block(db, owner, day, "09:30", "10:30", "Orbit 数据模型设计", "Orbit schema design", "human", "focus")
    add_block(db, owner, day, "14:00", "15:00", "牙医预约", "Dentist", "human", "external_cal", source="apple")
    add_block(db, owner, day, "14:30", "16:00", "整理项目周期", "Plan project cycle", "human", "focus")
    agent_duty(db, owner, day)
    recompute_conflicts(db, owner, day)

    add_triage(db, owner, "action", "navi", "schedule_proposal",
               "为「撰写 Orbit PRD」排入 1.5 小时专注块", "Slot a 1.5h focus block for “Write Orbit PRD”",
               ["结论：建议今天 16:30–18:00", "影响：今日容量增加 1.5 小时，仍在上限内", "风险：已避开 14:00 牙医（Apple 日历）"],
               ["Proposal: today 16:30–18:00", "Impact: +1.5h today, still within capacity", "Risk: avoids 14:00 dentist (Apple Calendar)"],
               payload={"date": day, "start": "16:30", "end": "18:00", "title_zh": "撰写 Orbit PRD", "title_en": "Write Orbit PRD"}, pid=launch)
    lon, _ = convert_hhmm("18:00", "Asia/Shanghai", "Europe/London", today)
    tyo, _ = convert_hhmm("18:00", "Asia/Shanghai", "Asia/Tokyo", today)
    add_triage(db, owner, "action", "tempo", "meeting_proposal",
               "与 Alex、Lin 的接口对齐会（18:00 上海）", "Interface sync with Alex and Lin (18:00 Shanghai)",
               [f"结论：18:00–18:45 上海 · {lon} 伦敦 · {tyo} 东京", "影响：三地均在清醒协作时段内（黄金重叠窗）", "风险：无冲突，位于你今日专注块之后"],
               [f"Proposal: 18:00–18:45 Shanghai · {lon} London · {tyo} Tokyo", "Impact: all three are inside awake hours (golden overlap)",
                "Risk: no conflicts, right after your focus blocks"],
               payload={"date": day, "start": "18:00", "end": "18:45", "title_zh": "接口对齐会（Alex · Lin）", "title_en": "Interface sync (Alex · Lin)",
                        "block_kind": "meeting"}, pid=launch)
    new_due = (today + timedelta(days=7)).isoformat()
    add_triage(db, owner, "action", "alex", "milestone_approval",
               "Alex 申请把「Beta 上线」推迟 2 天", "Alex asks to move “Beta launch” by 2 days",
               [f"结论：Beta 上线推迟到 {new_due}", "影响：协作项目 Orbit 跨国协同发布", "风险：与 Lin 的文案交付无冲突"],
               [f"Proposal: Beta launch moves to {new_due}", "Impact: shared project Orbit Global Launch", "Risk: no clash with Lin's copy delivery"],
               payload={"task_id": beta, "new_due": new_due}, pid=launch)
    add_triage(db, owner, "briefing", "navi", "morning_digest", "晨报：今日 2 个专注块、1 个外部日程、3 项待确认。",
               "Morning digest: 2 focus blocks, 1 external event, 3 approvals pending.")
    add_triage(db, owner, "briefing", "roam", "trip_reminder", "京都行 5 天后出发：NH960 09:15 起飞，建议 06:30 到浦东机场。",
               "Kyoto departs in 5 days: NH960 at 09:15, arrive at PVG by 06:30.", pid=trip)
    add_triage(db, owner, "briefing", "forge", "prism_sync", "Prism 同步：研发工单 PR-142 已完结，看板卡已更新。",
               "Prism sync: ticket PR-142 closed; board card updated.", pid=prism)
    add_triage(db, owner, "briefing", "scout", "deliverable", "调研交付：日历同步方案对比（5 页），已附到任务卡。",
               "Research delivered: calendar sync options (5 pp), attached to the task card.", pid=launch)
    add_triage(db, owner, "pulse", "tempo", "routine_check", "例行巡检", "Routine check", repeat=14)
    # Seed a realistic teammate delegation grant from Alex -> owner so Shared Schedules works out of the box.
    now_ts = _now()
    alex_day = today_in("Europe/London")
    add_block(db, alex, alex_day, "10:00", "11:30", "伦敦架构评审", "London architecture review", "human", "focus")
    add_block(db, alex, alex_day, "14:00", "15:00", "欧洲客户同步", "EU partner sync", "human", "meeting")
    db.execute(
        "INSERT OR IGNORE INTO user_delegation_grants("
        "host_user_id,grantee_user_id,allow_view_schedule,schedule_detail_tier,include_trips,allow_propose,created_at,updated_at)"
        " VALUES(?,?,1,'free_busy',1,1,?,?)",
        (alex, owner, now_ts, now_ts),
    )
    db.execute("UPDATE tasks SET is_sample=1 WHERE project_id IN (SELECT id FROM projects WHERE owner_id=?)", (owner,))
    for table in ("schedule_blocks", "triage_items"):
        db.execute(f"UPDATE {table} SET is_sample=1 WHERE user_id=?", (owner,))
    ensure_phase2_demo(db, owner)
    return owner

"""Companion LLM gateway, FinOps ledger metering, multi-step Change Manifests, and context-aware roundtable."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from datetime import date, timedelta

from . import ops, schedule, timezones, travel

MODEL_RATE_CNY_PER_1K = {
    "deepseek-v4-flash": 0.002,
    "minimax-m4": 0.0015,
    "gemini-flash": 0.0025,
    "gpt-mini": 0.003,
}


def gateway_status(db=None) -> dict:
    cfg = ops.get_llm_config(db)
    if cfg["api_key"]:
        if db is not None and cfg["global_monthly_budget_cny"] > 0 and ops.month_total_cost_cny(db) >= cfg["global_monthly_budget_cny"]:
            return {"mode": "circuit_open", "provider": cfg["provider"], "label": {"zh": "全局月度预算已触顶，自动降级为本地引擎", "en": "Global monthly cap reached; using local planner"}}
        provider = cfg["provider"]
        return {"mode": "live_gateway", "provider": provider, "label": {"zh": f"已连接外部模型网关（{provider}）", "en": f"Live LLM gateway ({provider})"}}
    return {"mode": "local_planner", "provider": "orbit-local", "label": {"zh": "本地上下文规划引擎（配置 API Key 自动切换真模型）", "en": "Local context planner (set API key for live LLM)"}}


def choose_model(agent_row) -> tuple[str, bool]:
    """Select primary model, or automatically fall back when budget is reached."""
    if not agent_row:
        return "deepseek-v4-flash", False
    today_cost = float(agent_row["today_cost_cny"] or 0.0)
    budget = float(agent_row["monthly_budget_cny"] or 10.0)
    if budget > 0 and today_cost >= budget:
        return agent_row["fallback_model"] or agent_row["primary_model"] or "minimax-m4", True
    return agent_row["primary_model"] or "deepseek-v4-flash", False


def record_usage(db, uid: int, slug: str, model: str, mode: str, prompt_tokens: int, completion_tokens: int, summary: str) -> float:
    rate = MODEL_RATE_CNY_PER_1K.get(model, 0.0025)
    cost = round(max(0.001, ((prompt_tokens + completion_tokens) / 1000.0) * rate), 4)
    db.execute(
        "INSERT INTO llm_ledger(user_id,agent_slug,model,mode,prompt_tokens,completion_tokens,cost_cny,summary,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (uid, slug, model, mode, prompt_tokens, completion_tokens, cost, summary[:120], int(time.time())),
    )
    db.execute(
        "UPDATE personal_agents SET today_cost_cny = ROUND(today_cost_cny + ?, 4) WHERE user_id=? AND slug=?",
        (cost, uid, slug),
    )
    return cost


def _try_live_summary(prompt: str, context_note: str, model: str, db=None) -> str | None:
    """Optional non-blocking live LLM enrichment when API key is configured; falls back cleanly on any error."""
    cfg = ops.get_llm_config(db)
    api_key = cfg["api_key"]
    if not api_key:
        return None
    if db is not None and cfg["global_monthly_budget_cny"] > 0 and ops.month_total_cost_cny(db) >= cfg["global_monthly_budget_cny"]:
        return None
    base_url = cfg["base_url"]
    payload = {
        "model": cfg["model"] or model,
        "messages": [
            {"role": "system", "content": "You are an Orbit personal companion. Reply in 1-2 crisp, factual sentences matching the user's language."},
            {"role": "user", "content": f"Context: {context_note}\nRequest: {prompt}"},
        ],
        "max_tokens": 120,
        "temperature": 0.3,
    }
    target = f"{base_url}/chat/completions"
    opener = ops.build_llm_opener(target, cfg["effective_proxy"])
    req = urllib.request.Request(
        target,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "Orbit-LivingOS/1.0",
        },
        method="POST",
    )
    try:
        with opener.open(req, timeout=6.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = data["choices"][0]["message"]["content"].strip()
        return text[:260] if text else None
    except Exception:
        return None


def _is_multistep_prompt(text: str) -> bool:
    low = text.lower()
    return bool(re.search(r"拆解|拆成|拆一下|多步|全套|整包|排期并|break\s*down|decompose|manifest|multi[- ]?step|checklist\s+and\s+schedule", low))


def build_multistep_manifest(db, uid: int, pid: int, domain: str, text: str, today_str: str) -> dict:
    clean = re.sub(r"^(帮我|请|把|下周|本周|please\s+|help\s+me\s+)", "", text.strip(), flags=re.I).strip("。！？.!? ")
    topic = clean[:32] or text[:32]
    free = schedule.find_free_slots(db, uid, today_str, duration_min=60)
    slot = free[0] if free else {"start": "16:30", "end": "17:30"}
    if domain == "trip":
        steps = [
            {"kind": "create_trip_item", "project_id": pid, "title": f"{topic}：动线与预约核对", "title_en": f"{topic}: route & reservations"},
            {"kind": "create_trip_item", "project_id": pid, "title": f"{topic}：交通与备选雨天方案", "title_en": f"{topic}: transit & rain backup"},
            {"kind": "create_block", "date": today_str, "start": slot["start"], "end": slot["end"], "title": f"出行准备：{topic}", "title_en": f"Trip prep: {topic}"},
        ]
    else:
        steps = [
            {"kind": "create_task", "project_id": pid, "priority": "P1", "title": f"{topic} · 方案与边界确认", "title_en": f"{topic} · Scope & spec"},
            {"kind": "create_task", "project_id": pid, "priority": "P1", "title": f"{topic} · 核心实现与验收", "title_en": f"{topic} · Core build & verify"},
            {"kind": "create_block", "date": today_str, "start": slot["start"], "end": slot["end"], "title": f"专注推进：{topic}", "title_en": f"Focus: {topic}"},
        ]
    return {"kind": "manifest", "title": topic, "project_id": pid, "steps": steps}


def workspace_context_snapshot(db, uid: int, user: dict, today_str: str) -> dict:
    planned = schedule.planned_hours(db, uid, today_str)
    limit = float(user["daily_capacity_hours"] or 5.0)
    free = schedule.find_free_slots(db, uid, today_str, duration_min=60)
    open_tasks = db.execute(
        "SELECT COUNT(*) FROM tasks t JOIN project_members m ON m.project_id=t.project_id "
        "WHERE m.user_id=? AND t.status IN ('backlog','in_progress') AND t.priority IN ('P0','P1')",
        (uid,),
    ).fetchone()[0]
    vault_warn = db.execute(
        "SELECT title_zh, title_en, expiry_date FROM life_vault WHERE user_id=? ORDER BY expiry_date LIMIT 1",
        (uid,),
    ).fetchone()
    next_slot = f"{free[0]['start']}–{free[0]['end']}" if free else "19:30–20:30"
    return {
        "planned": planned,
        "limit": limit,
        "remaining": round(max(0.0, limit - planned), 1),
        "next_slot": next_slot,
        "open_hi_tasks": open_tasks,
        "vault_next": dict(vault_warn) if vault_warn else None,
    }


def meter_agent_reply(db, uid: int, slug: str, mode: str, prompt: str, reply: str) -> tuple[str, bool]:
    row = db.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug=?", (uid, slug)).fetchone()
    model, fell_back = choose_model(row)
    p_tok = max(48, len(prompt) * 2 + 120)
    c_tok = max(36, len(reply) * 2 + 40)
    record_usage(db, uid, slug, model, mode, p_tok, c_tok, prompt)
    return model, fell_back

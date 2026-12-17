"""Work Cabin domain logic: milestones, project health updates, and public share portal."""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import date
from typing import Any

from .security import verify_password


def ensure_share_token(db, project_id: int) -> str:
    row = db.execute("SELECT share_token FROM projects WHERE id=?", (project_id,)).fetchone()
    tok = (row["share_token"] if row else "") or ""
    if not tok:
        tok = secrets.token_urlsafe(14)
        db.execute("UPDATE projects SET share_token=? WHERE id=?", (tok, project_id))
    return tok


def enrich_work_projects(db, projects: list[dict[str, Any]], raw_project_rows: dict[int, Any], tasks: list[dict[str, Any]]) -> None:
    work_projects = [p for p in projects if p.get("domain") == "work"]
    if not work_projects:
        return
    pids = [p["id"] for p in work_projects]
    marks = ",".join("?" for _ in pids)

    ms_rows = db.execute(
        f"SELECT * FROM project_milestones WHERE project_id IN ({marks}) ORDER BY sort_order, id",
        pids,
    ).fetchall()
    upd_rows = db.execute(
        f"SELECT * FROM project_updates WHERE project_id IN ({marks}) ORDER BY created_at DESC, id DESC",
        pids,
    ).fetchall()

    tasks_by_proj: dict[int, list[dict[str, Any]]] = {pid: [] for pid in pids}
    for t in tasks:
        if t.get("project_id") in tasks_by_proj:
            tasks_by_proj[t["project_id"]].append(t)

    ms_by_proj: dict[int, list[dict[str, Any]]] = {pid: [] for pid in pids}
    for m in ms_rows:
        ptasks = [t for t in tasks_by_proj.get(m["project_id"], []) if t.get("milestone_id") == m["id"]]
        total = len(ptasks)
        done = sum(1 for t in ptasks if t.get("status") == "done")
        pct = round(100 * done / total) if total else 0
        ms_by_proj[m["project_id"]].append({
            "id": m["id"],
            "project_id": m["project_id"],
            "title": {"zh": m["title_zh"], "en": m["title_en"]},
            "description": {
                "zh": (m["description_zh"] if "description_zh" in m.keys() else "") or "",
                "en": (m["description_en"] if "description_en" in m.keys() else "") or "",
            },
            "target_date": m["target_date"] or "",
            "sort_order": int(m["sort_order"] or 0),
            "total_tasks": total,
            "done_tasks": done,
            "pct": pct,
            "is_current": False,
        })

    for pid, mlist in ms_by_proj.items():
        for ms in mlist:
            if ms["total_tasks"] == 0 or ms["done_tasks"] < ms["total_tasks"]:
                ms["is_current"] = True
                break

    upd_by_proj: dict[int, list[dict[str, Any]]] = {pid: [] for pid in pids}
    for u in upd_rows:
        lst = upd_by_proj[u["project_id"]]
        if len(lst) < 10:
            lst.append({
                "id": u["id"],
                "project_id": u["project_id"],
                "author_name": u["author_name"] or "Orbit",
                "health": u["health"] or "on_track",
                "body": u["body"],
                "created_at": int(u["created_at"]),
            })

    for p in work_projects:
        pid = p["id"]
        raw = raw_project_rows.get(pid)
        updates = upd_by_proj.get(pid, [])
        p["health"] = (raw["health"] if raw and raw["health"] else "on_track")
        p["milestones"] = ms_by_proj.get(pid, [])
        p["updates"] = updates
        p["latest_update"] = updates[0] if updates else None
        if p.get("role") == "owner" and raw:
            p["share"] = share_config(raw)


def share_config(row):
    # Settings may change twice in one second. A passcode replacement must
    # invalidate old forms even though both show the same "protected" flag.
    fields = {key: bool(row["share_" + key]) for key in ("enabled", "show_backlog", "show_comments", "show_metrics")}
    fields.update(token=row["share_token"], has_passcode=bool(row["share_passcode_hash"]))
    version = hashlib.sha256(json.dumps([row["id"], fields, row["share_passcode_hash"]],
                                        sort_keys=True).encode()).hexdigest()
    return {**fields, "version": version}


def build_public_project_portal(db, token: str, passcode: str, today_iso: str) -> tuple[int, dict[str, Any]]:
    row = db.execute(
        "SELECT * FROM projects WHERE domain='work' AND share_token=? AND share_enabled=1",
        (token,),
    ).fetchone()
    if not row:
        return 404, {"detail": "project share link not found"}

    if row["share_passcode_hash"]:
        if not passcode:
            return 200, {
                "locked": True,
                "project_name": {"zh": row["name_zh"], "en": row["name_en"]},
            }
        if not verify_password(passcode, row["share_passcode_hash"]):
            return 401, {"detail": "invalid passcode"}

    pid = row["id"]
    owner = db.execute("SELECT display_name FROM users WHERE id=?", (row["owner_id"],)).fetchone()
    member_cnt = db.execute("SELECT COUNT(*) FROM project_members WHERE project_id=?", (pid,)).fetchone()[0]

    show_backlog = bool(row["share_show_backlog"])
    show_comments = bool(row["share_show_comments"])
    show_metrics = bool(row["share_show_metrics"])

    task_rows = db.execute(
        "SELECT t.id,t.title_zh,t.title_en,t.status,t.priority,t.due_date,t.milestone_id,t.is_milestone,t.estimate_min, "
        "(SELECT COUNT(*) FROM task_subtasks WHERE task_id=CAST(t.id AS TEXT) AND user_id=:owner) AS subtasks_total, "
        "(SELECT COUNT(*) FROM task_subtasks WHERE task_id=CAST(t.id AS TEXT) AND user_id=:owner AND done=1) AS subtasks_done, "
        "CASE WHEN :comments THEN (SELECT COUNT(*) FROM task_comments WHERE task_id=CAST(t.id AS TEXT) "
        "AND user_id=:owner) END AS comments_count, "
        "CASE WHEN :metrics THEN (SELECT COALESCE(SUM(actual_min),0) FROM focus_sessions "
        "WHERE task_id=CAST(t.id AS TEXT) AND user_id=:owner AND status='completed') END AS actual_focus_min "
        "FROM tasks t WHERE t.project_id=:pid ORDER BY "
        "CASE t.status WHEN 'in_progress' THEN 0 WHEN 'review' THEN 1 WHEN 'done' THEN 2 ELSE 3 END, "
        "CASE t.priority WHEN 'P0' THEN 0 WHEN 'P1' THEN 1 ELSE 2 END, t.id",
        {"pid": pid, "owner": row["owner_id"], "comments": show_comments, "metrics": show_metrics},
    ).fetchall()

    ms_rows = db.execute(
        "SELECT * FROM project_milestones WHERE project_id=? ORDER BY sort_order, id",
        (pid,),
    ).fetchall()
    upd_rows = db.execute(
        "SELECT * FROM project_updates WHERE project_id=? ORDER BY created_at DESC, id DESC LIMIT 10",
        (pid,),
    ).fetchall()

    by_status = {"backlog": 0, "in_progress": 0, "review": 0, "done": 0}
    by_priority = {"P0": 0, "P1": 0, "P2": 0}
    overdue = 0
    high_open = 0
    focus_min = 0
    estimate_min = 0

    for t in task_rows:
        st = t["status"]
        pr = t["priority"]
        if st in by_status:
            by_status[st] += 1
        if pr in by_priority:
            by_priority[pr] += 1
        if st != "done" and pr in ("P0", "P1"):
            high_open += 1
        if st != "done" and t["due_date"] and t["due_date"] < today_iso:
            overdue += 1
        focus_min += int(t["actual_focus_min"] or 0)
        estimate_min += int(t["estimate_min"] or 0)

    total_tasks = len(task_rows)
    done_tasks = by_status["done"]
    completion_pct = round(100 * done_tasks / total_tasks) if total_tasks else 0

    ms_name_map: dict[int, dict[str, str]] = {}
    milestones = []
    marked_current = False
    for m in ms_rows:
        ms_name_map[m["id"]] = {"zh": m["title_zh"], "en": m["title_en"]}
        mtasks = [t for t in task_rows if t["milestone_id"] == m["id"]]
        mtot = len(mtasks)
        mdone = sum(1 for t in mtasks if t["status"] == "done")
        is_cur = False
        if not marked_current and (mtot == 0 or mdone < mtot):
            is_cur = True
            marked_current = True
        milestones.append({
            "id": m["id"],
            "title": {"zh": m["title_zh"], "en": m["title_en"]},
            "description": {
                "zh": (m["description_zh"] if "description_zh" in m.keys() else "") or "",
                "en": (m["description_en"] if "description_en" in m.keys() else "") or "",
            },
            "target_date": m["target_date"] or "",
            "total_tasks": mtot,
            "done_tasks": mdone,
            "pct": round(100 * mdone / mtot) if mtot else 0,
            "is_current": is_cur,
        })

    public_tasks = []
    for t in task_rows:
        if t["status"] == "backlog" and not show_backlog:
            continue
        item: dict[str, Any] = {
            "id": t["id"],
            "title": {"zh": t["title_zh"], "en": t["title_en"]},
            "status": t["status"],
            "priority": t["priority"],
            "due_date": t["due_date"] or "",
            "milestone_id": t["milestone_id"],
            "milestone_title": ms_name_map.get(t["milestone_id"]) if t["milestone_id"] else None,
            "is_milestone": bool(t["is_milestone"]),
            "subtasks_total": int(t["subtasks_total"] or 0),
            "subtasks_done": int(t["subtasks_done"] or 0),
        }
        if show_comments:
            item["comments_count"] = t["comments_count"]
        public_tasks.append(item)

    updates = [
        {
            "id": u["id"],
            "author_name": u["author_name"] or "Orbit",
            "health": u["health"] or "on_track",
            "body": u["body"],
            "created_at": int(u["created_at"]),
        }
        for u in upd_rows
    ]

    metrics = {
        "total_tasks": total_tasks,
        "done_tasks": done_tasks,
        "in_progress_tasks": by_status["in_progress"],
        "review_tasks": by_status["review"],
        "backlog_tasks": by_status["backlog"],
        "completion_pct": completion_pct,
        "overdue_tasks": overdue,
        "high_priority_open": high_open,
        "focus_min": focus_min,
        "estimate_min": estimate_min,
        "by_status": by_status,
        "by_priority": by_priority,
    } if show_metrics else None

    return 200, {
        "locked": False,
        "project": {
            "id": pid,
            "name": {"zh": row["name_zh"], "en": row["name_en"]},
            "description": {"zh": row["description_zh"], "en": row["description_en"]},
            "cycle": row["cycle_label"] or "",
            "target_date": row["target_date"] or "",
            "timezone": row["timezone"] or "Asia/Shanghai",
            "health": row["health"] or "on_track",
            "status": row["status"] or "active",
            "owner_name": owner["display_name"] if owner else "Orbit",
            "member_count": int(member_cnt),
            "updated_at": int(row["updated_at"] or 0),
        },
        "metrics": metrics,
        "milestones": milestones,
        "updates": updates,
        "tasks": public_tasks,
        "options": {
            "show_backlog": show_backlog,
            "show_comments": show_comments,
            "show_metrics": show_metrics,
        },
    }

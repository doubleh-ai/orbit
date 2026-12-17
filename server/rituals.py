"""Morning and evening schedule plans. A preview never reserves time or mutates a task."""
import hashlib
import json
from datetime import date, timedelta

from . import google_link, schedule


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class _Day:
    """Reserve tentative placements in memory using one private snapshot per target date."""
    def __init__(self, db, user, day, capacity):
        self.db, self.uid, self.zone = db, user["id"], user["home_timezone"]
        self.day = day
        self.free_min = round(capacity * 60) - round(schedule.planned_hours(db, self.uid, day) * 60)
        occupied, self.unchecked = google_link.private_minutes(db, self.uid, day, self.zone)
        self.busy = list(occupied)
        self.booked = {}
        for row in db.execute(
            "SELECT task_id,start_time,end_time FROM schedule_blocks WHERE user_id=? AND date=? "
            "AND track='human' AND task_id IS NOT NULL ORDER BY start_time,id", (self.uid, day)
        ):
            self.booked.setdefault(row["task_id"], {"start": row["start_time"], "end": row["end_time"]})

    def slot(self, minutes, project, *, checked=True):
        if minutes > self.free_min:
            return None
        blocked = self.busy + self.unchecked if checked else self.busy
        slots = schedule.upcoming_slots(self.db, self.uid, self.day, minutes, project_id=project, extra_busy=blocked)
        return next((s for s in slots if schedule.valid_window(
            date.fromisoformat(self.day), s["start"], s["end"], self.zone)), None)

    def reserve(self, item, tid, minutes, project):
        if tid is not None and tid in self.booked:
            item.update(reason="already", **self.booked[tid])
            return
        slot = self.slot(minutes, project)
        if not slot:
            if self.unchecked and self.slot(minutes, project, checked=False):
                item.update(reason="unchecked")
            else:
                item.update(reason="capacity" if minutes > self.free_min else "no_slot")
            return
        # Keep the original hour if it still fits tomorrow's working window.
        if "old_start" in item:
            start, end = item["old_start"], item["old_end"]
            if ("09:00" <= start < end <= "20:30"
                    and schedule.valid_window(date.fromisoformat(self.day), start, end, self.zone)
                    and schedule.is_slot_free(self.db, self.uid, self.day, start, end,
                                              project_id=project, extra_busy=self.busy + self.unchecked)):
                slot = {"start": start, "end": end}
        self.busy.append((schedule.minutes(slot["start"]), schedule.minutes(slot["end"])))
        self.free_min -= minutes
        if tid is not None:
            self.booked[tid] = slot
        item.update(reason="scheduled", **slot)


def _title(row):
    return {"zh": row["title_zh"], "en": row["title_en"]}


def _task(db, uid, tid, task_role, revisions):
    task = db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
    role = task_role(db, task, uid)
    if not role or task["status"] == "done":
        return None, None
    revisions.append([tid, role, task["project_id"], task["owner_id"], task["status"], _title(task)])
    return task, role


def kickoff(db, user, today, body, task_role, write_roles):
    uid = user["id"]
    items, revisions = [], []
    target = _Day(db, user, today, body.capacity_hours) if body.task_ids else None
    unplaced = []
    for tid in dict.fromkeys(body.task_ids):
        item = {"id": tid, "reason": "unavailable"}
        items.append(item)
        task, role = _task(db, uid, tid, task_role, revisions)
        if not task:
            continue
        minutes = max(15, min(120, int(task["estimate_min"] or (task["appetite_blocks"] or 1) * 45)))
        item.update(title=_title(task), minutes=minutes)
        target.reserve(item, tid, minutes, task["project_id"])
        if item["reason"] == "scheduled":
            item["advance"] = task["status"] == "backlog" and role in write_roles
        elif item["reason"] != "already":
            unplaced.append((item, task["project_id"]))
    # Alternatives are suggestions only, evaluated after all real reservations.
    later = _Day(db, user, _tomorrow(today), body.capacity_hours) if unplaced else None
    for item, project in unplaced:
        alternatives = item["alternatives"] = []
        short = target.slot(15, project) if item["minutes"] > 15 else None
        if short:
            alternatives.append({"date": today, "duration_min": 15, **short})
        slot = later.slot(item["minutes"], project)
        if slot and item["id"] not in later.booked:
            alternatives.append({"date": later.day, "duration_min": item["minutes"], **slot})
    plan = {"date": today, "target_date": today, "timezone": user["home_timezone"], "items": items,
            "current_capacity": user["daily_capacity_hours"], "capacity_hours": body.capacity_hours}
    return {**plan, "version": _version(db, "kickoff", uid, plan, revisions)}


def _version(db, kind, uid, plan, revisions):
    # Only proposed writes to the calendar depend on private availability.
    if any(item["reason"] == "scheduled" for item in plan["items"]):
        if revision := google_link.busy_revision(db, uid):
            revisions.append(["busy", revision])
    return digest([kind, uid, plan, revisions])


def _tomorrow(today):
    return (date.fromisoformat(today) + timedelta(days=1)).isoformat()


def shutdown(db, user, today, body, task_role):
    uid, tomorrow = user["id"], _tomorrow(today)
    items, revisions = [], []
    if body.roll_unfinished:
        rows, zone, _, _, hard, gaps = schedule.focus_conflicts(db, uid, today)
        focus = [r for r in rows if r["kind"] == "focus"]
        target = _Day(db, user, tomorrow, user["daily_capacity_hours"]) if hard else None
        protected = schedule.protected_focus(db, uid, today)
        by_id = {}
        for row in focus:
            bid, tid = row["id"], row["task_id"]
            if bid not in hard:
                continue
            item = by_id[bid] = {"id": bid, "reason": "unavailable", "old_start": row["start_time"],
                                 "old_end": row["end_time"]}
            if protected.get(bid) == "unavailable":
                continue
            if tid is not None:
                _task(db, uid, tid, task_role, revisions)
            item["title"] = _title(row)
            if bid in protected:
                item["reason"] = "worked"
                continue
            minutes = schedule.minutes(row["end_time"]) - schedule.minutes(row["start_time"])
            target.reserve(item, tid, minutes, row["project_id"])
        # Focus overlaps left after the proposed moves require an explicit choice.
        manual = schedule._overlapping_ids([
            (schedule.minutes(r["start_time"]), schedule.minutes(r["end_time"]), r["id"]) for r in focus
            if by_id.get(r["id"], {}).get("reason") != "scheduled"])
        for r in focus:
            bid = r["id"]
            if bid in by_id:
                items.append(by_id[bid])
            elif bid in manual:
                item = {"id": bid, "reason": "unavailable", "old_start": r["start_time"], "old_end": r["end_time"]}
                if protected.get(bid) != "unavailable":
                    item.update(reason=protected.get(bid, "manual"), title=_title(r))
                items.append(item)
            else:
                continue
            revisions.append(schedule.edit_version(r, zone))
    plan = {"date": today, "target_date": tomorrow, "timezone": user["home_timezone"], "items": items,
            "focus_dnd": bool(user["focus_dnd"]), "roll_unfinished": body.roll_unfinished}
    if body.roll_unfinished:
        # Missing coverage never moves a block. Offer a check for today's unverified focus time.
        if any(schedule.overlaps(schedule.minutes(row["start_time"]), schedule.minutes(row["end_time"]), a, b)
               for row in focus if row["id"] not in protected and row["id"] not in hard for a, b in gaps):
            plan["check_today"] = True
    return {**plan, "version": _version(db, "shutdown", uid, plan, revisions)}

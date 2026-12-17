"""Validate the evidence behind the daily-journey action counts without a browser."""
from copy import deepcopy

import pytest

from scripts.check_journey_budget import busy_evidence, family_evidence, proposal_cost, travel_evidence


def busy_record(*, manual=False):
    decision = dict(block_id=1, date="2026-12-17", start="10:00", end="10:30")
    saved = dict(**decision, title="临时协调会", zone="Asia/Shanghai", zone_label="上海 · UTC+8")
    tap = ["pointerdown", "", "", "", "touch", ""]
    fill = ["input", "", "", "", "", ""]
    events = [
        {"stage": "02-review", "route": "", "steps": [fill, tap]},
        {"stage": "04-receipt", "route": "", "steps": [tap]},
    ]
    if manual:
        events.extend([
            {"stage": "04-calendar", "route": "schedule", "steps": [[*tap[:5], "1"]]},
            {"stage": "05-reply", "route": "triage",
             "steps": [["pointerdown", "#schedule", "", "triage", "touch", ""]]},
        ])
    return {
        "case": "390-zh-light", "mode": "manual" if manual else "receipt",
        "viewport": [390, 844], "passed": True, "errors": [],
        "scheduled": 1, "reminder_dismissed": True, "due_unchanged": True, "approval_pending": True,
        "events": events, "remaining": [fill, tap] * 3,
        "fixture": {"meeting": 10, "day": "2026-12-17", "start": "10:00", "end": "10:30", "zone": "Asia/Shanghai"},
        "decision": decision, "slot": saved, "receipt": saved.copy(),
        "calendar": dict(block_id=1, title="临时协调会 (10:00–10:30)", hit=True, focused=True) if manual else None,
        "counts": {"presses": 7 if manual else 5, "inputs": 4, "cabin_changes": 2 if manual else 0,
                   "chat_posts": 4, "extra_chat_posts": 0},
        "posts": ["/api/chat/stream"] * 4 + ["/api/triage/10/decide"],
        "replies": [{"id": n, "status": "done"} for n in range(4)],
    }


def test_busy_reconciles_pointer_events_and_duplicate_submissions():
    key, record = "390-zh-light", busy_record()
    assert busy_evidence(key, record)
    for path in ("/api/chat/stream", "/api/triage/10/decide"):
        assert not busy_evidence(key, {**record, "posts": record["posts"] + [path]})
    assert not busy_evidence(key, {**record, "remaining": []})
    for field in ("receipt", "decision", "slot"):
        assert not busy_evidence(key, {**record, field: None})
    for field, value in (("block_id", 2), ("date", "2026-12-18"), ("start", "09:30"), ("end", "10:45"),
                         ("title", "错误的会议"), ("zone", "Asia/Tokyo"), ("zone_label", "上海 · UTC+9")):
        assert not busy_evidence(key, {**record, "receipt": {**record["receipt"], field: value}})
    record["events"][1]["route"] = "schedule"
    assert not busy_evidence(key, record)


def test_busy_calendar_control_requires_receipt_navigation_and_focused_visible_meeting():
    key, record = "390-zh-light", busy_record(manual=True)
    assert busy_evidence(key, record, manual=True)
    assert not busy_evidence(key, record)
    assert not busy_evidence(key, busy_record(), manual=True)
    for field, value in (("block_id", 2), ("title", "临时协调会 (10:30–11:00)"), ("hit", False), ("focused", False)):
        assert not busy_evidence(key, {**record, "calendar": {**record["calendar"], field: value}}, manual=True)
    for index, value in (("route", "triage"), ("steps", [["pointerdown", "", "", "schedule", "touch", ""]])):
        invalid = deepcopy(record)
        invalid["events"][2][index] = value
        assert not busy_evidence(key, invalid, manual=True)
    record["counts"]["cabin_changes"] = 1
    assert not busy_evidence(key, record, manual=True)


def test_family_requires_right_device_and_rechecks_access_after_revocation():
    events = [
        {"action": "setup", "route": "manual", "viewport": [390, 844], "language": "zh", "theme": "light"},
        {"action": "fill", "field": "date", "value": "2026-12-19"},
        {"action": "tap", "label": "重试"},
        {"action": "retry-succeeded"}, {"action": "proposal"},
        {"action": "pass", "moved_work_only": True, "proposals": 1, "stale_decision": "dismiss",
         "shared": "16:15", "changed": "16:45", "private_only": "15:45", "errors": []},
    ]
    key = "390-zh-light"
    assert not family_evidence(key, events)[-1]
    assert family_evidence(key, events, manual=True) == (1, 1, 42, 28, True)
    for other in ("1440-zh-light", "390-en-light", "390-zh-dark"):
        assert not family_evidence(other, events, manual=True)[-1]
    assert not family_evidence(key, [*events[:-1], {**events[-1], "private_only": "16:15"}], manual=True)[-1]
    events.insert(3, {"action": "tap", "label": "下一周"})
    assert not family_evidence(key, events, manual=True)[-1]
    events[1]["value"] = "2026-12-21"
    assert family_evidence(key, events, manual=True) == (2, 1, 43, 28, True)
    events[0]["route"] = "chat"
    assert not family_evidence(key, events)[-1]
    events[3] = {"action": "target-day", "date": "2026-12-21", "recipient": "rowan"}
    assert family_evidence(key, events) == (1, 1, 38, 27, True)
    assert not family_evidence(key, events, manual=True)[-1]
    events[3]["recipient"] = "alex"
    assert not family_evidence(key, events)[-1]


def test_calendar_shortcut_counts_retry_and_rejects_unrelated_reads_or_refilling_the_date():
    events = [
        {"action": "reply"}, {"action": "reply"}, {"action": "tap"},
        {"action": "calendar-entry", "status": 503, "peer": "rowan", "reads": ["/api/delegation/peers/rowan/schedule"]},
        {"action": "tap"}, {"action": "retry-succeeded", "status": 200},
        {"action": "fill", "field": "meeting"}, {"action": "tap"},
        {"action": "proposal", "status": 201, "recipient": "Rowan"},
    ]
    assert proposal_cost(events) == {"clicks": 3, "inputs": 1, "ok": True}
    for extra in ({"action": "tap"}, {"action": "fill", "field": "date"}):
        assert not proposal_cost([*events[:-1], extra, events[-1]])["ok"]
    assert not proposal_cost(events[1:])["ok"]
    assert not proposal_cost(events[:-1])["ok"]
    events[3]["reads"].append("/api/delegation/peers/alex/schedule")
    assert not proposal_cost(events)["ok"]


@pytest.mark.parametrize("other,interrupted", [(True, False), (False, True)])
def test_travel_requires_consent_before_save_and_reconciles_actions(other, interrupted):
    mode = "dark" if interrupted else "light"
    key = "quick-390-zh-" + mode + ("-other-traveler" if other else "-interrupted")
    prefs = ["more", "theme"] if interrupted else []
    steps = ["demo", *prefs, "quick-import", "gmail", "demo-grant", "find", "open-one",
             "choose-flight-traveler", "confirm-save-local", "retry-save" if interrupted else "arrival-choice",
             "connection-choice" if other else "check-connection", "call", "return-draft"]
    retries = int(interrupted)
    item = {
        "entry": "quick", "width": 390, "lang": "zh", "theme": mode, "radarRefresh": False, "connectionShortcut": not other,
        "steps": steps, "arrivalPrefilled": not other, "setupClicks": len(prefs), "clicks": len(steps),
        "clickEvents": len(steps), "demoMailGrants": 1, "mailOperations": ["list", "open"] + ["check"] * (1 + retries),
        "retryHit": {"clear": True} if interrupted else None,
        "taskClicks": len(steps) - len(prefs), "mailReads": 1, "micDenied": 1, "cabinChanges": 2,
        "cabins": ["triage", "agents", "trips"], "retries": retries, "failedSaves": retries,
        "offlineRecoveries": 2 * retries, "unconfirmedWrites": 0, "delivery": "unsent", "privateDrafts": 1,
    }
    assert travel_evidence(key, item, retries)
    for field, value in (("steps", steps + ["open-one"]), ("arrivalPrefilled", other), ("mailReads", 2),
                         ("connectionShortcut", other),
                         ("offlineRecoveries", 1), ("unconfirmedWrites", 1)):
        assert not travel_evidence(key, {**item, field: value}, retries)
    for field, value in (("demoMailGrants", 0), ("clickEvents", len(steps) + 1), ("mailOperations", ["open", "check"])):
        assert not travel_evidence(key, {**item, field: value}, retries)
    if interrupted:
        assert not travel_evidence(key, {**item, "retryHit": {"clear": False}}, retries)
    for step in ("find", "demo-grant", "choose-flight-traveler", "confirm-save-local"):
        altered = ["skipped" if action == step else action for action in steps]
        assert not travel_evidence(key, {**item, "steps": altered}, retries)
    index = steps.index("choose-flight-traveler")
    steps[index:index + 2] = ["confirm-save-local", "choose-flight-traveler"]
    assert not travel_evidence(key, item, retries)

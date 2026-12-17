"""Check one fresh set of verify_busy_day, verify_family_day and verify_travel_entry_journey outputs.

Pass each script's separate ORBIT_ACCEPTANCE_DIR as --busy, --family and --travel.
Use --family-cases to print the ORBIT_FAMILY_CASES value for verify_family_day.
Counts include scripted setup as defined by each journey. Never treat them as human timings.
"""
import argparse
import json
from collections import Counter
from datetime import date, datetime
from itertools import product
from pathlib import Path
from zoneinfo import ZoneInfo


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


CORE = {f"{width}-{lang}-{mode}" for width, lang, mode in product((390, 1440), ("zh", "en"), ("light", "dark"))}
BUSY = CORE | {"1120-en-light", "430-en-light", "430-zh-light"}
BUSY_CONTROLS = {"390-zh-light", "1440-en-dark"}
FAMILY = CORE | {"1120-en-dark", "430-en-light"}
HEIGHT = {390: 844, 430: 860, 1120: 860, 1440: 900}


def busy_zone_label(zone, day, start, lang):
    # The four daytime fixtures use whole-hour offsets. Check the date's DST independently of the UI.
    cities = {"Asia/Shanghai": ("上海", "Shanghai"), "Europe/London": ("伦敦", "London"),
              "America/Los_Angeles": ("洛杉矶", "Los Angeles"), "Pacific/Auckland": ("奥克兰", "Auckland")}
    local = datetime.fromisoformat(f"{day}T{start}").replace(tzinfo=ZoneInfo(zone))
    hours = int(local.utcoffset().total_seconds() / 3600)
    return f"{cities[zone][int(lang == 'en')]} · UTC{hours:+d}"


def busy_routes(events, remaining):
    # Receipt navigation uses replaceState, not a data-cabin button. Include both the
    # location at the time of the action and where each screen actually settled.
    routes = []
    for event in [*events, {"steps": remaining}]:
        observations = [step[1] for step in event["steps"]]
        if "route" in event:
            observations.append(event["route"])
        for location in observations:
            route = location.lstrip("#") or "triage"
            if not routes or routes[-1] != route:
                routes.append(route)
    return routes


def busy_evidence(key, item, *, manual=False):
    size, lang, _ = key.split("-")
    width = int(size)
    events, fixture = item["events"], item["fixture"]
    steps = [step for stage in events for step in stage["steps"]] + item["remaining"]
    presses = [s for s in steps if s[0] == "pointerdown"]
    routes = busy_routes(events, item["remaining"])
    actual = {
        "presses": len(presses),
        "inputs": sum(s[0] == "input" for s in steps),
        "cabin_changes": len(routes) - 1,
        "chat_posts": item["posts"].count("/api/chat/stream"),
    }
    decisions = [path for path in item["posts"] if path.endswith("/decide")]
    stages = [event.get("stage") for event in events]
    receipt = item.get("receipt", {})
    if not receipt or stages.count("04-receipt") != 1 or stages.count("04-calendar") != int(manual):
        return False
    block_id, day = item["scheduled"], fixture["day"]
    start, end, zone = fixture["start"], fixture["end"], fixture["zone"]
    title = "临时协调会" if lang == "zh" else "Ad hoc sync"
    decision = dict(block_id=block_id, date=day, start=start, end=end)
    expected = dict(**decision, title=title, zone=zone, zone_label=busy_zone_label(zone, day, start, lang))
    links = [s[5] for s in presses if len(s) > 5 and s[5]]
    calendar = item.get("calendar")
    if manual:
        if (not calendar or stages.index("04-calendar") <= stages.index("04-receipt")
                or events[stages.index("04-calendar")]["route"] != "schedule"
                or calendar.get("block_id") != block_id or calendar.get("title") != f"{title} ({start}–{end})"
                or not calendar.get("focused") or not calendar.get("hit")):
            return False
    elif calendar is not None:
        return False
    return (item["case"] == key and item["viewport"] == [width, HEIGHT[width]]
            and item.get("mode") == ("manual" if manual else "receipt")
            and item.get("decision") == decision and item.get("slot") == expected and receipt == expected
            and routes == (["triage", "schedule", "triage"] if manual else ["triage"])
            and links == ([str(block_id)] if manual else [])
            and {s[4] for s in presses} == {"touch" if width < 500 else "mouse"}
            and all(item["counts"][k] == v for k, v in actual.items())
            and decisions == [f"/api/triage/{fixture['meeting']}/decide"]
            and actual["chat_posts"] == actual["inputs"] == 4 and item["counts"]["extra_chat_posts"] == 0
            and len(item["replies"]) == len({r["id"] for r in item["replies"]}) == 4
            and all(r["status"] == "done" for r in item["replies"])
            and item["passed"] and not item["errors"] and block_id > 0 and item["reminder_dismissed"]
            and item["due_unchanged"] and item["approval_pending"])


def family_evidence(key, events, *, manual=False):
    size, lang, mode = key.split("-")
    width = int(size)
    setup, end = events[0], events[-1]
    n = Counter(e["action"] for e in events)
    dates = {e["value"] for e in events if e.get("field") == "date"}
    # Manual navigation to next Monday needs one extra click. A direct
    # calendar link must instead land on the right person's day without it.
    monday = len(dates) == 1 and date.fromisoformat(next(iter(dates))).weekday() == 0
    extra = sum(e.get("label") in ("下一周", "Next week") for e in events if e["action"] in ("tap", "click"))
    target = [e for e in events if e["action"] == "target-day"]
    right_day = (not target if manual else
                 len(target) == 1 and target[0].get("recipient") == "rowan" and target[0].get("date") in dates)
    manual_flip = int(monday and manual)
    valid = (setup["action"] == "setup" and setup["viewport"] == [width, HEIGHT[width]]
             and setup.get("route") == ("manual" if manual else "chat") and right_day
             and setup["language"] == lang and setup["theme"] == mode
             and n["click" if width < 500 else "tap"] == 0 and len(dates) == 1 and extra == manual_flip
             and n["setup"] == n["pass"] == n["proposal"] == n["retry-succeeded"] == 1 and not n["failure"]
             and end["action"] == "pass" and end["moved_work_only"] and end["proposals"] == 1
             and end["stale_decision"] == "dismiss" and end["errors"] == []
             and (end["shared"], end["changed"], end["private_only"]) == ("16:15", "16:45", "15:45"))
    limit = (42 if manual else 38) + 2 * int(mode == "dark") + manual_flip
    return n["click"] + n["tap"], n["fill"], limit, 28 if manual else 27, valid


def proposal_cost(events, *, manual=False):
    """From the answer on screen to a single accepted proposal, including one read retry."""
    actions = [item["action"] for item in events]
    if actions.count("proposal") != 1:
        return dict(clicks=0, inputs=0, ok=False)
    end = actions.index("proposal")
    answers = [i for i, action in enumerate(actions[:end]) if action == "reply"]
    if len(answers) != 2:
        return dict(clicks=0, inputs=0, ok=False)
    segment = events[answers[-1] + 1:end]
    reads = [e for e in segment if e["action"] == "calendar-entry"]
    retries = [e for e in segment if e["action"] == "retry-succeeded"]
    fields = [e["field"] for e in segment if e["action"] == "fill"]
    presses = sum(e["action"] in ("tap", "click") for e in segment)
    limit = 3 if not manual else 7 + sum(e.get("label") in ("下一周", "Next week") for e in segment)
    valid = (len(reads) == len(retries) == 1 and segment.index(reads[0]) < segment.index(retries[0])
             and reads[0]["status"] == 503 and reads[0]["peer"] == "rowan"
             and (manual or reads[0]["reads"] == ["/api/delegation/peers/rowan/schedule"])
             and retries[0]["status"] == 200 and events[end]["status"] == 201 and events[end]["recipient"] == "Rowan"
             and 0 < presses <= limit and 0 < len(fields) <= (4 if manual else 3)
             and (manual or "date" not in fields))
    return dict(clicks=presses, inputs=len(fields), ok=valid)


def travel_evidence(key, item, retries):
    entry, width, lang, mode, *_ = key.split("-")
    steps = item["steps"]
    setup = item["setupClicks"]
    other = key.endswith("-other-traveler")
    # Only appearance switches before the journey are excluded from its cost.
    prefs = [s for s in ("lang", "theme") if s in steps]
    if int(width) < 500:
        prefs = [button for s in prefs for button in ("more", s)]
    required = ["demo", "quick-import" if entry == "quick" else "agents", "gmail", "demo-grant", "find",
                "open-one", "choose-flight-traveler", "confirm-save-local"]
    if retries:
        required.append("retry-save")
    if other:
        required.append("arrival-choice")
    shortcut = not other and not key.endswith("-radar-refresh")
    required.extend(["check-connection" if shortcut else "connection-choice", "call", "return-draft"])
    return ((item["entry"], item["width"], item["lang"], item["theme"]) == (entry, int(width), lang, mode)
            and item["radarRefresh"] == key.endswith("-radar-refresh")
            and item.get("connectionShortcut") == shortcut
            and steps.count("check-connection") == int(shortcut)
            and steps.count("connection-choice") == int(not shortcut)
            and item["arrivalPrefilled"] == (not other) and steps.count("arrival-choice") == int(other)
            and item["clicks"] == len(steps) == item["taskClicks"] + setup
            and item.get("clickEvents") == len(steps)
            and setup == len(prefs) and steps[:1 + setup] == ["demo", *prefs]
            and [s for s in steps if s in required] == required
            and item["mailReads"] == item["micDenied"] == 1 and item["cabins"] == ["triage", "agents", "trips"]
            and item.get("demoMailGrants") == 1 and item.get("mailOperations") == ["list", "open"] + ["check"] * (1 + retries)
            and (not retries or (item.get("retryHit") or {}).get("clear") is True)
            and item["cabinChanges"] == len(item["cabins"]) - 1
            and item["retries"] == item["failedSaves"] == steps.count("retry-save") == retries
            and item["offlineRecoveries"] == 2 * retries and item["unconfirmedWrites"] == 0
            and item["delivery"] == "unsent" and item["privateDrafts"] == 1)


def check(busy, family, travel):
    results = []
    errors = []

    def record(group, case, clicks, inputs, limit, fields, ok):
        if not ok or not (0 < clicks <= limit and 0 < inputs <= fields):
            errors.append(f"{group}/{case}: result={ok}, clicks={clicks}/{limit}, inputs={inputs}/{fields}")
        results.append(dict(group=group, case=case, clicks=clicks, inputs=inputs, max_clicks=limit, max_inputs=fields))

    busy_controls = {}
    for manual, keys in ((False, BUSY), (True, BUSY_CONTROLS)):
        for key in sorted(keys):
            path = (busy / "manual" if manual else busy) / key / "report.json"
            if not path.is_file():
                errors.append(f"busy/{'manual/' if manual else ''}{key}: missing")
                continue
            item = json.loads(path.read_text(encoding="utf-8"))
            count = item["counts"]
            limit = 11 + int(key.endswith("dark")) + 2 * int(manual)
            valid = busy_evidence(key, item, manual=manual)
            if manual:
                busy_controls[key] = dict(clicks=count["presses"], inputs=count["inputs"], max_clicks=limit,
                                          cabin_changes=count["cabin_changes"])
                if not valid or not 0 < count["presses"] <= limit:
                    errors.append(f"busy/manual/{key}: invalid calendar control")
            else:
                record("busy", key, count["presses"], count["inputs"], limit, 4, valid)

    proposals, controls = {}, {}
    for key in sorted(FAMILY):
        events = rows(family / key / "actions.jsonl")
        record("family", key, *family_evidence(key, events))
        proposals[key] = proposal_cost(events)
        if not proposals[key]["ok"]:
            errors.append(f"family/{key}: invalid proposal shortcut")
    # Controls have separate limits. They cannot stand in for the chat shortcut.
    for key in ("390-zh-light", "1440-en-dark"):
        events = rows(family / "manual" / key / "actions.jsonl")
        clicks, inputs, limit, fields, valid = family_evidence(key, events, manual=True)
        cost = proposal_cost(events, manual=True)
        controls[key] = dict(clicks=clicks, inputs=inputs, proposal=cost)
        if not valid or not cost["ok"] or not (0 < clicks <= limit and 0 < inputs <= fields):
            errors.append(f"manual/{key}: invalid control")

    # Key by scenario, so a second run cannot compensate for an untested scenario.
    expected = {}
    for key, entry in product(CORE, ("quick", "settings")):
        retry = int(key.endswith(("zh-dark", "en-light")))
        limit = 14 if entry == "quick" else 17 if key.startswith("390-") else 16
        expected[entry + "-" + key + ("-interrupted" if retry else "")] = (limit + retry, retry)
    expected["quick-390-zh-light-other-traveler"] = expected["quick-1440-en-dark-other-traveler"] = (19, 0)
    expected["settings-390-en-dark-radar-refresh"] = (20, 0)
    for name in ("results", "other-traveler", "radar-refresh"):
        for item in rows(travel / (name + ".jsonl")):
            key = item["case"]
            if key not in expected:
                errors.append(f"travel/{key}: unexpected or duplicate")
                continue
            limit, retries = expected.pop(key)
            record("travel", key, item["taskClicks"], item["textInputs"], limit, 2,
                   travel_evidence(key, item, retries))
    errors.extend(f"travel/{key}: missing" for key in sorted(expected))
    # A passing budget prevents regressions. It does not by itself establish
    # an improvement over the reference journey or human completion time.
    return {
        "ok": not errors,
        "counts": dict(Counter(r["group"] for r in results)),
        "at_click_limit": sum(r["clicks"] == r["max_clicks"] for r in results),
        "at_input_limit": sum(r["inputs"] == r["max_inputs"] for r in results),
        "errors": errors,
        "cases": results,
        "proposals": proposals,
        "manual_controls": controls,
        "busy_manual_controls": busy_controls,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family-cases", action="store_true")
    for name in ("busy", "family", "travel"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    if args.family_cases:
        print(",".join(sorted(FAMILY)))
        return
    if not all((args.busy, args.family, args.travel)):
        parser.error("specify --busy, --family and --travel")
    report = check(args.busy, args.family, args.travel)
    print(json.dumps(report, indent=2))
    if not report["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

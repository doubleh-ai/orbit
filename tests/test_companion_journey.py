"""Synthetic three-traveler journey through the real Orbit routes and SQLite database."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Barrier
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

import pytest
from fastapi.testclient import TestClient

from server import db, llm, security
from server.app import app


ALPHA, BETA, GAMMA, OUTSIDER = (f"journey_{name}" for name in ("alpha", "beta", "gamma", "outsider"))
ARRIVAL, RETURN, LATE_RETURN = "2031-04-10", "2031-04-14", "2031-04-15"
TOKYO, SHANGHAI = "Asia/Tokyo", "Asia/Shanghai"
PAYMENT = {"amount": 225, "currency": "CNY", "entry_type": "settlement", "split_mode": "reimburse",
           "title": "Hotel settlement", "payer_key": BETA, "beneficiaries": [ALPHA],
           "request_id": "journey-settlement-beta", "spent_date": RETURN}


@pytest.fixture
def journey(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path / "journey"))
    monkeypatch.setenv("ORBIT_DEMO", "1")
    db.init_db()
    security.reset_throttle()
    plan = []

    def fake_plan(*args, **kwargs):
        return {"model": "synthetic", "prompt_tokens": 0, "completion_tokens": 0,
                "plan": {"reply_kind": "proposal", "reply": "Review the itinerary change.", "actions": list(plan)}}

    monkeypatch.setattr(llm, "try_live_plan", fake_plan)
    counts = Counter()

    def request(client, method, path, status=200, body=None):
        result = client.request(method, path, json=body)
        counts[method, result.status_code] += 1
        assert result.status_code == status, (method, path.split("?")[0], result.status_code, result.text)
        return result.json()

    with ExitStack() as stack:
        def device(name=None, login=False):
            # Avoid entering the lifespan, which starts background jobs and seeds a demo workspace.
            client = TestClient(app)
            stack.callback(client.close)
            if name:
                credentials = {"username": name, "password": "synthetic-journey-password"}
                if not login:
                    credentials.update(display_name=name.removeprefix("journey_").title(), timezone=TOKYO)
                signed_in = request(client, "POST", "/api/auth/" + ("login" if login else "register"), body=credentials)
                client.headers["X-Orbit-CSRF"] = signed_in["csrf"]
            return lambda method, path, status=200, body=None: request(client, method, path, status, body)

        owner, beta, gamma, outsider = (device(name) for name in (ALPHA, BETA, GAMMA, OUTSIDER))
        second = device(BETA, login=True)
        pid = owner("POST", "/api/projects", 201, {"name": "Synthetic Hokkaido journey", "domain": "trip",
                    "destination": "札幌", "timezone": TOKYO, "start_date": ARRIVAL, "end_date": LATE_RETURN})["id"]
        for traveler in (BETA, GAMMA):
            owner("POST", f"/api/projects/{pid}/members", 201, {"username": traveler, "role": "editor"})
        yield SimpleNamespace(owner=owner, beta=beta, second=second, gamma=gamma, outsider=outsider,
                              public=device(), trip=f"/api/trips/{pid}", pid=pid, plan=plan, counts=counts)


def leg(journey, actor, traveler, badge, route, start, end, *, date=ARRIVAL, origin=TOKYO, dest=TOKYO):
    return actor("POST", journey.trip + "/ingest/commit", 201, {
        "kind": "transit", "date": date, "badge": badge, "title_zh": route, "title_en": route,
        "start_time": start, "end_time": end, "origin_tz": origin, "dest_tz": dest, "travelers": [traveler],
    })["id"]


def state(actor, date=ARRIVAL):
    return actor("GET", "/api/state?schedule_date=" + date)


def item(snapshot, item_id):
    return next(row for row in snapshot["trip_items"] if row["id"] == item_id)


def book(snapshot, pid):
    return next(row for row in snapshot["ledgers"] if row["project_id"] == pid)


def suggest(journey, actor, item_id, request_id, **changes):
    journey.plan[:] = [{"type": "update_trip_item", "item_id": item_id, **changes}]
    return actor("POST", "/api/chat/send", body={"message": "Review this synthetic itinerary change.",
                 "target": "roam", "cabin": "trips", "project_id": journey.pid,
                 "request_id": uuid5(NAMESPACE_URL, request_id).hex})["messages"][-1]


def approval(card):
    return f"/api/chat/messages/{card['id']}/action"


def public_path(response, route):
    return "/api/public/" + route + "/" + response["share_path"].split("=", 1)[1]


def test_japan_arrivals_meetup_rebooking_returns_shares_and_finances(journey, record_property):
    j = journey
    before = j.counts.copy()

    def cost(phase):
        nonlocal before
        delta = j.counts - before
        reads = sum(n for (method, _), n in delta.items() if method == "GET")
        success = sum(n for (method, status), n in delta.items() if method != "GET" and status < 400)
        rejected = sum(n for (method, status), n in delta.items() if method != "GET" and status >= 400)
        evidence = f"reads={reads}, accepted commands={success}, rejected commands={rejected}"
        record_property(phase, evidence)
        print(f"{phase}: {evidence}")
        before = j.counts.copy()

    leg(j, j.owner, ALPHA, "ZX101", "HGH → KIX", "08:00", "11:15", origin=SHANGHAI)
    alpha_connect = leg(j, j.owner, ALPHA, "ZX102", "KIX → CTS", "13:00", "15:05")
    assert leg(j, j.owner, ALPHA, "ZX 102", "KIX → CTS", "13:00", "15:05") == alpha_connect
    beta_arrival = leg(j, j.beta, BETA, "ZX201", "PVG → CTS", "11:30", "15:35", origin=SHANGHAI)
    leg(j, j.gamma, GAMMA, "ZX301", "HND → CTS", "15:00", "16:05")
    dinner = j.owner("POST", j.trip + "/items", 201, {"kind": "activity", "date": ARRIVAL,
                     "title": "Synthetic group dinner", "start_time": "19:00", "travelers": []})["id"]
    j.owner("POST", j.trip + "/ingest/commit", 201, {"kind": "stay", "date": ARRIVAL, "end_day": 5,
            "title_zh": "合成住宿", "title_en": "Synthetic hotel", "start_time": "18:00",
            "end_time": "10:00", "dest_tz": TOKYO, "travelers": []})

    meetups = j.owner("GET", j.trip + "/radar")["convergences"]
    assert any(m["location_code"] == "CTS" and m["wait_min"] == 60 for m in meetups)
    for actor, badges in ((j.owner, {"ZX101", "ZX102"}), (j.beta, {"ZX201"}), (j.gamma, {"ZX301"})):
        view = state(actor)
        assert {r["badge"] for r in view["schedule"] if r.get("badge", "").startswith("ZX")} == badges
        assert any(r["title"]["en"] == "Synthetic group dinner" for r in view["schedule"])
        assert item(view, dinner)["travelers"] == []
    cost("arrivals_and_meetup")

    initial = state(j.beta)
    card = suggest(j, j.beta, beta_arrival, "journey-rebooking-stale", end_time="16:45")
    assert card["action_results"][0]["status"] == "queued"
    assert suggest(j, j.second, beta_arrival, "journey-rebooking-stale", end_time="16:45")["id"] == card["id"]
    j.outsider("POST", approval(card), 404, {"action": "approve"})
    j.gamma("POST", approval(card), 404, {"action": "approve"})
    edit = f"/api/trips/items/{beta_arrival}"
    j.second("PATCH", edit, body={"base_version": item(initial, beta_arrival)["version"], "end_time": "17:05"})
    stale = j.beta("POST", approval(card), body={"action": "approve"})
    assert stale["action_results"][0]["status"] == "skipped"
    assert item(state(j.beta), beta_arrival)["end"] == "17:05"
    invalid = suggest(j, j.beta, beta_arrival, "journey-rebooking-wrong", travelers=[OUTSIDER])
    assert invalid["action_results"][0]["status"] == "skipped" and not invalid["action"]
    fresh = suggest(j, j.beta, beta_arrival, "journey-rebooking-fresh", end_time="17:25")
    assert j.second("POST", approval(fresh), body={"action": "approve"})["action_state"] == "applied"
    j.beta("POST", approval(fresh), 409, {"action": "approve"})
    revised = item(state(j.beta), beta_arrival)
    assert (revised["end"], revised["travelers"]) == ("17:25", [BETA])
    radar = j.owner("GET", j.trip + "/radar")
    assert any(m["location_code"] == "CTS" and m["wait_min"] == 140 for m in radar["convergences"])
    assert not any(a["kind"] == "cross_airport_transfer" for a in radar["alerts"])
    with db.get_db() as conn:
        changes = conn.execute("SELECT u.username,t.bullets_json FROM triage_items t JOIN users u ON u.id=t.user_id "
                               "WHERE t.project_id=? AND t.kind='trip_change' AND t.status='pending'", (j.pid,)).fetchall()
        assert len(changes) == 1 and changes[0]["username"] == BETA and "17:25" in changes[0]["bullets_json"]
    cost("rebooking")

    leg(j, j.owner, ALPHA, "ZX103", "CTS → HGH", "16:00", "19:00", date=RETURN, dest=SHANGHAI)
    leg(j, j.beta, BETA, "ZX202", "CTS → PVG", "17:00", "20:00", date=LATE_RETURN, dest=SHANGHAI)
    return_gamma = leg(j, j.gamma, GAMMA, "ZX302", "CTS → HND", "19:00", "20:40", date=RETURN)
    for actor, day, expected in ((j.owner, RETURN, {"ZX103"}), (j.beta, RETURN, set()),
                                 (j.beta, LATE_RETURN, {"ZX202"}), (j.gamma, RETURN, {"ZX302"})):
        assert {r["badge"] for r in state(actor, day)["schedule"] if r.get("badge", "").startswith("ZX")} == expected
    assert not any(a["kind"] == "missing_return" for a in j.owner("GET", j.trip + "/radar")["alerts"])
    cost("independent_returns")

    pass_link = j.owner("POST", j.trip + "/share")
    assert j.owner("POST", j.trip + "/share") == pass_link
    public_pass = public_path(pass_link, "trip")
    published = j.public("GET", public_pass)
    assert any(row["date"] == LATE_RETURN and row["location"]["en"] == "CTS → PVG" for row in published["items"])
    assert all(not (set(row) & {"travelers", "badge", "assignee"}) for row in published["items"])
    details = public_path(j.owner("POST", j.trip + "/share", body={"include_details": True}), "trip")
    detailed_pass = j.public("GET", details)
    arrival = next(row for row in detailed_pass["items"] if row.get("flight_number") == "ZX201")
    returned = next(row for row in detailed_pass["items"] if row.get("flight_number") == "ZX202")
    assert arrival["end_time"] == "17:25" and returned["date"] == LATE_RETURN
    assert len(arrival["traveler_ids"]) == 1 and returned["traveler_ids"] == arrival["traveler_ids"]
    assert not any(username in str(detailed_pass) for username in (ALPHA, BETA, GAMMA))
    summary_link = j.owner("POST", j.trip + "/expense-summary-share")
    public_summary = public_path(summary_link, "trip-expense-summary")
    cost("sharing")

    lid = book(state(j.owner), j.pid)["id"]
    entries = f"/api/ledgers/{lid}/entries"
    hotel = {"payer_key": ALPHA, "amount": 12000, "currency": "JPY", "fx_rate_to_base": 0.05,
             "title": "Synthetic hotel charge", "note": "Synthetic private receipt", "spent_date": ARRIVAL,
             "split_mode": "shares", "splits": {ALPHA: 1, BETA: 2, GAMMA: 1},
             "request_id": "journey-hotel-charge"}
    created = j.owner("POST", entries, 201, hotel)
    assert created["amount_base"] == 600
    assert j.owner("POST", entries, 201, hotel) == created
    refund_path = f"{entries}/{created['id']}/refund"
    j.beta("POST", refund_path, 403, {"amount": 3000})
    refund = j.owner("POST", refund_path, 201, {"amount": 3000, "refunded": 0})
    j.owner("POST", refund_path, 409, {"amount": 3000, "refunded": 0})
    j.owner("POST", refund_path, 422, {"amount": 9001, "refunded": 3000})
    after_refund = state(j.beta)
    assert after_refund["trip_expenses"][str(j.pid)]["owed_cny"] == {ALPHA: 112.5, BETA: 225, GAMMA: 112.5}
    j.beta("POST", entries, 422, {**PAYMENT, "payer_key": OUTSIDER})
    j.beta("POST", entries, 422, {**PAYMENT, "beneficiaries": [OUTSIDER]})
    expense_only = j.public("GET", public_summary)
    assert expense_only == j.owner("GET", j.trip + "/expense-summary-share")["preview"]
    paid = j.beta("POST", entries, 201, PAYMENT)
    assert j.second("POST", entries, 201, PAYMENT) == paid
    j.second("POST", entries, 409, {**PAYMENT, "amount": 224})
    assert j.public("GET", public_summary) == expense_only
    remaining = state(j.beta)["trip_expenses"][str(j.pid)]["settlements"]
    assert remaining == [{"from_user": GAMMA, "to_user": ALPHA, "amount_cny": 112.5}]
    j.gamma("POST", entries, 201, {**PAYMENT, "payer_key": GAMMA, "amount": 112.5,
            "request_id": "journey-settlement-gamma"})
    final = state(j.owner)
    ledger = book(final, j.pid)
    assert ledger["total_base"] == 450 and not ledger["settlements"]
    assert {row["member_key"]: row["net_base"] for row in ledger["participants"]} == {ALPHA: 0, BETA: 0, GAMMA: 0}
    assert len(ledger["entries"]) == 4
    refunded = next(row for row in ledger["entries"] if row["id"] == refund["id"])
    assert (refunded["amount"], refunded["amount_base"], refunded["fx_rate_to_base"], refunded["refund_of"]) == (
        -3000, -150, 0.05, created["id"],
    )
    trip_expenses = final["trip_expenses"][str(j.pid)]
    assert trip_expenses["total_cny"] == 450 and not trip_expenses["settlements"]
    assert len(trip_expenses["items"]) == 2
    summary = j.public("GET", public_summary)
    assert summary["total_cny"] == 450 and summary == expense_only
    assert summary == j.owner("GET", j.trip + "/expense-summary-share")["preview"]
    assert trip_expenses["owed_cny"] == {ALPHA: 112.5, BETA: 225, GAMMA: 112.5}
    assert trip_expenses["paid_cny"] == {ALPHA: 450, BETA: 0, GAMMA: 0}
    assert "Synthetic private receipt" not in str(summary) and "Synthetic hotel charge" not in str(summary)
    cost("refund_and_settlement")

    queued = suggest(j, j.beta, return_gamma, "journey-rebooking-revoked", start_time="19:10")
    assert queued["action_results"][0]["status"] == "queued"
    j.owner("DELETE", f"/api/projects/{j.pid}/members/{BETA}")
    assert j.second("POST", approval(queued), body={"action": "approve"})["action_results"] == [
        {"status": "skipped", "effect": "access_changed"},
    ]
    for actor in (j.beta, j.second):
        actor("GET", j.trip + "/radar", 404)
        actor("GET", f"{entries}/{created['id']}", 404)
        actor("POST", entries, 404, PAYMENT)
    after_revocation = state(j.owner)
    assert item(after_revocation, return_gamma)["start"] == "19:00"
    assert not book(after_revocation, j.pid)["settlements"]
    j.owner("DELETE", j.trip + "/share")
    j.owner("DELETE", j.trip + "/expense-summary-share")
    j.public("GET", public_pass, 404)
    j.public("GET", details, 404)
    j.public("GET", public_summary, 404)
    with db.get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM trip_items WHERE project_id=?", (j.pid,)).fetchone()[0] == 9
        assert conn.execute("SELECT COUNT(*) FROM trip_expenses WHERE project_id=?", (j.pid,)).fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM ledger_entries WHERE ledger_id=?", (lid,)).fetchone()[0] == 4
        assert not conn.execute("SELECT id FROM notification_logs LIMIT 1").fetchone()
        assert not conn.execute("SELECT id FROM direct_notification_queue LIMIT 1").fetchone()
    cost("revocation")


def test_rebooking_undo_respects_newer_edits_and_absolute_dates(journey):
    j = journey
    arrival = leg(j, j.beta, BETA, "ZX201", "PVG → CTS", "11:30", "15:35", origin=SHANGHAI)
    first = suggest(j, j.beta, arrival, "journey-undo-first", date="2031-04-11", end_time="16:35")
    j.second("POST", approval(first), body={"action": "approve"})
    leg(j, j.owner, ALPHA, "ZX100", "HGH → KIX", "08:00", "11:15", date="2031-04-09", origin=SHANGHAI)
    assert j.beta("POST", approval(first), body={"action": "dismiss"})["action_state"] == "undone"
    restored = item(state(j.beta), arrival)
    assert (restored["date"], restored["end"]) == (ARRIVAL, "15:35")
    j.second("POST", approval(first), 409, {"action": "dismiss"})

    second = suggest(j, j.beta, arrival, "journey-undo-second", end_time="16:45")
    j.beta("POST", approval(second), body={"action": "approve"})
    current = item(state(j.beta), arrival)
    j.second("PATCH", f"/api/trips/items/{arrival}", body={"base_version": current["version"], "end_time": "17:05"})
    j.beta("POST", approval(second), 409, {"action": "dismiss"})
    assert item(state(j.beta), arrival)["end"] == "17:05"


def test_concurrent_settlement_retries_use_one_ledger_entry(journey):
    j = journey
    lid = book(state(j.owner), j.pid)["id"]
    entries = f"/api/ledgers/{lid}/entries"
    j.owner("POST", entries, 201, {"title": "Shared booking", "amount": 225, "beneficiaries": [BETA]})
    ready = Barrier(2, timeout=5)

    def send(actor):
        ready.wait()
        return actor("POST", entries, 201, PAYMENT)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(send, (j.beta, j.second))
    assert first == second
    summary = book(state(j.owner), j.pid)
    assert len(summary["entries"]) == 2 and summary["total_base"] == 225 and not summary["settlements"]

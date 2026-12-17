"""A chat action or an old approval must not drift to another shared destination."""

import json

import pytest

from server import db, ledger, llm, seed
from test_trip_document_visibility import chat_file, visible
from test_trip_finance_access import delete
from test_v0171_coop_fixes import _setup


@pytest.fixture
def shared(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger, "_fetch_live_fx_to_cny", lambda: None)
    return _setup(tmp_path, monkeypatch)


def test_moved_task_rejects_old_project_approval(shared):
    owner, peer, _ = shared
    uid = peer.get("/api/me").json()["user"]["id"]
    source, destination = [
        owner.post("/api/projects", {"name": "Review", "domain": "work"}).json()["id"] for _ in range(2)
    ]
    for pid in (source, destination):
        assert owner.post(f"/api/projects/{pid}/members", {"username": "jodemo", "role": "editor"}).is_success
    task = owner.post("/api/tasks", {"project_id": source, "title": "Review"}).json()["id"]
    with db.get_db() as conn:
        card = seed.add_triage(conn, uid, "action", "forge", "milestone_approval", "改期", "Reschedule",
                               payload={"task_id": task, "old_due": "", "new_due": "2044-05-01"}, pid=source)

    def stale():
        return next(item["stale"] for item in peer.get("/api/state").json()["triage"] if item["id"] == card)

    assert not stale()
    assert owner.patch(f"/api/tasks/{task}", {"project_id": destination, "expected_project_id": source}).is_success
    assert stale()
    # The editor can still edit this task in its new project, but the old card belongs to the original one.
    path = f"/api/triage/{card}/decide"
    assert peer.post(path, {"action": "approve"}).status_code in (404, 409)
    assert delete(owner, f"/api/projects/{source}/members/jodemo").is_success
    assert owner.post(f"/api/projects/{source}/members", {"username": "jodemo", "role": "viewer"}).is_success
    assert peer.post(path, {"action": "approve"}).status_code in (403, 404, 409)
    current = owner.get(f"/api/tasks/{task}/details").json()["task"]
    assert current["project_id"] == destination and current["due_date"] == ""


def test_restored_task_draft_checks_source_including_unassigned(shared, monkeypatch):
    owner, peer, _ = shared
    source, destination = [owner.post("/api/projects", {"name": "Review"}).json()["id"] for _ in range(2)]
    for pid in (source, destination):
        assert owner.post(f"/api/projects/{pid}/members", {"username": "jodemo"}).is_success
    tid = owner.post("/api/tasks", {"project_id": source, "title": "Review"}).json()["id"]
    path = f"/api/tasks/{tid}"
    assert owner.patch(path, {"project_id": None, "expected_project_id": source}).is_success
    assert owner.patch(path, {"project_id": destination, "expected_project_id": None}).is_success
    for expected in (source, None):
        assert peer.patch(path, {"notes_md": "Stale draft", "expected_project_id": expected}).status_code == 409
    stale = {"type": "update_task", "task_id": tid, "project_id": source, "status": "done"}
    result = chat(peer, monkeypatch, [stale], cabin="work", project_id=source)
    assert result["action_results"][0]["status"] == "skipped"
    task = owner.get(path + "/details").json()["task"]
    assert not task["notes_md"] and task["status"] == "backlog"
    saved = peer.patch(path, {"notes_md": "Current draft", "expected_project_id": destination})
    assert saved.json()["notes_md"] == "Current draft"


def test_chat_original_requires_a_selected_writable_destination_even_on_retry(shared):
    owner, peer, pid = shared
    other = peer.post("/api/projects", {"domain": "trip", "name": "Other trip"}).json()["id"]
    file = chat_file(peer, "confirmation.pdf")
    path = f"/api/chat/attachments/{file['id']}/archive-to-trip"
    assert peer.post(path, {"visibility": "shared"}).status_code == 422
    assert not visible(owner, pid) and not visible(peer, other)
    body = {"project_id": pid, "visibility": "shared"}
    doc = peer.post(path, body).json()["document"]
    assert owner.get(doc["file_url"]).is_success
    revision = peer.get("/api/state").json()["revision"]
    assert delete(owner, f"/api/projects/{pid}/members/jodemo").is_success
    assert peer.get("/api/state").json()["revision"] != revision
    assert peer.get(doc["file_url"]).status_code == peer.post(path, body).status_code == 404
    assert owner.post(f"/api/projects/{pid}/members", {"username": "jodemo", "role": "viewer"}).is_success
    assert peer.get(doc["file_url"]).is_success
    assert peer.post(path, body).status_code == 403
    assert not visible(peer, other)


def chat(peer, monkeypatch, actions, *, gear="autopilot", cabin="trips", **context):
    def plan(*args, **kwargs):
        return {"model": "fixture", "prompt_tokens": 1, "completion_tokens": 1,
                "plan": {"reply": "Proposed", "reply_kind": "proposal", "actions": actions}}

    monkeypatch.setattr(llm, "try_live_plan", plan)
    uid = peer.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        conn.execute("UPDATE personal_agents SET autonomy_gear=? WHERE user_id=?", (gear, uid))
    reply = peer.post("/api/chat/send", {"message": "帮我记录刚才的安排", "cabin": cabin, **context})
    assert reply.is_success, reply.text
    return reply.json()["messages"][-1]


TODO = {"type": "create_trip_todo", "title": "Collect pass"}
MEMO = {"type": "update_trip_memo", "content": "Private pickup instructions"}
EXPENSE = {"type": "add_ledger_expense", "title": "Cab ride", "amount": 14, "currency": "CNY"}


def test_task_plan_preserves_explicit_project_life_routines_and_trip_todos(shared, monkeypatch):
    owner, peer, trip = shared
    target = owner.post("/api/projects", {"name": "Review"}).json()["id"]
    assert owner.post(f"/api/projects/{target}/members", {"username": "jodemo"}).is_success
    life = next(p["id"] for p in peer.get("/api/state").json()["projects"] if p["domain"] == "life")
    task = {"type": "create_task", "priority": "p2", "title": "Collect pass"}
    actions = [dict(task, project_id=target), task, TODO]
    result = chat(peer, monkeypatch, actions, project_id=trip)
    assert [r["status"] for r in result["action_results"]] == ["applied", "skipped", "applied"]
    routine = chat(peer, monkeypatch, [task], cabin="life", project_id=life)
    assert routine["action_results"][0]["status"] == "applied"
    # A previously accessible target must never be replaced by the chat's current project.
    card = chat(peer, monkeypatch, [actions[0]], gear="copilot", cabin="triage")
    assert card["action_results"][0]["status"] == "queued"
    assert delete(owner, f"/api/projects/{target}/members/jodemo").is_success
    reply = peer.post(f"/api/chat/messages/{card['id']}/action", {"action": "approve"})
    assert reply.status_code in (403, 404, 409) or reply.json()["action_results"][0]["status"] == "skipped"
    with db.get_db() as conn:
        tasks = conn.execute("SELECT project_id FROM tasks WHERE title_zh=? ORDER BY id", (task["title"],))
        assert [t[0] for t in tasks] == [target, life]
        assert conn.execute("SELECT project_id FROM trip_todos WHERE title=?", (TODO["title"],)).fetchone()[0] == trip


def test_missing_action_ids_use_selected_trip_not_first_shared_trip_or_personal_book(shared, monkeypatch):
    _, peer, _ = shared
    selected = peer.post("/api/projects", {"name": "My trip", "domain": "trip"}).json()["id"]
    books = peer.get("/api/state").json()["ledgers"]
    lid = next(b["id"] for b in books if b["project_id"] == selected)
    result = chat(peer, monkeypatch, [TODO, MEMO, EXPENSE], page_context={"project_id": selected})
    assert [r["status"] for r in result["action_results"]] == ["applied"] * 3
    with db.get_db() as conn:
        def ids(sql, value):
            return [row[0] for row in conn.execute(sql, (value,))]

        assert ids("SELECT project_id FROM trip_todos WHERE title=?", TODO["title"]) == [selected]
        assert ids("SELECT id FROM projects WHERE trip_memo_md=?", MEMO["content"]) == [selected]
        assert ids("SELECT ledger_id FROM ledger_entries WHERE title_zh=?", EXPENSE["title"]) == [lid]
        assert ids("SELECT project_id FROM trip_expenses WHERE title_zh=?", EXPENSE["title"]) == [selected]


@pytest.mark.parametrize("domain", ["work", "trip"])
def test_creation_receipt_never_reopens_a_removed_destination(shared, domain):
    owner, peer, _ = shared
    path = "/api/projects"
    payload = {"name": "Local test", "domain": domain, "request_id": "temporary-create-001"}
    status = {"request_id": payload["request_id"]}
    assert owner.post(path + "/receipt", payload).json() is None
    created = owner.post(path, payload).json()
    assert owner.post(path, payload).json() == created
    assert owner.post(path + "/receipt", payload).json() == created
    assert owner.post(path, {**payload, "name": "Different"}).status_code == 409
    found = owner.post("/api/creation-receipts/status", status).json()
    assert (found["status"], found["domain"], found["id"]) == ("saved", domain, created["id"])
    assert peer.post(path + "/receipt", payload).json() is None
    assert delete(owner, f"{path}/{created['id']}").is_success
    assert owner.post(path, payload).status_code == 409
    assert owner.post("/api/creation-receipts/status", status).json()["status"] == "removed"


def test_personal_task_without_selection_skips_shared_destinations(shared, monkeypatch):
    owner, _, _ = shared
    first = next(p["id"] for p in owner.get("/api/state").json()["projects"] if p["domain"] == "work")
    assert owner.post(f"/api/projects/{first}/members", {"username": "jodemo", "role": "editor"}).is_success
    task = {"type": "create_task", "title": "Book checkup", "priority": "p2"}
    ambiguous = chat(owner, monkeypatch, [task], cabin="triage")
    assert ambiguous["action_results"][0]["status"] == "skipped"
    private = owner.post("/api/projects", {"name": "Private", "domain": "work"}).json()["id"]
    assert chat(owner, monkeypatch, [task], cabin="triage")["action_results"][0]["status"] == "applied"
    assert chat(owner, monkeypatch, [task], cabin="work", project_id=first)["action_results"][0]["status"] == "applied"
    with db.get_db() as conn:
        rows = conn.execute("SELECT project_id FROM tasks WHERE title_zh=? ORDER BY id", (task["title"],))
        assert [row[0] for row in rows] == [private, first]


def test_private_task_approval_stops_when_project_becomes_shared(shared, monkeypatch):
    owner, peer, _ = shared
    pid = next(p["id"] for p in owner.get("/api/state").json()["projects"] if p["domain"] == "work")
    task = {"type": "create_task", "title": "Personal checkup", "priority": "p2", "private_project_id": False}
    card = chat(owner, monkeypatch, [task], gear="copilot", cabin="triage")
    assert card["action_results"][0]["status"] == "queued"
    assert owner.post(f"/api/projects/{pid}/members", {"username": "jodemo", "role": "editor"}).is_success
    # A new private option must not silently receive the old approval either.
    assert owner.post("/api/projects", {"name": "New workspace"}).is_success
    result = owner.post(f"/api/chat/messages/{card['id']}/action", {"action": "approve"})
    assert result.json()["action_results"][0]["status"] == "skipped"
    assert not any(t["title"]["zh"] == task["title"] for t in peer.get("/api/state").json()["tasks"])
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM tasks WHERE title_zh=?", (task["title"],)).fetchone()
    # Explicitly selecting the shared project remains valid, regardless of fields invented by the model.
    card = chat(owner, monkeypatch, [dict(task, private_project_id=pid)], gear="copilot", cabin="work",
                page_context={"project_id": pid})
    result = owner.post(f"/api/chat/messages/{card['id']}/action", {"action": "approve"})
    assert result.json()["action_results"][0]["status"] == "applied"
    assert any(t["title"]["zh"] == task["title"] for t in peer.get("/api/state").json()["tasks"])


def test_personal_task_rechecks_private_destination_after_model_call(shared, monkeypatch):
    owner, _, _ = shared
    pid = next(p["id"] for p in owner.get("/api/state").json()["projects"] if p["domain"] == "work")
    task = {"type": "create_task", "title": "Personal checkup", "priority": "p2", "project_id": pid}

    def plan(*args, **kwargs):
        # A second tab opens sharing while the model is thinking and echoes the original project ID.
        assert owner.client.put(f"/api/projects/{pid}/share", json={"enabled": True},
                                headers={"X-Orbit-CSRF": owner.csrf}).is_success
        return {"model": "fixture", "prompt_tokens": 1, "completion_tokens": 1,
                "plan": {"reply": "Proposed", "reply_kind": "proposal", "actions": [task]}}

    monkeypatch.setattr(llm, "try_live_plan", plan)
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        conn.execute("UPDATE personal_agents SET autonomy_gear='autopilot' WHERE user_id=?", (uid,))
    reply = owner.post("/api/chat/send", {"message": "帮我记录刚才的安排", "cabin": "triage"})
    assert reply.json()["messages"][-1]["action_results"][0]["status"] == "skipped"
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM tasks WHERE title_zh=?", (task["title"],)).fetchone()


@pytest.mark.parametrize("domain,sharing", [
    ("work", "member"), ("work", "link"), ("work", None), ("life", None),
])
def test_legacy_task_approval_requires_reselection_only_for_shared_work(shared, monkeypatch, domain, sharing):
    owner, _, _ = shared
    pid = next(p["id"] for p in owner.get("/api/state").json()["projects"] if p["domain"] == domain)
    task = {"type": "create_task", "title": "Legacy task", "priority": "p2"}
    card = chat(owner, monkeypatch, [task], gear="copilot", cabin=domain, project_id=pid)
    # Older cards only retained the chat's project, not the action destination.
    with db.get_db() as conn:
        plan = json.loads(conn.execute("SELECT action_json FROM agent_messages WHERE id=?", (card["id"],)).fetchone()[0])
        assert plan["queued"][0]["action"].pop("project_id") == pid
        original = json.dumps(plan)
        conn.execute("UPDATE agent_messages SET action_json=? WHERE id=?", (original, card["id"]))
    if sharing == "member":
        assert owner.post(f"/api/projects/{pid}/members", {"username": "jodemo", "role": "viewer"}).is_success
    if sharing == "link":
        assert owner.client.put(f"/api/projects/{pid}/share", json={"enabled": True},
                                headers={"X-Orbit-CSRF": owner.csrf}).is_success
    result = owner.post(f"/api/chat/messages/{card['id']}/action", {"action": "approve"})
    with db.get_db() as conn:
        targets = conn.execute("SELECT project_id FROM tasks WHERE title_zh=?", (task["title"],)).fetchall()
        if sharing:
            assert result.status_code == 409 and result.json()["detail"] == "reselect-project"
            assert not targets
            saved = conn.execute("SELECT action_state,action_json FROM agent_messages WHERE id=?", (card["id"],)).fetchone()
            assert not saved["action_state"] and saved["action_json"] == original
        else:
            assert result.json()["action_results"][0]["status"] == "applied"
            assert [r["project_id"] for r in targets] == [pid]


def test_chat_without_a_selection_never_uses_an_implicit_first_project(shared, monkeypatch):
    _, peer, _ = shared
    assert peer.post("/api/projects", {"name": "My trip", "domain": "trip"}).is_success
    peer.get("/api/state")
    result = chat(peer, monkeypatch, [TODO, MEMO, EXPENSE])
    assert [r["status"] for r in result["action_results"]] == ["skipped"] * 3


def test_explicit_ids_are_never_replaced_by_the_page_or_a_new_first_match(shared, monkeypatch):
    _, peer, trip = shared
    lid = next(b["id"] for b in peer.get("/api/state").json()["ledgers"] if b["project_id"] == trip)
    invalid = [dict(TODO, trip_id="gone"), dict(MEMO, trip_id=-1), dict(EXPENSE, ledger_id=0)]
    result = chat(peer, monkeypatch, invalid, project_id=trip)
    assert [r["status"] for r in result["action_results"]] == ["skipped"] * 3
    # The selected trip is not needed when the plan identifies an authorized target itself.
    result = chat(peer, monkeypatch, [dict(TODO, trip_id=trip),
                                      dict(EXPENSE, type="add_trip_expense", trip_id=trip)], cabin="triage")
    todo, expense = result["action_results"]
    assert todo["status"] == expense["status"] == "applied"
    # Verify the mirror before /api/state can backfill a missing entry.
    with db.get_db() as conn:
        assert conn.execute("SELECT project_id FROM trip_todos WHERE id=?", (todo["id"],)).fetchone()[0] == trip
        assert conn.execute("SELECT ledger_id FROM ledger_entries WHERE source_trip_expense_id=?",
                            (expense["id"],)).fetchone()[0] == lid


def test_conflicting_item_and_trip_cannot_modify_another_writable_itinerary(shared, monkeypatch):
    owner, peer, original = shared
    other = peer.post("/api/projects", {"domain": "trip", "name": "Other trip"}).json()["id"]
    item = owner.post(f"/api/trips/{original}/items", {"kind": "activity", "title": "Museum", "day_index": 2})
    iid = item.json()["id"]
    result = chat(peer, monkeypatch, [
        {"type": "update_trip_item", "trip_id": other, "item_id": iid, "title": "Changed"},
        {"type": "delete_trip_item", "item_id": iid},
    ], project_id=other)
    assert [r["status"] for r in result["action_results"]] == ["skipped", "skipped"]
    current = next(i for i in owner.get("/api/state").json()["trip_items"] if i["id"] == iid)
    assert current["project_id"] == original and current["title"]["zh"] == "Museum"


def test_selected_ledger_is_pinned_and_rechecked_when_confirming_after_role_change(shared, monkeypatch):
    owner, peer, pid = shared
    lid = next(b["id"] for b in peer.get("/api/state").json()["ledgers"] if b["project_id"] == pid)
    card = chat(peer, monkeypatch, [EXPENSE], gear="copilot", cabin="ledger", page_context={"ledger_id": lid})
    assert card["action_results"][0]["status"] == "queued"
    assert delete(owner, f"/api/projects/{pid}/members/jodemo").is_success
    assert owner.post(f"/api/projects/{pid}/members", {"username": "jodemo", "role": "viewer"}).is_success
    reply = peer.post(f"/api/chat/messages/{card['id']}/action", {"action": "approve"})
    assert reply.status_code in (403, 404, 409) or reply.json()["action_results"][0]["status"] == "skipped"
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM ledger_entries WHERE title_zh=?", (EXPENSE["title"],)).fetchone()

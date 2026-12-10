"""Structured address changes must target the dated stop, persist the address and respect later edits."""
import pytest

from server import agent_brain, db as database, llm
from test_trip_calendar_dates import add, rows
from test_v0171_coop_fixes import _setup

NAME = "东京大酒店"
ADDRESS = "东京都港区芝2丁目5-2"


@pytest.fixture
def stays(tmp_path, monkeypatch):
    owner, editor, trip = _setup(tmp_path, monkeypatch)
    first = add(owner, trip, kind="stay", title=NAME, date="2031-04-11", address="旧址一")
    second = add(owner, trip, kind="stay", title=NAME, date="2031-04-14", address="旧址二")
    return owner, editor, trip, first, second


def ask(actor, trip, text):
    result = actor.post("/api/chat/send", {"message": text, "cabin": "trips", "mode": "direct", "target": "roam",
                                           "project_id": trip, "page_context": {"project_id": trip, "tab": "map"}})
    assert result.status_code == 200, result.text
    return result.json()["messages"][-1]


def decide(actor, card, action):
    return actor.post(f"/api/chat/messages/{card['id']}/action", {"action": action})


def patch(actor, ident, **body):
    return actor.patch(f"/api/trips/items/{ident}", body)


def test_dated_address_card_preview_apply_and_undo_only_touch_address(stays):
    owner, editor, trip, first, second = stays
    card = ask(editor, trip, f"帮我把4月14日{NAME}的地址更新为{ADDRESS}")
    step, = card["action"]["steps"]
    assert (step["item_id"], step["date"], step["address"]) == (second,"2031-04-14",ADDRESS)
    assert step["title"] == f"2031-04-14 {NAME}" and ADDRESS not in step["title_en"]
    assert card["action_results"][0]["status"] == "queued" and "请确认" in card["content"]["zh"]
    assert rows(owner, trip)[1][second]["address"] == "旧址二"
    result = decide(editor, card, "approve")
    assert result.status_code == 200 and result.json()["action_results"][0]["address"] == ADDRESS
    focus, = result.json()["ui_intents"]
    assert (focus["action_id"], focus["target_kind"], focus["target_id"]) == ("trips.focus_address", "trip_item", second)
    items = rows(owner, trip)[1]
    assert items[second]["address"] == ADDRESS and items[first]["address"] == "旧址一"
    assert items[second]["meta"]["zh"] != ADDRESS
    assert patch(owner, second, title="Tokyo Grand Hotel").status_code == 200
    assert decide(editor, card, "dismiss").status_code == 200
    item = rows(owner, trip)[1][second]
    assert item["address"] == "旧址二" and item["title"]["zh"] == "Tokyo Grand Hotel"


def test_ambiguous_scope_and_read_only_keep_both_hotels_intact(stays):
    owner, editor, trip, first, second = stays
    reply = ask(editor, trip, f"把{NAME}地址改为{ADDRESS}")
    assert not reply["action"] and all(day in reply["content"]["zh"] for day in ("2031-04-11","2031-04-14"))
    assert not ask(editor, trip, f"帮我把4月13日{NAME}的地址改为{ADDRESS}")["action"]
    with database.get_db() as db:
        db.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=(SELECT id FROM users WHERE username='jodemo')", (trip,))
    reply = ask(editor, trip, f"帮我把4月14日{NAME}的地址更新成{ADDRESS}")
    assert not reply["action"] and "编辑者" in reply["content"]["zh"]
    assert rows(owner, trip)[1][second]["address"] == "旧址二"


def test_intervening_address_edit_and_revoked_access_block_approval_and_undo(stays):
    owner, editor, trip, _, hotel = stays
    text = f"把4月14日{NAME}的地址改成{ADDRESS}"
    stale = ask(editor, trip, text)
    assert patch(owner, hotel, address="新订的地址").status_code == 200
    reply = decide(editor, stale, "approve")
    assert reply.status_code == 200 and reply.json()["action_results"][0]["status"] == "skipped"
    assert rows(owner, trip)[1][hotel]["address"] == "新订的地址"
    card = ask(editor, trip, text)
    assert decide(editor, card, "approve").status_code == 200
    assert patch(owner, hotel, address="后来修订的地址").status_code == 200
    assert decide(editor, card, "dismiss").status_code == 409
    assert rows(owner, trip)[1][hotel]["address"] == "后来修订的地址"
    card = ask(editor, trip, text)
    with database.get_db() as db:
        db.execute("DELETE FROM project_members WHERE project_id=? AND user_id=(SELECT id FROM users WHERE username='jodemo')", (trip,))
    reply = decide(editor, card, "approve")
    assert reply.status_code == 200 and reply.json()["action_results"][0]["status"] == "skipped"
    assert rows(owner, trip)[1][hotel]["address"] == "后来修订的地址"


def test_autopilot_and_bad_model_receipt(stays, monkeypatch):
    owner, editor, trip, _, hotel = stays
    with database.get_db() as db:
        db.execute("UPDATE personal_agents SET autonomy_gear='autopilot' WHERE slug='roam'")
    done = ask(editor, trip, f"更新4月14日{NAME}地址为{ADDRESS}")
    assert done["action_results"][0]["status"] == "applied" and ADDRESS in done["content"]["zh"]
    assert [(i["action_id"], i["target_id"]) for i in done["meta"]["ui_intents"]] == [("trips.focus_address", hotel)]
    assert rows(owner, trip)[1][hotel]["address"] == ADDRESS
    monkeypatch.setattr(llm, "try_live_plan", lambda *a, **kw: {"plan": {"reply_kind": "proposal", "reply": "已经写到地图",
        "actions": [{"type":"update_trip_item","item_id":hotel,"meta":"totally wrong"}]},
        "model":"fixture","prompt_tokens":1,"completion_tokens":1})
    answer = ask(editor, trip, f"帮我修改{NAME}的地址")
    assert not answer["action"] and "已经写到地图" not in answer["content"]["zh"]
    assert rows(owner, trip)[1][hotel]["address"] == ADDRESS


def test_model_can_create_stop_with_address_and_cannot_retarget_other_trip(stays):
    owner, editor, trip, _, current = stays
    other = owner.post("/api/projects", {"name":"Other","domain":"trip","start_date":"2031-04-10"}).json()["id"]
    uid = owner.get("/api/me").json()["user"]["id"]
    with database.get_db() as db:
        assert not agent_brain.guard_action(db, uid, {"type":"update_trip_item","item_id":current,"address":ADDRESS}, other)
        create = agent_brain.guard_action(db, uid, {"type":"create_trip_item", "trip_id":trip,"title":"東京タワー",
                                                    "kind":"activity","date":"2031-04-14","address":"東京都港区芝公園4丁目2-8"}, trip)
        item, _ = agent_brain.apply_action(db, uid, "roam", create, trip)
    assert rows(editor, trip)[1][item]["address"] == "東京都港区芝公園4丁目2-8"


def test_date_only_followup_and_status_question(stays):
    owner, editor, trip, first, second = stays
    ambiguous = ask(editor, trip, f"把{NAME}的地址更新为{ADDRESS}")
    assert ambiguous["action"] is None
    followup = ask(editor, trip, "4月14日那家")
    assert followup["action"]["steps"][0]["item_id"] == second
    assert decide(editor, followup, "approve").status_code == 200
    saved = next(m for m in editor.get("/api/state").json()["messages"] if m["id"] == followup["id"])
    assert "已保存地址变更" in saved["content"]["zh"]
    lookup = ask(owner, trip, f"4月11日{NAME}的地址更新为{ADDRESS}了吗？")
    assert lookup["action"] is None and "旧址一" in lookup["content"]["zh"]
    assert rows(owner, trip)[1][first]["address"] == "旧址一"


def test_clear_address_targets_map_and_other_changes_keep_original_focus(stays):
    _, editor, trip, _, hotel = stays
    card = ask(editor, trip, f"清空4月14日{NAME}的地址")
    step, = card["action"]["steps"]
    assert step["address"] == "" and step["title"] == f"2031-04-14 {NAME}"
    result = decide(editor, card, "approve").json()
    assert [(i["action_id"], i["target_kind"], i["target_id"]) for i in result["ui_intents"]] == [
        ("trips.focus_address", "trip_item", hotel)]
    actions = [{"type": "update_trip_item", "id": hotel, "status": "applied"},
               {"type": "create_trip_item", "id": hotel + 1, "status": "applied"},
               {"type": "update_trip_item", "address": ADDRESS, "status": "skipped"}]
    assert [i["action_id"] for i in agent_brain.intents_for_results(actions)] == ["trips.focus_item", "trips.focus_item"]

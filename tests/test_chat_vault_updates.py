"""Life Vault approval must apply the same date and rename as the chat preview."""

import pytest

from server import agent_brain, db
from test_orbit_api import app, owner
from test_workspace_tools import gateway


@pytest.mark.parametrize("rename", [False, True])
def test_expiry_survives_confirmation_and_undo_preserves_bilingual_titles(owner, monkeypatch, rename):
    state = owner.get("/api/state").json()
    original = next(v for v in state["life_vault"] if v["title"]["zh"] != v["title"]["en"])
    agent = next(a for a in state["agents"] if a["slug"] == "navi")
    assert owner.patch(f"/api/agents/{agent['id']}", {"autonomy_gear": "copilot"}).status_code == 200
    expiry = "2032-02-29"
    action = {"type": "update_vault_item", "item_id": original["id"], "expires_on": expiry}
    prompt = f"更新生活存档中{original['title']['zh']}的到期日为{expiry}"
    if rename:
        action["title"] = "续期凭证"
        prompt += "，改名为续期凭证"
    gateway(monkeypatch, lambda *_: {"reply": "拟更新存档", "reply_kind": "proposal", "actions": [action]})

    def current():
        return next(v for v in owner.get("/api/state").json()["life_vault"] if v["id"] == original["id"])

    result = owner.post("/api/chat/send", {"message": prompt, "web_search": False})
    assert result.status_code == 200, result.text
    message = result.json()["messages"][-1]
    step, = message["action"]["steps"]
    assert step["expiry_date"] == expiry and step["title"] == action.get("title", original["title"]["zh"])
    assert current() == original
    url = f"/api/chat/messages/{message['id']}/action"
    assert owner.post(url, {"action": "approve"}).json()["action_state"] == "applied"
    saved = current()
    assert saved["expiry_date"] == expiry
    assert saved["title"] == ({"zh": "续期凭证", "en": "续期凭证"} if rename else original["title"])
    assert owner.post(url, {"action": "dismiss"}).json()["action_state"] == "undone"
    assert current() == original


def test_vault_review_revalidates_normalized_fields_and_ignores_display_titles(owner):
    state = owner.get("/api/state").json()
    item = next(v for v in state["life_vault"] if v["title"]["zh"] != v["title"]["en"])
    raw = {"type": "update_vault_item", "item_id": item["id"], "title": item["title"]["en"], "amount": 60}
    uid = state["user"]["id"]
    with db.get_db() as conn:
        proposed = agent_brain.guard_action(conn, uid, raw, None)
        assert "new_title" not in proposed
        reviewed = agent_brain.guard_action(conn, uid, {**proposed, "title": "Display only"}, None, approving=True)
        assert reviewed == proposed
        for invalid in ({"expiry_date": "2031-02-29"}, {"new_title": "x" * 101}):
            assert agent_brain.guard_action(conn, uid, {**proposed, **invalid}, None, approving=True) is None

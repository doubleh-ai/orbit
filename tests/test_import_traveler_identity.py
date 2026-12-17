"""A voucher must stay on the exact passenger track that was reviewed."""

import pytest

from server import agent_documents as docs, db as database
from test_agent_documents import turn, upload
from test_v0140_trip_hub import make_flate_pdf
from test_v0171_coop_fixes import _setup


def _trip(tmp_path, monkeypatch, username="river-"):
    owner, peer, pid = _setup(tmp_path, monkeypatch)
    upload(owner, pid, "one.pdf", raw=make_flate_pdf(["2031-04-11 NH959 ITM 14:10 -> NKG 16:00"]))
    upload(peer, pid, "two.pdf", raw=make_flate_pdf(["2031-04-11 NH960 ITM 14:10 -> NKG 16:00"]))
    with database.get_db() as db:
        db.execute("UPDATE users SET username='river', display_name='小河' WHERE username='mayademo'")
        db.execute("UPDATE users SET username=?, display_name='小河' WHERE username='jodemo'", (username,))
        user = dict(db.execute("SELECT * FROM users WHERE username='river'").fetchone())
    return owner, peer, pid, user


@pytest.mark.parametrize("account", [
    "river-", ".river", "river.", "_river", "123", "123river", "---", "all", "she", "river.pdf",
])
def test_explicit_account_wins_over_selected_passenger_and_similar_account(tmp_path, monkeypatch, account):
    case = _trip(tmp_path, monkeypatch, account)
    with database.get_db() as db:
        for text in (f"请看 @{account} 上传的凭证，帮她添加航班",
                     f"Add flights from the voucher uploaded by @{account}"):
            result = turn(db, case, text, traveler="river")
            assert [r["label"] for r in result["evidence"]] == ["two.pdf"]
            action, = result["actions"]
            assert action["travelers"] == [account] and action["badge"] == "NH960"
            assert f"@{account}" in result["reply"]
        different = turn(db, case, f"请用 @river 上传的凭证给 @{account} 添加航班", traveler="river")
        passenger, = different["actions"]
        assert passenger["travelers"] == [account] and passenger["badge"] == "NH959"


def test_missing_or_ambiguous_account_never_falls_back_to_selected_traveler(tmp_path, monkeypatch):
    case = _trip(tmp_path, monkeypatch)
    with database.get_db() as db:
        for text in ("请用 one.pdf 给 @river-- 添加航班", "请用 one.pdf 给小河添加航班",
                     "请看 @river 上传的凭证，给小河添加航班"):
            assert not turn(db, case, text, traveler="river")["actions"]


def test_all_is_a_real_username_only_when_selected_or_explicit(tmp_path, monkeypatch):
    case = _trip(tmp_path, monkeypatch, "all")
    with database.get_db() as db:
        for traveler in ("river", "all", None):
            result = turn(db, case, "Add all flights from one.pdf", "en", traveler=traveler)
            if traveler:
                action, = result["actions"]
                assert action["travelers"] == [traveler]
            else:
                assert not result["actions"]


def test_passenger_label_cannot_claim_a_different_or_ambiguous_track():
    roster = [{"username": username, "display_name": "River"} for username in ("river", "river-", "123")]
    for label in ("River", "@river--", "river.lee", "river.lee-123", "Unknown River"):
        assert not docs.passenger_keys([label], roster)
    for account in ("river", "river-", "123"):
        assert docs.passenger_keys(["@" + account], roster) == {account}
    assert docs.passenger_keys(["123"], roster) == {"123"}
    assert not docs.passenger_keys(["123", "Unknown"], roster)


def test_recreated_guest_cannot_inherit_voucher_from_old_confirmation(tmp_path, monkeypatch):
    owner, _, trip = _setup(tmp_path, monkeypatch)
    upload(owner, trip, "one.pdf", raw=make_flate_pdf(["2031-04-11 NH959 ITM 14:10 -> NKG 16:00"]))
    path = f"/api/trips/{trip}/companions"
    request = {"message": "用 one.pdf 给 River 添加航班", "cabin": "trips", "project_id": trip,
               "page_context": {"project_id": trip, "tab": "vault", "traveler": "river"}}

    def propose():
        response = owner.post("/api/chat/send", request)
        assert response.status_code == 200, response.text
        card = response.json()["messages"][-1]
        assert card["action"]["steps"][0]["travelers"] == ["river"]
        return f"/api/chat/messages/{card['id']}/action"

    assert owner.post(path, {"display_name": "River"}).status_code == 201
    first = propose()
    assert owner.client.delete(f"{path}/river", headers={"X-Orbit-CSRF": owner.csrf}).status_code == 200
    assert owner.post(path, {"display_name": "River"}).status_code == 201
    assert owner.post(first, {"action": "approve"}).status_code == 409
    assert not [i for i in owner.get("/api/state").json()["trip_items"] if i["project_id"] == trip]
    fresh = propose()
    assert owner.post(fresh, {"action": "approve"}).status_code == 200
    item, = [i for i in owner.get("/api/state").json()["trip_items"] if i["project_id"] == trip]
    assert item["travelers"] == ["river"] and item["badge"] == "NH959"

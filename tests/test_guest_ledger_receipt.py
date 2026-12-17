"""The public ledger can prove one submitted write without exposing receipt history."""
import test_orbit_api as orbit_api

app = orbit_api.app
owner = orbit_api.owner

REQUEST = "bridge-ticket-2026"
CHECK = {"X-Orbit-Check-Request": REQUEST}
PIN = {"X-Ledger-Passcode": "485712"}


def shared(owner):
    book = owner.post("/api/ledgers", {"name": "Weekend", "kind": "shared"}).json()
    path = f"/api/ledgers/{book['id']}"
    token = owner.patch(path, {"share_enabled": True, "share_allow_write": True,
                               "passcode": PIN["X-Ledger-Passcode"]}).json()["share_token"]
    return path, "/api/public/ledger/" + token


def submit(owner, url):
    result = owner.c.post(url + "/entries", headers=PIN, json={
        "guest_name": "Visitor", "amount": 22, "title": "Ticket", "request_id": REQUEST,
    })
    assert result.status_code == 201
    return result.json()["id"]


def test_guest_receipt_requires_current_link_and_passcode(owner):
    path, url = shared(owner)
    entry_id = submit(owner, url)
    verified = {**PIN, **CHECK}
    assert owner.get(url, headers=CHECK).json()["locked"]
    assert "confirmed_entry_id" not in owner.get(url, headers=CHECK).json()
    assert owner.get(url, headers={**CHECK, "X-Ledger-Passcode": "wrong"}).status_code == 401
    for headers in (PIN, {**PIN, "X-Orbit-Check-Request": REQUEST + "2"}):
        assert "confirmed_entry_id" not in owner.get(url, headers=headers).json()
    result = owner.get(url, headers=verified)
    assert result.json()["confirmed_entry_id"] == entry_id
    assert "no-store" in result.headers["cache-control"]
    assert REQUEST not in result.text and "request_id" not in result.text and "request_digest" not in result.text
    assert [e["id"] for e in result.json()["entries"]] == [entry_id]

    owner.patch(path, {"share_enabled": False}).raise_for_status()
    assert owner.get(url, headers=verified).status_code == 404
    replacement = owner.patch(path, {"share_enabled": True}).json()["share_token"]
    reopened = owner.get("/api/public/ledger/" + replacement, headers=verified).json()
    assert reopened["entries"][0]["id"] == entry_id and "confirmed_entry_id" not in reopened


def test_guest_receipt_excludes_member_hidden_older_and_removed_entries(owner):
    from server.db import get_db

    path, url = shared(owner)

    def read():
        return owner.get(url, headers={**PIN, **CHECK}).json()

    owner.post(path + "/entries", {"amount": 22, "title": "Ticket", "request_id": REQUEST}).raise_for_status()
    assert "confirmed_entry_id" not in read()
    entry_id = submit(owner, url)
    assert read()["confirmed_entry_id"] == entry_id
    with get_db() as db:
        db.execute("UPDATE ledger_entries SET stage='estimate' WHERE id=?", (entry_id,))
    hidden = read()
    assert len(hidden["entries"]) == 1 and "confirmed_entry_id" not in hidden
    with get_db() as db:
        db.execute("UPDATE ledger_entries SET stage='posted' WHERE id=?", (entry_id,))
        db.executemany(
            """INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,spent_date,created_at)
               SELECT ledger_id,payer_key,amount,amount_base,title_zh,title_en,spent_date,created_at
               FROM ledger_entries WHERE id=?""", [(entry_id,)] * 200)
    outside = read()
    assert len(outside["entries"]) == 200 and "confirmed_entry_id" not in outside
    with get_db() as db:
        db.execute("DELETE FROM ledger_entries WHERE ledger_id=? AND id>?", (int(path.rsplit("/", 1)[1]), entry_id))
    assert read()["confirmed_entry_id"] == entry_id
    owner.delete(f"{path}/entries/{entry_id}").raise_for_status()
    assert "confirmed_entry_id" not in read()

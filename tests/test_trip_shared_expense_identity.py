"""An existing public trip link must keep expense parties distinct and anonymous."""
import json

from server import app as app_mod, db
from test_debt_ledger import A, B, delete, entry, ok
from test_ledger_stages import accounts, trip  # noqa: F401


def share(owner, pid):
    link = ok(owner.post(f"/api/trips/{pid}/expense-summary-share"))["share_path"]
    return "/api/public/trip-expense-summary/" + link.split("=", 1)[1]


def public(owner, pid, url):
    result = ok(owner.get(url))
    assert result == ok(owner.get(f"/api/trips/{pid}/expense-summary-share"))["preview"]
    return result


def rename_owner(label):
    with db.get_db() as conn:
        conn.execute("UPDATE users SET display_name=? WHERE username=?", (label, A))


def test_guest_alias_cannot_turn_transfer_into_payment_to_self(accounts):
    owner, _, pid, lid = accounts
    rename_owner("Guest 1")
    ok(entry(owner, lid, 32))
    link = share(owner, pid)
    ok(delete(owner, f"/api/projects/{pid}/members/{B}"))
    result = public(owner, pid, link)
    assert len({p["name"].casefold() for p in result["people"]}) == 2
    transfer, = result["settlements"]
    assert transfer["from_user"] != transfer["to_user"]
    assert transfer["amount_cny"] == 32


def test_former_handle_does_not_resurface_in_another_display_name(accounts):
    owner, _, pid, lid = accounts
    rename_owner(f"Traveler (@{B})")
    ok(entry(owner, lid, 32))
    link = share(owner, pid)
    assert B not in json.dumps(public(owner, pid, link))
    ok(delete(owner, f"/api/projects/{pid}/members/{B}"))
    assert B not in json.dumps(public(owner, pid, link))


def test_refund_does_not_exchange_two_anonymous_parties(accounts):
    owner, _, pid, lid = accounts
    path = f"/api/ledgers/{lid}"
    guest = ok(owner.post(path + "/participants", {"display_name": "Private Guest"}))["member_key"]
    saved = ok(entry(owner, lid, 32, beneficiaries=[guest]))["id"]
    ok(entry(owner, lid, 15))
    ok(delete(owner, path + "/participants/" + guest))
    ok(delete(owner, f"/api/projects/{pid}/members/{B}"))
    link = share(owner, pid)
    before = {p["owed_cny"]: p["name"] for p in public(owner, pid, link)["people"]}
    ok(owner.post(f"{path}/entries/{saved}/refund", {"amount": 3.01}))
    result = public(owner, pid, link)
    assert "Private Guest" not in json.dumps(result) and B not in json.dumps(result)
    assert trip(owner, pid)["owed_cny"] == {A: 0, B: 15, guest: 28.99}
    after = {p["owed_cny"]: p["name"] for p in result["people"]}
    assert after == {0: before[0], 15: before[15], 28.99: before[32]}


def test_recreated_book_guest_never_inherits_old_expense_or_public_alias(accounts):
    owner, _, pid, lid = accounts
    path = f"/api/ledgers/{lid}/participants"
    guest = {"display_name": "Private Guest"}
    old = ok(owner.post(path, guest))["member_key"]
    saved = ok(entry(owner, lid, 32, beneficiaries=[old], note="private receipt"))["id"]
    link = share(owner, pid)
    before = public(owner, pid, link)
    ok(delete(owner, path + "/" + old))
    new = ok(owner.post(path, guest))["member_key"]
    assert old != new
    assert public(owner, pid, link) == before
    ok(entry(owner, lid, 7, beneficiaries=[new]))
    after = public(owner, pid, link)
    assert [p["name"] for p in after["people"] if p["owed_cny"] == 32] == [
        p["name"] for p in before["people"] if p["owed_cny"] == 32
    ]
    assert sorted(p["owed_cny"] for p in after["people"]) == [0, 0, 7, 32]
    assert not any(private in json.dumps(after) for private in (old, new, guest["display_name"], "private receipt"))
    ok(owner.post(f"/api/ledgers/{lid}/entries/{saved}/refund", {"amount": 32}))
    refunded = public(owner, pid, link)
    assert {p["name"] for p in refunded["people"]} == {p["name"] for p in after["people"]}
    assert sorted(p["owed_cny"] for p in refunded["people"]) == [0, 0, 0, 7]


def test_trash_restore_and_reinvite_do_not_reveal_retired_handle(accounts):
    owner, former, pid, lid = accounts
    rename_owner(f"Traveler (@{B})")
    saved = ok(entry(owner, lid, 32))["id"]
    link = share(owner, pid)
    ok(delete(owner, f"/api/projects/{pid}/members/{B}"))
    before = public(owner, pid, link)
    archived = ok(delete(owner, f"/api/ledgers/{lid}/entries/{saved}"))
    empty = public(owner, pid, link)
    assert len(empty["people"]) == 1 and B not in json.dumps(empty)
    ok(owner.post(f"/api/trash/{archived['trash_id']}/restore"))
    assert public(owner, pid, link) == before
    assert former.get(f"/api/ledgers/{lid}/entries/{saved}").status_code == 404
    ok(owner.post(f"/api/projects/{pid}/members", {"username": B, "role": "editor"}))
    restored = public(owner, pid, link)
    assert B not in json.dumps(restored)
    assert sorted(p["owed_cny"] for p in restored["people"]) == [0, 32]
    assert ok(former.get(f"/api/ledgers/{lid}/entries/{saved}"))["owed"] == {B: 32}


def test_restoring_trip_keeps_costs_but_never_restores_shared_link_or_membership(accounts):
    owner, former, pid, lid = accounts
    saved = ok(entry(owner, lid, 32))["id"]
    guest = ok(owner.post(f"/api/ledgers/{lid}/participants", {"display_name": "Book only"}))["member_key"]
    ok(entry(owner, lid, 15, beneficiaries=[guest]))
    old = share(owner, pid)
    alias, = [p["name"] for p in public(owner, pid, old)["people"] if p["owed_cny"] == 15]
    archived = ok(delete(owner, f"/api/projects/{pid}"))
    assert owner.get(old).status_code == 404
    ok(owner.post(f"/api/trash/{archived['trash_id']}/restore"))
    assert owner.get(old).status_code == 404
    assert former.get(f"/api/ledgers/{lid}/entries/{saved}").status_code == 404
    link = share(owner, pid)
    assert old != link
    restored = public(owner, pid, link)
    assert sorted(p["owed_cny"] for p in restored["people"]) == [0, 15, 32]
    assert not any(private in json.dumps(restored) for private in (B, guest, "Book only"))
    assert alias not in {p["name"] for p in restored["people"]}


def test_deleting_an_earlier_charge_never_reassigns_its_alias(accounts):
    owner, _, pid, lid = accounts
    path = f"/api/ledgers/{lid}"
    guest = ok(owner.post(path + "/participants", {"display_name": "Not public"}))["member_key"]
    saved = ok(entry(owner, lid, 32))["id"]
    ok(entry(owner, lid, 15, beneficiaries=[guest]))
    ok(delete(owner, f"/api/projects/{pid}/members/{B}"))
    link = share(owner, pid)
    before = public(owner, pid, link)
    aliases = {p["owed_cny"]: p["name"] for p in before["people"]}
    archived = ok(delete(owner, f"{path}/entries/{saved}"))
    after = public(owner, pid, link)
    assert {p["owed_cny"]: p["name"] for p in after["people"]} == {0: aliases[0], 15: aliases[15]}
    assert aliases[32] not in json.dumps(after)
    ok(owner.post(f"/api/trash/{archived['trash_id']}/restore"))
    assert public(owner, pid, link) == before


def test_reissuing_a_link_rotates_its_aliases_and_refreshes_the_preview(accounts):
    owner, _, pid, lid = accounts
    ok(entry(owner, lid, 32))
    ok(delete(owner, f"/api/projects/{pid}/members/{B}"))
    path = f"/api/trips/{pid}/expense-summary-share"
    first = ok(owner.post(path))
    link = share(owner, pid)
    old = public(owner, pid, link)
    assert first["preview"] == old
    alias, = [p["name"] for p in old["people"] if p["owed_cny"] == 32]
    rename_owner(alias)
    matching = public(owner, pid, link)
    assert len({p["name"].casefold() for p in matching["people"]}) == 2
    assert matching["settlements"][0]["from_user"] == alias
    rename_owner("Traveler")
    revoked = ok(delete(owner, path))
    assert revoked["preview"] == ok(owner.get(path))["preview"]
    assert owner.get(link).status_code == 404
    second = ok(owner.post(path))
    assert alias not in json.dumps(second["preview"])
    assert second["preview"] == public(owner, pid, share(owner, pid))


def test_existing_link_upgrades_once_without_exposing_the_private_salt(accounts):
    owner, _, pid, lid = accounts
    ok(entry(owner, lid, 32))
    ok(delete(owner, f"/api/projects/{pid}/members/{B}"))
    link = share(owner, pid)
    with db.get_db() as conn:
        conn.execute("DELETE FROM system_settings WHERE key='trip_expense_alias_secret'")
    assert owner.get(link).status_code == 503
    db.init_db()
    updated = public(owner, pid, link)
    with db.get_db() as conn:
        salt = conn.execute("SELECT value FROM system_settings WHERE key='trip_expense_alias_secret'").fetchone()[0]
    assert len(salt) == 64
    for response in (updated, ok(owner.get("/api/state")), ok(owner.get(f"/api/trips/{pid}/expense-summary-share"))):
        assert salt not in json.dumps(response) and "trip_expense_alias_secret" not in json.dumps(response)
    db.init_db()
    assert public(owner, pid, link) == updated
    with db.get_db() as conn:
        conn.execute("DELETE FROM system_settings WHERE key='trip_expense_alias_secret'")
    assert ok(delete(owner, f"/api/trips/{pid}/expense-summary-share"))["ok"]
    assert owner.get(link).status_code == 404


def test_colliding_code_prefixes_expand_instead_of_reassigning(monkeypatch):
    # Force the same six base32 digits while leaving the rest of each digest distinct.
    def digest(secret, message, algorithm):
        return b"\x00" * 4 + message.ljust(28, b"\x00")

    monkeypatch.setattr(app_mod.hmac, "digest", digest)
    labels = app_mod._trip_guest_codes(b"isolated", 1, "link", [A, B])
    assert labels[A][:7] == labels[B][:7] and labels[A] != labels[B]
    assert labels == app_mod._trip_guest_codes(b"isolated", 1, "link", [B, A])


def test_stale_owner_page_cannot_revoke_a_replacement_trip_link(accounts):
    owner, member, pid, _ = accounts
    path = f"/api/trips/{pid}/expense-summary-share"
    inactive = ok(owner.get(path))
    first = ok(owner.post(path))
    ok(delete(owner, path))  # Older clients omit the version.
    second = ok(owner.post(path))
    assert inactive["version"] == ""
    assert second == ok(owner.get(path)) == ok(owner.post(path))
    token = second["share_path"].split("=", 1)[1]
    version = second["version"]
    assert len(version) == 64 and token not in version and version != app_mod.token_hash(token)
    assert first["version"] != version
    for stale in (first["version"], "", token):
        mismatch = delete(owner, path + "?version=" + stale)
        assert mismatch.status_code == 409 and mismatch.headers["cache-control"] == "no-store"
        assert version not in mismatch.text and token not in mismatch.text
    assert delete(member, path + "?version=" + version).status_code == 403
    public_path = "/api/public/trip-expense-summary/" + token
    assert "version" not in public(owner, pid, public_path)
    assert ok(delete(owner, path + "?version=" + version))["ok"]
    assert owner.get(public_path).status_code == 404 and ok(owner.get(path))["version"] == ""
    assert delete(owner, path + "?version=" + version).status_code == 409

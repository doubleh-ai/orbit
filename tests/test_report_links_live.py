"""Two owners' tabs can review the same figures but see different live links."""
import json

from fastapi.testclient import TestClient
from test_ledger_reports import A, B, actors, create, delete, entry, ok, preview, read, share  # noqa: F401
from server import security


def test_replacing_a_link_retires_older_previews_even_without_money_changes(actors):
    owner, _, _ = actors
    lid = create(owner, "shared")
    ok(entry(owner, lid, 52))
    action = f"/api/ledgers/{lid}/report/share"
    old = preview(owner, lid, B)
    summary = preview(owner, lid)
    one = ok(owner.post(action, {"member_key": B, "preview_token": old["preview_token"]}))
    second_device = owner.post(action, {"member_key": B, "preview_token": old["preview_token"]})
    assert second_device.status_code == 409
    assert read(owner, one["token"]).status_code == 200
    current = preview(owner, lid, B)
    assert current["preview_token"] == one["preview_token"] != old["preview_token"]
    # An independent scope is unaffected.
    whole = ok(owner.post(action, {"preview_token": summary["preview_token"]}))
    replacement = share(owner, lid, B)
    assert read(owner, one["token"]).status_code == 404
    assert read(owner, replacement).status_code == read(owner, whole["token"]).status_code == 200
    assert old["report"]["entries"] == current["report"]["entries"]


def test_owner_controls_do_not_revoke_a_newer_snapshot_or_expose_tokens(actors):
    owner, reader, _ = actors
    lid = create(owner, "shared")
    base = f"/api/ledgers/{lid}/report"
    ok(entry(owner, lid, 16, note="never public"))
    first = share(owner, lid, B)
    old = preview(owner, lid, B)
    version = old["shares"][0]["version"]
    summary = share(owner, lid)
    latest = share(owner, lid, B)
    assert delete(owner, f"{base}/share?member_key={B}&version={version}").status_code == 409
    assert read(owner, latest).status_code == 200
    shares = ok(owner.get(base + "/shares"))["shares"]
    assert len(shares) == 2 and {s["member_key"] for s in shares} == {B, ""}
    assert all(set(s) == {"member_key", "shared_at", "version"} for s in shares)
    assert reader.get(base + "/shares").status_code == 403
    assert "shares" not in preview(reader, lid, B)
    for token in (first, summary, latest):
        assert token not in json.dumps(shares)
        assert security.token_hash(token) not in json.dumps(shares)
    current = next(s["version"] for s in shares if s["member_key"] == B)
    assert current != version
    assert delete(reader, f"{base}/share?member_key={B}&version={current}").status_code == 403
    result = ok(delete(owner, f"{base}/share?member_key={B}&version={current}"))
    assert [s["member_key"] for s in result["shares"]] == [""]
    assert read(owner, latest).status_code == 404
    assert read(owner, summary).status_code == 200


def test_guest_can_revalidate_without_fetching_any_financial_data(actors):
    owner, _, _ = actors
    lid = create(owner, "shared")
    ok(entry(owner, lid, 16))
    url = "/api/public/ledger-report"
    guest = TestClient(owner.client.app)
    token = share(owner, lid)
    body = {"token": token, "check_only": True}
    res = guest.post(url, json=body)
    assert res.json() == {"active": True} and res.headers["cache-control"] == "no-store"
    assert guest.post(url, json={**body, "account": A}).status_code == 422
    ok(delete(owner, f"/api/ledgers/{lid}/participants/{B}"))
    gone = guest.post(url, json=body)
    assert gone.status_code == 404 and gone.headers["cache-control"] == "no-store"


def test_preview_requires_the_selected_identity_even_if_the_key_is_reused(actors):
    owner, _, _ = actors
    path = f'/api/ledgers/{create(owner, "shared")}'
    request = {"display_name": "Kaya", "role": "viewer", "require_new": True}
    old = ok(owner.post(path + "/participants", request))
    key = old["member_key"]
    people = lambda: next(b for b in ok(owner.get("/api/state"))["ledgers"] if path.endswith("/" + str(b["id"])))["participants"]
    selected = next(p for p in people() if p["member_key"] == key)
    request_body = {"member_key": key, "participant_id": selected["id"]}
    assert owner.post(path + "/report/preview", request_body).status_code == 200
    ok(delete(owner, path + "/participants/" + key))
    assert ok(owner.post(path + "/participants", request))["member_key"] == key
    assert owner.post(path + "/report/preview", request_body).status_code == 409

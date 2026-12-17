"""An old member list must not authorize removal of a replacement."""

from test_debt_ledger import A, B, create, delete, ok
from test_ledger_live_identity import member_ids
from test_ledger_stages import accounts  # noqa: F401


def test_same_name_replacement_survives_delete_from_stale_owner_tab(accounts):
    owner, editor, _, _ = accounts
    lid = create(owner, "shared")
    path = f"/api/ledgers/{lid}/participants"
    guest = {"display_name": "Guest"}
    key = ok(owner.post(path, guest))["member_key"]
    target = f"{path}/{key}"
    first = member_ids(owner, lid)[key]
    ok(delete(owner, target))  # Existing clients do not include a participant ID.
    assert ok(owner.post(path, guest))["member_key"] == key
    current = member_ids(owner, lid)
    assert first != current[key]
    for stale in (first, current[B]):
        response = delete(owner, f"{target}?participant_id={stale}")
        assert response.status_code == 409
        assert response.json()["detail"] == "ledger participants changed"
    assert member_ids(owner, lid) == current
    latest = f"{target}?participant_id={current[key]}"
    assert delete(editor, latest).status_code == 403
    assert ok(delete(owner, latest))["ok"]
    assert delete(owner, latest).status_code == 409
    assert delete(owner, target).status_code == 404


def test_matching_id_still_protects_owner_and_travelers(accounts):
    owner, _, _, lid = accounts
    ids = member_ids(owner, lid)
    for key in (A, B):
        path = f"/api/ledgers/{lid}/participants/{key}?participant_id={ids[key]}"
        assert delete(owner, path).status_code == 409
    assert member_ids(owner, lid) == ids

"""Only a current, reviewed shortcut token may be replaced by a versioned client."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import re
from threading import Barrier

import pytest

from server import db as db_mod
from test_orbit_api import app, owner, register


STATUS = "/api/pwa/status"
ROTATE = "/api/pwa/ingest-token/rotate"


def current(client):
    response = client.get(STATUS)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    return response.json()


def rotate(client, expected):
    response = client.c.post(ROTATE, json={}, headers={**client.h(), "If-Match": expected})
    assert "no-store" in response.headers["cache-control"]
    return response


@pytest.mark.parametrize("invalid", ['"old"', '*', '', 'W/"old"'])
def test_rejects_stale_or_invalid_conditions_without_disclosing_token(owner, invalid):
    before = current(owner)
    failed = rotate(owner, invalid)
    assert failed.status_code == 412
    assert before["ingest_token"] not in failed.text
    assert current(owner)["ingest_token"] == before["ingest_token"]


def test_two_tabs_reviewing_one_version_rotate_only_once(owner):
    before = current(owner)
    version = before["ingest_token_version"]
    assert re.fullmatch("[0-9a-f]{64}", version)
    assert version != hashlib.sha256(before["ingest_token"].encode()).hexdigest()
    assert rotate(owner, version).status_code == 412  # A strong quoted tag is required.
    assert current(owner)["ingest_token_version"] == version
    ready = Barrier(2)

    def submit(_):
        ready.wait(timeout=3)
        return rotate(owner, f'"{version}"')

    with ThreadPoolExecutor(max_workers=2) as pool:
        success, stale = sorted(pool.map(submit, range(2)), key=lambda response: response.status_code)
    assert (success.status_code, stale.status_code) == (200, 412)
    after = current(owner)
    for key in ("ingest_token", "ingest_token_version"):
        assert success.json()[key] == after[key] != before[key]
        assert before[key] not in stale.text and after[key] not in stale.text
    assert before["ingest_token"] not in success.text
    assert rotate(owner, f'"{version}"').status_code == 412
    assert current(owner)["ingest_token"] == after["ingest_token"]
    assert rotate(owner, f'"{after["ingest_token_version"]}"').status_code == 200


def test_usage_does_not_age_version_or_recreate_a_removed_token(owner):
    uid = owner.get("/api/me").json()["user"]["id"]
    reviewed = current(owner)["ingest_token_version"]
    with db_mod.get_db() as db:
        db.execute("UPDATE user_ingest_tokens SET last_used_at=last_used_at+1 WHERE user_id=?", (uid,))
    assert current(owner)["ingest_token_version"] == reviewed
    with db_mod.get_db() as db:
        db.execute("DELETE FROM user_ingest_tokens WHERE user_id=?", (uid,))
    assert rotate(owner, f'"{reviewed}"').status_code == 412
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM user_ingest_tokens WHERE user_id=?", (uid,)).fetchone()


def test_foreign_version_fails_and_unversioned_clients_still_rotate(owner, app):
    other = register(app, "shortcutpeer")
    try:
        before, foreign = current(owner), current(other)
        assert rotate(owner, f'"{foreign["ingest_token_version"]}"').status_code == 412
        assert current(owner)["ingest_token"] == before["ingest_token"]
        legacy = owner.post(ROTATE, {})
        assert legacy.status_code == 200 and "no-store" in legacy.headers["cache-control"]
        after = current(owner)
        for key in ("ingest_token", "ingest_token_version"):
            assert legacy.json()[key] == after[key] != before[key]
            assert current(other)[key] == foreign[key]
    finally:
        other.close()

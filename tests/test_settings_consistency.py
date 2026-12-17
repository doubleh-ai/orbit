"""Settings compare-and-set and test-delivery boundaries. No external providers."""
import json

import pytest

from test_orbit_api import app, owner
from server import db, notify


def patch(owner, path, data, expected):
    return owner.c.patch("/api/" + path, json=data,
                         headers={**owner.h(), "X-Orbit-Expected": json.dumps(expected)})


def test_link_quiet_hours_to_the_displayed_timezone(owner):
    state = owner.get("/api/state").json()
    current = {k: state["user"][k] for k in ("home_timezone", "quiet_hours")}
    path = "me/preferences"
    assert patch(owner, path, {"quiet_hours": "22:15-06:45"}, current).status_code == 200
    assert patch(owner, path, {"quiet_hours": "22:15-06:45"}, current).status_code == 200
    assert patch(owner, path, {"quiet_hours": "09:00-10:00"}, current).status_code == 412
    current["quiet_hours"] = "22:15-06:45"
    assert owner.patch("/api/" + path, {"home_timezone": "Asia/Tokyo"}).status_code == 200
    assert patch(owner, path, {"quiet_hours": ""}, current).status_code == 412
    current["home_timezone"] = "Asia/Tokyo"
    assert patch(owner, path, {"quiet_hours": ""}, current).status_code == 200
    assert owner.get("/api/state").json()["user"]["quiet_hours"] == ""
    assert not notify.in_quiet_hours("", "00:00")


@pytest.mark.parametrize("value", ["00:00-00:00", "07:61-08:00", "24:00-12:00", "9:00-10:00", "10:00-22:01x"])
def test_bad_range_rejected_without_changing_account(owner, value):
    before = owner.get("/api/state").json()["user"]
    assert owner.patch("/api/me/preferences", {"quiet_hours": value, "home_timezone": "Europe/Paris"}).status_code == 422
    assert owner.get("/api/state").json()["user"] == before


def test_policy_changes_do_not_replace_unrelated_fields(owner):
    path = "notifications/policy"
    assert owner.patch("/api/" + path, {"summary_only": True, "urgent": "none"}).status_code == 200
    assert patch(owner, path, {"urgent": "travel"}, {"urgent": "none"}).status_code == 200
    assert patch(owner, path, {"urgent": "all"}, {"urgent": "none"}).status_code == 412
    assert patch(owner, path, {"urgent": "all"}, {"summary_only": True}).status_code == 422
    assert patch(owner, path, {"summary_only": False}, {"summary_only": True}).json() == {
        "urgent": "travel", "summary_only": False}
    for invalid in ({}, {"urgent": None}, {"summary_only": None}):
        assert owner.patch("/api/" + path, invalid).status_code == 422
    malformed = owner.c.patch("/api/me/preferences", headers={**owner.h(), "X-Orbit-Expected": "invalid"},
                              json={"theme": "dark"})
    assert malformed.status_code == 422


def test_briefing_and_channel_cannot_target_an_unreviewed_destination(owner, monkeypatch):
    before = owner.get("/api/state").json()
    channel = next(c for c in before["channels"] if c["enabled"])
    path = "/api/channels/" + str(channel["id"])
    def match(version):
        return {**owner.h(), "If-Match": f'"{version}"'}
    calls = []
    monkeypatch.setattr(notify, "build_morning_briefing", lambda *args, **kw: calls.append(True) or {"results": []})
    target = "https://example.invalid/not-called"
    assert owner.c.patch(path, headers=match(channel["version"]), json={"webhook_url": target}).status_code == 200
    assert owner.c.patch(path, headers=match(channel["version"]), json={"enabled": False}).status_code == 412
    after = owner.get("/api/state").json()
    assert before["briefing_version"] != after["briefing_version"]
    assert len(after["briefing_version"]) == 64
    url = "/api/notifications/test-briefing"
    assert owner.c.post(url, headers=match(before["briefing_version"])).status_code == 412
    assert not calls
    assert owner.c.post(url, headers=match(after["briefing_version"])).status_code == 200
    assert calls == [True]
    with db.get_db() as conn:
        conn.execute("INSERT INTO push_subscriptions(user_id, endpoint, p256dh, auth, created_at, last_used_at) "
                     "VALUES(?, ?, ?, ?, unixepoch(), unixepoch())",
                     (after["user"]["id"], "https://example.invalid/dummy", "dummy", "dummy"))
    assert owner.c.post(url, headers=match(after["briefing_version"])).status_code == 412
    assert calls == [True]

"""A busy family calendar seen from a second account, a public link and the owner's phone."""
from fastapi.testclient import TestClient
import pytest

from test_delegation_portal import app, calendar_pair

GRANT = "/api/delegation/grants/calendar_peer"
SETTINGS = "/api/delegation/settings"
PROPOSAL = "/api/delegation/peers/calendar_host/propose"
DAY = "2042-04-10"


def delegation(host):
    return host.get("/api/state").json()["delegation"]


def test_revoked_grant_cannot_be_resurrected_from_an_old_drawer(calendar_pair):
    host, _, _ = calendar_pair
    version = delegation(host)["grants"][0]["version"]
    assert host.put(GRANT, {"base_version": "new"}).status_code == 409
    assert host.delete(GRANT + "?base_version=" + version).is_success
    stale = host.put(GRANT, {"base_version": version, "schedule_detail_tier": "full"})
    assert stale.status_code == 409 and stale.json()["detail"] == "delegation_changed"
    assert not delegation(host)["grants"]
    assert host.put(GRANT, {"base_version": "new", "include_trips": True}).is_success
    assert host.delete(GRANT + "?base_version=" + version).status_code == 409
    assert len(delegation(host)["grants"]) == 1
    assert delegation(calendar_pair[1])["shared_with_me"][0]["version"] == delegation(host)["grants"][0]["version"]
    assert calendar_pair[1].post(PROPOSAL, {"kind": "task", "title": "old", "grant_version": version}).status_code == 409


def test_calendar_rejects_unrepresentable_weeks(app, calendar_pair):
    _, peer, url = calendar_pair
    for day in ("0001-01-01", "9999-12-31"):
        assert peer.get(f"/api/delegation/peers/calendar_host/schedule?start_date={day}").status_code == 422
        assert TestClient(app).get(f"{url}?start_date={day}").status_code == 422


def test_stale_passcode_and_rotation_cannot_clobber_newer_access(calendar_pair):
    host, _, url = calendar_pair
    version = delegation(host)["settings"]["version"]
    changed = host.patch(SETTINGS, {"base_version": version, "passcode": "sample-pin"})
    assert changed.is_success and changed.json()["version"] != version
    assert host.patch(SETTINGS, {"base_version": version, "clear_passcode": True}).status_code == 409
    assert host.post(SETTINGS + "/rotate-token", {"base_version": version}).status_code == 409
    assert TestClient(host.c.app).get(url).json()["locked"]
    assert host.post(SETTINGS + "/rotate-token", {"base_version": changed.json()["version"]}).is_success


@pytest.mark.parametrize("public", [True, False])
def test_selected_slot_rechecked_and_lost_reply_does_not_duplicate(app, calendar_pair, public):
    host, peer, url = calendar_pair
    guest = TestClient(app)

    def send(**kwargs):
        data = dict(kind="schedule", title="Review plan", proposer_name="Guest", date=DAY,
                    start="09:00", end="10:00", request_id="test-replay-selected", require_free=True,
                    proposer_tz="Asia/Shanghai")
        data.update(kwargs)
        return guest.post(url + "/propose", json=data) if public else peer.post(PROPOSAL, data)

    before = len(host.get("/api/state").json()["triage"])
    def private(start, end):
        r = host.post("/api/schedule/blocks", {"title": "Private medical visit", "date": DAY,
                                             "start": start, "end": end})
        assert r.is_success, r.text

    private("09:30", "10:30")
    stale = send()
    assert stale.status_code == 409 and stale.json()["detail"] == "slot_changed"
    assert len(host.get("/api/state").json()["triage"]) == before
    chosen = {"start": "11:00", "end": "12:00", "request_id": "test-fresh-selection"}
    saved = send(**chosen)
    assert saved.status_code == 201, saved.text
    private("11:30", "12:00")
    assert send(**chosen).json() == saved.json()
    assert send(**chosen, title="Other").status_code == 409
    assert len(host.get("/api/state").json()["triage"]) == before + 1
    result = host.post(f"/api/triage/{saved.json()['triage_id']}/decide", {"action": "approve"})
    assert result.status_code == 409
    # Proposal-only visitors can suggest their own time but cannot use the
    # availability check to infer whether a given private time is occupied.
    hide = {"allow_view_schedule": False, "allow_propose": True, "include_trips": False}
    assert (host.patch(SETTINGS, hide) if public else host.put(GRANT, hide)).is_success
    for start, end in (("09:00", "10:00"), ("14:00", "15:00")):
        assert send(start=start, end=end).status_code == 403
    assert send(require_free=False, request_id="manual-negotiation").is_success
    assert send(kind="task", require_free=False, request_id="request-for-task").is_success

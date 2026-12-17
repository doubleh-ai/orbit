"""Watch forms must save only the itinerary legs their owner reviewed."""

import pytest
from fastapi.testclient import TestClient

from server import app as orbit, config, db, seed
from test_trip_watch import create, option, setup as setup, watch


@pytest.fixture
def travelers(setup):
    _, _, base, flight, train, _, accounts, pid = setup
    with db.get_db() as conn:
        conn.execute("UPDATE project_members SET role='editor' WHERE project_id=? AND user_id=?",
                     (pid, accounts["ben"]))
        alternate = seed.add_trip_item(conn, pid, "transit", "接驳巴士", "Shuttle bus", 1, "18:00", "19:00")

    def client(name):
        return TestClient(orbit.app, cookies={config.SESSION_COOKIE: "fixture-" + name},
                          headers={config.CSRF_HEADER: "csrf-" + name})

    return client("arya"), client("ben"), base, flight, train, alternate


def selection(client, flight, train):
    state = client.get("/api/state")
    assert state.status_code == 200, state.text
    versions = {item["id"]: item["version"] for item in state.json()["trip_items"]}
    return dict(arrival_item_version=versions[flight], connection_item_id=train, connection_item_version=versions[train])


def saved():
    with db.get_db() as conn:
        return [tuple(r) for r in conn.execute("SELECT * FROM trip_watches ORDER BY id")]


def stale(response):
    assert (response.status_code, response.json()) == (409, {"detail": "watch_stale"})


@pytest.mark.parametrize("change", ["arrival", "connection", "remove", "reassign"])
def test_create_rechecks_selected_legs_after_peer_edit(travelers, change):
    arya, ben, base, flight, train, _ = travelers
    body = dict(arrival_item_id=flight, **selection(arya, flight, train))
    if change == "remove":
        updated = ben.delete(f"/api/trips/items/{train}")
    elif change == "reassign":
        updated = ben.patch(f"/api/trips/items/{train}", json={"travelers": ["ben"]})
    elif change == "arrival":
        updated = ben.patch(f"/api/trips/items/{flight}", json={"end_time": "15:55"})
    else:
        updated = ben.patch(f"/api/trips/items/{train}", json={"start_time": "17:05"})
    assert updated.status_code == 200, updated.text
    stale(arya.post(base, json=body))
    assert not saved()
    if change in ("arrival", "connection"):
        body.update(selection(arya, flight, train))
        assert arya.post(base, json=body).status_code == 201
        assert len(saved()) == 1


@pytest.mark.parametrize("changed_leg", ["arrival", "current", "replacement"])
def test_settings_recheck_the_requested_connection_before_discarding_previous_option(travelers, changed_leg):
    arya, ben, base, flight, train, alternate = travelers
    path = create(arya, base, flight, train)
    option(arya, path, watch(arya, base))
    current = watch(arya, base)
    target = train if changed_leg == "current" else alternate
    body = dict(version=current["version"], buffer_min=75, until_local="2030-06-10T21:00",
                **selection(arya, flight, target))
    edited = flight if changed_leg == "arrival" else target
    result = ben.patch(f"/api/trips/items/{edited}", json={"end_time": "16:00" if edited == flight else "19:30"})
    assert result.status_code == 200, result.text
    before = saved()
    assert watch(arya, base)["version"] == body["version"]
    stale(arya.patch(path, json=body))
    assert saved() == before
    body.update(selection(arya, flight, target))
    assert arya.patch(path, json=body).status_code == 200
    after = watch(arya, base)
    assert after["buffer_min"] == 75 and after["connection_item_id"] == target
    assert (after["option"] is None) == (target != train)


def test_versions_cannot_be_reused_for_a_different_target_or_owner(travelers):
    arya, ben, base, flight, train, alternate = travelers
    fields = selection(arya, flight, train)
    stale(arya.post(base, json={**fields, "arrival_item_id": flight, "connection_item_id": alternate}))
    assert not saved()
    path = create(arya, base, flight, train)
    body = dict(version=watch(arya, base)["version"], buffer_min=60, until_local="2030-06-10T21:00",
                **selection(arya, flight, alternate))
    before = saved()
    assert ben.patch(path, json=body).status_code == 404
    stale(arya.patch(path, json={**body, "connection_item_id": None}))
    assert saved() == before
    # Removing the connection explicitly is valid without a target version.
    assert arya.patch(path, json={**body, "connection_item_id": None, "connection_item_version": None}).status_code == 200
    assert watch(arya, base)["connection_item_id"] is None


def test_legacy_clients_without_item_versions_can_still_change_connections(travelers):
    arya, _, base, flight, train, alternate = travelers
    path = create(arya, base, flight, train)
    body = dict(version=watch(arya, base)["version"], connection_item_id=alternate,
                buffer_min=60, until_local="2030-06-10T21:00")
    assert arya.patch(path, json=body).status_code == 200
    assert watch(arya, base)["connection_item_id"] == alternate
    stale(arya.patch(path, json=body))

"""Tests for v0.8.0 Minimal Office skin preference persistence and multi-device sync."""

from __future__ import annotations

import test_orbit_api as orbit_api

app = orbit_api.app
owner = orbit_api.owner


def test_skin_preference_persists_across_devices_and_exports(owner):
    me = owner.get("/api/me")
    assert me.status_code == 200
    assert me.json()["user"]["skin"] == "companion"

    state_before = owner.get("/api/state").json()
    assert state_before["user"]["skin"] == "companion"
    rev_before = state_before["revision"]

    # Reject invalid skin
    bad = owner.patch("/api/me/preferences", {"skin": "arcade"})
    assert bad.status_code == 422

    # Switch to minimal office skin
    patched = owner.patch("/api/me/preferences", {"skin": "minimal"})
    assert patched.status_code == 200
    assert patched.json()["user"]["skin"] == "minimal"

    # Revision bumps for live multi-device SSE sync, and /api/state reflects minimal
    state_after = owner.get("/api/state").json()
    assert state_after["user"]["skin"] == "minimal"
    assert state_after["revision"] > rev_before

    # Export snapshot includes skin
    exported = owner.get("/api/me/export.json")
    assert exported.status_code == 200
    assert exported.json()["profile"]["skin"] == "minimal"

    # Switch back to companion cleanly
    restored = owner.patch("/api/me/preferences", {"skin": "companion"})
    assert restored.status_code == 200
    assert restored.json()["user"]["skin"] == "companion"

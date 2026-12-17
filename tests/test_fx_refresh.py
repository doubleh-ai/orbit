"""Refresh only on provider success, without blocking the ledger during a network call."""
import json

import pytest

from test_orbit_api import app, owner  # noqa: F401


@pytest.mark.parametrize("live", [False, True])
def test_refresh_allows_other_writers_and_preserves_previous_rates(owner, monkeypatch, live):
    from server import db, ledger

    old = dict(ledger.default_fx_to_cny(), USD=7.20)
    fresh = dict(old, USD=7.45)
    with db.get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO system_settings(key,value,updated_at) VALUES('fx_rates_cache_json',?,1)",
            (json.dumps(old),),
        )

    def provider():
        # Another request must be able to write while the provider is slow.
        with db.get_db() as other:
            other.execute("PRAGMA busy_timeout=50")
            other.execute("BEGIN IMMEDIATE")
        return fresh if live else None

    monkeypatch.setattr(ledger, "_FX_MEM_CACHE", {})
    monkeypatch.setattr(ledger, "_fetch_live_fx_to_cny", provider)
    response = owner.post("/api/ledgers/fx/refresh", {})
    assert response.status_code == 200
    assert response.json()["source"] == ("live" if live else "reference")
    with db.get_db() as conn:
        row = conn.execute("SELECT value, updated_at FROM system_settings WHERE key='fx_rates_cache_json'").fetchone()
    assert json.loads(row["value"]) == (fresh if live else old)
    assert (row["updated_at"] > 1) is live

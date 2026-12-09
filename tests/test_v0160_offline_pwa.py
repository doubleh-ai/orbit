"""Tests for v0.16.0 PWA Offline Vault Engine, Blob CSP headers, and Service Worker multi-bucket invariants."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from server import app as app_mod

ROOT = Path(__file__).resolve().parent.parent


def test_spa_csp_allows_local_blob_pdf_and_image_previews(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ORBIT_DEMO", "1")
    with TestClient(app_mod.app) as client:
        res = client.get("/api/health")
        assert res.status_code == 200
        csp = res.headers.get("content-security-policy", "")
        assert "img-src 'self' data: blob:" in csp
        assert "connect-src 'self' blob:" in csp
        assert "frame-src 'self' blob:" in csp
        assert "object-src 'self' blob:" in csp
        assert "frame-ancestors 'none'" in csp


def test_service_worker_preserves_offline_buckets_and_wipes_on_logout():
    sw_text = (ROOT / "web" / "public" / "sw.js").read_text(encoding="utf-8")
    assert re.search(r'const CACHE = "orbit-shell-v\d+";', sw_text)
    assert 'const DATA_CACHE = "orbit-offline-data-v1";' in sw_text
    assert 'const FILES_CACHE = "orbit-offline-files-v1";' in sw_text
    assert "const KEEP_CACHES = new Set([CACHE, DATA_CACHE, FILES_CACHE]);" in sw_text
    assert "ORBIT_CLEAR_OFFLINE" in sw_text
    assert 'url.pathname === "/api/auth/logout"' in sw_text
    assert 'copy.searchParams.delete("download")' in sw_text

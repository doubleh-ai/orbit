"""Tests for Orbit v0.7.0: PWA icons/manifest, RFC 8291/8292 Web Push crypto interop, push lifecycle & quick-ingest."""

from __future__ import annotations

import json
import secrets
import struct
import subprocess
import urllib.error
from pathlib import Path

from server import webpush
from test_orbit_api import app, owner  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


def test_pwa_manifest_and_png_icons():
    manifest = json.loads((ROOT / "web/public/manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["display"] == "standalone"
    assert manifest["share_target"]["action"] == "/share-target"
    assert manifest["share_target"]["method"] == "POST"
    assert len(manifest["shortcuts"]) >= 3

    expected = [
        ("web/public/icons/apple-touch-icon.png", 180, 180),
        ("web/public/icons/icon-192.png", 192, 192),
        ("web/public/icons/icon-512.png", 512, 512),
        ("web/public/icons/icon-maskable-512.png", 512, 512),
    ]
    expected.append(("web/public/icons/icon-32.png", 32, 32))
    expected += [(rel.replace("icons/", "icons/dusk-"), w, h) for rel, w, h in expected]
    for rel, ew, eh in expected:
        raw = (ROOT / rel).read_bytes()
        assert raw.startswith(b"\x89PNG\r\n\x1a\n")
        w, h = struct.unpack(">II", raw[16:24])
        assert (w, h) == (ew, eh)


def test_webpush_rfc8291_and_vapid_es256_verified_by_node_crypto():
    """Verify bit-exact RFC 8291 aes128gcm decryption and RFC 8292 ES256 JWT verification via Node's OpenSSL crypto."""
    # Generate subscriber P-256 keypair + 16-byte auth secret
    ua_priv_b64, ua_pub_b64 = webpush.generate_vapid_keypair()
    auth_b64 = webpush.b64u_encode(secrets.token_bytes(16))

    # Generate VAPID keypair
    vapid_priv_b64, vapid_pub_b64 = webpush.generate_vapid_keypair()
    endpoint = "https://web.push.apple.com/QDummyEndpointToken123"
    payload_obj = {"title": "Orbit 锁屏推送测试", "body": "Roam 已导入 CA725 杭州→大阪", "badge": 2, "url": "/#trips"}
    payload_bytes = json.dumps(payload_obj, ensure_ascii=False).encode("utf-8")

    encrypted = webpush.encrypt_webpush(payload_bytes, ua_pub_b64, auth_b64)
    headers = webpush.build_vapid_headers(endpoint, vapid_priv_b64, vapid_pub_b64)
    assert headers["Content-Encoding"] == "aes128gcm"
    assert headers["Authorization"].startswith("vapid t=")

    # Independent verification in Node.js (OpenSSL)
    node_script = r"""
const crypto = require('node:crypto');
const inp = JSON.parse(process.argv[1]);
const b64u = (s) => Buffer.from(s + '='.repeat((4 - s.length % 4) % 4), 'base64url');

// 1. Verify VAPID ES256 JWT signature (IEEE P1363 raw 64-byte r||s)
const authHdr = inp.headers.Authorization;
const m = authHdr.match(/^vapid t=([^,]+), k=(.+)$/);
if (!m) throw new Error('bad vapid header');
const [hdrB64, payB64, sigB64] = m[1].split('.');
const vapidPubRaw = b64u(m[2]);
// Wrap raw 65-byte uncompressed P-256 key in SPKI DER header
const spkiPrefix = Buffer.from('3059301306072a8648ce3d020106082a8648ce3d030107034200', 'hex');
const pubKey = crypto.createPublicKey({ key: Buffer.concat([spkiPrefix, vapidPubRaw]), format: 'der', type: 'spki' });
const okSig = crypto.verify(
  'sha256',
  Buffer.from(`${hdrB64}.${payB64}`),
  { key: pubKey, dsaEncoding: 'ieee-p1363' },
  b64u(sigB64),
);
if (!okSig) throw new Error('ES256 JWT verification failed');

// 2. Decrypt RFC 8291 aes128gcm packet
const pkt = Buffer.from(inp.encrypted_hex, 'hex');
const salt = pkt.subarray(0, 16);
const rs = pkt.readUInt32BE(16);
const idlen = pkt[20];
if (rs !== 4096 || idlen !== 65) throw new Error('bad aes128gcm header');
const asPub = pkt.subarray(21, 21 + 65);
const ctAndTag = pkt.subarray(21 + 65);
const ct = ctAndTag.subarray(0, ctAndTag.length - 16);
const tag = ctAndTag.subarray(ctAndTag.length - 16);

const ecdh = crypto.createECDH('prime256v1');
ecdh.setPrivateKey(b64u(inp.ua_priv_b64));
const uaPub = ecdh.getPublicKey();
const shared = ecdh.computeSecret(asPub);

const authSecret = b64u(inp.auth_b64);
const prkKey = crypto.createHmac('sha256', authSecret).update(shared).digest();
const keyInfo = Buffer.concat([Buffer.from('WebPush: info\0'), uaPub, asPub, Buffer.from([1])]);
const ikm = crypto.createHmac('sha256', prkKey).update(keyInfo).digest().subarray(0, 32);
const prk = crypto.createHmac('sha256', salt).update(ikm).digest();
const cek = crypto.createHmac('sha256', prk).update(Buffer.from('Content-Encoding: aes128gcm\0\x01')).digest().subarray(0, 16);
const nonce = crypto.createHmac('sha256', prk).update(Buffer.from('Content-Encoding: nonce\0\x01')).digest().subarray(0, 12);

const decipher = crypto.createDecipheriv('aes-128-gcm', cek, nonce);
decipher.setAuthTag(tag);
const plain = Buffer.concat([decipher.update(ct), decipher.final()]);
if (plain[plain.length - 1] !== 2) throw new Error('missing 0x02 delimiter');
console.log(plain.subarray(0, plain.length - 1).toString('utf8'));
"""
    arg = json.dumps({
        "ua_priv_b64": ua_priv_b64,
        "auth_b64": auth_b64,
        "encrypted_hex": encrypted.hex(),
        "headers": headers,
    })
    res = subprocess.run(["node", "-e", node_script, arg], capture_output=True, text=True, check=True)
    decoded = json.loads(res.stdout.strip())
    assert decoded == payload_obj


def test_pwa_push_subscription_lifecycle_and_ssrf_guard(owner, monkeypatch):
    st = owner.get("/api/pwa/status").json()
    assert len(webpush.b64u_decode(st["vapid_public_key"])) == 65
    assert st["ingest_token"].startswith("orb_ing_")

    _, ua_pub = webpush.generate_vapid_keypair()
    auth_b64 = webpush.b64u_encode(secrets.token_bytes(16))

    # Reject non-HTTPS or loopback/private SSRF endpoints
    assert owner.post("/api/pwa/push/subscribe", {
        "endpoint": "http://127.0.0.1:8095/push", "p256dh": ua_pub, "auth": auth_b64,
    }).status_code == 400
    assert owner.post("/api/pwa/push/subscribe", {
        "endpoint": "https://127.0.0.1/push", "p256dh": ua_pub, "auth": auth_b64,
    }).status_code == 400

    # Allow test push endpoint via DNS mock
    monkeypatch.setattr(webpush, "validate_push_endpoint", lambda ep, resolve_dns=True: ep.startswith("https://push.example/"))
    sub = owner.post("/api/pwa/push/subscribe", {
        "endpoint": "https://push.example/sub/abc", "p256dh": ua_pub, "auth": auth_b64, "device_label": "iPhone 16",
    })
    assert sub.status_code == 201
    sub_id = sub.json()["id"]

    # Send test push (mock urlopen returning 201)
    pushed: list[dict] = []

    class _OkResp:
        status = 201
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(req, timeout=4.0):
        pushed.append({"url": req.full_url, "len": len(req.data or b""), "enc": req.headers.get("Content-encoding")})
        return _OkResp()

    monkeypatch.setattr("server.notification_http.post", fake_urlopen)
    test_res = owner.post("/api/pwa/push/test", {})
    assert test_res.status_code == 200
    assert test_res.json()["sent"] == 1
    assert len(pushed) == 1 and pushed[0]["enc"] == "aes128gcm" and pushed[0]["len"] > 90

    # Simulate 410 Gone -> subscription auto-removed
    def gone_urlopen(req, timeout=4.0):
        raise urllib.error.HTTPError(req.full_url, 410, "Gone", {}, None)

    monkeypatch.setattr("server.notification_http.post", gone_urlopen)
    r_gone = owner.post("/api/pwa/push/test", {})
    assert r_gone.status_code == 200 and r_gone.json()["sent"] == 0
    assert owner.get("/api/pwa/status").json()["subscriptions"] == []

    # Deleting already-removed sub returns 404
    assert owner.delete(f"/api/pwa/push/subscriptions/{sub_id}").status_code == 404


def test_oppo_direct_push_and_fcm_unreachable_fallback(owner, monkeypatch):
    # 1. Direct zero-FCM subscription (OPPO ColorOS Chrome without Google FCM)
    r_dir = owner.c.post(
        "/api/pwa/push/subscribe/direct",
        headers={
            "X-Orbit-CSRF": owner.csrf,
            "User-Agent": "Mozilla/5.0 (Linux; Android 15; PJD110; ColorOS) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36",
        },
        json={"client_id": "dp_oppo_find_n3_001"},
    )
    assert r_dir.status_code == 201, r_dir.text
    sub_data = r_dir.json()
    assert sub_data["mode"] == "direct"
    assert sub_data["device_label"] == "Android · OPPO"

    st = owner.get("/api/pwa/status").json()
    assert len(st["subscriptions"]) == 1
    assert st["subscriptions"][0]["mode"] == "direct"

    # Trigger test push -> queued for direct pull
    r_test = owner.post("/api/pwa/push/test", {})
    assert r_test.status_code == 200 and r_test.json()["sent"] == 1

    pulled = owner.get("/api/pwa/push/pull?client_id=dp_oppo_find_n3_001").json()
    assert len(pulled["items"]) == 1
    assert "Orbit" in pulled["items"][0]["title"]
    # Second pull returns empty (idempotent once-only delivery)
    assert owner.get("/api/pwa/push/pull?client_id=dp_oppo_find_n3_001").json()["items"] == []

    # 2. If Android subscribed to FCM while briefly on proxy, and server->FCM later times out, auto-fallback to direct queue
    _, ua_pub = webpush.generate_vapid_keypair()
    auth_b64 = webpush.b64u_encode(secrets.token_bytes(16))
    monkeypatch.setattr(webpush, "validate_push_endpoint", lambda ep, resolve_dns=True: ep.startswith("https://fcm.example/"))
    r_fcm = owner.post("/api/pwa/push/subscribe", {
        "endpoint": "https://fcm.example/fcm/send/tok1",
        "p256dh": ua_pub,
        "auth": auth_b64,
        "device_label": "Android · OPPO",
        "direct_client_id": "dp_oppo_find_n3_001",
    })
    assert r_fcm.status_code == 201

    def timeout_urlopen(req, timeout=4.0):
        raise TimeoutError("FCM unreachable")

    monkeypatch.setattr("server.notification_http.post", timeout_urlopen)
    r_test2 = owner.post("/api/pwa/push/test", {})
    assert r_test2.status_code == 200 and r_test2.json()["sent"] == 1
    pulled2 = owner.get("/api/pwa/push/pull?client_id=dp_oppo_find_n3_001").json()
    assert len(pulled2["items"]) == 1
    owner.delete(f"/api/pwa/push/subscriptions/{r_fcm.json()['id']}")

    # 3. Chrome 110+ UA-reduced Android ("Android 10; K") + Sec-CH-UA-Model still recognizes OPPO
    r_ch = owner.c.post(
        "/api/pwa/push/subscribe/direct",
        headers={
            "X-Orbit-CSRF": owner.csrf,
            "User-Agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36",
            "Sec-CH-UA-Model": '"PKH110"',
        },
        json={"client_id": "dp_oppo_find_n5_002", "device_label": "Android"},
    )
    assert r_ch.status_code == 201 and r_ch.json()["device_label"] == "Android · OPPO"

    # 4. Dynamic /manifest.webmanifest matches user theme & skin (eliminating #2f7a62 bottom Android gesture bar)
    owner.patch("/api/me/preferences", {"theme": "dark", "skin": "companion"})
    m_dark = owner.get("/manifest.webmanifest")
    assert m_dark.status_code == 200
    assert m_dark.json()["theme_color"] == "#131917"
    assert m_dark.json()["background_color"] == "#131917"

    owner.patch("/api/me/preferences", {"theme": "dark", "skin": "minimal", "minimal_tone": "graphite"})
    m_min = owner.get("/manifest.webmanifest")
    assert m_min.json()["theme_color"] == "#101114"
    assert m_min.json()["background_color"] == "#101114"

    # Device-pinned orbit_ui_bg cookie takes precedence over account skin
    owner.c.cookies.set("orbit_ui_bg", "#faf8f5")
    m_cookie = owner.c.get("/manifest.webmanifest")
    owner.c.cookies.delete("orbit_ui_bg")
    assert m_cookie.json()["theme_color"] == "#faf8f5"


def test_install_icons_match_requesting_tab_across_device_and_account_changes(owner):
    owner.c.cookies.set("orbit_ui_bg", "#131917")
    for bg in ("131917", "faf8f3", "101114", "131312", "fafafa", "faf8f5"):
        data = owner.get("/manifest.webmanifest", params={"bg": bg}).raise_for_status().json()
        prefix = "/icons/icon-" if bg in ("131917", "faf8f3") else "/icons/dusk-icon-"
        assert data["theme_color"] == data["background_color"] == "#" + bg
        for group in [data, *data["shortcuts"]]:
            for icon in group["icons"]:
                assert icon["src"].startswith(prefix)
                assert (ROOT / "web/public" / icon["src"].split("?")[0].lstrip("/")).is_file()
    invalid = owner.get("/manifest.webmanifest?bg=bad").json()
    assert invalid["background_color"] == "#131917"
    owner.c.cookies.delete("orbit_ui_bg")


def test_pwa_quick_ingest_bearer_token_and_auto_routing(app, owner, monkeypatch):
    from fastapi.testclient import TestClient

    token = owner.get("/api/pwa/status").json()["ingest_token"]
    client = TestClient(app)

    # 1. Flight booking via Bearer token (iOS Shortcut style, no cookie/CSRF)
    r_book = client.post(
        "/api/pwa/quick-ingest",
        headers={"Authorization": f"Bearer {token}"},
        json={"text": "CA725 杭州萧山 HGH 08:00 → 大阪关西 KIX 11:15 Day 1"},
    )
    assert r_book.status_code == 201, r_book.text
    assert r_book.json()["kind"] == "booking" and r_book.json()["cabin"] == "trips"

    # 2. Subscription via Bearer token -> Life Vault
    r_vault = client.post(
        "/api/pwa/quick-ingest",
        headers={"Authorization": f"Bearer {token}"},
        json={"text": "iCloud+ 2TB 订阅 68元/月 到期 2027-01-01"},
    )
    assert r_vault.status_code == 201, r_vault.text
    assert r_vault.json()["kind"] == "vault" and r_vault.json()["cabin"] == "life"

    # 3. Receipt via Bearer token -> Trip Expense Ledger
    r_exp = client.post(
        "/api/pwa/quick-ingest",
        headers={"Authorization": f"Bearer {token}"},
        json={"text": "一兰拉面 合计 JPY 2,480 晚餐"},
    )
    assert r_exp.status_code == 201, r_exp.text
    assert r_exp.json()["kind"] == "expense" and r_exp.json()["cabin"] == "trips"

    # 4. Generic todo -> Work Task
    r_task = client.post(
        "/api/pwa/quick-ingest",
        headers={"Authorization": f"Bearer {token}"},
        json={"text": "核对下周 Q1 预算方案"},
    )
    assert r_task.status_code == 201, r_task.text
    assert r_task.json()["kind"] == "task" and r_task.json()["cabin"] == "work"

    # 5. Rotate token -> old token immediately rejected with 401
    new_token = owner.post("/api/pwa/ingest-token/rotate", {}).json()["ingest_token"]
    assert new_token != token
    assert client.post(
        "/api/pwa/quick-ingest",
        headers={"Authorization": f"Bearer {token}"},
        json={"text": "should fail"},
    ).status_code == 401
    assert client.post(
        "/api/pwa/quick-ingest",
        headers={"Authorization": f"Bearer {new_token}"},
        json={"text": "new token works"},
    ).status_code == 201

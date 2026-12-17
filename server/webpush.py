"""Zero-dependency RFC 8291 (aes128gcm) + RFC 8292 (VAPID ES256) Web Push engine."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager

from . import config, notification_http

# ---- NIST P-256 (secp256r1) curve parameters ----
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_A = _P - 3
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
_GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5


def b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64u_decode(text: str) -> bytes:
    s = (text or "").strip()
    pad = (-len(s)) % 4
    return base64.urlsafe_b64decode(s + ("=" * pad))


def _is_on_curve(x: int, y: int) -> bool:
    if not (0 <= x < _P and 0 <= y < _P):
        return False
    return (y * y - (x * x * x + _A * x + _B)) % _P == 0


def _jac_double(p: tuple[int, int, int]) -> tuple[int, int, int]:
    x1, y1, z1 = p
    if y1 == 0 or z1 == 0:
        return (0, 1, 0)
    z1_sq = (z1 * z1) % _P
    # A = -3 mod P optimization: M = 3 * (X1 - Z1^2) * (X1 + Z1^2)
    m = (3 * (x1 - z1_sq) * (x1 + z1_sq)) % _P
    y1_sq = (y1 * y1) % _P
    s = (4 * x1 * y1_sq) % _P
    x3 = (m * m - 2 * s) % _P
    y3 = (m * (s - x3) - 8 * y1_sq * y1_sq) % _P
    z3 = (2 * y1 * z1) % _P
    return (x3, y3, z3)


def _jac_add(p: tuple[int, int, int], q: tuple[int, int, int]) -> tuple[int, int, int]:
    x1, y1, z1 = p
    x2, y2, z2 = q
    if z1 == 0:
        return q
    if z2 == 0:
        return p
    z1_sq = (z1 * z1) % _P
    z2_sq = (z2 * z2) % _P
    u1 = (x1 * z2_sq) % _P
    u2 = (x2 * z1_sq) % _P
    s1 = (y1 * z2_sq * z2) % _P
    s2 = (y2 * z1_sq * z1) % _P
    if u1 == u2:
        if s1 != s2:
            return (0, 1, 0)
        return _jac_double(p)
    h = (u2 - u1) % _P
    r = (s2 - s1) % _P
    h_sq = (h * h) % _P
    h_cu = (h * h_sq) % _P
    u1_h2 = (u1 * h_sq) % _P
    x3 = (r * r - h_cu - 2 * u1_h2) % _P
    y3 = (r * (u1_h2 - x3) - s1 * h_cu) % _P
    z3 = (h * z1 * z2) % _P
    return (x3, y3, z3)


def _scalar_mult(k: int, point: tuple[int, int]) -> tuple[int, int]:
    k %= _N
    if k == 0:
        raise ValueError("zero scalar")
    res = (0, 1, 0)
    addend = (point[0], point[1], 1)
    while k:
        if k & 1:
            res = _jac_add(res, addend)
        addend = _jac_double(addend)
        k >>= 1
    x, y, z = res
    if z == 0:
        raise ValueError("point at infinity")
    z_inv = pow(z, _P - 2, _P)
    z_inv2 = (z_inv * z_inv) % _P
    z_inv3 = (z_inv2 * z_inv) % _P
    return ((x * z_inv2) % _P, (y * z_inv3) % _P)


def decode_uncompressed_p256(pub_bytes: bytes) -> tuple[int, int]:
    if len(pub_bytes) != 65 or pub_bytes[0] != 0x04:
        raise ValueError("invalid uncompressed P-256 public key")
    x = int.from_bytes(pub_bytes[1:33], "big")
    y = int.from_bytes(pub_bytes[33:65], "big")
    if not _is_on_curve(x, y):
        raise ValueError("public key point not on P-256")
    return (x, y)


def encode_uncompressed_p256(pt: tuple[int, int]) -> bytes:
    return b"\x04" + pt[0].to_bytes(32, "big") + pt[1].to_bytes(32, "big")


def generate_vapid_keypair() -> tuple[str, str]:
    d = secrets.randbelow(_N - 1) + 1
    pub = encode_uncompressed_p256(_scalar_mult(d, (_GX, _GY)))
    return b64u_encode(d.to_bytes(32, "big")), b64u_encode(pub)


def sign_es256(priv_d: int, message: bytes) -> bytes:
    z = int.from_bytes(hashlib.sha256(message).digest(), "big")
    while True:
        k = secrets.randbelow(_N - 1) + 1
        rx, _ = _scalar_mult(k, (_GX, _GY))
        r = rx % _N
        if r == 0:
            continue
        k_inv = pow(k, _N - 2, _N)
        s = (k_inv * (z + r * priv_d)) % _N
        if s == 0:
            continue
        return r.to_bytes(32, "big") + s.to_bytes(32, "big")


# ---- Pure-Python AES-128 & NIST SP 800-38D AES-128-GCM ----
_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)
_XTIME = tuple(((i << 1) ^ 0x1B) & 0xFF if (i & 0x80) else (i << 1) for i in range(256))


def _aes128_expand_key(key: bytes) -> list[list[int]]:
    rk = list(key)
    for i in range(10):
        t0, t1, t2, t3 = rk[-4], rk[-3], rk[-2], rk[-1]
        t0, t1, t2, t3 = _SBOX[t1] ^ _RCON[i], _SBOX[t2], _SBOX[t3], _SBOX[t0]
        for j in range(4):
            base = len(rk) - 16
            if j == 0:
                w = (rk[base] ^ t0, rk[base + 1] ^ t1, rk[base + 2] ^ t2, rk[base + 3] ^ t3)
            else:
                w = (
                    rk[base] ^ rk[-4],
                    rk[base + 1] ^ rk[-3],
                    rk[base + 2] ^ rk[-2],
                    rk[base + 3] ^ rk[-1],
                )
            rk.extend(w)
    return [rk[i:i + 16] for i in range(0, 176, 16)]


def _aes128_encrypt_block(round_keys: list[list[int]], block: bytes) -> bytes:
    k0 = round_keys[0]
    s = [block[i] ^ k0[i] for i in range(16)]
    for rnd in range(1, 10):
        # SubBytes + ShiftRows
        b0, b1, b2, b3 = _SBOX[s[0]], _SBOX[s[5]], _SBOX[s[10]], _SBOX[s[15]]
        b4, b5, b6, b7 = _SBOX[s[4]], _SBOX[s[9]], _SBOX[s[14]], _SBOX[s[3]]
        b8, b9, b10, b11 = _SBOX[s[8]], _SBOX[s[13]], _SBOX[s[2]], _SBOX[s[7]]
        b12, b13, b14, b15 = _SBOX[s[12]], _SBOX[s[1]], _SBOX[s[6]], _SBOX[s[11]]
        k = round_keys[rnd]
        # MixColumns + AddRoundKey
        t = b0 ^ b1 ^ b2 ^ b3
        s[0] = b0 ^ t ^ _XTIME[b0 ^ b1] ^ k[0]
        s[1] = b1 ^ t ^ _XTIME[b1 ^ b2] ^ k[1]
        s[2] = b2 ^ t ^ _XTIME[b2 ^ b3] ^ k[2]
        s[3] = b3 ^ t ^ _XTIME[b3 ^ b0] ^ k[3]
        t = b4 ^ b5 ^ b6 ^ b7
        s[4] = b4 ^ t ^ _XTIME[b4 ^ b5] ^ k[4]
        s[5] = b5 ^ t ^ _XTIME[b5 ^ b6] ^ k[5]
        s[6] = b6 ^ t ^ _XTIME[b6 ^ b7] ^ k[6]
        s[7] = b7 ^ t ^ _XTIME[b7 ^ b4] ^ k[7]
        t = b8 ^ b9 ^ b10 ^ b11
        s[8] = b8 ^ t ^ _XTIME[b8 ^ b9] ^ k[8]
        s[9] = b9 ^ t ^ _XTIME[b9 ^ b10] ^ k[9]
        s[10] = b10 ^ t ^ _XTIME[b10 ^ b11] ^ k[10]
        s[11] = b11 ^ t ^ _XTIME[b11 ^ b8] ^ k[11]
        t = b12 ^ b13 ^ b14 ^ b15
        s[12] = b12 ^ t ^ _XTIME[b12 ^ b13] ^ k[12]
        s[13] = b13 ^ t ^ _XTIME[b13 ^ b14] ^ k[13]
        s[14] = b14 ^ t ^ _XTIME[b14 ^ b15] ^ k[14]
        s[15] = b15 ^ t ^ _XTIME[b15 ^ b12] ^ k[15]
    k10 = round_keys[10]
    return bytes((
        _SBOX[s[0]] ^ k10[0], _SBOX[s[5]] ^ k10[1], _SBOX[s[10]] ^ k10[2], _SBOX[s[15]] ^ k10[3],
        _SBOX[s[4]] ^ k10[4], _SBOX[s[9]] ^ k10[5], _SBOX[s[14]] ^ k10[6], _SBOX[s[3]] ^ k10[7],
        _SBOX[s[8]] ^ k10[8], _SBOX[s[13]] ^ k10[9], _SBOX[s[2]] ^ k10[10], _SBOX[s[7]] ^ k10[11],
        _SBOX[s[12]] ^ k10[12], _SBOX[s[1]] ^ k10[13], _SBOX[s[6]] ^ k10[14], _SBOX[s[11]] ^ k10[15],
    ))


def _gf_mul(x: int, y: int) -> int:
    z = 0
    v = y
    for i in range(127, -1, -1):
        if (x >> i) & 1:
            z ^= v
        if v & 1:
            v = (v >> 1) ^ 0xE1000000000000000000000000000000
        else:
            v >>= 1
    return z


def _ghash(h_int: int, aad: bytes, ct: bytes) -> bytes:
    y = 0
    for data in (aad, ct):
        for off in range(0, len(data), 16):
            blk = data[off:off + 16]
            if len(blk) < 16:
                blk = blk + b"\x00" * (16 - len(blk))
            y = _gf_mul(y ^ int.from_bytes(blk, "big"), h_int)
    len_blk = struct.pack(">QQ", len(aad) * 8, len(ct) * 8)
    y = _gf_mul(y ^ int.from_bytes(len_blk, "big"), h_int)
    return y.to_bytes(16, "big")


def encrypt_aes128_gcm(key: bytes, nonce: bytes, plaintext: bytes, aad: bytes = b"") -> bytes:
    if len(key) != 16 or len(nonce) != 12:
        raise ValueError("AES-128-GCM requires 16-byte key and 12-byte nonce")
    rks = _aes128_expand_key(key)
    h_int = int.from_bytes(_aes128_encrypt_block(rks, b"\x00" * 16), "big")
    j0 = nonce + b"\x00\x00\x00\x01"
    s_tag_mask = _aes128_encrypt_block(rks, j0)

    out = bytearray()
    ctr = 2
    for off in range(0, len(plaintext), 16):
        ks = _aes128_encrypt_block(rks, nonce + struct.pack(">I", ctr))
        chunk = plaintext[off:off + 16]
        out.extend(a ^ b for a, b in zip(chunk, ks))
        ctr = (ctr + 1) & 0xFFFFFFFF

    ct = bytes(out)
    gh = _ghash(h_int, aad, ct)
    tag = bytes(a ^ b for a, b in zip(gh, s_tag_mask))
    return ct + tag


# ---- RFC 8291 (aes128gcm) + RFC 8292 (VAPID) ----
def _hmac_sha256(key: bytes, msg: bytes) -> bytes:
    return hmac.new(key, msg, hashlib.sha256).digest()


def encrypt_webpush(
    payload: bytes,
    p256dh_b64u: str,
    auth_b64u: str,
    *,
    salt: bytes | None = None,
    as_priv: int | None = None,
) -> bytes:
    ua_pub = b64u_decode(p256dh_b64u)
    ua_pt = decode_uncompressed_p256(ua_pub)
    auth_secret = b64u_decode(auth_b64u)
    if len(auth_secret) != 16:
        raise ValueError("auth secret must be 16 bytes")

    priv = as_priv if as_priv is not None else (secrets.randbelow(_N - 1) + 1)
    as_pub = encode_uncompressed_p256(_scalar_mult(priv, (_GX, _GY)))
    shared_x, _ = _scalar_mult(priv, ua_pt)
    ecdh_secret = shared_x.to_bytes(32, "big")

    prk_key = _hmac_sha256(auth_secret, ecdh_secret)
    key_info = b"WebPush: info\x00" + ua_pub + as_pub
    ikm = _hmac_sha256(prk_key, key_info + b"\x01")[:32]

    use_salt = salt if salt is not None else secrets.token_bytes(16)
    prk = _hmac_sha256(use_salt, ikm)
    cek = _hmac_sha256(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac_sha256(prk, b"Content-Encoding: nonce\x00\x01")[:12]

    ciphertext = encrypt_aes128_gcm(cek, nonce, payload + b"\x02")
    return use_salt + struct.pack(">I", 4096) + bytes([len(as_pub)]) + as_pub + ciphertext


def build_vapid_headers(endpoint: str, vapid_priv_b64u: str, vapid_pub_b64u: str, sub: str = "") -> dict[str, str]:
    parsed = urllib.parse.urlsplit(endpoint)
    aud = f"{parsed.scheme}://{parsed.netloc}"
    subject = sub or f"mailto:orbit@{config.public_domain()}"
    hdr = b64u_encode(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode("utf-8"))
    pay = b64u_encode(json.dumps({"aud": aud, "exp": int(time.time()) + 43200, "sub": subject}, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{hdr}.{pay}".encode("ascii")
    priv_d = int.from_bytes(b64u_decode(vapid_priv_b64u), "big")
    sig = b64u_encode(sign_es256(priv_d, signing_input))
    jwt = f"{hdr}.{pay}.{sig}"
    return {
        "Authorization": f"vapid t={jwt}, k={vapid_pub_b64u}",
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": "86400",
        "Urgency": "high",
    }


def validate_push_endpoint(endpoint: str, *, resolve_dns: bool = True) -> bool:
    try:
        parsed = urllib.parse.urlsplit((endpoint or "").strip())
    except ValueError:
        return False
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local") or host.endswith(".internal"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_global
    except ValueError:
        pass
    if not resolve_dns:
        return True
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
            if not ip.is_global:
                return False
        except ValueError:
            return False
    return True


def validate_subscription_keys(p256dh: str, auth: str) -> bool:
    try:
        decode_uncompressed_p256(b64u_decode(p256dh))
        return len(b64u_decode(auth)) == 16
    except Exception:
        return False


def get_or_create_vapid_keys(db) -> tuple[str, str]:
    priv_row = db.execute("SELECT value FROM system_settings WHERE key='vapid_private_key'").fetchone()
    pub_row = db.execute("SELECT value FROM system_settings WHERE key='vapid_public_key'").fetchone()
    if priv_row and pub_row and priv_row["value"] and pub_row["value"]:
        return priv_row["value"], pub_row["value"]
    priv_b64, pub_b64 = generate_vapid_keypair()
    now_ts = int(time.time())
    db.execute(
        "INSERT OR REPLACE INTO system_settings(key,value,updated_at) VALUES('vapid_private_key',?,?)",
        (priv_b64, now_ts),
    )
    db.execute(
        "INSERT OR REPLACE INTO system_settings(key,value,updated_at) VALUES('vapid_public_key',?,?)",
        (pub_b64, now_ts),
    )
    return priv_b64, pub_b64


@contextmanager
def provider_window(db, detached: bool):
    """Only a delivery-owned transaction may publish its claim before network I/O."""
    if not detached:
        yield
        return
    db.commit()
    try:
        yield
    finally:
        db.execute("BEGIN IMMEDIATE")


def device_notifications_enabled(db, uid):
    # Existing accounts without a seeded switch keep their enrollment behavior.
    return db.execute(
        "SELECT 1 FROM notification_channels WHERE user_id=? AND provider='webpush' AND enabled=0",
        (uid,),
    ).fetchone() is None


def current_subscription(db, sub):
    # Endpoint keys or fallback routes can rotate in place while the provider
    # is responding. A late HTTP 410 must not delete the replacement.
    return device_notifications_enabled(db, sub["user_id"]) and db.execute(
        "SELECT 1 FROM push_subscriptions s JOIN users u ON u.id=s.user_id "
        "WHERE s.id=? AND s.user_id=? AND u.is_active=1 AND s.endpoint=? AND s.p256dh=? "
        "AND s.auth=? AND s.direct_client_id=?",
        tuple(sub[key] for key in ("id", "user_id", "endpoint", "p256dh", "auth", "direct_client_id")),
    ).fetchone() is not None


def _remaining_ttl(sub_row):
    ttl = sub_row.get("notification_ttl")
    return ttl() if callable(ttl) else ttl


def send_web_push(db, sub_row: dict, payload_dict: dict, *, detached=False) -> tuple[bool, int, str]:
    priv_b64, pub_b64 = get_or_create_vapid_keys(db)
    # A browser subscription can outlive a login. Even a stale worker must
    # never receive private text, links or badge counts from the transport.
    # The dot puts these opaque references outside the direct client alphabet.
    notice = "wp." + secrets.token_urlsafe(24)
    raw = json.dumps({"notice": notice}).encode("utf-8")
    body = encrypt_webpush(raw, sub_row["p256dh"], sub_row["auth"])
    headers = build_vapid_headers(sub_row["endpoint"], priv_b64, pub_b64)
    # Key generation and encryption can straddle the final second of an alert.
    ttl = _remaining_ttl(sub_row)
    if ttl is not None:
        if ttl <= 0:
            return False, 0, "expired"
        headers["TTL"] = str(ttl)
    headers["Content-Length"] = str(len(body))
    req = urllib.request.Request(sub_row["endpoint"], data=body, headers=headers, method="POST")
    sub_row["_queue_id"] = enqueue_direct_push(
        db, sub_row["user_id"], notice, payload_dict, ttl=ttl, subscription_id=sub_row["id"])
    # Bind the in-flight receipt before the network call commits the claim.
    # After a process interruption, a late pickup can still settle that exact send.
    if sub_row.get("_reserved_receipt"):
        db.execute("UPDATE notification_logs SET queue_id=? WHERE id=? AND user_id=?",
                   (sub_row["_queue_id"], sub_row["_reserved_receipt"], sub_row["user_id"]))
    with provider_window(db, detached):
        try:
            with notification_http.post(req, timeout=4.0) as resp:
                status = getattr(resp, "status", 201)
        except urllib.error.HTTPError as exc:
            exc.close()
            status = exc.code
        except Exception:
            status = 0  # Never retain provider URLs or transport secrets in receipts.

    binding = (sub_row["user_id"], notice, sub_row["id"])
    if detached and not current_subscription(db, sub_row):
        db.execute("DELETE FROM direct_notification_queue WHERE user_id=? AND client_id=? AND subscription_id=?", binding)
        return False, 0, "subscription changed"
    if 200 <= status < 300:
        db.execute("UPDATE push_subscriptions SET last_used_at=? WHERE id=?", (int(time.time()), sub_row["id"]))
        return True, status, f"HTTP {status}"
    if status or (sub_row.get("direct_client_id") and sub_row.get("allow_fallback", True)):
        # A service worker can resolve the notice before the gateway times out.
        # Never follow an already fetched copy with a second direct notification.
        removed = db.execute(
            "DELETE FROM direct_notification_queue WHERE user_id=? AND client_id=? AND subscription_id=? "
            "AND delivered_at IS NULL", binding,
        ).rowcount
        if not removed:
            seen = db.execute("SELECT 1 FROM direct_notification_queue WHERE user_id=? AND client_id=? "
                              "AND subscription_id=? AND delivered_at IS NOT NULL", binding).fetchone()
            return (True, 200, "already fetched") if seen else (False, 0, "notice withdrawn")
    if status in (404, 410):
        db.execute("DELETE FROM push_subscriptions WHERE id=?", (sub_row["id"],))
        return False, status, f"expired ({status}, removed)"
    return False, status, f"HTTP {status}" if status else "outcome unknown"


DIRECT_ENDPOINT_PREFIX = "orbit-direct://"


def retire_device_routes(db, uid: int, client_id: str, keep_endpoint: str) -> None:
    """Replace an Android browser's previous primary or fallback, in the enrollment transaction."""
    if not client_id:
        return
    db.execute(
        "DELETE FROM push_subscriptions WHERE user_id=? AND endpoint<>? "
        "AND (direct_client_id=? OR endpoint=?)",
        (uid, keep_endpoint, client_id, DIRECT_ENDPOINT_PREFIX + client_id),
    )


def forget_device(db, uid: int, subscription_id) -> bool:
    """Also retire duplicate routes kept by older versions on the same account/device."""
    row = db.execute(
        "SELECT endpoint,direct_client_id FROM push_subscriptions WHERE id=? AND user_id=?",
        (subscription_id, uid),
    ).fetchone()
    if not row:
        return False
    endpoint, client_id = row
    if endpoint.startswith(DIRECT_ENDPOINT_PREFIX):
        client_id = endpoint[len(DIRECT_ENDPOINT_PREFIX):]
    retire_device_routes(db, uid, client_id, endpoint)
    db.execute("DELETE FROM push_subscriptions WHERE id=? AND user_id=?", (subscription_id, uid))
    return True


def enqueue_direct_push(db, uid: int, client_id: str, payload_dict: dict, *, ttl: int | None = None,
                        subscription_id: int | None = None) -> int:
    now_ts = int(time.time())
    db.execute("DELETE FROM direct_notification_queue WHERE created_at < ?", (now_ts - 172800,))
    queue_id = db.execute(
        "INSERT INTO direct_notification_queue(user_id,client_id,title,body,url,badge,tag,created_at,subscription_id,test_log_id,"
        "ingest_user_id,ingest_project_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            uid,
            client_id,
            str(payload_dict.get("title") or "Orbit")[:120],
            str(payload_dict.get("body") or "")[:240],
            str(payload_dict.get("url") or "/#triage")[:120],
            int(payload_dict.get("badge") or 0),
            str(payload_dict.get("tag") or "orbit-push")[:80],
            # The pull endpoint uses an inclusive 24-hour age filter. Offset the
            # queue timestamp so a time-sensitive item stops matching at its deadline.
            now_ts if ttl is None else now_ts + min(86400, ttl) - 86400 - 1,
            subscription_id, payload_dict.get("_test_log_id"),
            payload_dict.get("_ingest_user_id"), payload_dict.get("_ingest_project_id"),
        ),
    ).lastrowid
    if payload_dict.get("_test_log_id"):
        db.execute("UPDATE notification_logs SET queue_id=? WHERE id=? AND user_id=?",
                   (queue_id, payload_dict["_test_log_id"], uid))
    return queue_id


def record_handoff(db, uid, digest, outcome, now):
    """Complete a single pickup. Browser acceptance does not prove visibility or a user action."""
    row = db.execute(
        "SELECT q.id,q.test_log_id FROM direct_notification_queue q JOIN push_subscriptions s "
        "ON s.id=q.subscription_id AND s.user_id=q.user_id "
        "WHERE q.handoff_hash=? AND q.user_id=? AND q.handoff_status IS NULL "
        "AND (q.client_id LIKE 'wp.%' OR s.direct_client_id=q.client_id OR s.endpoint='orbit-direct://'||q.client_id) "
        "AND q.delivered_at BETWEEN ? AND ? AND q.created_at>=?",
        (digest, uid, now - 300, now, now - 86400),
    ).fetchone()
    if not row or not device_notifications_enabled(db, uid):
        return False
    # A worker can finish before the provider returns and creates the final log.
    # Keep the outcome on the queue too, and retire any interrupted pickup.
    db.execute("UPDATE direct_notification_queue SET handoff_status=?,handoff_hash=NULL,pickup_hash=NULL WHERE id=?",
               (outcome, row["id"]))
    db.execute(
        "UPDATE notification_logs SET status=? WHERE user_id=? AND provider='PWA Push' AND status='device_fetched' "
        "AND (queue_id=? OR (queue_id IS NULL AND id=?))",
        (outcome, uid, row["id"], row["test_log_id"]),
    )
    return True


def record_pickup(db, uid, rows):
    """A device requested the content. This says nothing about the lock screen."""
    updated = db.executemany(
        "UPDATE notification_logs SET status='device_fetched' WHERE user_id=? AND queue_id=? "
        "AND provider='PWA Push' AND status IN ('delivery_unknown','delivered_webpush','delivered_direct','accepted')",
        [(uid, r["id"]) for r in rows],
    )
    # Legacy tests enqueued before the history migration only have test_log_id.
    legacy = db.executemany(
        "UPDATE notification_logs SET status='device_fetched' WHERE queue_id IS NULL AND user_id=? AND id=? "
        "AND provider='PWA Push' AND status IN ('delivery_unknown','delivered_webpush','delivered_direct')",
        [(uid, r["test_log_id"]) for r in rows if r["test_log_id"] and r["tag"] == "orbit-test"],
    )
    return updated.rowcount > 0 or legacy.rowcount > 0


def deliver_subscription_push(db, uid: int, sub_row: dict, payload_dict: dict, *,
                              detached=False, fallback_allowed=None) -> tuple[bool, int, str]:
    endpoint = (sub_row.get("endpoint") or "").strip()
    now_ts = int(time.time())
    if endpoint.startswith(DIRECT_ENDPOINT_PREFIX):
        client_id = endpoint[len(DIRECT_ENDPOINT_PREFIX):].strip()
        if not client_id:
            return False, 0, "missing direct client_id"
        ttl = _remaining_ttl(sub_row)
        if ttl is not None and ttl <= 0:
            return False, 0, "expired"
        sub_row["_queue_id"] = enqueue_direct_push(
            db, uid, client_id, payload_dict, ttl=ttl, subscription_id=sub_row["id"])
        db.execute("UPDATE push_subscriptions SET last_used_at=? WHERE id=?", (now_ts, sub_row["id"]))
        return True, 202, "queued (direct)"
    ok, code, info = (send_web_push(db, sub_row, payload_dict, detached=True) if detached
                      else send_web_push(db, sub_row, payload_dict))
    fallback_cid = (sub_row.get("direct_client_id") or "").strip()
    if (not ok and fallback_cid and sub_row.get("allow_fallback", True)
            and code not in (404, 410) and info not in ("subscription changed", "notice withdrawn", "expired")
            and (fallback_allowed is None or fallback_allowed())):
        ttl = _remaining_ttl(sub_row)
        if ttl is not None and ttl <= 0:
            return False, 0, "expired"
        enqueue_direct_push(db, uid, fallback_cid, payload_dict, ttl=ttl, subscription_id=sub_row["id"])
        db.execute("UPDATE push_subscriptions SET last_used_at=? WHERE id=?", (now_ts, sub_row["id"]))
        return True, 202, f"direct fallback ({info})"
    return ok, code, info

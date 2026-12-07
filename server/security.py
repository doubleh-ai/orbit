"""Password hashing, session tokens and login throttling."""

import hashlib
import hmac
import os
import secrets
import time
from collections import defaultdict, deque

_ITERATIONS = 310_000
_attempts: dict[str, deque] = defaultdict(deque)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return f"pbkdf2_sha256${_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt, digest = stored.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        probe = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
        return hmac.compare_digest(probe.hex(), digest)
    except (ValueError, TypeError):
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def throttled(key: str, limit: int = 8, window: int = 60) -> bool:
    """Record an attempt; return True when the key exceeded `limit` within `window` seconds."""
    now = time.monotonic()
    bucket = _attempts[key]
    while bucket and now - bucket[0] > window:
        bucket.popleft()
    bucket.append(now)
    return len(bucket) > limit


def reset_throttle() -> None:
    _attempts.clear()

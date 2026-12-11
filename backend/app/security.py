"""Security primitives: API key auth, webhook allow-list, HMAC signing, and rate limiting."""

import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from urllib.parse import urlparse

from app.config import Settings, get_settings


def generate_api_key() -> str:
    """Create a fresh opaque API key."""
    return f"agnt_{secrets.token_urlsafe(24)}"


def hash_api_key(raw_key: str) -> str:
    """Return hex-encoded SHA-256 hash for storage."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def verify_api_key(raw_key: str, expected_hash: str) -> bool:
    """Constant-time verification against a stored SHA-256 hash."""
    return hmac.compare_digest(hash_api_key(raw_key), expected_hash)


def validate_webhook_url(url: str | None, settings: Settings | None = None) -> str | None:
    """Validate webhook URL against allowed schemes and host allow-list (SSRF guard)."""
    if url is None or url == "":
        return None
    cfg = settings or get_settings()
    parsed = urlparse(url)
    allowed_schemes = {"https", "http"} if cfg.allow_http_webhooks else {"https"}
    if parsed.scheme.lower() not in allowed_schemes:
        raise ValueError(f"Webhook scheme '{parsed.scheme}' is not allowed")
    if parsed.username or parsed.password:
        raise ValueError("Webhook URL must not contain embedded credentials")
    host = (parsed.hostname or "").lower()
    if not host or host not in cfg.allowed_webhook_hosts:
        raise ValueError(f"Webhook host '{host or '<empty>'}' is not in allow-list")
    return url


def sign_webhook_payload(secret: str, timestamp: str, body: bytes) -> str:
    """Compute HMAC-SHA256 signature header value over '<timestamp>.<body>'."""
    signed_content = f"{timestamp}.".encode("utf-8") + body
    digest = hmac.new(secret.encode("utf-8"), signed_content, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(
    secret: str,
    timestamp: str,
    body: bytes,
    signature: str,
    max_age_seconds: int = 300,
    now_ts: int | None = None,
) -> bool:
    """Verify timestamp freshness and HMAC-SHA256 signature."""
    try:
        ts_val = int(timestamp)
    except (TypeError, ValueError):
        return False
    current = int(time.time()) if now_ts is None else now_ts
    if abs(current - ts_val) > max_age_seconds:
        return False
    expected = sign_webhook_payload(secret, timestamp, body)
    return hmac.compare_digest(expected, signature or "")


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter per (agent_id, action)."""

    def __init__(self, window_seconds: int = 60) -> None:
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def check_and_record(self, agent_id: str, action: str, limit: int) -> bool:
        """Return True and record the event if under limit, else False."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        key = (agent_id, action)
        with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                return False
            bucket.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter(window_seconds=60)

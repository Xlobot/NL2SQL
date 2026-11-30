"""
Production security and scalability utilities:
- Thread-safe sliding-window rate limiter
- Thread-safe bounded TTL/LRU query result cache
- Constant-time optional API key verification
"""

from __future__ import annotations

import hmac
import os
import threading
import time
from collections import OrderedDict, defaultdict, deque
from typing import Any, Optional

from fastapi import Header, HTTPException, Request


class SlidingWindowRateLimiter:
    """In-memory per-client sliding-window rate limiter."""

    def __init__(self, max_requests: int = 60, window_seconds: int = 60):
        self.max_requests = max(1, max_requests)
        self.window_seconds = max(1, window_seconds)
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> tuple[bool, int, int]:
        """Return (allowed, remaining_requests, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - self.window_seconds

        with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(bucket[0] + self.window_seconds - now) + 1)
                return False, 0, retry_after

            bucket.append(now)
            remaining = self.max_requests - len(bucket)

            # Evict stale empty keys occasionally to keep memory bounded
            if len(self._buckets) > 4096:
                stale = [k for k, v in self._buckets.items() if not v]
                for k in stale:
                    del self._buckets[k]

            return True, remaining, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


class TTLCache:
    """Thread-safe bounded LRU cache with per-entry TTL."""

    def __init__(self, max_size: int = 256, ttl_seconds: int = 30):
        self.max_size = max(1, max_size)
        self.ttl_seconds = max(0, ttl_seconds)
        self._lock = threading.Lock()
        self._store: OrderedDict[Any, tuple[float, Any]] = OrderedDict()

    def get(self, key: Any) -> Optional[Any]:
        if self.ttl_seconds <= 0:
            return None

        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if now >= expires_at:
                del self._store[key]
                return None
            self._store.move_to_end(key)
            return value

    def set(self, key: Any, value: Any) -> None:
        if self.ttl_seconds <= 0:
            return

        expires_at = time.monotonic() + self.ttl_seconds
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = (expires_at, value)
            while len(self._store) > self.max_size:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()


def get_client_ip(request: Request) -> str:
    """Extract client IP, honoring X-Forwarded-For only when TRUST_PROXY=true."""
    if os.getenv("TRUST_PROXY", "false").lower() == "true":
        forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unknown"


def verify_api_key(x_api_key: Optional[str] = Header(default=None, alias="X-API-Key")) -> None:
    """
    Validate X-API-Key when API_KEY is configured in environment variables.
    If API_KEY is unset or empty, authentication is skipped for local usage.
    """
    expected = os.getenv("API_KEY", "").strip()
    if not expected:
        return
    if not x_api_key or not hmac.compare_digest(x_api_key, expected):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing API key.",
            headers={"WWW-Authenticate": "ApiKey"},
        )

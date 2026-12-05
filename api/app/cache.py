"""Thread-safe per-user TTL cache for read-heavy aggregation endpoints."""

import threading
import time
from typing import Any


class UserTTLCache:
    """Short-lived per-user cache keyed by (user_id, namespace), invalidated on writes."""

    def __init__(self, ttl_seconds: float = 15.0, max_entries: int = 2000):
        self.ttl = ttl_seconds
        self.max_entries = max_entries
        self._lock = threading.Lock()
        self._store: dict[tuple[str, str], tuple[float, Any]] = {}

    def get(self, user_id: str, key: str) -> Any | None:
        now = time.monotonic()
        with self._lock:
            entry = self._store.get((user_id, key))
            if entry is None:
                return None
            expires_at, value = entry
            if now >= expires_at:
                del self._store[(user_id, key)]
                return None
            return value

    def set(self, user_id: str, key: str, value: Any) -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._store) >= self.max_entries:
                expired = [k for k, (exp, _) in self._store.items() if now >= exp]
                for k in expired:
                    del self._store[k]
                if len(self._store) >= self.max_entries:
                    self._store.pop(next(iter(self._store)), None)
            self._store[(user_id, key)] = (now + self.ttl, value)

    def invalidate_user(self, user_id: str) -> None:
        with self._lock:
            for k in [k for k in self._store if k[0] == user_id]:
                del self._store[k]


summary_cache = UserTTLCache(ttl_seconds=15.0, max_entries=4000)

"""Cache abstraction: Redis when REDIS_URL is set and reachable,
otherwise a process-local in-memory fallback. The active mode is always
reported honestly in /health - the fallback is never labelled as Redis.
"""

import json

from .config import settings


class Cache:
    def __init__(self) -> None:
        self._memory: dict[str, str] = {}
        self._redis = None
        self.mode = "in-memory-fallback"
        if settings.redis_url:
            try:
                import redis  # local import: optional at runtime

                client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=2)
                client.ping()
                self._redis = client
                self.mode = "redis"
            except Exception:  # noqa: BLE001 - degrade, and say so in /health
                self._redis = None
                self.mode = "in-memory-fallback (redis configured but unreachable)"

    def get_json(self, key: str):
        if self._redis is not None:
            raw = self._redis.get(key)
        else:
            raw = self._memory.get(key)
        return json.loads(raw) if raw else None

    def set_json(self, key: str, value, ttl_seconds: int = 60) -> None:
        raw = json.dumps(value)
        if self._redis is not None:
            self._redis.setex(key, ttl_seconds, raw)
        else:
            self._memory[key] = raw

    def delete_prefix(self, prefix: str) -> None:
        if self._redis is not None:
            for key in self._redis.scan_iter(match=f"{prefix}*"):
                self._redis.delete(key)
        else:
            for key in [k for k in self._memory if k.startswith(prefix)]:
                del self._memory[key]


cache = Cache()

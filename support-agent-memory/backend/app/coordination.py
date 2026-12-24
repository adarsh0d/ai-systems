"""Short-lived coordination: Redis in production, local equivalent here.

Honest labelling: production uses Redis for the short-lived,
cross-instance coordination keys -- in-flight message markers, the
per-approval execution lock, rate-limit counters -- all with TTLs so a
crashed holder never wedges the system. Locally the same interface is
implemented over the SQLite `coordination` table (and an in-memory
variant for unit tests). `RedisCoordination` documents the production
interface; it is not faked -- constructing it without a Redis client
fails loudly.

Locks carry fencing tokens: every successful acquire takes the next
monotonic token for that lock name, atomically with the acquire, and
the token is embedded in the lock value (`"<fence>:<random>"`). A
holder whose lease expired and was taken over therefore holds a
strictly smaller token than the new holder; guarded commits compare
tokens (`fencing_token_of`, `is_current_holder`) and refuse the stale
holder -- the same fencing discipline the job queue enforces in
app/db.py. A lock alone (without fencing) cannot stop a slow holder
that wakes up after losing its lease; the token check can.

Interface (mirrors the Redis commands used in production):
- set_nx(key, value, ttl_s)  -> SET key value NX EX ttl
- get(key) / delete(key)     -> GET / DEL (expired keys read as absent)
- acquire_lock(name, ttl_s)  -> Lua script: INCR fence:{name} +
  SET lock:{name} "<fence>:<random>" NX EX ttl, atomically, so the
  fencing token is only issued to the holder that actually won
- release_lock(name, token)  -> Lua compare-and-delete (only the
  current holder's exact token releases the lock)
"""
import threading
import time
import uuid
from typing import Protocol


class CoordinationInterface(Protocol):
    backend: str
    def set_nx(self, key: str, value: str, ttl_s: float) -> bool: ...
    def get(self, key: str) -> str | None: ...
    def delete(self, key: str) -> None: ...
    def acquire_lock(self, name: str, ttl_s: float = 30.0) -> str | None: ...
    def release_lock(self, name: str, token: str) -> bool: ...
    def is_current_holder(self, name: str, token: str) -> bool: ...


class RedisCoordination:
    """Production target (labelled, not faked): same interface backed
    by Redis SET NX EX / GET / DEL, a Lua compare-and-delete for lock
    release, and a Lua INCR+SET-NX for fenced lock acquisition (the
    fencing counter is a Redis INCR key per lock name). No Redis in
    the local demo, so this raises instead of pretending."""
    backend = "redis"

    def __init__(self, url: str | None = None):
        raise NotImplementedError(
            "Redis coordination is the production interface; locally use "
            "SQLiteCoordination / InMemoryCoordination. Provide a Redis "
            "client to enable it.")


def fencing_token_of(lock_token: str | None) -> int | None:
    """Extract the monotonic fencing token from a lock token."""
    if not lock_token or ":" not in lock_token:
        return None
    head = lock_token.split(":", 1)[0]
    return int(head) if head.isdigit() else None


class _LockMixin:
    def release_lock(self, name: str, token: str) -> bool:
        if self.get(f"lock:{name}") != token:
            return False
        self.delete(f"lock:{name}")
        return True

    def is_current_holder(self, name: str, token: str) -> bool:
        """Fencing check before a guarded commit: the caller must
        still hold the lock with the exact token it acquired. A
        stale holder (lease expired, lock retaken with a higher
        fencing token) fails this and must not commit."""
        return token is not None and self.get(f"lock:{name}") == token


class InMemoryCoordination(_LockMixin):
    """In-memory local equivalent (single process only)."""
    backend = "in-memory (Redis interface ready)"

    def __init__(self):
        self._data: dict[str, tuple[str, float]] = {}
        self._fences: dict[str, int] = {}
        self._lock = threading.Lock()

    def set_nx(self, key: str, value: str, ttl_s: float) -> bool:
        now = time.time()
        with self._lock:
            current = self._data.get(key)
            if current and current[1] > now:
                return False
            self._data[key] = (value, now + ttl_s)
            return True

    def get(self, key: str) -> str | None:
        with self._lock:
            current = self._data.get(key)
            if not current or current[1] <= time.time():
                self._data.pop(key, None)
                return None
            return current[0]

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)

    def acquire_lock(self, name: str, ttl_s: float = 30.0) -> str | None:
        # Fence increment + acquire under one lock: only the winner
        # is issued a token, and tokens increase per successful lease.
        now = time.time()
        with self._lock:
            current = self._data.get(f"lock:{name}")
            if current and current[1] > now:
                return None
            fence = self._fences.get(name, 0) + 1
            self._fences[name] = fence
            token = f"{fence}:{uuid.uuid4().hex}"
            self._data[f"lock:{name}"] = (token, now + ttl_s)
            return token

    def reset(self) -> None:
        with self._lock:
            self._data.clear()
            self._fences.clear()


class SQLiteCoordination(_LockMixin):
    """SQLite-backed local equivalent: TTL keys in the coordination
    table, atomic via the database transaction. Survives restarts
    when SUPPORT_DB_PATH is a file, like the rest of the store. The
    fencing counter per lock lives in the same table under
    `fence:{name}` with no expiry, incremented inside the acquire
    transaction (Redis production equivalent: INCR in the Lua
    acquire script)."""
    backend = "sqlite (Redis interface ready)"

    def __init__(self, db):
        self._db = db

    def set_nx(self, key: str, value: str, ttl_s: float) -> bool:
        now = time.time()
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM coordination WHERE expires_at<=?",
                         (now,))
            cur = conn.execute(
                "INSERT OR IGNORE INTO coordination VALUES (?,?,?)",
                (key, value, now + ttl_s))
            return cur.rowcount == 1

    def get(self, key: str) -> str | None:
        with self._db._lock:
            row = self._db._conn.execute(
                "SELECT value, expires_at FROM coordination WHERE key=?",
                (key,)).fetchone()
            if not row or row["expires_at"] <= time.time():
                return None
            return row["value"]

    def delete(self, key: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM coordination WHERE key=?", (key,))

    def acquire_lock(self, name: str, ttl_s: float = 30.0) -> str | None:
        now = time.time()
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM coordination WHERE expires_at<=?",
                         (now,))
            held = conn.execute(
                "SELECT value FROM coordination WHERE key=?",
                (f"lock:{name}",)).fetchone()
            if held is not None:
                return None
            fence_row = conn.execute(
                "SELECT value FROM coordination WHERE key=?",
                (f"fence:{name}",)).fetchone()
            fence = int(fence_row["value"]) + 1 if fence_row else 1
            # Fence keys never expire (far-future expiry); the TTL
            # sweep above only removes expired lock/coordination keys.
            conn.execute(
                "INSERT OR REPLACE INTO coordination VALUES (?,?,?)",
                (f"fence:{name}", str(fence), now + 10**12))
            token = f"{fence}:{uuid.uuid4().hex}"
            conn.execute(
                "INSERT INTO coordination VALUES (?,?,?)",
                (f"lock:{name}", token, now + ttl_s))
            return token

    def reset(self) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM coordination")

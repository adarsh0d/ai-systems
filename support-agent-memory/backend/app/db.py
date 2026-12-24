"""Durable store: SQLite locally, Postgres in production.

Honest labelling: this module is the *local equivalent* of the
production Postgres database. It implements the same semantics the
service relies on -- real transactions (BEGIN IMMEDIATE ... COMMIT /
ROLLBACK), unique constraints for idempotency, and optimistic locking
via a `version` column checked on every update -- against SQLite
(stdlib, no extra dependency). `SUPPORT_DB_PATH` points it at a file
for durability across restarts; the default in-memory database is for
the offline demo/tests. Production swaps the connection for Postgres
(`PostgresDatabase` below documents that interface); the SQL here is
deliberately plain (parameterised, standard types) so the port is
mechanical.

Tables:
- orders            seeded demo orders; ownership is one query on
                    (order_id, customer_id), never "fetch then trust".
- case_records      case mirror with optimistic-locking version.
- message_results   one row per chat message idempotency key: the
                    persisted final response + status, retrievable by
                    request_id after streaming (or a disconnect).
- memory_records    canonical structured memory, one row per
                    (session, field) with version + source.
- workflows         durable workflow state per approval/execution.
- jobs              queue with attempts, backoff, dead-letter.
- coordination      short-lived TTL keys (see app/coordination.py;
                    the Redis equivalent).
- case_messages     messages appended to a case (see the
                    transactional-outbox write below).
- outbox_events     transactional outbox: an event row written in the
                    SAME transaction as the state change it describes
                    (append message + update case under optimistic
                    locking + outbox event), relayed afterwards by
                    app/outbox.py. A rolled-back transaction leaves
                    no message, no case change and no outbox event.
- fencing_sequence  monotonic fencing-token source for worker
                    leases: every job claim takes the next token, and
                    completion/failure/side-effect commits are guarded
                    by it, so a slow/crashed worker holding an old
                    token cannot overwrite a resumed worker's result.
"""
import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator, Protocol


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class VersionConflict(Exception):
    """Optimistic-locking failure: the row changed under the caller."""


class IdempotencyPayloadConflict(Exception):
    """Same idempotency key, different payload."""


class FencingTokenError(Exception):
    """Stale worker: its fencing token is no longer the job's current
    lease token, so its commit/side effect is refused."""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL,
    product TEXT NOT NULL, amount_paid REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'USD', status TEXT NOT NULL,
    sku TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS case_records (
    case_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL,
    order_id TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
    payload_json TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS message_results (
    session_id TEXT NOT NULL, idempotency_key TEXT NOT NULL,
    request_id TEXT NOT NULL UNIQUE, payload_hash TEXT NOT NULL,
    customer_id TEXT, case_id TEXT, status TEXT NOT NULL,
    response_text TEXT, detail TEXT, trace_id TEXT,
    http_status INTEGER NOT NULL DEFAULT 200,
    tools_json TEXT NOT NULL DEFAULT '[]',
    fallback INTEGER NOT NULL DEFAULT 0,
    human_handoff INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY (session_id, idempotency_key));
CREATE TABLE IF NOT EXISTS memory_records (
    session_id TEXT NOT NULL, field TEXT NOT NULL, value TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1, source TEXT NOT NULL,
    updated_at TEXT NOT NULL, PRIMARY KEY (session_id, field));
CREATE TABLE IF NOT EXISTS workflows (
    workflow_id TEXT PRIMARY KEY, case_id TEXT, customer_id TEXT,
    order_id TEXT, action TEXT, state TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1, payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY, workflow_id TEXT, kind TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE, payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    next_attempt_at REAL NOT NULL DEFAULT 0,
    last_error TEXT, result_json TEXT,
    fencing_token INTEGER NOT NULL DEFAULT 0,
    lease_owner TEXT, lease_expires_at REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS coordination (
    key TEXT PRIMARY KEY, value TEXT NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS case_messages (
    message_id TEXT PRIMARY KEY, case_id TEXT NOT NULL,
    session_id TEXT, request_id TEXT, idempotency_key TEXT UNIQUE,
    payload_hash TEXT, role TEXT NOT NULL DEFAULT 'customer',
    body TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox_events (
    event_id TEXT PRIMARY KEY, aggregate_type TEXT NOT NULL,
    aggregate_id TEXT NOT NULL, event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    dedupe_key TEXT UNIQUE, last_error TEXT,
    created_at TEXT NOT NULL, published_at TEXT);
CREATE TABLE IF NOT EXISTS fencing_sequence (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    value INTEGER NOT NULL DEFAULT 0);
INSERT OR IGNORE INTO fencing_sequence (id, value) VALUES (1, 0);
"""


class StoreInterface(Protocol):
    """The interface production Postgres implements (same method set)."""
    def transaction(self): ...
    def lookup_order_owned(self, order_id: str, customer_id: str): ...
    def upsert_case(self, case: dict, expected_version: int | None): ...
    def claim_message(self, **kw): ...
    def complete_message(self, request_id: str, **kw): ...
    def upsert_memory(self, session_id: str, fields: dict, source: str): ...
    def create_workflow(self, **kw): ...
    def transition_workflow(self, workflow_id: str, state: str,
                            expected_version: int | None = None): ...
    def enqueue_job(self, **kw): ...
    def claim_due_jobs(self, limit: int = 10): ...
    def complete_job(self, job_id: str, result: dict,
                     fencing_token: int | None = None): ...
    def fail_job(self, job_id: str, error: str, backoff_s: float,
                 fencing_token: int | None = None): ...
    def append_case_message(self, **kw): ...
    def list_outbox(self, status: str | None = None): ...
    def mark_outbox_published(self, event_id: str): ...


class PostgresDatabase:
    """Production target, labelled not faked: same interface as
    `Database`, backed by Postgres (unique constraints + `version`
    optimistic locking with `UPDATE ... WHERE version = ?` returning
    409 to the loser, SELECT ... FOR UPDATE SKIP LOCKED for the job
    queue with lease-expiry reclaim, a sequence for monotonic fencing
    tokens checked on every guarded commit, and the outbox table
    written in the same transaction as the state change, relayed with
    FOR UPDATE SKIP LOCKED). Not wired up locally -- no Postgres in
    the demo -- so constructing it without a DSN/driver fails loudly
    instead of pretending."""
    backend = "postgres"

    def __init__(self, dsn: str | None = None):
        raise NotImplementedError(
            "Postgres backend is the production interface; locally use "
            "SQLite via Database (SUPPORT_DB_PATH). Set up a Postgres "
            "driver + DSN to enable it.")


class Database:
    backend = "sqlite"

    def __init__(self, path: str | None = None):
        self.path = path or os.getenv("SUPPORT_DB_PATH", ":memory:")
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        """Add columns to pre-v13 file databases (CREATE TABLE IF NOT
        EXISTS does not alter existing tables)."""
        wanted = {
            "orders": {"sku": "TEXT NOT NULL DEFAULT ''"},
            "jobs": {"fencing_token": "INTEGER NOT NULL DEFAULT 0",
                     "lease_owner": "TEXT",
                     "lease_expires_at": "REAL NOT NULL DEFAULT 0"},
        }
        for table, columns in wanted.items():
            existing = {r[1] for r in self._conn.execute(
                f"PRAGMA table_info({table})")}
            for name, decl in columns.items():
                if name not in existing:
                    self._conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    # ---------------------------------------------------------- plumbing
    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """One atomic unit: commit on success, roll back on any error.
        BEGIN IMMEDIATE takes the write lock up front, which is what
        makes claim/enqueue check-then-insert race-free locally (in
        Postgres: unique constraint + ON CONFLICT / row locks)."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except Exception:
                self._conn.rollback()
                raise
            else:
                self._conn.commit()

    def reset(self) -> None:
        with self.transaction() as conn:
            for table in ("case_records", "message_results",
                          "memory_records", "workflows", "jobs",
                          "coordination", "case_messages",
                          "outbox_events"):
                conn.execute(f"DELETE FROM {table}")
            conn.execute("UPDATE fencing_sequence SET value=0 WHERE id=1")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------- orders
    def seed_orders(self, orders) -> None:
        with self.transaction() as conn:
            for o in orders:
                conn.execute(
                    "INSERT OR REPLACE INTO orders (order_id, "
                    "customer_id, product, amount_paid, currency, "
                    "status, sku) VALUES (?,?,?,?,?,?,?)",
                    (o.order_id, o.customer_id, o.product, o.amount_paid,
                     o.currency, o.status, getattr(o, "sku", "") or ""))

    def lookup_order_owned(self, order_id: str,
                           customer_id: str | None) -> dict | None:
        """Ownership as a single query on (order_id, customer_id): the
        row only comes back if it belongs to this customer."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM orders WHERE order_id=? AND customer_id=?",
                (str(order_id), customer_id)).fetchone()
            return dict(row) if row else None

    def order_exists(self, order_id: str) -> bool:
        with self._lock:
            return self._conn.execute(
                "SELECT 1 FROM orders WHERE order_id=?",
                (str(order_id),)).fetchone() is not None

    # -------------------------------------------------------------- cases
    def upsert_case(self, case: dict,
                    expected_version: int | None = None) -> int:
        """Insert or update a case mirror under optimistic locking.
        Returns the new version. A stale expected_version raises
        VersionConflict instead of silently overwriting."""
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT version FROM case_records WHERE case_id=?",
                (case["case_id"],)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO case_records VALUES (?,?,?,?,?,?)",
                    (case["case_id"], case["customer_id"], case["order_id"],
                     1, json.dumps(case), _now()))
                return 1
            current = row["version"]
            if expected_version is not None and expected_version != current:
                raise VersionConflict(
                    f"case {case['case_id']} at version {current}, "
                    f"caller expected {expected_version}")
            cur = conn.execute(
                "UPDATE case_records SET customer_id=?, order_id=?, "
                "version=version+1, payload_json=?, updated_at=? "
                "WHERE case_id=? AND version=?",
                (case["customer_id"], case["order_id"], json.dumps(case),
                 _now(), case["case_id"], current))
            if cur.rowcount != 1:  # lost a race between read and write
                raise VersionConflict(f"case {case['case_id']} changed")
            return current + 1

    def get_case_record(self, case_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM case_records WHERE case_id=?",
                (case_id,)).fetchone()
            if not row:
                return None
            out = json.loads(row["payload_json"])
            out["version"] = row["version"]
            return out

    # ------------------------------------------- transactional outbox
    @staticmethod
    def _insert_outbox(conn, *, aggregate_type: str, aggregate_id: str,
                       event_type: str, payload: dict,
                       dedupe_key: str | None = None) -> dict:
        """Write an outbox event on an existing transaction's
        connection. The event commits or rolls back with the state
        change it describes -- there is no window where the change
        exists without its event, or vice versa."""
        event_id = f"evt-{uuid.uuid4().hex[:16]}"
        conn.execute(
            "INSERT INTO outbox_events (event_id, aggregate_type, "
            "aggregate_id, event_type, payload_json, dedupe_key, "
            "created_at) VALUES (?,?,?,?,?,?,?)",
            (event_id, aggregate_type, aggregate_id, event_type,
             json.dumps(payload), dedupe_key, _now()))
        return {"event_id": event_id, "aggregate_type": aggregate_type,
                "aggregate_id": aggregate_id, "event_type": event_type,
                "payload": payload, "status": "pending", "attempts": 0,
                "dedupe_key": dedupe_key}

    def append_case_message(self, *, case: dict, expected_version: int,
                            message: dict,
                            event_type: str = "case.message_appended"
                            ) -> dict:
        """Transactional outbox write, all in ONE transaction:

        1. append the message to the case,
        2. write the outbox event describing it,
        3. update the case + bump its version under optimistic
           locking (`WHERE version = expected_version`).

        If the version check loses (a concurrent writer bumped the
        case first) the whole transaction rolls back: no message, no
        case change, no outbox event -- and the caller turns the
        VersionConflict into a clean 409. Replaying the same
        idempotency key + payload returns the existing append without
        a second message/event/version bump; the same key with a
        different payload is a conflict.
        """
        digest = self.payload_hash(
            {"case_id": case["case_id"], "body": message["body"],
             "role": message.get("role", "customer")})
        with self.transaction() as conn:
            idem = message.get("idempotency_key")
            if idem:
                seen = conn.execute(
                    "SELECT * FROM case_messages "
                    "WHERE idempotency_key=?", (idem,)).fetchone()
                if seen is not None:
                    if seen["payload_hash"] != digest:
                        raise IdempotencyPayloadConflict(
                            "Idempotency-Key was already used with a "
                            "different message")
                    event = conn.execute(
                        "SELECT * FROM outbox_events WHERE dedupe_key=?",
                        (f"case-message:{seen['message_id']}",)).fetchone()
                    record = conn.execute(
                        "SELECT version FROM case_records "
                        "WHERE case_id=?", (case["case_id"],)).fetchone()
                    return {"message": self._case_message_dict(seen),
                            "case_version": record["version"]
                            if record else expected_version,
                            "outbox_event": self._outbox_dict(event)
                            if event else None,
                            "duplicate": True}
            message_id = message.get("message_id") or \
                f"cmsg-{uuid.uuid4().hex[:16]}"
            conn.execute(
                "INSERT INTO case_messages (message_id, case_id, "
                "session_id, request_id, idempotency_key, payload_hash, "
                "role, body, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (message_id, case["case_id"], message.get("session_id"),
                 message.get("request_id"), idem, digest,
                 message.get("role", "customer"), message["body"],
                 _now()))
            event = self._insert_outbox(
                conn, aggregate_type="case",
                aggregate_id=case["case_id"], event_type=event_type,
                payload={"case_id": case["case_id"],
                         "message_id": message_id,
                         "request_id": message.get("request_id"),
                         "case_version": expected_version + 1},
                dedupe_key=f"case-message:{message_id}")
            updated = {**case, "version": expected_version + 1}
            cur = conn.execute(
                "UPDATE case_records SET customer_id=?, order_id=?, "
                "version=version+1, payload_json=?, updated_at=? "
                "WHERE case_id=? AND version=?",
                (case["customer_id"], case["order_id"],
                 json.dumps(updated), _now(), case["case_id"],
                 expected_version))
            if cur.rowcount != 1:
                # Optimistic-locking loser: raising here rolls back
                # the message append and the outbox event with it.
                raise VersionConflict(
                    f"case {case['case_id']} changed: caller expected "
                    f"version {expected_version}")
            row = conn.execute(
                "SELECT * FROM case_messages WHERE message_id=?",
                (message_id,)).fetchone()
            return {"message": self._case_message_dict(row),
                    "case_version": expected_version + 1,
                    "outbox_event": event, "duplicate": False}

    @staticmethod
    def _case_message_dict(row) -> dict:
        return {"message_id": row["message_id"], "case_id": row["case_id"],
                "session_id": row["session_id"],
                "request_id": row["request_id"],
                "idempotency_key": row["idempotency_key"],
                "role": row["role"], "body": row["body"],
                "created_at": row["created_at"]}

    def list_case_messages(self, case_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM case_messages WHERE case_id=? "
                "ORDER BY created_at, rowid", (case_id,)).fetchall()
            return [self._case_message_dict(r) for r in rows]

    @staticmethod
    def _outbox_dict(row) -> dict:
        return {"event_id": row["event_id"],
                "aggregate_type": row["aggregate_type"],
                "aggregate_id": row["aggregate_id"],
                "event_type": row["event_type"],
                "payload": json.loads(row["payload_json"]),
                "status": row["status"], "attempts": row["attempts"],
                "dedupe_key": row["dedupe_key"],
                "last_error": row["last_error"],
                "created_at": row["created_at"],
                "published_at": row["published_at"]}

    def list_outbox(self, status: str | None = None,
                    limit: int = 100) -> list[dict]:
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT * FROM outbox_events WHERE status=? "
                    "ORDER BY created_at, rowid LIMIT ?",
                    (status, limit)).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM outbox_events "
                    "ORDER BY created_at, rowid LIMIT ?",
                    (limit,)).fetchall()
            return [self._outbox_dict(r) for r in rows]

    def get_outbox_event(self, event_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM outbox_events WHERE event_id=?",
                (event_id,)).fetchone()
            return self._outbox_dict(row) if row else None

    def mark_outbox_published(self, event_id: str) -> bool:
        """Mark an event published. Idempotent: an already-published
        event stays published and returns False, so a relay retry
        after a crash never re-marks or resurrects it."""
        with self.transaction() as conn:
            cur = conn.execute(
                "UPDATE outbox_events SET status='published', "
                "published_at=?, last_error=NULL WHERE event_id=? "
                "AND status='pending'", (_now(), event_id))
            return cur.rowcount == 1

    def record_outbox_failure(self, event_id: str, error: str) -> dict:
        """A failed dispatch stays pending for the next relay tick,
        with the attempt counted and the error kept for inspection."""
        with self.transaction() as conn:
            conn.execute(
                "UPDATE outbox_events SET attempts=attempts+1, "
                "last_error=? WHERE event_id=? AND status='pending'",
                (error, event_id))
            row = conn.execute(
                "SELECT * FROM outbox_events WHERE event_id=?",
                (event_id,)).fetchone()
            return self._outbox_dict(row)

    def outbox_counts(self) -> dict:
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, COUNT(*) AS n FROM outbox_events "
                "GROUP BY status").fetchall()
            counts = {"pending": 0, "published": 0}
            counts.update({r["status"]: r["n"] for r in rows})
            return counts

    # ----------------------------------------------------------- messages
    @staticmethod
    def payload_hash(payload: dict) -> str:
        return hashlib.sha256(json.dumps(
            payload, sort_keys=True).encode()).hexdigest()

    def claim_message(self, *, session_id: str, idempotency_key: str,
                      request_id: str, payload: dict,
                      customer_id: str | None,
                      case_id: str | None) -> tuple[dict, bool]:
        """Atomically claim a message idempotency key.

        Returns (record, claimed). claimed=False means this exact
        message was already seen: the caller must return the existing
        result (or 409 if it is still in flight) instead of running
        the turn again. Same key + different payload is a conflict.
        """
        digest = self.payload_hash(payload)
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM message_results WHERE session_id=? "
                "AND idempotency_key=?",
                (session_id, idempotency_key)).fetchone()
            if row is not None:
                if row["payload_hash"] != digest:
                    raise IdempotencyPayloadConflict(
                        "Idempotency-Key was already used with a "
                        "different message")
                return self._message_dict(row), False
            # A request_id reused for a different message is also a
            # conflict (request_id is UNIQUE in the schema).
            clash = conn.execute(
                "SELECT payload_hash FROM message_results "
                "WHERE request_id=?", (request_id,)).fetchone()
            if clash is not None:
                raise IdempotencyPayloadConflict(
                    "X-Request-Id was already used for another message")
            conn.execute(
                "INSERT INTO message_results (session_id, idempotency_key,"
                " request_id, payload_hash, customer_id, case_id, status,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,'pending',?,?)",
                (session_id, idempotency_key, request_id, digest,
                 customer_id, case_id, _now(), _now()))
            row = conn.execute(
                "SELECT * FROM message_results WHERE request_id=?",
                (request_id,)).fetchone()
            return self._message_dict(row), True

    def complete_message(self, request_id: str, *, status: str,
                         response_text: str | None = None,
                         detail: str | None = None,
                         trace_id: str | None = None,
                         tools: list | None = None,
                         fallback: bool = False,
                         human_handoff: bool = False,
                         http_status: int = 200,
                         outbox_event: dict | None = None) -> dict | None:
        """Persist the final response/status for later retrieval.
        When `outbox_event` is given it is written in the same
        transaction (dedupe key = request id), so the persisted
        response and its event commit or roll back together."""
        with self.transaction() as conn:
            conn.execute(
                "UPDATE message_results SET status=?, response_text=?, "
                "detail=?, trace_id=?, tools_json=?, fallback=?, "
                "human_handoff=?, http_status=?, updated_at=? "
                "WHERE request_id=?",
                (status, response_text, detail, trace_id,
                 json.dumps(tools or []), int(fallback),
                 int(human_handoff), http_status, _now(), request_id))
            if outbox_event is not None and conn.execute(
                    "SELECT 1 FROM outbox_events WHERE dedupe_key=?",
                    (f"chat-message:{request_id}",)).fetchone() is None:
                self._insert_outbox(
                    conn, aggregate_type="chat_message",
                    aggregate_id=request_id,
                    event_type=outbox_event.get(
                        "event_type", "chat.message_completed"),
                    payload=outbox_event.get("payload", {}),
                    dedupe_key=f"chat-message:{request_id}")
            row = conn.execute(
                "SELECT * FROM message_results WHERE request_id=?",
                (request_id,)).fetchone()
            return self._message_dict(row) if row else None

    def set_message_status(self, request_id: str, status: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                "UPDATE message_results SET status=?, updated_at=? "
                "WHERE request_id=?", (status, _now(), request_id))

    def get_message(self, request_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM message_results WHERE request_id=?",
                (request_id,)).fetchone()
            return self._message_dict(row) if row else None

    def get_message_by_key(self, session_id: str,
                           idempotency_key: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM message_results WHERE session_id=? "
                "AND idempotency_key=?",
                (session_id, idempotency_key)).fetchone()
            return self._message_dict(row) if row else None

    @staticmethod
    def _message_dict(row) -> dict:
        return {
            "request_id": row["request_id"],
            "idempotency_key": row["idempotency_key"],
            "session_id": row["session_id"],
            "customer_id": row["customer_id"], "case_id": row["case_id"],
            "status": row["status"], "response_text": row["response_text"],
            "detail": row["detail"], "trace_id": row["trace_id"],
            "tools_used": json.loads(row["tools_json"]),
            "http_status": row["http_status"],
            "fallback": bool(row["fallback"]),
            "human_handoff": bool(row["human_handoff"]),
            "created_at": row["created_at"], "updated_at": row["updated_at"],
        }

    # ------------------------------------------------------------- memory
    def upsert_memory(self, session_id: str, fields: dict,
                      source: str) -> dict:
        """Canonical structured-memory update: one row per field,
        version bumps only when the value actually changes, and the
        source of the winning value is recorded (case ingestion /
        user message / verified order lookup)."""
        out = {}
        with self.transaction() as conn:
            for field_name, value in fields.items():
                value = str(value)
                row = conn.execute(
                    "SELECT value, version FROM memory_records WHERE "
                    "session_id=? AND field=?",
                    (session_id, field_name)).fetchone()
                if row is None:
                    conn.execute(
                        "INSERT INTO memory_records VALUES (?,?,?,1,?,?)",
                        (session_id, field_name, value, source, _now()))
                    out[field_name] = {"value": value, "version": 1,
                                       "source": source}
                elif row["value"] != value:
                    conn.execute(
                        "UPDATE memory_records SET value=?, "
                        "version=version+1, source=?, updated_at=? WHERE "
                        "session_id=? AND field=? AND version=?",
                        (value, source, _now(), session_id, field_name,
                         row["version"]))
                    out[field_name] = {"value": value,
                                       "version": row["version"] + 1,
                                       "source": source}
                else:
                    out[field_name] = {"value": value,
                                       "version": row["version"],
                                       "source": source}
        return out

    def get_memory(self, session_id: str) -> dict:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM memory_records WHERE session_id=?",
                (session_id,)).fetchall()
            return {r["field"]: {"value": r["value"],
                                 "version": r["version"],
                                 "source": r["source"],
                                 "updated_at": r["updated_at"]}
                    for r in rows}

    # ---------------------------------------------------------- workflows
    def create_workflow(self, *, case_id, customer_id, order_id, action,
                        state="pending_approval",
                        workflow_id: str | None = None) -> dict:
        workflow_id = workflow_id or f"wf-{uuid.uuid4().hex[:12]}"
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM workflows WHERE workflow_id=?",
                (workflow_id,)).fetchone()
            if existing is not None:
                return self._workflow_dict(existing)
            conn.execute(
                "INSERT INTO workflows VALUES (?,?,?,?,?,?,1,?,?,?)",
                (workflow_id, case_id, customer_id, order_id, action,
                 state, json.dumps({}), _now(), _now()))
            row = conn.execute(
                "SELECT * FROM workflows WHERE workflow_id=?",
                (workflow_id,)).fetchone()
            return self._workflow_dict(row)

    def transition_workflow(self, workflow_id: str, state: str,
                            expected_version: int | None = None,
                            payload: dict | None = None) -> dict:
        """Durable state transition under optimistic locking."""
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM workflows WHERE workflow_id=?",
                (workflow_id,)).fetchone()
            if row is None:
                raise KeyError(workflow_id)
            if expected_version is not None and \
                    expected_version != row["version"]:
                raise VersionConflict(
                    f"workflow {workflow_id} at version {row['version']}")
            merged = {**json.loads(row["payload_json"]), **(payload or {})}
            cur = conn.execute(
                "UPDATE workflows SET state=?, version=version+1, "
                "payload_json=?, updated_at=? WHERE workflow_id=? "
                "AND version=?",
                (state, json.dumps(merged), _now(), workflow_id,
                 row["version"]))
            if cur.rowcount != 1:
                raise VersionConflict(f"workflow {workflow_id} changed")
            row = conn.execute(
                "SELECT * FROM workflows WHERE workflow_id=?",
                (workflow_id,)).fetchone()
            return self._workflow_dict(row)

    def get_workflow(self, workflow_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM workflows WHERE workflow_id=?",
                (workflow_id,)).fetchone()
            return self._workflow_dict(row) if row else None

    def workflows_for_case(self, case_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM workflows WHERE case_id=? "
                "ORDER BY created_at", (case_id,)).fetchall()
            return [self._workflow_dict(r) for r in rows]

    @staticmethod
    def _workflow_dict(row) -> dict:
        return {"workflow_id": row["workflow_id"], "case_id": row["case_id"],
                "customer_id": row["customer_id"],
                "order_id": row["order_id"], "action": row["action"],
                "state": row["state"], "version": row["version"],
                "payload": json.loads(row["payload_json"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"]}

    # --------------------------------------------------------------- jobs
    def enqueue_job(self, *, kind: str, idempotency_key: str,
                    payload: dict, workflow_id: str | None = None,
                    max_attempts: int = 3) -> tuple[dict, bool]:
        """Idempotent enqueue: same key returns the existing job, so a
        retried approval/resume never creates a second execution."""
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE idempotency_key=?",
                (idempotency_key,)).fetchone()
            if row is not None:
                return self._job_dict(row), False
            job_id = f"job-{uuid.uuid4().hex[:12]}"
            conn.execute(
                "INSERT INTO jobs (job_id, workflow_id, kind, "
                "idempotency_key, payload_json, max_attempts, created_at, "
                "updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (job_id, workflow_id, kind, idempotency_key,
                 json.dumps(payload), max_attempts, _now(), _now()))
            row = conn.execute("SELECT * FROM jobs WHERE job_id=?",
                               (job_id,)).fetchone()
            return self._job_dict(row), True

    def _next_fencing_token(self, conn) -> int:
        """Next monotonic fencing token (Postgres: a SEQUENCE;
        Redis-coordinated workers: INCR). Tokens only ever increase,
        so a later lease always fences out every earlier holder."""
        conn.execute("UPDATE fencing_sequence SET value=value+1 "
                     "WHERE id=1")
        return conn.execute(
            "SELECT value FROM fencing_sequence WHERE id=1"
        ).fetchone()["value"]

    def claim_due_jobs(self, limit: int = 10,
                       now: float | None = None,
                       worker_id: str | None = None,
                       lease_s: float = 30.0) -> list[dict]:
        """Claim due jobs under a lease with a fencing token.

        Claims queued jobs that are due, plus running jobs whose
        lease has expired (their worker crashed or stalled -- a
        resumed worker takes over). Every claim takes the next
        monotonic fencing token and stamps lease owner/expiry, in one
        transaction. Postgres equivalent: FOR UPDATE SKIP LOCKED +
        sequence. The token must be presented to complete/fail the
        job and is checked before the side effect, so the previous
        holder can no longer commit over the resumed worker.
        """
        now = time.time() if now is None else now
        worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        claimed = []
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE (status='queued' "
                "AND next_attempt_at<=?) OR (status='running' "
                "AND lease_expires_at<=?) "
                "ORDER BY created_at LIMIT ?",
                (now, now, limit)).fetchall()
            for row in rows:
                token = self._next_fencing_token(conn)
                cur = conn.execute(
                    "UPDATE jobs SET status='running', "
                    "attempts=attempts+1, fencing_token=?, "
                    "lease_owner=?, lease_expires_at=?, updated_at=? "
                    "WHERE job_id=? AND fencing_token=?",
                    (token, worker_id, now + lease_s, _now(),
                     row["job_id"], row["fencing_token"]))
                if cur.rowcount != 1:
                    continue  # another claim won; skip, do not double-run
                claimed.append(self._job_dict(conn.execute(
                    "SELECT * FROM jobs WHERE job_id=?",
                    (row["job_id"],)).fetchone()))
        return claimed

    def assert_fencing_token(self, job_id: str,
                             fencing_token: int) -> dict:
        """Side-effect guard: raise FencingTokenError unless this
        token is still the job's current lease token. Workers call
        this immediately before the external side effect, and the
        completion commit is guarded by the same token."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            if row["fencing_token"] != fencing_token or \
                    row["status"] != "running":
                raise FencingTokenError(
                    f"stale worker for job {job_id}: fencing token "
                    f"{fencing_token} is no longer current "
                    f"(current {row['fencing_token']}, "
                    f"status {row['status']})")
            return self._job_dict(row)

    def complete_job(self, job_id: str, result: dict,
                     fencing_token: int | None = None) -> dict:
        """Commit success, guarded by the fencing token when given:
        a stale worker's completion is refused and cannot overwrite
        the resumed worker's result."""
        with self.transaction() as conn:
            if fencing_token is None:
                cur = conn.execute(
                    "UPDATE jobs SET status='succeeded', result_json=?, "
                    "last_error=NULL, lease_expires_at=0, updated_at=? "
                    "WHERE job_id=?",
                    (json.dumps(result), _now(), job_id))
            else:
                cur = conn.execute(
                    "UPDATE jobs SET status='succeeded', result_json=?, "
                    "last_error=NULL, lease_expires_at=0, updated_at=? "
                    "WHERE job_id=? AND fencing_token=? "
                    "AND status='running'",
                    (json.dumps(result), _now(), job_id, fencing_token))
            if cur.rowcount != 1:
                raise FencingTokenError(
                    f"stale worker cannot complete job {job_id}: "
                    f"fencing token {fencing_token} is not current")
            return self._job_dict(conn.execute(
                "SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone())

    def fail_job(self, job_id: str, error: str,
                 backoff_s: float,
                 fencing_token: int | None = None) -> dict:
        """Retry with backoff, or dead-letter once attempts are spent.
        The job row (and its error) survives for inspection/resume.
        Guarded by the fencing token when given: a stale worker
        cannot fail/requeue a job a resumed worker now owns."""
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id=?",
                               (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            if fencing_token is not None and (
                    row["fencing_token"] != fencing_token
                    or row["status"] != "running"):
                raise FencingTokenError(
                    f"stale worker cannot fail job {job_id}: fencing "
                    f"token {fencing_token} is not current")
            if row["attempts"] >= row["max_attempts"]:
                status, next_at = "dead_letter", row["next_attempt_at"]
            else:
                status = "queued"
                next_at = time.time() + backoff_s
            conn.execute(
                "UPDATE jobs SET status=?, next_attempt_at=?, "
                "last_error=?, lease_expires_at=0, updated_at=? "
                "WHERE job_id=?",
                (status, next_at, error, _now(), job_id))
            return self._job_dict(conn.execute(
                "SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone())

    def requeue_job(self, job_id: str) -> dict:
        """Resume a dead-lettered/failed job. A succeeded job is
        returned as-is -- resume never repeats a finished side effect.
        Requeueing takes a fresh fencing token, fencing out any
        worker still holding the old lease."""
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id=?",
                               (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            if row["status"] == "succeeded":
                return self._job_dict(row)
            token = self._next_fencing_token(conn)
            conn.execute(
                "UPDATE jobs SET status='queued', attempts=0, "
                "next_attempt_at=0, fencing_token=?, lease_owner=NULL, "
                "lease_expires_at=0, updated_at=? WHERE job_id=?",
                (token, _now(), job_id))
            return self._job_dict(conn.execute(
                "SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone())

    def get_job(self, job_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            return self._job_dict(row) if row else None

    def list_jobs(self, status: str | None = None) -> list[dict]:
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT * FROM jobs WHERE status=? ORDER BY created_at",
                    (status,)).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM jobs ORDER BY created_at").fetchall()
            return [self._job_dict(r) for r in rows]

    @staticmethod
    def _job_dict(row) -> dict:
        return {"job_id": row["job_id"], "workflow_id": row["workflow_id"],
                "kind": row["kind"],
                "idempotency_key": row["idempotency_key"],
                "payload": json.loads(row["payload_json"]),
                "status": row["status"], "attempts": row["attempts"],
                "max_attempts": row["max_attempts"],
                "next_attempt_at": row["next_attempt_at"],
                "fencing_token": row["fencing_token"],
                "lease_owner": row["lease_owner"],
                "lease_expires_at": row["lease_expires_at"],
                "last_error": row["last_error"],
                "result": json.loads(row["result_json"])
                if row["result_json"] else None,
                "created_at": row["created_at"],
                "updated_at": row["updated_at"]}

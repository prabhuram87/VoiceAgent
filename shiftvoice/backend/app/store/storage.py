"""Storage abstraction supporting SQLite (demo) and Cloud SQL PostgreSQL (multi-instance)."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional, Protocol, runtime_checkable

from backend.app.config import Settings, get_settings
from backend.app.store.db import get_connection, init_db, utc_now_iso

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


@runtime_checkable
class StorageBackend(Protocol):
    """Durable state interface across SQLite and PostgreSQL backends."""

    backend_name: str

    def init_schema(self) -> None: ...
    def ping(self) -> bool: ...
    def upsert_session(
        self,
        session_id: str,
        owner_principal: str,
        phase: str = "IDLE",
        listener_lang: str = "hi-en",
        pending_id: Optional[str] = None,
        ttl_seconds: int = 3600,
    ) -> dict[str, Any]: ...
    def get_session(self, session_id: str, now: Optional[float] = None) -> Optional[dict[str, Any]]: ...
    def expire_stale_sessions(self, now: Optional[float] = None) -> int: ...
    def consume_ws_nonce(self, nonce: str, principal: str, expires_at: float) -> bool: ...
    def claim_pending_action(
        self,
        pending_id: str,
        session_id: str,
        now: float,
        lease_seconds: float,
    ) -> bool: ...
    def claim_outbox_rows(
        self,
        limit: int,
        now: float,
        worker_id: str,
        lease_seconds: float,
    ) -> list[dict[str, Any]]: ...


class SQLiteStorageBackend:
    """SQLite WAL storage backend for controlled single-instance demos."""

    backend_name = "sqlite"

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = db_path

    def init_schema(self) -> None:
        init_db(self.db_path)

    def ping(self) -> bool:
        conn = get_connection(self.db_path)
        try:
            conn.execute("SELECT 1").fetchone()
            return True
        finally:
            conn.close()

    def _ensure_sessions_table(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                owner_principal TEXT NOT NULL,
                phase TEXT NOT NULL DEFAULT 'IDLE',
                listener_lang TEXT NOT NULL DEFAULT 'hi-en',
                pending_id TEXT,
                updated_at REAL NOT NULL,
                expires_at REAL NOT NULL
            )
            """
        )

    def upsert_session(
        self,
        session_id: str,
        owner_principal: str,
        phase: str = "IDLE",
        listener_lang: str = "hi-en",
        pending_id: Optional[str] = None,
        ttl_seconds: int = 3600,
    ) -> dict[str, Any]:
        now_ts = time.time()
        exp_ts = now_ts + float(ttl_seconds)
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._ensure_sessions_table(conn)
            conn.execute(
                """
                INSERT INTO sessions (session_id, owner_principal, phase, listener_lang, pending_id, updated_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    owner_principal = excluded.owner_principal,
                    phase = excluded.phase,
                    listener_lang = excluded.listener_lang,
                    pending_id = COALESCE(excluded.pending_id, sessions.pending_id),
                    updated_at = excluded.updated_at,
                    expires_at = excluded.expires_at
                """,
                (session_id, owner_principal, phase, listener_lang, pending_id, now_ts, exp_ts),
            )
            conn.commit()
            return {
                "session_id": session_id,
                "owner_principal": owner_principal,
                "phase": phase,
                "listener_lang": listener_lang,
                "pending_id": pending_id,
                "updated_at": now_ts,
                "expires_at": exp_ts,
            }
        finally:
            conn.close()

    def get_session(self, session_id: str, now: Optional[float] = None) -> Optional[dict[str, Any]]:
        check_ts = time.time() if now is None else float(now)
        conn = get_connection(self.db_path)
        try:
            self._ensure_sessions_table(conn)
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ? AND expires_at >= ?",
                (session_id, check_ts),
            ).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def expire_stale_sessions(self, now: Optional[float] = None) -> int:
        check_ts = time.time() if now is None else float(now)
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._ensure_sessions_table(conn)
            cur = conn.execute("DELETE FROM sessions WHERE expires_at < ?", (check_ts,))
            conn.commit()
            return int(cur.rowcount or 0)
        finally:
            conn.close()

    def consume_ws_nonce(self, nonce: str, principal: str, expires_at: float) -> bool:
        now_ts = time.time()
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ws_used_nonces (
                    nonce TEXT PRIMARY KEY,
                    principal TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    used_at REAL NOT NULL
                )
                """
            )
            conn.execute("DELETE FROM ws_used_nonces WHERE expires_at < ?", (now_ts,))
            try:
                conn.execute(
                    "INSERT INTO ws_used_nonces (nonce, principal, expires_at, used_at) VALUES (?, ?, ?, ?)",
                    (nonce, principal, expires_at, now_ts),
                )
                conn.commit()
                return True
            except sqlite3.IntegrityError:
                conn.rollback()
                return False
        finally:
            conn.close()

    def claim_pending_action(
        self,
        pending_id: str,
        session_id: str,
        now: float,
        lease_seconds: float,
    ) -> bool:
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                """
                UPDATE pending_actions
                SET status = 'PROCESSING',
                    processing_started_at = ?,
                    lease_expires_at = ?,
                    attempt_count = COALESCE(attempt_count, 0) + 1
                WHERE pending_id = ? AND session_id = ? AND status = 'PENDING' AND expires_at >= ?
                """,
                (now, now + lease_seconds, pending_id, session_id, now),
            )
            conn.commit()
            return cur.rowcount == 1
        finally:
            conn.close()

    def claim_outbox_rows(
        self,
        limit: int,
        now: float,
        worker_id: str,
        lease_seconds: float,
    ) -> list[dict[str, Any]]:
        from backend.app.cmms.outbox import ensure_outbox_table, process_outbox_once

        ensure_outbox_table(self.db_path)
        conn = get_connection(self.db_path)
        now_iso = utc_now_iso()
        lease_exp = now + lease_seconds
        claimed: list[dict[str, Any]] = []
        try:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                """
                SELECT outbox_id FROM cmms_outbox
                WHERE status = 'SYNC_PENDING'
                   OR (status = 'RETRY_PENDING' AND (next_retry_at IS NULL OR next_retry_at <= ?))
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (now, int(limit)),
            ).fetchall()
            for r in rows:
                cur = conn.execute(
                    """
                    UPDATE cmms_outbox
                    SET status = 'SYNCING', claimed_at = ?, lease_expires_at = ?, worker_id = ?,
                        attempt_count = COALESCE(attempt_count, 0) + 1, updated_at = ?
                    WHERE outbox_id = ?
                      AND (status = 'SYNC_PENDING' OR (status = 'RETRY_PENDING' AND (next_retry_at IS NULL OR next_retry_at <= ?)))
                    """,
                    (now, lease_exp, worker_id, now_iso, r["outbox_id"], now),
                )
                if cur.rowcount == 1:
                    row = conn.execute("SELECT * FROM cmms_outbox WHERE outbox_id = ?", (r["outbox_id"],)).fetchone()
                    if row is not None:
                        claimed.append(dict(row))
            conn.commit()
            return claimed
        finally:
            conn.close()


class PostgresStorageBackend:
    """PostgreSQL / Cloud SQL storage backend using row-level locking (FOR UPDATE SKIP LOCKED)."""

    backend_name = "postgres"

    def __init__(self, database_url: str) -> None:
        if not database_url.strip():
            raise ValueError("DATABASE_URL is required for PostgresStorageBackend.")
        self.database_url = database_url

    def _connect(self) -> Any:
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError(
                "psycopg is not installed. Install requirements-postgres.txt to use STORAGE_BACKEND=postgres."
            ) from exc
        return psycopg.connect(self.database_url, row_factory=dict_row)

    def init_schema(self) -> None:
        migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"
                )
                for mf in migration_files:
                    version = mf.stem
                    cur.execute("SELECT 1 FROM schema_migrations WHERE version = %s", (version,))
                    if cur.fetchone() is None:
                        cur.execute(mf.read_text(encoding="utf-8"))
                        cur.execute("INSERT INTO schema_migrations (version) VALUES (%s) ON CONFLICT DO NOTHING", (version,))
            conn.commit()

    def ping(self) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                return cur.fetchone() is not None

    def upsert_session(
        self,
        session_id: str,
        owner_principal: str,
        phase: str = "IDLE",
        listener_lang: str = "hi-en",
        pending_id: Optional[str] = None,
        ttl_seconds: int = 3600,
    ) -> dict[str, Any]:
        now_ts = time.time()
        exp_ts = now_ts + float(ttl_seconds)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO sessions (session_id, owner_principal, phase, listener_lang, pending_id, updated_at, expires_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (session_id) DO UPDATE SET
                        owner_principal = EXCLUDED.owner_principal,
                        phase = EXCLUDED.phase,
                        listener_lang = EXCLUDED.listener_lang,
                        pending_id = COALESCE(EXCLUDED.pending_id, sessions.pending_id),
                        updated_at = EXCLUDED.updated_at,
                        expires_at = EXCLUDED.expires_at
                    """,
                    (session_id, owner_principal, phase, listener_lang, pending_id, now_ts, exp_ts),
                )
            conn.commit()
        return {
            "session_id": session_id,
            "owner_principal": owner_principal,
            "phase": phase,
            "listener_lang": listener_lang,
            "pending_id": pending_id,
            "updated_at": now_ts,
            "expires_at": exp_ts,
        }

    def get_session(self, session_id: str, now: Optional[float] = None) -> Optional[dict[str, Any]]:
        check_ts = time.time() if now is None else float(now)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM sessions WHERE session_id = %s AND expires_at >= %s",
                    (session_id, check_ts),
                )
                row = cur.fetchone()
                return dict(row) if row is not None else None

    def expire_stale_sessions(self, now: Optional[float] = None) -> int:
        check_ts = time.time() if now is None else float(now)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM sessions WHERE expires_at < %s", (check_ts,))
                count = int(cur.rowcount or 0)
            conn.commit()
            return count

    def consume_ws_nonce(self, nonce: str, principal: str, expires_at: float) -> bool:
        now_ts = time.time()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM ws_used_nonces WHERE expires_at < %s", (now_ts,))
                cur.execute(
                    """
                    INSERT INTO ws_used_nonces (nonce, principal, expires_at, used_at)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (nonce) DO NOTHING
                    """,
                    (nonce, principal, expires_at, now_ts),
                )
                inserted = cur.rowcount == 1
            conn.commit()
            return inserted

    def claim_pending_action(
        self,
        pending_id: str,
        session_id: str,
        now: float,
        lease_seconds: float,
    ) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE pending_actions
                    SET status = 'PROCESSING',
                        processing_started_at = %s,
                        lease_expires_at = %s,
                        attempt_count = COALESCE(attempt_count, 0) + 1
                    WHERE pending_id = %s AND session_id = %s AND status = 'PENDING' AND expires_at >= %s
                    """,
                    (now, now + lease_seconds, pending_id, session_id, now),
                )
                claimed = cur.rowcount == 1
            conn.commit()
            return claimed

    def claim_outbox_rows(
        self,
        limit: int,
        now: float,
        worker_id: str,
        lease_seconds: float,
    ) -> list[dict[str, Any]]:
        now_iso = utc_now_iso()
        lease_exp = now + lease_seconds
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    WITH due AS (
                        SELECT outbox_id
                        FROM cmms_outbox
                        WHERE status = 'SYNC_PENDING'
                           OR (status = 'RETRY_PENDING' AND (next_retry_at IS NULL OR next_retry_at <= %s))
                        ORDER BY created_at ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT %s
                    )
                    UPDATE cmms_outbox AS o
                    SET status = 'SYNCING',
                        claimed_at = %s,
                        lease_expires_at = %s,
                        worker_id = %s,
                        attempt_count = COALESCE(o.attempt_count, 0) + 1,
                        updated_at = %s
                    FROM due
                    WHERE o.outbox_id = due.outbox_id
                    RETURNING o.*
                    """,
                    (now, int(limit), now, lease_exp, worker_id, now_iso),
                )
                rows = [dict(r) for r in cur.fetchall()]
            conn.commit()
            return rows


def get_storage_backend(settings: Optional[Settings] = None) -> StorageBackend:
    """Instantiate the configured storage backend ('sqlite' or 'postgres')."""
    s = settings or get_settings()
    kind = s.storage_backend.strip().lower()
    if kind == "sqlite":
        return SQLiteStorageBackend()
    if kind == "postgres":
        return PostgresStorageBackend(s.database_url)
    raise ValueError(f"Unsupported storage_backend '{s.storage_backend}'. Must be 'sqlite' or 'postgres'.")

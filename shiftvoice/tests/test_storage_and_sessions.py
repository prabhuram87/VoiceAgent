"""Tests for StorageBackend abstraction, SQLite/PostgreSQL migrations, and durable sessions."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend.app.config import Settings
from backend.app.main import _assert_session_owner, _session_owners
from backend.app.store.storage import (
    MIGRATIONS_DIR,
    PostgresStorageBackend,
    SQLiteStorageBackend,
    get_storage_backend,
)


def test_sqlite_storage_backend_sessions_nonces_and_claims(tmp_path: Path):
    db_path = tmp_path / "storage.db"
    backend = SQLiteStorageBackend(db_path=db_path)
    backend.init_schema()
    assert backend.ping() is True

    now = time.time()
    sess = backend.upsert_session("sess-1", "alice", phase="QUERY", listener_lang="hi-en", ttl_seconds=60)
    assert sess["owner_principal"] == "alice"
    loaded = backend.get_session("sess-1", now=now)
    assert loaded is not None
    assert loaded["owner_principal"] == "alice"
    assert loaded["phase"] == "QUERY"

    # Stale session expiry
    assert backend.get_session("sess-1", now=now + 120) is None
    assert backend.expire_stale_sessions(now=now + 120) == 1

    # Single-use WS nonce
    assert backend.consume_ws_nonce("nonce-abc", "alice", now + 30) is True
    assert backend.consume_ws_nonce("nonce-abc", "alice", now + 30) is False


def test_postgres_migration_sql_is_valid_and_free_of_sqlite_syntax():
    mig = MIGRATIONS_DIR / "0001_initial.sql"
    assert mig.exists()
    sql = mig.read_text(encoding="utf-8")
    for required_table in (
        "schema_migrations",
        "sessions",
        "pending_actions",
        "cmms_outbox",
        "ws_used_nonces",
        "audit_log",
        "work_orders",
        "handovers",
        "knowledge_entries",
    ):
        assert f"CREATE TABLE IF NOT EXISTS {required_table}" in sql

    assert "AUTOINCREMENT" not in sql.upper()
    assert "INSERT OR IGNORE" not in sql.upper()
    assert "INSERT OR REPLACE" not in sql.upper()

    with pytest.raises(ValueError, match="DATABASE_URL"):
        PostgresStorageBackend("")

    assert isinstance(get_storage_backend(Settings(storage_backend="sqlite")), SQLiteStorageBackend)


def test_durable_session_ownership_survives_in_memory_cache_clear():
    backend = get_storage_backend()
    backend.init_schema()
    backend.upsert_session("sess-durable-99", "operator-a", phase="CONFIRM", ttl_seconds=120)
    _session_owners.clear()

    # Same principal allowed even though _session_owners is empty
    _assert_session_owner("sess-durable-99", "operator-a")

    # Different principal blocked (403)
    with pytest.raises(HTTPException) as exc:
        _assert_session_owner("sess-durable-99", "operator-b")
    assert exc.value.status_code == 403


@pytest.mark.skipif(not os.getenv("POSTGRES_TEST_URL"), reason="POSTGRES_TEST_URL not configured")
def test_postgres_storage_backend_live_integration():
    pg = PostgresStorageBackend(os.environ["POSTGRES_TEST_URL"])
    pg.init_schema()
    assert pg.ping() is True
    now = time.time()
    pg.upsert_session("pg-sess-1", "alice", phase="QUERY", ttl_seconds=60)
    loaded = pg.get_session("pg-sess-1", now=now)
    assert loaded is not None and loaded["owner_principal"] == "alice"
    assert pg.consume_ws_nonce("pg-nonce-1", "alice", now + 30) is True
    assert pg.consume_ws_nonce("pg-nonce-1", "alice", now + 30) is False

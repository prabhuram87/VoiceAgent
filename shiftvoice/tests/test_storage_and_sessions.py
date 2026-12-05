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


def test_pgvector_migration_sql_and_reconnect_cross_owner_rejected(monkeypatch):
    pgv_sql = (MIGRATIONS_DIR / "0002_pgvector.sql").read_text(encoding="utf-8")
    assert "CREATE EXTENSION IF NOT EXISTS vector" in pgv_sql
    assert "CREATE TABLE IF NOT EXISTS knowledge_vectors" in pgv_sql
    assert "embedding vector NOT NULL" in pgv_sql

    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    from backend.app.auth import issue_ws_ticket
    from backend.app.config import get_settings
    from backend.app.main import app

    settings = get_settings()
    monkeypatch.setattr(settings, "demo_access_token", "tok-reconnect")
    monkeypatch.setattr(settings, "ws_ticket_secret", "sec-reconnect")
    backend = get_storage_backend()
    backend.init_schema()
    backend.upsert_session("sess-recon-1", "principal-a", phase="CONFIRM", listener_lang="en", ttl_seconds=120)

    ticket_b, _ = issue_ws_ticket("principal-b", settings=settings)
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(f"/ws/voice?session_id=sess-recon-1&ticket={ticket_b}"):
                pass


@pytest.mark.skipif(not os.getenv("POSTGRES_TEST_URL"), reason="POSTGRES_TEST_URL not configured")
def test_postgres_storage_backend_live_integration():
    from concurrent.futures import ThreadPoolExecutor
    from backend.app.rag.pgvector_search import PostgresPgvectorSearch
    from backend.app.store.seed import DATA_DIR

    pg = PostgresStorageBackend(os.environ["POSTGRES_TEST_URL"])
    pg.init_schema()
    pg.init_schema()  # Repeated migration idempotency
    assert pg.ping() is True
    readiness = pg.check_readiness()
    assert all(readiness.values())

    import json
    eq_items = json.loads((DATA_DIR / "equipment.json").read_text(encoding="utf-8"))
    sp_items = json.loads((DATA_DIR / "stock.json").read_text(encoding="utf-8"))
    hd_items = [json.loads(ln) for ln in (DATA_DIR / "handovers.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    pg.seed_reference_data(eq_items, sp_items, hd_items, force=True)

    assert pg.equipment_exists("MTR-L3-014") is True
    assert pg.get_spare_stock("SEN-LBL-OPT")["found"] is True
    assert pg.get_floor_state()["equipment"]
    assert pg.get_briefing_items()["count"] >= 1

    # Idempotent work order + conflict check
    wo1 = pg.insert_work_order("WO-PG-1", "MTR-L3-014", "Check belt", "medium", "2026-12-04 14:00")
    assert wo1["wo_id"] == "WO-PG-1"
    wo2 = pg.insert_work_order("WO-PG-1", "MTR-L3-014", "Check belt", "medium", "2026-12-04 14:00")
    assert wo2["deduplicated"] is True
    with pytest.raises(ValueError, match="conflicting"):
        pg.insert_work_order("WO-PG-1", "MTR-L3-014", "Different", "high", "2026-12-04 14:00")

    # Concurrent ActionGuard claim on PostgreSQL
    now = time.time()
    pg.propose_pending_action(
        pending_id="act-pg-1",
        session_id="pg-sess-conc",
        tool_name="create_work_order",
        args_json='{"equipment_id":"MTR-L3-014"}',
        args_hash="h1",
        readback="rb",
        created_at=now,
        expires_at=now + 120,
        idempotency_key="idem-pg-1",
        max_actions_per_session=10,
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(
            pg.claim_pending_action_for_confirm,
            pending_id="act-pg-1", session_id="pg-sess-conc", now=now,
            lease_seconds=30.0, max_actions_per_session=10, user_confirmed=True,
            expected_hash=None, mem_expires_at=None, compute_hash_fn=lambda t, a: "h1",
        )
        f2 = pool.submit(
            pg.claim_pending_action_for_confirm,
            pending_id="act-pg-1", session_id="pg-sess-conc", now=now,
            lease_seconds=30.0, max_actions_per_session=10, user_confirmed=True,
            expected_hash=None, mem_expires_at=None, compute_hash_fn=lambda t, a: "h1",
        )
        outcomes = sorted([f1.result()[0], f2.result()[0]])
    assert outcomes.count("claimed") == 1

    # pgvector integration
    pgv = PostgresPgvectorSearch(os.environ["POSTGRES_TEST_URL"])
    assert pgv.check_ready() is True
    hits = pgv.search("MTR-L3-014 vibration limit torque spec", top_k=3)
    assert any(h["source"] == "MTR-01.md" and h["section"] == "S1.2" for h in hits)
    pgv.add_entry("KB-PG1", "MTR-L3-014", "Overheat", "Dust", "Clean intake", "HND-1")
    kb_hits = pgv.search("KB-PG1 Clean intake", top_k=3)
    assert any(h["section"] == "KB-PG1" for h in kb_hits)

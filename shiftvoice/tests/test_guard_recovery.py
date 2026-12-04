"""Tests for ActionGuard stale lease reconciliation, recovery, startup lifespan, and migrations."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import threading
import time

from fastapi.testclient import TestClient
import pytest

from backend.app.guard import ActionGuard
from backend.app.main import app
from backend.app.store.db import get_connection
from backend.app.store.seed import seed_database


@pytest.fixture(autouse=True)
def _seed():
    seed_database(force=True)


def _insert_processing_action(
    guard: ActionGuard,
    session_id: str,
    lease_expires_at: float,
    attempt_count: int = 1,
) -> str:
    prop = guard.propose_action(
        session_id,
        "create_work_order",
        {
            "equipment_id": "MTR-L3-014",
            "summary": "Inspect bearing vibration",
            "priority": "high",
            "due": "2026-12-04 08:00",
        },
    )
    assert prop["accepted"] is True
    pending_id = prop["pending_id"]
    now = time.time()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            UPDATE pending_actions
            SET status = 'PROCESSING',
                processing_started_at = ?,
                lease_expires_at = ?,
                attempt_count = ?
            WHERE pending_id = ?
            """,
            (now - 60.0, lease_expires_at, attempt_count, pending_id),
        )
        conn.execute(
            """
            INSERT INTO session_action_counts (session_id, action_count)
            VALUES (?, 1)
            ON CONFLICT(session_id) DO UPDATE SET action_count = action_count + 1
            """,
            (session_id,),
        )
        conn.commit()
    finally:
        conn.close()
    return pending_id


def test_reconcile_stale_actions_detects_expired_and_is_idempotent():
    guard = ActionGuard()
    now = time.time()
    stale_id = _insert_processing_action(guard, "s-reconcile", lease_expires_at=now - 10.0)
    active_id = _insert_processing_action(guard, "s-reconcile", lease_expires_at=now + 60.0)

    reconciled = guard.reconcile_stale_actions(now=now)
    assert len(reconciled) == 1
    assert reconciled[0]["pending_id"] == stale_id
    assert reconciled[0]["session_id"] == "s-reconcile"

    stale_state = guard.get_action_status(stale_id)
    active_state = guard.get_action_status(active_id)
    assert stale_state is not None and stale_state["status"] == "FAILED"
    assert active_state is not None and active_state["status"] == "PROCESSING"

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT action_count FROM session_action_counts WHERE session_id = ?",
            ("s-reconcile",),
        ).fetchone()
        assert row is not None and int(row["action_count"]) == 1
    finally:
        conn.close()

    # Repeated call is a no-op and does not double-decrement session_action_counts.
    second = guard.reconcile_stale_actions(now=now + 1.0)
    assert second == []
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT action_count FROM session_action_counts WHERE session_id = ?",
            ("s-reconcile",),
        ).fetchone()
        assert row is not None and int(row["action_count"]) == 1
    finally:
        conn.close()


def test_startup_lifespan_reconciles_stale_actions_and_new_guard_recovers(caplog):
    crashed_guard = ActionGuard()
    stale_id = _insert_processing_action(
        crashed_guard,
        "s-restart",
        lease_expires_at=time.time() - 30.0,
        attempt_count=1,
    )
    original_status = crashed_guard.get_action_status(stale_id)
    assert original_status is not None
    original_idem_key = original_status["idempotency_key"]

    with caplog.at_level(logging.WARNING, logger="shiftvoice.main"):
        with TestClient(app) as client:
            health = client.get("/health")
            assert health.status_code == 200

    assert any(stale_id in rec.message for rec in caplog.records)

    fresh_guard = ActionGuard()
    after_startup = fresh_guard.get_action_status(stale_id)
    assert after_startup is not None
    assert after_startup["status"] == "FAILED"

    seen_keys: list[str] = []

    def executor(tool_name: str, args: dict, idempotency_key: str) -> dict:
        seen_keys.append(idempotency_key)
        return {"wo_id": "WO-RECOVERED"}

    recovered = fresh_guard.recover_failed_action("s-restart", stale_id, executor=executor)
    assert recovered["executed"] is True
    assert recovered["recovered"] is True
    assert recovered["result"] == {"wo_id": "WO-RECOVERED"}
    assert seen_keys == [original_idem_key]

    final_state = fresh_guard.get_action_status(stale_id)
    assert final_state is not None
    assert final_state["status"] == "COMPLETED"
    assert final_state["attempt_count"] == 2


def test_concurrent_recover_failed_action_runs_at_most_once():
    setup_guard = ActionGuard()
    stale_id = _insert_processing_action(
        setup_guard,
        "s-conc-rec",
        lease_expires_at=time.time() - 5.0,
        attempt_count=1,
    )
    assert len(setup_guard.reconcile_stale_actions()) == 1

    workers = 8
    barrier = threading.Barrier(workers)
    exec_count = 0
    exec_lock = threading.Lock()

    def slow_executor(tool_name: str, args: dict, idempotency_key: str) -> dict:
        nonlocal exec_count
        time.sleep(0.03)
        with exec_lock:
            exec_count += 1
        return {"wo_id": "WO-CONC-REC"}

    def attempt() -> dict:
        # Separate ActionGuard instances exercise SQLite BEGIN IMMEDIATE atomicity across callers.
        worker_guard = ActionGuard()
        barrier.wait()
        return worker_guard.recover_failed_action("s-conc-rec", stale_id, executor=slow_executor)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda _: attempt(), range(workers)))

    assert exec_count == 1
    assert sum(1 for r in results if r.get("executed") is True) == 1
    assert sum(1 for r in results if r.get("executed") is False) == workers - 1

    final_state = setup_guard.get_action_status(stale_id)
    assert final_state is not None
    assert final_state["status"] == "COMPLETED"
    assert final_state["attempt_count"] == 2


def test_legacy_pending_actions_table_migrates_via_alter_table():
    now = time.time()
    conn = get_connection()
    try:
        conn.execute("DROP TABLE IF EXISTS pending_actions")
        conn.execute(
            """
            CREATE TABLE pending_actions (
                pending_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                args_json TEXT NOT NULL,
                args_hash TEXT NOT NULL,
                readback TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO pending_actions
            (pending_id, session_id, tool_name, args_json, args_hash, readback, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "act-legacy01",
                "s-legacy",
                "flag_safety_issue",
                '{"description": "Oil spill", "equipment_id": "SEN-L3-019"}',
                "legacy-hash",
                "Flag safety notice",
                now,
                now + 120.0,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    guard = ActionGuard()
    reconciled = guard.reconcile_stale_actions(now=now)
    assert reconciled == []

    conn = get_connection()
    try:
        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(pending_actions)").fetchall()
        }
    finally:
        conn.close()

    expected_cols = {
        "status",
        "processing_started_at",
        "lease_expires_at",
        "completed_at",
        "attempt_count",
        "idempotency_key",
        "result_json",
        "error_text",
    }
    assert expected_cols.issubset(cols)

    status = guard.get_action_status("act-legacy01")
    assert status is not None
    assert status["status"] == "PENDING"
    assert status["attempt_count"] == 0

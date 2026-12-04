"""Multiprocessing concurrency, crash-recovery, and guardrail tests for ActionGuard."""

from __future__ import annotations

import multiprocessing
import os
import time
from pathlib import Path
from typing import Any

import pytest

from backend.app.config import get_settings
from backend.app.guard import ActionGuard
from backend.app.store.db import get_connection
from backend.app.store.seed import seed_database
from backend.app.tools.registry import execute_write_tool


def _configure_child_env(db_path: str, env_overrides: dict[str, str] | None = None) -> None:
    os.environ["DB_PATH"] = db_path
    if env_overrides:
        for key, value in env_overrides.items():
            os.environ[key] = value
    get_settings.cache_clear()


def _worker_concurrent_confirm(
    db_path: str,
    session_id: str,
    pending_id: str,
    barrier: Any,
    result_queue: Any,
) -> None:
    _configure_child_env(db_path)
    guard = ActionGuard()
    barrier.wait(timeout=10)
    res = guard.confirm_action(
        session_id=session_id,
        pending_id=pending_id,
        user_confirmed=True,
        executor=execute_write_tool,
    )
    result_queue.put(res)


def _worker_crash_before_execution(
    db_path: str,
    session_id: str,
    pending_id: str,
    marker_path: str,
) -> None:
    _configure_child_env(db_path)
    guard = ActionGuard()

    def _crash_executor(tool_name: str, args: dict[str, Any], idempotency_key: str | None = None) -> dict[str, Any]:
        Path(marker_path).write_text(f"claimed:{tool_name}:{idempotency_key}", encoding="utf-8")
        os._exit(1)

    guard.confirm_action(
        session_id=session_id,
        pending_id=pending_id,
        user_confirmed=True,
        executor=_crash_executor,
    )


def _worker_crash_after_execution(
    db_path: str,
    session_id: str,
    pending_id: str,
) -> None:
    _configure_child_env(db_path)
    guard = ActionGuard()

    def _execute_then_crash(
        tool_name: str,
        args: dict[str, Any],
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        execute_write_tool(tool_name, args, idempotency_key=idempotency_key)
        os._exit(1)

    guard.confirm_action(
        session_id=session_id,
        pending_id=pending_id,
        user_confirmed=True,
        executor=_execute_then_crash,
    )


def _worker_confirm_action(
    db_path: str,
    session_id: str,
    pending_id: str,
    user_confirmed: bool,
    result_queue: Any,
    env_overrides: dict[str, str] | None = None,
) -> None:
    _configure_child_env(db_path, env_overrides)
    guard = ActionGuard()
    res = guard.confirm_action(
        session_id=session_id,
        pending_id=pending_id,
        user_confirmed=user_confirmed,
        executor=execute_write_tool,
    )
    result_queue.put(res)


def _worker_propose_and_maybe_confirm(
    db_path: str,
    session_id: str,
    tool_name: str,
    args: dict[str, Any],
    confirm: bool,
    result_queue: Any,
    env_overrides: dict[str, str] | None = None,
) -> None:
    _configure_child_env(db_path, env_overrides)
    guard = ActionGuard()
    prop = guard.propose_action(session_id=session_id, tool_name=tool_name, args=args)
    if not prop.get("accepted") or not confirm:
        result_queue.put({"proposed": prop, "confirmed": None})
        return
    conf = guard.confirm_action(
        session_id=session_id,
        pending_id=prop["pending_id"],
        user_confirmed=True,
        executor=execute_write_tool,
    )
    result_queue.put({"proposed": prop, "confirmed": conf})


@pytest.fixture
def shared_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    db_file = tmp_path / "shared.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    get_settings.cache_clear()
    seed_database(db_path=db_file, force=True)
    yield str(db_file)
    get_settings.cache_clear()


def _table_count(table_name: str) -> int:
    conn = get_connection()
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0])
    finally:
        conn.close()


def test_multiprocess_concurrent_confirmations_execute_at_most_once(shared_db: str) -> None:
    guard = ActionGuard()
    prop = guard.propose_action(
        session_id="mp-sess-1",
        tool_name="create_work_order",
        args={
            "equipment_id": "MTR-L3-014",
            "summary": "Inspect drive bearing vibration",
            "priority": "high",
            "due": "2026-12-05 08:00",
        },
    )
    assert prop["accepted"] is True
    pending_id = prop["pending_id"]

    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(4)
    result_queue = ctx.Queue()
    procs = [
        ctx.Process(
            target=_worker_concurrent_confirm,
            args=(shared_db, "mp-sess-1", pending_id, barrier, result_queue),
        )
        for _ in range(4)
    ]

    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=15)
        assert p.exitcode == 0

    results = [result_queue.get(timeout=5) for _ in range(4)]
    executed_true = [r for r in results if r.get("executed") is True]
    executed_false = [r for r in results if r.get("executed") is False]

    assert len(executed_true) == 1
    assert len(executed_false) == 3
    assert _table_count("work_orders") == 1

    status = guard.get_action_status(pending_id)
    assert status is not None
    assert status["status"] == "COMPLETED"


def test_multiprocess_crash_after_claim_before_execution_recovers(shared_db: str, tmp_path: Path) -> None:
    guard = ActionGuard()
    prop = guard.propose_action(
        session_id="mp-sess-crash-1",
        tool_name="flag_safety_issue",
        args={
            "equipment_id": "SEN-L3-019",
            "description": "Light curtain alignment fault during cycle",
        },
    )
    assert prop["accepted"] is True
    pending_id = prop["pending_id"]
    marker_file = tmp_path / "claimed.marker"

    ctx = multiprocessing.get_context("spawn")
    proc = ctx.Process(
        target=_worker_crash_before_execution,
        args=(shared_db, "mp-sess-crash-1", pending_id, str(marker_file)),
    )
    proc.start()
    proc.join(timeout=15)

    assert proc.exitcode != 0
    assert marker_file.exists()
    assert _table_count("safety_notices") == 0

    status_after_crash = guard.get_action_status(pending_id)
    assert status_after_crash is not None
    assert status_after_crash["status"] == "PROCESSING"

    reconciled = guard.reconcile_stale_actions(now=time.time() + 60)
    assert len(reconciled) == 1
    assert reconciled[0]["pending_id"] == pending_id

    status_after_reconcile = guard.get_action_status(pending_id)
    assert status_after_reconcile is not None
    assert status_after_reconcile["status"] == "FAILED"

    recovered = guard.recover_failed_action(
        session_id="mp-sess-crash-1",
        pending_id=pending_id,
        executor=execute_write_tool,
    )
    assert recovered["executed"] is True
    assert recovered["recovered"] is True

    status_after_recover = guard.get_action_status(pending_id)
    assert status_after_recover is not None
    assert status_after_recover["status"] == "COMPLETED"
    assert _table_count("safety_notices") == 1


def test_multiprocess_crash_after_execution_before_completion_is_idempotent(shared_db: str) -> None:
    guard = ActionGuard()
    prop = guard.propose_action(
        session_id="mp-sess-crash-2",
        tool_name="create_work_order",
        args={
            "equipment_id": "MTR-L3-014",
            "summary": "Replace worn drive belt",
            "priority": "critical",
            "due": "2026-12-05 10:00",
        },
    )
    assert prop["accepted"] is True
    pending_id = prop["pending_id"]

    ctx = multiprocessing.get_context("spawn")
    proc = ctx.Process(
        target=_worker_crash_after_execution,
        args=(shared_db, "mp-sess-crash-2", pending_id),
    )
    proc.start()
    proc.join(timeout=15)

    assert proc.exitcode != 0
    assert _table_count("work_orders") == 1

    status_after_crash = guard.get_action_status(pending_id)
    assert status_after_crash is not None
    assert status_after_crash["status"] == "PROCESSING"

    reconciled = guard.reconcile_stale_actions(now=time.time() + 60)
    assert len(reconciled) == 1
    assert reconciled[0]["pending_id"] == pending_id

    status_after_reconcile = guard.get_action_status(pending_id)
    assert status_after_reconcile is not None
    assert status_after_reconcile["status"] == "FAILED"

    recovered = guard.recover_failed_action(
        session_id="mp-sess-crash-2",
        pending_id=pending_id,
        executor=execute_write_tool,
    )
    assert recovered["recovered"] is True
    assert recovered["executed"] is True

    status_after_recover = guard.get_action_status(pending_id)
    assert status_after_recover is not None
    assert status_after_recover["status"] == "COMPLETED"
    assert _table_count("work_orders") == 1


def test_multiprocess_session_mismatch_expired_cancel_and_rate_limit(
    shared_db: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = multiprocessing.get_context("spawn")
    guard = ActionGuard()

    # 1. Session mismatch + 2. Cancellation (PENDING -> CANCELLED) across processes
    prop = guard.propose_action(
        session_id="mp-owner",
        tool_name="flag_safety_issue",
        args={
            "equipment_id": "SEN-L3-019",
            "description": "Emergency stop guard loose",
        },
    )
    assert prop["accepted"] is True
    pending_id = prop["pending_id"]

    q_mismatch = ctx.Queue()
    p_mismatch = ctx.Process(
        target=_worker_confirm_action,
        args=(shared_db, "mp-intruder", pending_id, True, q_mismatch),
    )
    p_mismatch.start()
    p_mismatch.join(timeout=15)
    assert p_mismatch.exitcode == 0
    mismatch_res = q_mismatch.get(timeout=5)
    assert mismatch_res["executed"] is False
    assert "mismatch" in mismatch_res["error"].lower()
    assert guard.get_action_status(pending_id)["status"] == "PENDING"

    q_cancel = ctx.Queue()
    p_cancel = ctx.Process(
        target=_worker_confirm_action,
        args=(shared_db, "mp-owner", pending_id, False, q_cancel),
    )
    p_cancel.start()
    p_cancel.join(timeout=15)
    assert p_cancel.exitcode == 0
    cancel_res = q_cancel.get(timeout=5)
    assert cancel_res["executed"] is False
    assert cancel_res["cancelled"] is True
    assert guard.get_action_status(pending_id)["status"] == "CANCELLED"
    assert _table_count("safety_notices") == 0

    # 3. Expired TTL across processes
    monkeypatch.setenv("CONFIRMATION_TTL_SECONDS", "1")
    get_settings.cache_clear()
    prop_exp = guard.propose_action(
        session_id="mp-owner",
        tool_name="flag_safety_issue",
        args={
            "equipment_id": "SEN-L3-019",
            "description": "Conveyor pinch point guard check",
        },
    )
    assert prop_exp["accepted"] is True
    exp_id = prop_exp["pending_id"]
    time.sleep(1.15)

    q_exp = ctx.Queue()
    p_exp = ctx.Process(
        target=_worker_confirm_action,
        args=(shared_db, "mp-owner", exp_id, True, q_exp, {"CONFIRMATION_TTL_SECONDS": "1"}),
    )
    p_exp.start()
    p_exp.join(timeout=15)
    assert p_exp.exitcode == 0
    exp_res = q_exp.get(timeout=5)
    assert exp_res["executed"] is False
    assert "expired" in exp_res["error"].lower()
    assert guard.get_action_status(exp_id)["status"] == "EXPIRED"

    # 4. Rate limit across separate processes
    rate_env = {"MAX_ACTIONS_PER_SESSION": "2", "CONFIRMATION_TTL_SECONDS": "120"}
    rate_session = "mp-rate-sess"
    wo_args = {
        "equipment_id": "MTR-L3-014",
        "summary": "Lubricate bearing housing",
        "priority": "medium",
        "due": "2026-12-05 12:00",
    }

    for idx in range(2):
        q_ok = ctx.Queue()
        p_ok = ctx.Process(
            target=_worker_propose_and_maybe_confirm,
            args=(shared_db, rate_session, "create_work_order", wo_args, True, q_ok, rate_env),
        )
        p_ok.start()
        p_ok.join(timeout=15)
        assert p_ok.exitcode == 0
        res_ok = q_ok.get(timeout=5)
        assert res_ok["proposed"]["accepted"] is True, f"Action {idx + 1} proposal failed: {res_ok}"
        assert res_ok["confirmed"]["executed"] is True, f"Action {idx + 1} confirm failed: {res_ok}"

    q_limited = ctx.Queue()
    p_limited = ctx.Process(
        target=_worker_propose_and_maybe_confirm,
        args=(shared_db, rate_session, "create_work_order", wo_args, True, q_limited, rate_env),
    )
    p_limited.start()
    p_limited.join(timeout=15)
    assert p_limited.exitcode == 0
    res_limited = q_limited.get(timeout=5)
    assert res_limited["proposed"]["accepted"] is False
    assert "rate limit" in res_limited["proposed"]["error"].lower()
    assert _table_count("work_orders") == 2

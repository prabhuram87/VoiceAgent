"""Unit tests for guard.py (confirmation gate, validators, rate limiting)."""

import time
from backend.app.guard import ActionGuard, validate_write_args
from backend.app.store.seed import seed_database
from backend.app.tools.registry import dispatch_tool_call
import pytest


@pytest.fixture(autouse=True)
def _seed():
    seed_database(force=True)


def test_propose_and_confirm_success():
    guard = ActionGuard()
    prop = guard.propose_action(
        "s1",
        "create_work_order",
        {"equipment_id": "MTR-L3-014", "summary": "Check bearing", "priority": "high", "due": "2026-12-04 08:00"},
    )
    assert prop["accepted"] is True
    executed_calls = []

    res = guard.confirm_action(
        "s1",
        prop["pending_id"],
        True,
        executor=lambda t, a: executed_calls.append((t, a)) or {"wo_id": "WO-123"},
    )
    assert res["executed"] is True
    assert len(executed_calls) == 1


def test_reject_without_confirmation():
    guard = ActionGuard()
    prop = guard.propose_action(
        "s1",
        "flag_safety_issue",
        {"equipment_id": "SEN-L3-019", "description": "Light curtain fault"},
    )
    res = guard.confirm_action("s1", prop["pending_id"], False, executor=lambda t, a: {"ok": True})
    assert res["executed"] is False
    assert res["cancelled"] is True

    # Replay same pending_id must fail
    replay = guard.confirm_action("s1", prop["pending_id"], True, executor=lambda t, a: {"ok": True})
    assert replay["executed"] is False


def test_expired_pending_action_blocked():
    guard = ActionGuard()
    prop = guard.propose_action(
        "s1",
        "flag_safety_issue",
        {"equipment_id": "SEN-L3-019", "description": "Light curtain fault"},
    )
    guard._pending[prop["pending_id"]].expires_at = time.time() - 1.0
    res = guard.confirm_action("s1", prop["pending_id"], True, executor=lambda t, a: {"ok": True})
    assert res["executed"] is False
    assert "expired" in res["error"].lower()


def test_session_mismatch_blocked():
    guard = ActionGuard()
    prop = guard.propose_action(
        "s1",
        "flag_safety_issue",
        {"equipment_id": "SEN-L3-019", "description": "Light curtain fault"},
    )
    res = guard.confirm_action("other_session", prop["pending_id"], True, executor=lambda t, a: {"ok": True})
    assert res["executed"] is False


def test_validation_rejects_bad_equipment_and_priority():
    err_eq = validate_write_args(
        "create_work_order",
        {"equipment_id": "NON-EXISTENT-99", "summary": "Fix", "priority": "high", "due": "2026-12-04"},
    )
    assert err_eq is not None

    err_prio = validate_write_args(
        "create_work_order",
        {"equipment_id": "MTR-L3-014", "summary": "Fix", "priority": "urgent", "due": "2026-12-04"},
    )
    assert err_prio is not None


@pytest.mark.asyncio
async def test_direct_write_tool_blocked_in_dispatch():
    res = await dispatch_tool_call(
        "s1",
        "create_work_order",
        {"equipment_id": "MTR-L3-014", "summary": "Bypass", "priority": "high", "due": "2026-12-04"},
    )
    assert "error" in res
    assert "blocked" in res["error"].lower()

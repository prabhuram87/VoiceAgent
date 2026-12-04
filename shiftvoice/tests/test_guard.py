"""Unit tests for guard.py (confirmation gate, validators, rate limiting)."""

from concurrent.futures import ThreadPoolExecutor
import threading
import time
from backend.app.config import Settings, get_settings
from backend.app.guard import ActionGuard, normalize_write_args, validate_write_args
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


def test_log_handover_validates_both_flat_and_nested_and_normalizes():
    flat_missing = validate_write_args(
        "log_handover",
        {"equipment_id": "MTR-L3-014", "issue": "Overheating"},
    )
    assert flat_missing is not None
    assert "missing required handover fields" in flat_missing.lower()

    nested_missing = validate_write_args(
        "log_handover",
        {"record": {"equipment_id": "MTR-L3-014", "issue": "Overheating"}},
    )
    assert nested_missing is not None
    assert "missing required handover fields" in nested_missing.lower()

    flat_bad_date = validate_write_args(
        "log_handover",
        {
            "equipment_id": "MTR-L3-014",
            "issue": "Overheating",
            "action_taken": "Cleaned vents",
            "open_risk": "May trip again",
            "follow_up_due": "not-a-date",
            "owner": "Ramesh",
        },
    )
    assert flat_bad_date is not None
    assert "follow_up_due" in flat_bad_date

    valid_flat = {
        "equipment_id": "mtr-l3-014",
        "issue": "Overheating",
        "action_taken": "Cleaned vents",
        "open_risk": "May trip again",
        "follow_up_due": "2026-12-04 08:00",
        "owner": "Ramesh",
    }
    assert validate_write_args("log_handover", valid_flat) is None
    assert validate_write_args("log_handover", {"record": valid_flat}) is None

    norm_flat = normalize_write_args("log_handover", valid_flat)
    norm_nested = normalize_write_args("log_handover", {"record": valid_flat})
    assert "record" in norm_flat and "record" in norm_nested
    assert norm_flat["record"]["equipment_id"] == "MTR-L3-014"
    assert norm_flat == norm_nested


def test_validation_checks_string_lengths_and_empty_fields():
    too_long = "x" * 501
    assert validate_write_args(
        "flag_safety_issue",
        {"equipment_id": "SEN-L3-019", "description": too_long},
    ) is not None
    assert validate_write_args(
        "log_handover",
        {
            "record": {
                "equipment_id": "MTR-L3-014",
                "issue": too_long,
                "action_taken": "a",
                "open_risk": "b",
                "follow_up_due": "08:00",
                "owner": "c",
            }
        },
    ) is not None
    assert validate_write_args(
        "save_knowledge_entry",
        {"equipment_id": "MTR-L3-014", "symptom": "s", "cause": "", "fix": "f"},
    ) is not None
    assert validate_write_args("unknown_tool", {"equipment_id": "MTR-L3-014"}) is not None


def test_confirmed_action_cannot_be_replayed():
    guard = ActionGuard()
    prop = guard.propose_action(
        "s1",
        "flag_safety_issue",
        {"equipment_id": "SEN-L3-019", "description": "Guard loose"},
    )
    calls = []
    first = guard.confirm_action("s1", prop["pending_id"], True, executor=lambda t, a: calls.append(t) or {"ok": True})
    second = guard.confirm_action("s1", prop["pending_id"], True, executor=lambda t, a: calls.append(t) or {"ok": True})
    assert first["executed"] is True
    assert second["executed"] is False
    assert len(calls) == 1


def test_concurrent_confirmations_execute_at_most_once():
    guard = ActionGuard()
    prop = guard.propose_action(
        "s1",
        "create_work_order",
        {"equipment_id": "MTR-L3-014", "summary": "Inspect bearing", "priority": "high", "due": "2026-12-04 08:00"},
    )
    pending_id = prop["pending_id"]
    workers = 8
    barrier = threading.Barrier(workers)
    exec_count = 0
    exec_lock = threading.Lock()

    def slow_executor(tool: str, args: dict) -> dict:
        nonlocal exec_count
        time.sleep(0.02)
        with exec_lock:
            exec_count += 1
        return {"wo_id": "WO-CONC"}

    def attempt() -> dict:
        barrier.wait()
        return guard.confirm_action("s1", pending_id, True, executor=slow_executor)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda _: attempt(), range(workers)))

    assert exec_count == 1
    assert sum(1 for r in results if r.get("executed") is True) == 1
    assert sum(1 for r in results if r.get("executed") is False) == workers - 1


def test_pending_proposals_are_rate_limited_and_ttl_default_is_120():
    assert Settings(_env_file=None).confirmation_ttl_seconds == 120
    settings = get_settings()

    guard = ActionGuard()
    for i in range(settings.max_actions_per_session):
        prop = guard.propose_action(
            "s-spam",
            "flag_safety_issue",
            {"equipment_id": "SEN-L3-019", "description": f"Issue {i}"},
        )
        assert prop["accepted"] is True

    overflow = guard.propose_action(
        "s-spam",
        "flag_safety_issue",
        {"equipment_id": "SEN-L3-019", "description": "Overflow"},
    )
    assert overflow["accepted"] is False
    assert "rate limit" in overflow["error"].lower()

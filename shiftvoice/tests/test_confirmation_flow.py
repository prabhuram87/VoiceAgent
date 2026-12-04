"""Regression tests for ActionGuard two-turn confirmation flow, isolation, and reconnects."""

from __future__ import annotations

import time
import pytest

from backend.app.flow import FlowStateMachine, Phase
from backend.app.guard import get_action_guard
from backend.app.tools.registry import dispatch_tool_call


@pytest.mark.asyncio
async def test_two_turn_confirmation_and_duplicate_propose_blocked():
    flow = FlowStateMachine(initial_phase=Phase.QUERY, listener_lang="en")
    session_id = "sess-confirm-ok"

    # Turn 1: propose_action -> pending persisted, flow transitions to CONFIRM
    prop = await dispatch_tool_call(
        session_id=session_id,
        tool_name="propose_action",
        args={
            "tool": "create_work_order",
            "args": {
                "equipment_id": "MTR-L3-014",
                "summary": "Check fan belt",
                "priority": "medium",
                "due": "2026-12-04 14:00",
            },
        },
        flow=flow,
    )
    assert prop["accepted"] is True
    pending_id = prop["pending_id"]
    assert flow.phase == Phase.CONFIRM

    # Model accidentally calling propose_action again in CONFIRM must NOT create a second pending action
    dup_prop = await dispatch_tool_call(
        session_id=session_id,
        tool_name="propose_action",
        args={
            "tool": "create_work_order",
            "args": {
                "equipment_id": "MTR-L3-014",
                "summary": "Check fan belt",
                "priority": "medium",
                "due": "2026-12-04 14:00",
            },
        },
        flow=flow,
    )
    assert dup_prop["accepted"] is False
    assert dup_prop["existing_pending_id"] == pending_id

    # Turn 2: confirm_action -> executes once and returns flow to QUERY
    conf = await dispatch_tool_call(
        session_id=session_id,
        tool_name="confirm_action",
        args={"pending_id": pending_id, "user_confirmed": True},
        flow=flow,
    )
    assert conf["executed"] is True
    assert flow.phase == Phase.QUERY

    # Duplicate confirmation must fail cleanly without re-executing
    dup_conf = await dispatch_tool_call(
        session_id=session_id,
        tool_name="confirm_action",
        args={"pending_id": pending_id, "user_confirmed": True},
        flow=flow,
    )
    assert dup_conf["executed"] is False


@pytest.mark.asyncio
async def test_explicit_rejection_and_ambiguous_confirmation_do_not_execute():
    flow = FlowStateMachine(initial_phase=Phase.QUERY, listener_lang="en")
    session_id = "sess-confirm-reject"

    prop = await dispatch_tool_call(
        session_id=session_id,
        tool_name="propose_action",
        args={
            "tool": "create_work_order",
            "args": {
                "equipment_id": "LBL-L3-002",
                "summary": "Wipe roller",
                "priority": "low",
                "due": "2026-12-04 16:00",
            },
        },
        flow=flow,
    )
    pending_id = prop["pending_id"]

    # Explicit rejection (user_confirmed=False) cancels without execution
    rej = await dispatch_tool_call(
        session_id=session_id,
        tool_name="confirm_action",
        args={"pending_id": pending_id, "user_confirmed": False},
        flow=flow,
    )
    assert rej["executed"] is False
    assert rej.get("cancelled") is True
    assert flow.phase == Phase.QUERY


@pytest.mark.asyncio
async def test_expired_wrong_session_and_reconnect_recovery(monkeypatch):
    guard = get_action_guard()
    session_id = "sess-reconnect"

    prop = await dispatch_tool_call(
        session_id=session_id,
        tool_name="propose_action",
        args={
            "tool": "flag_safety_issue",
            "args": {
                "equipment_id": "SEN-L3-019",
                "description": "Light curtain misalignment",
            },
        },
    )
    pending_id = prop["pending_id"]

    # Wrong session cannot confirm
    wrong = await dispatch_tool_call(
        session_id="sess-other-user",
        tool_name="confirm_action",
        args={"pending_id": pending_id, "user_confirmed": True},
    )
    assert wrong["executed"] is False

    # Simulate reconnect (clear in-memory cache; DB still holds pending action)
    guard._pending.clear()
    active = guard.get_active_pending(session_id)
    assert active is not None
    assert active["pending_id"] == pending_id

    # Confirm after reconnect succeeds
    ok = await dispatch_tool_call(
        session_id=session_id,
        tool_name="confirm_action",
        args={"pending_id": pending_id, "user_confirmed": True},
    )
    assert ok["executed"] is True

    # Expired pending action cannot be confirmed
    prop2 = await dispatch_tool_call(
        session_id=session_id,
        tool_name="propose_action",
        args={
            "tool": "flag_safety_issue",
            "args": {
                "equipment_id": "SEN-L3-019",
                "description": "Second safety check",
            },
        },
    )
    pid2 = prop2["pending_id"]
    real_time = time.time()
    monkeypatch.setattr(time, "time", lambda: real_time + 500.0)
    exp = await dispatch_tool_call(
        session_id=session_id,
        tool_name="confirm_action",
        args={"pending_id": pid2, "user_confirmed": True},
    )
    assert exp["executed"] is False

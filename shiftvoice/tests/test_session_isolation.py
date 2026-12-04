"""Tests for session isolation (phase, guard, metrics), UI confirm sync, and /health."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
import pytest

from backend.app.audio.noise import get_noise_backend_name
from backend.app.flow import FlowStateMachine, Phase
from backend.app.guard import ActionGuard, get_action_guard
from backend.app import main
from backend.app.metrics import clear_session_metrics, get_session_metrics
from backend.app.store.seed import seed_database


class DummyLiveManager:
    """Minimal async stub for LiveSessionManager in endpoint isolation tests."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.system_instructions: list[str] = []
        self.json_events: list[dict[str, Any]] = []
        self.injected_turns: list[str] = []

    async def update_system_instruction(self, instruction: str) -> None:
        self.system_instructions.append(instruction)

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.json_events.append(payload)

    async def inject_text_turn(self, text: str) -> None:
        self.injected_turns.append(text)


@pytest.fixture(autouse=True)
def _clean_state():
    seed_database(force=True)
    main._active_sessions.clear()
    main._default_flow.transition(Phase.IDLE, force=True)
    clear_session_metrics()
    guard = get_action_guard()
    guard._pending.clear()
    guard._session_action_counts.clear()
    yield
    main._active_sessions.clear()
    clear_session_metrics()
    guard._pending.clear()
    guard._session_action_counts.clear()


def test_phase_endpoint_does_not_mutate_other_sessions():
    mgr1 = DummyLiveManager("sess-1")
    flow1 = FlowStateMachine(initial_phase=Phase.IDLE)
    mgr2 = DummyLiveManager("sess-2")
    flow2 = FlowStateMachine(initial_phase=Phase.QUERY)

    main._active_sessions["sess-1"] = (mgr1, flow1)  # type: ignore[assignment]
    main._active_sessions["sess-2"] = (mgr2, flow2)  # type: ignore[assignment]

    client = TestClient(main.app)

    # Missing session_id when active sessions exist must be rejected (no broadcast)
    r_no_sid = client.post("/api/phase", json={"phase": "BRIEF"})
    assert r_no_sid.status_code == 400
    assert flow1.phase == Phase.IDLE
    assert flow2.phase == Phase.QUERY
    assert mgr1.json_events == []
    assert mgr2.json_events == []

    # Updating sess-1 must not touch sess-2
    r_s1 = client.post("/api/phase", json={"phase": "CAPTURE", "session_id": "sess-1"})
    assert r_s1.status_code == 200
    assert r_s1.json() == {"phase": "CAPTURE", "session_id": "sess-1"}
    assert flow1.phase == Phase.CAPTURE
    assert flow2.phase == Phase.QUERY
    assert len(mgr1.json_events) == 1
    assert mgr2.json_events == []

    # Unknown session_id returns 404
    r_unknown = client.post("/api/phase", json={"phase": "BRIEF", "session_id": "sess-missing"})
    assert r_unknown.status_code == 404


def test_metrics_are_scoped_per_session_and_aggregated():
    m1 = get_session_metrics("sess-a")
    m2 = get_session_metrics("sess-b")

    m1.record_confirmation()
    m1.record_confirmation()
    m1.record_latency(120.0)

    m2.record_rejection()
    m2.record_not_found()
    m2.record_latency(240.0)

    client = TestClient(main.app)

    r1 = client.get("/api/metrics", params={"session_id": "sess-a"})
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["session_id"] == "sess-a"
    assert d1["confirmations"] == 2
    assert d1["rejections"] == 0
    assert d1["not_found_refusals"] == 0

    r2 = client.get("/api/metrics", params={"session_id": "sess-b"})
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["session_id"] == "sess-b"
    assert d2["confirmations"] == 0
    assert d2["rejections"] == 1
    assert d2["not_found_refusals"] == 1

    r_agg = client.get("/api/metrics")
    assert r_agg.status_code == 200
    d_agg = r_agg.json()
    assert d_agg["confirmations"] == 2
    assert d_agg["rejections"] == 1
    assert d_agg["not_found_refusals"] == 1
    assert d_agg["turns"] == 2


def test_guard_rate_limit_and_pending_isolated_per_session():
    guard = ActionGuard()
    # Exhaust sess-a quota
    for i in range(10):
        prop = guard.propose_action(
            "sess-a",
            "flag_safety_issue",
            {"equipment_id": "SEN-L3-019", "description": f"Fault {i}"},
        )
        assert prop["accepted"] is True

    blocked = guard.propose_action(
        "sess-a",
        "flag_safety_issue",
        {"equipment_id": "SEN-L3-019", "description": "Extra"},
    )
    assert blocked["accepted"] is False

    # sess-b is completely unaffected
    prop_b = guard.propose_action(
        "sess-b",
        "flag_safety_issue",
        {"equipment_id": "SEN-L3-019", "description": "Valid in B"},
    )
    assert prop_b["accepted"] is True

    # sess-a cannot confirm sess-b's pending action
    cross = guard.confirm_action("sess-a", prop_b["pending_id"], True, executor=lambda t, a: {"ok": True})
    assert cross["executed"] is False
    assert "mismatch" in cross["error"].lower()

    # sess-b can still confirm its own action
    ok_b = guard.confirm_action("sess-b", prop_b["pending_id"], True, executor=lambda t, a: {"ok": True})
    assert ok_b["executed"] is True


def test_ui_confirm_returns_result_and_synchronizes_live_session():
    mgr1 = DummyLiveManager("sess-1")
    flow1 = FlowStateMachine(initial_phase=Phase.CONFIRM)
    mgr2 = DummyLiveManager("sess-2")
    flow2 = FlowStateMachine(initial_phase=Phase.CAPTURE)

    main._active_sessions["sess-1"] = (mgr1, flow1)  # type: ignore[assignment]
    main._active_sessions["sess-2"] = (mgr2, flow2)  # type: ignore[assignment]

    guard = get_action_guard()
    prop = guard.propose_action(
        "sess-1",
        "create_work_order",
        {
            "equipment_id": "MTR-L3-014",
            "summary": "Check drive motor bearing",
            "priority": "high",
            "due": "2026-12-04 10:00",
        },
    )
    assert prop["accepted"] is True

    client = TestClient(main.app)
    resp = client.post(
        "/api/confirm",
        json={"pending_id": prop["pending_id"], "user_confirmed": True, "session_id": "sess-1"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["executed"] is True
    assert body["tool"] == "create_work_order"
    assert body["result"]["status"] == "open"
    assert body["result"]["wo_id"].startswith("WO-")

    # sess-1 transitioned to QUERY and received Live context sync; sess-2 untouched
    assert flow1.phase == Phase.QUERY
    assert flow2.phase == Phase.CAPTURE
    assert len(mgr1.injected_turns) == 1
    assert prop["pending_id"] in mgr1.injected_turns[0]
    assert mgr2.injected_turns == []

    # Session metrics updated only for sess-1
    assert get_session_metrics("sess-1").confirmations == 1
    assert get_session_metrics("sess-2").confirmations == 0

    # Replay via /api/confirm must fail
    replay = client.post(
        "/api/confirm",
        json={"pending_id": prop["pending_id"], "user_confirmed": True, "session_id": "sess-1"},
    )
    assert replay.status_code == 200
    assert replay.json()["executed"] is False


def test_ui_cancel_synchronizes_live_session():
    mgr1 = DummyLiveManager("sess-1")
    flow1 = FlowStateMachine(initial_phase=Phase.CONFIRM)
    main._active_sessions["sess-1"] = (mgr1, flow1)  # type: ignore[assignment]

    guard = get_action_guard()
    prop = guard.propose_action(
        "sess-1",
        "flag_safety_issue",
        {"equipment_id": "SEN-L3-019", "description": "Sensor misaligned"},
    )
    client = TestClient(main.app)
    resp = client.post(
        "/api/confirm",
        json={"pending_id": prop["pending_id"], "user_confirmed": False, "session_id": "sess-1"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["executed"] is False
    assert body["cancelled"] is True
    assert flow1.phase == Phase.QUERY
    assert len(mgr1.injected_turns) == 1
    assert "cancelled" in mgr1.injected_turns[0].lower()


def test_health_exposes_truthful_noise_backend():
    client = TestClient(main.app)
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert "noise_backend" in data
    assert data["noise_backend"] == get_noise_backend_name(data["noise_filter"])
    assert get_noise_backend_name("off") == "off"
    # When native pyrnnoise/df are absent, fallback is truthfully reported as spectral-gate
    assert get_noise_backend_name("rnnoise") in {"pyrnnoise", "spectral-gate"}
    assert get_noise_backend_name("deepfilter") in {"deepfilter", "spectral-gate"}

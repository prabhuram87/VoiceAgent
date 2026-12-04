"""Tests for ADK agent orchestration, two-layer evaluation, and LiveSessionManager metrics."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from google.adk.agents import Agent
from google.adk.tools import FunctionTool

from backend.app.flow import FlowStateMachine, Phase
from backend.app.live_session import LiveSessionManager
from backend.app.metrics import MetricsCollector
from backend.app.store.seed import seed_database
from backend.app.tools.registry import build_adk_agent, build_adk_tools
from eval.run_eval import evaluate_flow_component, run_agent_eval, run_component_eval


def test_build_adk_tools_and_agent_instantiation() -> None:
    seed_database()
    tools = build_adk_tools("test-adk-sess")
    assert len(tools) == 6
    assert all(isinstance(t, FunctionTool) for t in tools)
    names = [t.name for t in tools]
    assert names == [
        "lookup_equipment",
        "search_knowledge",
        "get_briefing",
        "check_spare_stock",
        "propose_action",
        "confirm_action",
    ]

    flow = FlowStateMachine(initial_phase=Phase.QUERY, listener_lang="hi-en")
    agent = build_adk_agent("test-adk-sess", flow=flow)
    assert isinstance(agent, Agent)
    assert agent.name == "shiftvoice_agent"
    assert len(agent.tools) == 6


def test_adk_propose_action_tool_uses_guard_without_executing() -> None:
    seed_database()
    flow = FlowStateMachine(initial_phase=Phase.QUERY)
    tools = {t.name: t for t in build_adk_tools("test-adk-guard", flow=flow)}
    propose = tools["propose_action"]
    res = asyncio.run(
        propose.func(
            tool="create_work_order",
            args={
                "equipment_id": "MTR-L3-014",
                "summary": "Check bearing temperature",
                "priority": "high",
                "due": "2026-12-04 08:00",
            },
        )
    )
    assert res["accepted"] is True
    assert res["pending_id"]
    assert flow.phase == Phase.CONFIRM


def test_component_eval_runner_and_flow_check(tmp_path: Path) -> None:
    flow_res = evaluate_flow_component()
    assert flow_res["passed"] is True
    assert flow_res["final_phase"] == "QUERY"

    report_file = tmp_path / "report.md"
    summary = run_component_eval(report_path=report_file)
    assert report_file.exists()
    text = report_file.read_text(encoding="utf-8")
    assert "Component/Deterministic Evaluation Report (No LLM)" in text
    assert summary["total"] > 0
    assert summary["flow_passed"] is True


def test_agent_eval_marks_not_run_when_credentials_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app import config

    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: config.Settings(google_genai_use_vertexai=True, google_cloud_project=""),
    )
    agent_report = tmp_path / "agent_report.md"
    res = asyncio.run(run_agent_eval(agent_report_path=agent_report))
    assert res["status"] == "NOT_RUN"
    assert res["n"] == 0
    assert "NOT RUN" in agent_report.read_text(encoding="utf-8")


def test_live_session_latency_interruption_usage_and_ptt_handling() -> None:
    ws = SimpleNamespace(
        send_text=AsyncMock(),
        send_bytes=AsyncMock(),
        receive=AsyncMock(),
    )
    metrics = MetricsCollector()
    mgr = LiveSessionManager(websocket=ws, session_id="live-test", metrics_collector=metrics, initial_ptt=False)

    fake_session = SimpleNamespace(
        send_realtime_input=AsyncMock(),
        send_tool_response=AsyncMock(),
        send_client_content=AsyncMock(),
    )

    # 1. PTT end records turn_speech_end_ts and client_flush_ms without polluting latencies_ms
    asyncio.run(mgr._handle_client_control(fake_session, {"type": "ptt_end", "client_flush_ms": 14.2}))
    assert mgr._turn_speech_end_ts is not None
    assert mgr._last_client_flush_ms == 14.2
    assert metrics.latencies_ms == []

    # 2. set_ptt_mode reports vad_disabled_at_connect honestly
    asyncio.run(mgr._handle_client_control(fake_session, {"type": "set_ptt_mode", "enabled": True}))
    sent_payloads = [json.loads(c.args[0]) for c in ws.send_text.call_args_list]
    assert any(p.get("type") == "ptt_mode" and p.get("vad_disabled_at_connect") is False for p in sent_payloads)

    # 3. Receiving first audio chunk records latency once, plus usage_metadata and interruption reset
    mgr._running = True
    usage = SimpleNamespace(prompt_token_count=100, response_token_count=20)
    audio_msg = SimpleNamespace(
        voice_activity_detection_signal=None,
        usage_metadata=usage,
        server_content=SimpleNamespace(
            interrupted=False,
            input_transcription=None,
            output_transcription=None,
            model_turn=SimpleNamespace(
                parts=[
                    SimpleNamespace(inline_data=SimpleNamespace(data=b"\x00\x01" * 16), text=None),
                    SimpleNamespace(inline_data=SimpleNamespace(data=b"\x02\x03" * 16), text=None),
                ]
            ),
            turn_complete=False,
        ),
        tool_call=None,
    )
    interrupt_msg = SimpleNamespace(
        voice_activity_detection_signal=None,
        usage_metadata=None,
        server_content=SimpleNamespace(
            interrupted=True,
            input_transcription=None,
            output_transcription=None,
            model_turn=None,
            turn_complete=False,
        ),
        tool_call=None,
    )

    async def fake_receive():
        yield audio_msg
        yield interrupt_msg

    fake_session.receive = fake_receive
    asyncio.run(mgr._live_to_client_loop(fake_session))

    assert len(metrics.latencies_ms) == 1
    assert metrics.tokens_in == 100
    assert metrics.tokens_out == 20
    assert metrics.interruptions == 1
    assert mgr._first_audio_recorded is False
    assert mgr._turn_speech_end_ts is None

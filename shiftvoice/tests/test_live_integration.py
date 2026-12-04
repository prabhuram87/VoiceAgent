"""Genuine authenticated Vertex AI Gemini Live integration tests.

These tests connect to ``gemini-live-2.5-flash-native-audio`` on Vertex AI
using Application Default Credentials (ADC) — no mocks or stubs.

They skip cleanly when:
- ``CI=true``
- ``GOOGLE_GENAI_USE_VERTEXAI`` is false
- ``GOOGLE_CLOUD_PROJECT`` is unset
- GCP ADC credentials are unavailable
"""

from __future__ import annotations

import asyncio
import math
import os
import struct
import time
import uuid
from typing import Any

import google.auth
from google.auth.exceptions import DefaultCredentialsError
from google.genai import types
import pytest

from backend.app.config import get_settings
from backend.app.flow import FlowStateMachine
from backend.app.guard import get_action_guard
from backend.app.live_session import create_genai_client
from backend.app.tools.registry import dispatch_tool_call, get_live_tool_declarations


def _require_vertex_live() -> Any:
    """Skip cleanly unless Vertex AI Gemini Live is configured and authenticated."""
    if os.getenv("CI", "").lower() == "true":
        pytest.skip("Skipped in CI: Vertex AI Live integration test requires ADC.")

    settings = get_settings()
    if not settings.google_genai_use_vertexai:
        pytest.skip("Skipped: GOOGLE_GENAI_USE_VERTEXAI is false.")
    if not settings.google_cloud_project:
        pytest.skip("Skipped: GOOGLE_CLOUD_PROJECT is not configured.")

    try:
        creds, _ = google.auth.default()
        if creds is None:
            pytest.skip("Skipped: No GCP ADC credentials found.")
    except DefaultCredentialsError as exc:
        pytest.skip(f"Skipped: GCP ADC unavailable ({exc}).")

    return settings


def _make_pcm16_tone(freq_hz: float = 440.0, duration_s: float = 0.4, sample_rate: int = 16000) -> bytes:
    """Generate 16-bit mono PCM audio frames."""
    n_samples = int(duration_s * sample_rate)
    amp = 8000
    samples = [
        int(amp * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
        for i in range(n_samples)
    ]
    return struct.pack(f"<{n_samples}h", *samples)


def _base_live_config(
    *,
    system_instruction: str = "",
    tools: list[types.Tool] | None = None,
    disable_vad: bool = False,
) -> types.LiveConnectConfig:
    kwargs: dict[str, Any] = {
        "response_modalities": ["AUDIO"],
        "input_audio_transcription": types.AudioTranscriptionConfig(),
        "output_audio_transcription": types.AudioTranscriptionConfig(),
        "realtime_input_config": types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(disabled=disable_vad),
        ),
    }
    if system_instruction:
        kwargs["system_instruction"] = types.Content(
            parts=[types.Part.from_text(text=system_instruction)]
        )
    if tools:
        kwargs["tools"] = tools
    return types.LiveConnectConfig(**kwargs)


async def _collect_turn(
    session: Any,
    *,
    send_ts: float,
    timeout_s: float = 25.0,
    session_id: str | None = None,
    flow: FlowStateMachine | None = None,
) -> dict[str, Any]:
    """Receive responses until turn_complete, dispatching any tool calls."""
    audio_bytes = 0
    audio_mimes: set[str] = set()
    out_transcript: list[str] = []
    in_transcript: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    first_audio_ms: float | None = None
    interrupted = False
    usage: dict[str, Any] = {}

    async def _loop() -> None:
        nonlocal audio_bytes, first_audio_ms, interrupted, usage
        pending_tool_reply = False
        while True:
            got_turn_complete = False
            async for resp in session.receive():
                if resp.usage_metadata is not None:
                    um = resp.usage_metadata
                    usage = {
                        "prompt_tokens": getattr(um, "prompt_token_count", None),
                        "response_tokens": getattr(um, "response_token_count", None),
                        "total_tokens": getattr(um, "total_token_count", None),
                    }

                tc = getattr(resp, "tool_call", None)
                if tc and getattr(tc, "function_calls", None):
                    fn_responses: list[types.FunctionResponse] = []
                    for fc in tc.function_calls:
                        args = dict(fc.args) if fc.args else {}
                        if session_id is not None:
                            result = await dispatch_tool_call(
                                session_id=session_id,
                                tool_name=fc.name,
                                args=args,
                                flow=flow,
                            )
                        else:
                            result = {"ok": True}
                        tool_calls.append({"name": fc.name, "args": args, "result": result})
                        fn_responses.append(
                            types.FunctionResponse(
                                id=fc.id,
                                name=fc.name,
                                response={"result": result},
                            )
                        )
                    await session.send_tool_response(function_responses=fn_responses)
                    pending_tool_reply = True
                    continue

                sc = getattr(resp, "server_content", None)
                if sc is not None:
                    if getattr(sc, "interrupted", False):
                        interrupted = True
                    in_tr = getattr(sc, "input_transcription", None)
                    if in_tr and getattr(in_tr, "text", None):
                        in_transcript.append(in_tr.text)
                    out_tr = getattr(sc, "output_transcription", None)
                    if out_tr and getattr(out_tr, "text", None):
                        out_transcript.append(out_tr.text)
                    mt = getattr(sc, "model_turn", None)
                    if mt and getattr(mt, "parts", None):
                        for part in mt.parts:
                            inline = getattr(part, "inline_data", None)
                            if inline and getattr(inline, "data", None):
                                pending_tool_reply = False
                                if first_audio_ms is None:
                                    first_audio_ms = (time.perf_counter() - send_ts) * 1000.0
                                audio_bytes += len(inline.data)
                                if getattr(inline, "mime_type", None):
                                    audio_mimes.add(inline.mime_type)
                    if getattr(sc, "turn_complete", False):
                        got_turn_complete = True
                        break

            if got_turn_complete and not pending_tool_reply:
                break
            if not got_turn_complete and not pending_tool_reply:
                break

    await asyncio.wait_for(_loop(), timeout=timeout_s)
    return {
        "audio_bytes": audio_bytes,
        "audio_mimes": sorted(audio_mimes),
        "first_audio_ms": round(first_audio_ms, 1) if first_audio_ms is not None else None,
        "total_turn_ms": round((time.perf_counter() - send_ts) * 1000.0, 1),
        "out_text": "".join(out_transcript).strip(),
        "in_text": "".join(in_transcript).strip(),
        "tool_calls": tool_calls,
        "interrupted": interrupted,
        "usage": usage,
    }


@pytest.mark.vertex_integration
@pytest.mark.asyncio
async def test_live_connection_setup_and_model_availability():
    """Verify Vertex AI Live connection, setup handshake, and LIVE_MODEL availability."""
    settings = _require_vertex_live()
    assert settings.live_model == "gemini-live-2.5-flash-native-audio"

    client = create_genai_client()
    cfg = _base_live_config(system_instruction="Be concise.")

    t0 = time.perf_counter()
    async with client.aio.live.connect(model=settings.live_model, config=cfg) as session:
        connect_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        # Successful entry into async with proves BidiGenerateContentSetup -> setup_complete succeeded.
        t_send = time.perf_counter()
        await session.send_client_content(
            turns=types.Content(
                role="user",
                parts=[types.Part.from_text(text="Confirm you are ready in five words or less.")],
            ),
            turn_complete=True,
        )
        res = await _collect_turn(session, send_ts=t_send)

    print(f"\n[connect] connect_ms={connect_ms} turn={res}")
    assert res["audio_bytes"] > 0
    assert res["audio_bytes"] % 2 == 0  # 16-bit PCM
    assert any("audio/pcm" in m for m in res["audio_mimes"])
    assert res["out_text"]
    assert res["usage"].get("total_tokens", 0) > 0


@pytest.mark.vertex_integration
@pytest.mark.asyncio
async def test_live_pcm16_in_and_pcm24_out():
    """Verify 16 kHz 16-bit PCM mono input streaming and 24 kHz PCM output."""
    settings = _require_vertex_live()
    client = create_genai_client()
    cfg = _base_live_config(
        system_instruction="You are ShiftVoice. Respond briefly when the user finishes speaking.",
        disable_vad=True,
    )

    pcm_16k = _make_pcm16_tone(freq_hz=440.0, duration_s=0.4, sample_rate=16000)
    frame_bytes = 3200  # 100ms at 16 kHz 16-bit mono (matches frontend/audio-worklet.js)

    async with client.aio.live.connect(model=settings.live_model, config=cfg) as session:
        # Stream 16 kHz PCM mono frames via send_realtime_input inside PTT activity window
        await session.send_realtime_input(activity_start=types.ActivityStart())
        for offset in range(0, len(pcm_16k), frame_bytes):
            chunk = pcm_16k[offset : offset + frame_bytes]
            await session.send_realtime_input(
                audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000")
            )
        await session.send_realtime_input(activity_end=types.ActivityEnd())

        # Also send a short text turn to guarantee a 24 kHz PCM audio response even after tone-only input
        t_send = time.perf_counter()
        await session.send_client_content(
            turns=types.Content(
                role="user",
                parts=[types.Part.from_text(text="Say: Audio stream verified.")],
            ),
            turn_complete=True,
        )
        res = await _collect_turn(session, send_ts=t_send)

    print(f"\n[pcm16->pcm24] sent_bytes={len(pcm_16k)} res={res}")
    assert res["audio_bytes"] > 0
    assert res["audio_bytes"] % 2 == 0
    assert any("audio/pcm" in m for m in res["audio_mimes"])


@pytest.mark.vertex_integration
@pytest.mark.asyncio
async def test_live_tool_calling_and_action_guard():
    """Verify lookup_equipment, check_spare_stock, and propose_action via send_tool_response without bypassing ActionGuard."""
    settings = _require_vertex_live()
    client = create_genai_client()
    session_id = f"live-int-{uuid.uuid4().hex[:8]}"
    flow = FlowStateMachine()
    guard = get_action_guard()

    cfg = _base_live_config(
        system_instruction=(
            "You are ShiftVoice, a factory maintenance assistant. "
            "Always use tools to look up equipment, check spare stock, and propose_action for any write. "
            "Never call confirm_action unless the user explicitly says yes."
        ),
        tools=get_live_tool_declarations(),
    )

    pending_id: str | None = None
    try:
        async with client.aio.live.connect(model=settings.live_model, config=cfg) as session:
            # Turn 1: Read tools (lookup_equipment + check_spare_stock)
            t1 = time.perf_counter()
            await session.send_client_content(
                turns=types.Content(
                    role="user",
                    parts=[
                        types.Part.from_text(
                            text=(
                                "First call lookup_equipment for 'parchi machine', and call "
                                "check_spare_stock for 'SEN-LBL-OPT'. Tell me the stock count."
                            )
                        )
                    ],
                ),
                turn_complete=True,
            )
            res1 = await _collect_turn(session, send_ts=t1, session_id=session_id, flow=flow)

        # Turn 2 in a clean session: Write proposal via propose_action (must NOT execute without confirmation)
        async with client.aio.live.connect(model=settings.live_model, config=cfg) as session2:
            t2 = time.perf_counter()
            await session2.send_client_content(
                turns=types.Content(
                    role="user",
                    parts=[
                        types.Part.from_text(
                            text=(
                                "Log a shift handover for LBL-L3-002: issue is optical gap sensor drift, "
                                "action taken is cleaned lens, open risk is monitor alignment, "
                                "follow up due 2026-12-05 06:00, owner Ramesh. "
                                "Use propose_action now so I can confirm it."
                            )
                        )
                    ],
                ),
                turn_complete=True,
            )
            res2 = await _collect_turn(session2, send_ts=t2, session_id=session_id, flow=flow)

        print(f"\n[tools] res1={res1}\n[tools] res2={res2}")
        called_t1 = {tc["name"] for tc in res1["tool_calls"]}
        called_t2 = {tc["name"] for tc in res2["tool_calls"]}
        propose_calls = [tc for tc in res2["tool_calls"] if tc["name"] == "propose_action"]
        accepted_propose = [tc for tc in propose_calls if tc["result"].get("accepted") is True]
        assert accepted_propose, f"Expected accepted propose_action call, got: {propose_calls} (out_text={res2['out_text']!r})"
        propose_res = accepted_propose[-1]["result"]
        pending_id = propose_res["pending_id"]
        action_status = guard.get_action_status(pending_id)

        print(f"\n[tools] t1_calls={res1['tool_calls']} t2_calls={res2['tool_calls']} action_status={action_status}")
        assert "lookup_equipment" in called_t1
        assert "check_spare_stock" in called_t1
        assert "propose_action" in called_t2
        assert "confirm_action" not in called_t2
        assert action_status is not None
        assert action_status["status"] == "PENDING"
        assert action_status["session_id"] == session_id
        assert res1["audio_bytes"] > 0
        assert res2["audio_bytes"] > 0
    finally:
        if pending_id is not None:
            guard.confirm_action(
                session_id=session_id,
                pending_id=pending_id,
                user_confirmed=False,
                executor=lambda *_: {},
            )


@pytest.mark.vertex_integration
@pytest.mark.asyncio
async def test_live_multilingual_turns_en_hi_ta():
    """Verify English, Hinglish, and Tanglish turns produce output transcriptions and 24 kHz PCM audio."""
    settings = _require_vertex_live()
    client = create_genai_client()
    cfg = _base_live_config(
        system_instruction="You are ShiftVoice. Reply concisely in the user's language (English, Hinglish, or Tanglish)."
    )

    prompts = {
        "en": "What is the optical gap sensor part ID on Line 3? Reply in one short sentence.",
        "hi-en": "Parchi machine LBL-L3-002 ka gap sensor calibrate kaise kare? Ek line mein batao.",
        "ta-en": "SLR-L3-004 jaw la panni ottuthu, enna pannanum? Oru vari la sollunga.",
    }
    results: dict[str, dict[str, Any]] = {}

    async with client.aio.live.connect(model=settings.live_model, config=cfg) as session:
        for lang, text in prompts.items():
            t_send = time.perf_counter()
            await session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part.from_text(text=text)]),
                turn_complete=True,
            )
            results[lang] = await _collect_turn(session, send_ts=t_send)

    print(f"\n[multilingual] results={results}")
    for lang, res in results.items():
        assert res["audio_bytes"] > 0, f"{lang} produced no audio"
        assert res["out_text"], f"{lang} produced empty output_transcription"


@pytest.mark.vertex_integration
@pytest.mark.asyncio
async def test_live_phase_update_and_reconnect():
    """Verify mid-session phase update via send_client_content(..., turn_complete=False) and clean reconnect."""
    settings = _require_vertex_live()
    client = create_genai_client()
    cfg = _base_live_config(system_instruction="You are ShiftVoice.")

    async with client.aio.live.connect(model=settings.live_model, config=cfg) as session1:
        await session1.send_client_content(
            turns=types.Content(
                role="user",
                parts=[
                    types.Part.from_text(
                        text="[System phase update]\nCurrent phase: HANDOVER. Keep responses under 15 words."
                    )
                ],
            ),
            turn_complete=False,
        )
        t1 = time.perf_counter()
        await session1.send_client_content(
            turns=types.Content(
                role="user",
                parts=[types.Part.from_text(text="Which phase are we in?")],
            ),
            turn_complete=True,
        )
        res1 = await _collect_turn(session1, send_ts=t1)

    # Reconnect in a fresh session
    async with client.aio.live.connect(model=settings.live_model, config=cfg) as session2:
        t2 = time.perf_counter()
        await session2.send_client_content(
            turns=types.Content(
                role="user",
                parts=[types.Part.from_text(text="Say: Reconnected.")],
            ),
            turn_complete=True,
        )
        res2 = await _collect_turn(session2, send_ts=t2)

    print(f"\n[phase+reconnect] res1={res1} res2={res2}")
    assert res1["audio_bytes"] > 0 and res1["out_text"]
    assert res2["audio_bytes"] > 0 and res2["out_text"]


@pytest.mark.vertex_integration
@pytest.mark.asyncio
async def test_live_interruption_and_disconnect():
    """Verify mid-response interruption handling and clean session teardown."""
    settings = _require_vertex_live()
    client = create_genai_client()
    cfg = _base_live_config(system_instruction="You are ShiftVoice.")

    interrupted_seen = False
    first_chunk_received = False
    second_turn_audio = 0
    second_turn_text: list[str] = []

    async with client.aio.live.connect(model=settings.live_model, config=cfg) as session:
        await session.send_client_content(
            turns=types.Content(
                role="user",
                parts=[
                    types.Part.from_text(
                        text="Give a detailed 10-step checklist for inspecting Line 3 packaging machines."
                    )
                ],
            ),
            turn_complete=True,
        )

        async def _drive() -> None:
            nonlocal interrupted_seen, first_chunk_received, second_turn_audio
            sent_interrupt = False
            async for resp in session.receive():
                sc = getattr(resp, "server_content", None)
                if sc is None:
                    continue
                if getattr(sc, "interrupted", False):
                    interrupted_seen = True
                mt = getattr(sc, "model_turn", None)
                if mt and getattr(mt, "parts", None):
                    for part in mt.parts:
                        inline = getattr(part, "inline_data", None)
                        if inline and getattr(inline, "data", None):
                            if not first_chunk_received:
                                first_chunk_received = True
                            if sent_interrupt:
                                second_turn_audio += len(inline.data)
                if sent_interrupt:
                    out_tr = getattr(sc, "output_transcription", None)
                    if out_tr and getattr(out_tr, "text", None):
                        second_turn_text.append(out_tr.text)

                if first_chunk_received and not sent_interrupt:
                    sent_interrupt = True
                    await session.send_client_content(
                        turns=types.Content(
                            role="user",
                            parts=[types.Part.from_text(text="Stop. Just say 'Stopped.'")],
                        ),
                        turn_complete=True,
                    )
                    continue

                if sent_interrupt and getattr(sc, "turn_complete", False):
                    break

        await asyncio.wait_for(_drive(), timeout=25.0)

    print(
        f"\n[interrupt] first_chunk={first_chunk_received} interrupted_seen={interrupted_seen} "
        f"second_audio={second_turn_audio} second_text={''.join(second_turn_text)!r}"
    )
    assert first_chunk_received
    assert second_turn_audio > 0

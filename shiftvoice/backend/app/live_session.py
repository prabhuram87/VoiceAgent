"""Gemini Live session manager for ShiftVoice.

Manages one Gemini Live session per browser WebSocket using ``google-genai``
Live API (``client.aio.live.connect`` + ``dispatch_tool_call``):
- Streams 16 kHz 16-bit PCM mono audio from client to Gemini Live
- Streams 24 kHz 16-bit PCM audio from Gemini Live to client
- Handles built-in semantic VAD, interruption events, and optional push-to-talk
- Enables input/output audio transcription
- Dispatches function calls to registered tools
- Supports mid-session system instruction updates on phase change

Note: Text-mode agent evaluation and ADK orchestration live in
``backend.app.tools.registry.run_adk_turn`` (Google ADK ``InMemoryRunner``
+ ``gemini-2.5-flash``), while real-time voice uses Gemini Live directly.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
import uuid
from typing import Any, Awaitable, Callable, Optional

from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from backend.app.asr_normalizer import normalize_transcript
from backend.app.config import get_settings

logger = logging.getLogger("shiftvoice.live")


def create_genai_client() -> genai.Client:
    """Create a Google GenAI client configured for Vertex AI or Gemini API."""
    settings = get_settings()
    if settings.google_genai_use_vertexai:
        return genai.Client(
            vertexai=True,
            project=settings.google_cloud_project or None,
            location=settings.google_cloud_location,
        )
    return genai.Client(api_key=settings.gemini_api_key or None)


class LiveSessionManager:
    """Bridges a FastAPI WebSocket with a Gemini Live API AsyncSession."""

    def __init__(
        self,
        websocket: WebSocket,
        session_id: Optional[str] = None,
        system_instruction: str = "",
        tools: Optional[list[types.Tool]] = None,
        tool_executor: Optional[Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]] = None,
        noise_filter_fn: Optional[Callable[[bytes, Optional[str]], tuple[bytes, float]]] = None,
        metrics_collector: Optional[Any] = None,
        on_phase_event: Optional[Callable[[dict[str, Any]], Awaitable[None]]] = None,
        initial_ptt: bool = False,
    ) -> None:
        self.ws = websocket
        self.session_id = session_id or f"sess-{uuid.uuid4().hex[:8]}"
        self.settings = get_settings()
        self.system_instruction = system_instruction
        self.tools = tools or []
        self.tool_executor = tool_executor
        self.noise_filter_fn = noise_filter_fn
        self.metrics = metrics_collector
        self.on_phase_event = on_phase_event

        self._live_session: Any = None
        self._push_to_talk: bool = initial_ptt
        self._vad_disabled: bool = initial_ptt
        self._noise_mode: str = self.settings.noise_filter
        self._running: bool = False
        self._turn_speech_end_ts: Optional[float] = None
        self._first_audio_recorded: bool = False
        self._last_audio_in_ts: Optional[float] = None
        self._last_client_flush_ms: Optional[float] = None

    def _build_config(self) -> types.LiveConnectConfig:
        """Build LiveConnectConfig with verified SDK types."""
        aad = types.AutomaticActivityDetection(
            disabled=self._push_to_talk,
        )
        config_kwargs: dict[str, Any] = {
            "response_modalities": ["AUDIO"],
            "input_audio_transcription": types.AudioTranscriptionConfig(),
            "output_audio_transcription": types.AudioTranscriptionConfig(),
            "realtime_input_config": types.RealtimeInputConfig(
                automatic_activity_detection=aad,
            ),
        }
        if self.system_instruction:
            config_kwargs["system_instruction"] = types.Content(
                parts=[types.Part.from_text(text=self.system_instruction)]
            )
        if self.tools:
            config_kwargs["tools"] = self.tools
        return types.LiveConnectConfig(**config_kwargs)

    async def send_json(self, payload: dict[str, Any]) -> None:
        """Send a JSON control/UI event to the browser WebSocket."""
        try:
            await self.ws.send_text(json.dumps(payload))
        except Exception:
            pass

    async def update_system_instruction(self, instruction: str) -> None:
        """Update phase context mid-session safely.

        Note: Live API ``send_context_update`` requires project-level allowlisting
        (returns 1007 ``context_update is not enabled for the project`` when disabled),
        so we inject a non-completing context turn via ``send_client_content``.
        """
        self.system_instruction = instruction
        if self._live_session is not None:
            try:
                await self._live_session.send_client_content(
                    turns=types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=f"[System phase update]\n{instruction}")],
                    ),
                    turn_complete=False,
                )
                logger.info("Updated Live phase context for session %s", self.session_id)
            except Exception as exc:
                logger.warning("Failed mid-session context update: %s", exc)

    async def inject_text_turn(self, text: str) -> None:
        """Send a text prompt into the active Live session."""
        if self._live_session is not None:
            self._turn_speech_end_ts = time.perf_counter()
            self._first_audio_recorded = False
            await self._live_session.send_client_content(
                turns=types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=text)],
                ),
                turn_complete=True,
            )

    async def run(self) -> None:
        """Connect to Gemini Live and run bidirectional streaming loops."""
        self._running = True
        await self.send_json({
            "type": "session_ready",
            "session_id": self.session_id,
            "model": self.settings.live_model,
            "input_sample_rate": self.settings.input_sample_rate,
            "output_sample_rate": self.settings.output_sample_rate,
        })

        client = create_genai_client()
        config = self._build_config()

        try:
            async with client.aio.live.connect(
                model=self.settings.live_model,
                config=config,
            ) as session:
                self._live_session = session
                await self.send_json({"type": "live_connected", "session_id": self.session_id})

                client_task = asyncio.create_task(self._client_to_live_loop(session))
                live_task = asyncio.create_task(self._live_receive_forever(session))

                done, pending = await asyncio.wait(
                    {client_task, live_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                for task in done:
                    exc = task.exception()
                    if exc and not isinstance(exc, (WebSocketDisconnect, asyncio.CancelledError)):
                        logger.error("Live loop error: %s", exc)
                        await self.send_json({"type": "error", "message": str(exc)})
        except WebSocketDisconnect:
            logger.info("Client disconnected: %s", self.session_id)
        except Exception as exc:
            logger.exception("Live session connection error for %s", self.session_id)
            await self.send_json({
                "type": "error",
                "message": f"Gemini Live connection failed: {exc}",
            })
        finally:
            self._running = False
            self._live_session = None

    async def _client_to_live_loop(self, session: Any) -> None:
        """Read audio bytes or JSON control messages from the browser WebSocket."""
        while self._running:
            message = await self.ws.receive()
            if message.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect()

            if "bytes" in message and message["bytes"] is not None:
                pcm_bytes: bytes = message["bytes"]
                if self.noise_filter_fn and self._noise_mode != "off":
                    pcm_bytes, added_ms = self.noise_filter_fn(pcm_bytes, self._noise_mode)
                    if self.metrics:
                        self.metrics.record_noise_latency(added_ms)

                self._last_audio_in_ts = time.perf_counter()
                await session.send_realtime_input(
                    audio=types.Blob(
                        data=pcm_bytes,
                        mime_type=f"audio/pcm;rate={self.settings.input_sample_rate}",
                    )
                )
                # Yield slightly so buffered bursts do not trigger Gemini Live 1011 rate limit
                await asyncio.sleep(0.02)
            elif "text" in message and message["text"] is not None:
                try:
                    data = json.loads(message["text"])
                except json.JSONDecodeError:
                    continue
                await self._handle_client_control(session, data)

    async def _handle_client_control(self, session: Any, data: dict[str, Any]) -> None:
        """Handle control messages from browser UI."""
        msg_type = data.get("type")
        if msg_type == "ptt_start":
            self._push_to_talk = True
            if self._vad_disabled:
                await session.send_realtime_input(activity_start=types.ActivityStart())
        elif msg_type == "ptt_end":
            self._turn_speech_end_ts = time.perf_counter()
            self._first_audio_recorded = False
            if data.get("client_flush_ms") is not None:
                self._last_client_flush_ms = float(data["client_flush_ms"])
            if self._vad_disabled:
                await session.send_realtime_input(activity_end=types.ActivityEnd())
        elif msg_type == "set_ptt_mode":
            requested = bool(data.get("enabled", False))
            self._push_to_talk = requested
            if requested != self._vad_disabled:
                logger.info(
                    "set_ptt_mode=%s for session %s; VAD config (disabled=%s) is bound at session connect.",
                    requested,
                    self.session_id,
                    self._vad_disabled,
                )
            await self.send_json({
                "type": "ptt_mode",
                "enabled": self._push_to_talk,
                "vad_disabled_at_connect": self._vad_disabled,
            })
        elif msg_type == "client_metrics":
            if data.get("client_flush_ms") is not None:
                self._last_client_flush_ms = float(data["client_flush_ms"])
        elif msg_type == "set_noise_filter":
            self._noise_mode = str(data.get("mode", "off"))
            await self.send_json({"type": "noise_filter", "mode": self._noise_mode})
        elif msg_type == "text_input":
            text = str(data.get("text", "")).strip()
            if text:
                await self.inject_text_turn(text)
        elif msg_type == "audio_base64":
            raw = base64.b64decode(data["data"])
            if self.noise_filter_fn and self._noise_mode != "off":
                raw, added_ms = self.noise_filter_fn(raw, self._noise_mode)
                if self.metrics:
                    self.metrics.record_noise_latency(added_ms)
            self._last_audio_in_ts = time.perf_counter()
            await session.send_realtime_input(
                audio=types.Blob(
                    data=raw,
                    mime_type=f"audio/pcm;rate={self.settings.input_sample_rate}",
                )
            )
        elif msg_type == "phase_event" and self.on_phase_event:
            await self.on_phase_event(data)

    async def _live_receive_forever(self, session: Any) -> None:
        """Continuously re-enter session.receive() across turns while the session is active."""
        while self._running:
            await self._live_to_client_loop(session)

    async def _live_to_client_loop(self, session: Any) -> None:
        """Receive audio, transcriptions, interruptions, and tool calls for one model turn."""
        async for response in session.receive():
            if not self._running:
                break

            # Track VAD end-of-speech signal if emitted
            vad_sig = getattr(response, "voice_activity_detection_signal", None)
            if vad_sig is not None:
                vad_type = getattr(vad_sig, "vad_signal_type", None)
                if str(vad_type).endswith("EOS") or "END" in str(vad_type).upper():
                    self._turn_speech_end_ts = time.perf_counter()
                    self._first_audio_recorded = False

            # Usage metadata
            usage = getattr(response, "usage_metadata", None)
            if usage is not None and self.metrics:
                self.metrics.record_usage(usage)

            # Server content: audio, transcriptions, interruptions
            server_content = getattr(response, "server_content", None)
            if server_content is not None:
                if getattr(server_content, "interrupted", False):
                    if self.metrics:
                        self.metrics.record_interruption()
                    await self.send_json({
                        "type": "interrupted",
                        "timestamp": time.time(),
                    })
                    self._first_audio_recorded = False
                    self._turn_speech_end_ts = None

                in_tr = getattr(server_content, "input_transcription", None)
                if in_tr and getattr(in_tr, "text", None):
                    if self._turn_speech_end_ts is None:
                        self._turn_speech_end_ts = self._last_audio_in_ts or time.perf_counter()
                    norm = normalize_transcript(in_tr.text)
                    if self.metrics and hasattr(self.metrics, "record_transcript"):
                        self.metrics.record_transcript(
                            raw_text=norm.raw_text,
                            normalized_text=norm.normalized_text,
                            corrections=norm.corrections,
                        )
                    await self.send_json({
                        "type": "transcript",
                        "speaker": "user",
                        "text": in_tr.text,
                        "raw_text": norm.raw_text,
                        "normalized_text": norm.normalized_text,
                        "corrections": norm.corrections,
                        "ambiguous_candidates": norm.ambiguous_candidates,
                        "finished": bool(getattr(in_tr, "finished", False)),
                    })

                out_tr = getattr(server_content, "output_transcription", None)
                if out_tr and getattr(out_tr, "text", None):
                    await self.send_json({
                        "type": "transcript",
                        "speaker": "agent",
                        "text": out_tr.text,
                        "finished": bool(getattr(out_tr, "finished", False)),
                    })

                model_turn = getattr(server_content, "model_turn", None)
                if model_turn and getattr(model_turn, "parts", None):
                    for part in model_turn.parts:
                        inline_data = getattr(part, "inline_data", None)
                        if inline_data and getattr(inline_data, "data", None):
                            if not self._first_audio_recorded:
                                ref_ts = self._turn_speech_end_ts or self._last_audio_in_ts
                                if ref_ts is not None:
                                    latency_ms = (time.perf_counter() - ref_ts) * 1000.0
                                    if self.metrics:
                                        self.metrics.record_latency(latency_ms)
                                    await self.send_json({
                                        "type": "latency",
                                        "latency_ms": round(latency_ms, 1),
                                    })
                                self._first_audio_recorded = True
                            await self.ws.send_bytes(inline_data.data)
                        elif getattr(part, "text", None):
                            await self.send_json({
                                "type": "agent_text",
                                "text": part.text,
                            })

                if getattr(server_content, "turn_complete", False):
                    self._turn_speech_end_ts = None
                    self._first_audio_recorded = False
                    await self.send_json({"type": "turn_complete"})

            # Tool calls
            tool_call = getattr(response, "tool_call", None)
            if tool_call and getattr(tool_call, "function_calls", None):
                function_responses: list[types.FunctionResponse] = []
                for fc in tool_call.function_calls:
                    args = dict(fc.args) if fc.args else {}
                    if self.metrics:
                        self.metrics.record_tool_call()
                    if self.tool_executor:
                        result = await self.tool_executor(fc.name, args)
                    else:
                        result = {"error": f"No executor registered for {fc.name}"}

                    await self.send_json({
                        "type": "tool_event",
                        "tool": fc.name,
                        "args": args,
                        "result": result,
                    })
                    function_responses.append(
                        types.FunctionResponse(
                            id=fc.id,
                            name=fc.name,
                            response={"result": result},
                        )
                    )
                await session.send_tool_response(function_responses=function_responses)

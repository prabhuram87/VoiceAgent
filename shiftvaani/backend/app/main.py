"""FastAPI entrypoint for ShiftVaani."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.app.audio.noise import make_noise_filter
from backend.app.config import ROOT_DIR, get_settings
from backend.app.flow import FlowStateMachine, Phase
from backend.app.guard import get_action_guard
from backend.app.live_session import LiveSessionManager
from backend.app.metrics import get_metrics
from backend.app.store.db import log_audit
from backend.app.store.seed import seed_database
from backend.app.tools.lookup_equipment import get_glossary_resolver
from backend.app.tools.registry import (
    dispatch_tool_call,
    execute_write_tool,
    get_live_tool_declarations,
)
from backend.app.tools.search_knowledge import get_search_backend

settings = get_settings()
logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("shiftvaani.main")

# Active sessions keyed by session_id
_active_sessions: dict[str, tuple[LiveSessionManager, FlowStateMachine]] = {}
_default_flow = FlowStateMachine(initial_phase=Phase.IDLE)


@asynccontextmanager
async def lifespan(app: FastAPI):
    counts = seed_database()
    get_search_backend()
    logger.info("ShiftVaani startup complete (seeded=%s)", counts)
    yield


app = FastAPI(title="ShiftVaani", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class PhaseRequest(BaseModel):
    phase: str
    session_id: Optional[str] = None
    listener_lang: Optional[str] = None


class ConfirmRequest(BaseModel):
    pending_id: str
    user_confirmed: bool
    session_id: Optional[str] = None


class GlossaryLearnRequest(BaseModel):
    term: str
    target_id: str
    target_type: str = "equipment"
    lang: str = "hi"


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse(
        {
            "status": "ok",
            "service": "shiftvaani",
            "live_model": settings.live_model,
            "noise_filter": settings.noise_filter,
        }
    )


@app.get("/api/metrics")
async def api_metrics() -> JSONResponse:
    return JSONResponse(get_metrics().snapshot())


@app.post("/api/phase")
async def api_phase(req: PhaseRequest) -> JSONResponse:
    try:
        target = Phase(req.phase.upper())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid phase: {req.phase}")

    if req.session_id and req.session_id in _active_sessions:
        mgr, flow = _active_sessions[req.session_id]
        flow.transition(target, force=True)
        if req.listener_lang:
            flow.listener_lang = req.listener_lang
        await mgr.update_system_instruction(flow.build_system_instruction())
        await mgr.send_json({"type": "phase_changed", "phase": flow.phase.value})
        return JSONResponse({"phase": flow.phase.value, "session_id": req.session_id})

    for sid, (mgr, flow) in list(_active_sessions.items()):
        flow.transition(target, force=True)
        if req.listener_lang:
            flow.listener_lang = req.listener_lang
        await mgr.update_system_instruction(flow.build_system_instruction())
        await mgr.send_json({"type": "phase_changed", "phase": flow.phase.value})

    _default_flow.transition(target, force=True)
    return JSONResponse({"phase": _default_flow.phase.value})


@app.post("/api/confirm")
async def api_confirm(req: ConfirmRequest) -> JSONResponse:
    guard = get_action_guard()
    metrics = get_metrics()
    sid = req.session_id
    if not sid:
        pending = guard._pending.get(req.pending_id)
        sid = pending.session_id if pending else "default"

    res = guard.confirm_action(
        session_id=sid,
        pending_id=req.pending_id,
        user_confirmed=req.user_confirmed,
        executor=execute_write_tool,
    )
    if res.get("executed"):
        metrics.record_confirmation()
    else:
        metrics.record_rejection()

    if sid in _active_sessions:
        mgr, flow = _active_sessions[sid]
        flow.transition(Phase.QUERY, force=True)
        await mgr.update_system_instruction(flow.build_system_instruction())
        await mgr.send_json({"type": "phase_changed", "phase": flow.phase.value})
    return JSONResponse(res)


@app.post("/api/glossary/learn")
async def api_glossary_learn(req: GlossaryLearnRequest) -> JSONResponse:
    entry = get_glossary_resolver().learn_mapping(
        term=req.term,
        target_id=req.target_id,
        target_type=req.target_type,
        lang=req.lang,
    )
    log_audit("system", "glossary_learned", payload=entry)
    return JSONResponse({"status": "learned", "entry": entry})


@app.websocket("/ws/voice")
async def ws_voice(
    websocket: WebSocket,
    lang: str = Query(default="hi-en"),
    ptt: bool = Query(default=False),
) -> None:
    await websocket.accept()
    flow = FlowStateMachine(initial_phase=_default_flow.phase, listener_lang=lang)
    metrics = get_metrics()
    noise_fn = make_noise_filter(
        mode=settings.noise_filter,
        sample_rate=settings.input_sample_rate,
    )

    mgr: Optional[LiveSessionManager] = None

    async def tool_exec(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        sid = mgr.session_id if mgr else "unknown"
        prev_phase = flow.phase
        result = await dispatch_tool_call(
            session_id=sid,
            tool_name=tool_name,
            args=args,
            metrics=metrics,
            flow=flow,
        )
        if flow.phase != prev_phase and mgr is not None:
            await mgr.update_system_instruction(flow.build_system_instruction())
            await mgr.send_json({"type": "phase_changed", "phase": flow.phase.value})
        return result

    mgr = LiveSessionManager(
        websocket=websocket,
        system_instruction=flow.build_system_instruction(),
        tools=get_live_tool_declarations(),
        tool_executor=tool_exec,
        noise_filter_fn=noise_fn,
        metrics_collector=metrics,
        initial_ptt=ptt,
    )
    _active_sessions[mgr.session_id] = (mgr, flow)
    try:
        await mgr.run()
    finally:
        _active_sessions.pop(mgr.session_id, None)


frontend_dir = ROOT_DIR / "frontend"
if frontend_dir.exists():
    app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")

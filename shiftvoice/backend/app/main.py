"""FastAPI entrypoint for ShiftVoice."""

from __future__ import annotations

import hmac
import logging
import uuid
from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.app.audio.noise import get_noise_backend_name, make_noise_filter
from backend.app.config import ROOT_DIR, get_settings
from backend.app.flow import FlowStateMachine, Phase
from backend.app.guard import get_action_guard
from backend.app.live_session import LiveSessionManager
from backend.app.metrics import get_aggregate_metrics, get_session_metrics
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
logger = logging.getLogger("shiftvoice.main")

# Active sessions keyed by session_id
_active_sessions: dict[str, tuple[LiveSessionManager, FlowStateMachine]] = {}
_default_flow = FlowStateMachine(initial_phase=Phase.IDLE)


@asynccontextmanager
async def lifespan(app: FastAPI):
    counts = seed_database()
    reconciled = get_action_guard().reconcile_stale_actions()
    if reconciled:
        logger.warning(
            "Reconciled %d stale PROCESSING action(s) on startup: %s",
            len(reconciled),
            [item["pending_id"] for item in reconciled],
        )
    get_search_backend()
    logger.info("ShiftVoice startup complete (seeded=%s, reconciled=%d)", counts, len(reconciled))
    yield


app = FastAPI(title="ShiftVoice", version="0.1.0", lifespan=lifespan)

allowed_origins = [
    o.strip() for o in settings.cors_allowed_origins.split(",") if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
)


def _check_token(candidate: Optional[str]) -> bool:
    expected = get_settings().demo_access_token
    if not expected:
        return True
    if not candidate:
        return False
    return hmac.compare_digest(candidate.strip(), expected)


async def require_api_auth(
    authorization: Optional[str] = Header(default=None),
    x_api_key: Optional[str] = Header(default=None),
) -> None:
    if not get_settings().demo_access_token:
        return
    bearer = None
    if authorization and authorization.lower().startswith("bearer "):
        bearer = authorization[7:].strip()
    if not (_check_token(bearer) or _check_token(x_api_key)):
        raise HTTPException(status_code=401, detail="Unauthorized: valid Bearer token or X-API-Key required.")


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
    s = get_settings()
    return JSONResponse(
        {
            "status": "ok",
            "service": "shiftvoice",
            "live_model": s.live_model,
            "noise_filter": s.noise_filter,
            "noise_backend": get_noise_backend_name(
                s.noise_filter, sample_rate=s.input_sample_rate
            ),
            "auth_required": bool(s.demo_access_token),
        }
    )


@app.get("/api/metrics", dependencies=[Depends(require_api_auth)])
async def api_metrics(session_id: Optional[str] = Query(default=None)) -> JSONResponse:
    if session_id:
        return JSONResponse({"session_id": session_id, **get_session_metrics(session_id).snapshot()})
    return JSONResponse(get_aggregate_metrics())


@app.post("/api/phase", dependencies=[Depends(require_api_auth)])
async def api_phase(req: PhaseRequest) -> JSONResponse:
    try:
        target = Phase(req.phase.upper())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid phase: {req.phase}")

    if req.session_id:
        if req.session_id not in _active_sessions:
            raise HTTPException(status_code=404, detail=f"Session '{req.session_id}' not found.")
        mgr, flow = _active_sessions[req.session_id]
        flow.transition(target, force=True)
        if req.listener_lang:
            flow.listener_lang = req.listener_lang
        await mgr.update_system_instruction(flow.build_system_instruction())
        await mgr.send_json({"type": "phase_changed", "phase": flow.phase.value})
        return JSONResponse({"phase": flow.phase.value, "session_id": req.session_id})

    if _active_sessions:
        raise HTTPException(
            status_code=400,
            detail="session_id is required when active sessions exist.",
        )

    _default_flow.transition(target, force=True)
    if req.listener_lang:
        _default_flow.listener_lang = req.listener_lang
    return JSONResponse({"phase": _default_flow.phase.value})


@app.post("/api/confirm", dependencies=[Depends(require_api_auth)])
async def api_confirm(req: ConfirmRequest) -> JSONResponse:
    guard = get_action_guard()
    sid = req.session_id or guard.get_pending_session_id(req.pending_id) or "default"
    metrics = get_session_metrics(sid)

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

    if (res.get("executed") or res.get("cancelled")) and sid in _active_sessions:
        mgr, flow = _active_sessions[sid]
        flow.transition(Phase.QUERY, force=True)
        await mgr.update_system_instruction(flow.build_system_instruction())
        await mgr.send_json({"type": "phase_changed", "phase": flow.phase.value})
        try:
            if res.get("executed"):
                sync_note = (
                    f"[System notice: User confirmed action {req.pending_id} "
                    f"({res.get('tool')}) in the UI. Execution result: {res.get('result')}. "
                    f"Briefly acknowledge this to the user and continue.]"
                )
            else:
                sync_note = (
                    f"[System notice: User cancelled pending action {req.pending_id} in the UI. "
                    f"Do not execute it. Briefly acknowledge cancellation.]"
                )
            await mgr.inject_text_turn(sync_note)
        except Exception as exc:
            logger.warning("Failed to synchronize Live session %s on UI confirm: %s", sid, exc)

    return JSONResponse(res)


@app.post("/api/glossary/learn", dependencies=[Depends(require_api_auth)])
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
    token: Optional[str] = Query(default=None),
) -> None:
    if get_settings().demo_access_token:
        auth_header = websocket.headers.get("authorization")
        bearer = auth_header[7:].strip() if auth_header and auth_header.lower().startswith("bearer ") else None
        if not (_check_token(token) or _check_token(bearer)):
            await websocket.close(code=1008, reason="Unauthorized")
            return
    await websocket.accept()
    session_id = f"sess-{uuid.uuid4().hex[:8]}"
    flow = FlowStateMachine(initial_phase=_default_flow.phase, listener_lang=lang)
    metrics = get_session_metrics(session_id)
    noise_fn = make_noise_filter(
        mode=settings.noise_filter,
        sample_rate=settings.input_sample_rate,
    )

    mgr: Optional[LiveSessionManager] = None

    async def tool_exec(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        prev_phase = flow.phase
        result = await dispatch_tool_call(
            session_id=session_id,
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
        session_id=session_id,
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

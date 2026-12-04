"""FastAPI entrypoint for ShiftVoice."""

from __future__ import annotations

import logging
import secrets
from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.app.audio.noise import get_noise_backend_name, make_noise_filter
from backend.app.auth import (
    authenticate_token,
    check_ws_rate_limit,
    extract_bearer_token,
    get_client_ip,
    issue_ws_ticket,
    require_api_auth,
    validate_auth_config,
    validate_cors_origins,
    verify_ws_ticket,
)
from backend.app.cmms import ensure_outbox_table, reconcile_stale_outbox
from backend.app.config import ROOT_DIR, get_settings, validate_cmms_config
from backend.app.flow import FlowStateMachine, Phase
from backend.app.guard import get_action_guard
from backend.app.live_session import LiveSessionManager
from backend.app.metrics import get_aggregate_metrics, get_session_metrics
from backend.app.store.db import get_connection, log_audit
from backend.app.store.seed import seed_database
from backend.app.store.storage import get_storage_backend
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
_session_owners: dict[str, str] = {}
_default_flow = FlowStateMachine(initial_phase=Phase.IDLE)


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_auth_config()
    validate_cmms_config()
    counts = seed_database()
    reconciled = get_action_guard().reconcile_stale_actions()
    reconciled_outbox = reconcile_stale_outbox()
    expired_sessions = get_storage_backend().expire_stale_sessions()
    if reconciled:
        logger.warning(
            "Reconciled %d stale PROCESSING action(s) on startup: %s",
            len(reconciled),
            [item["pending_id"] for item in reconciled],
        )
    if reconciled_outbox:
        logger.warning(
            "Recovered %d stale SYNCING CMMS outbox item(s) on startup: %s",
            len(reconciled_outbox),
            [item["outbox_id"] for item in reconciled_outbox],
        )
    get_search_backend()
    logger.info(
        "ShiftVoice startup complete (seeded=%s, reconciled_actions=%d, reconciled_outbox=%d)",
        counts,
        len(reconciled),
        len(reconciled_outbox),
    )
    yield
    # Graceful shutdown: stop active WebSocket live sessions cleanly
    for sid, (mgr, _) in list(_active_sessions.items()):
        try:
            mgr._running = False
        except Exception:
            pass
    _active_sessions.clear()


app = FastAPI(title="ShiftVoice", version="0.1.0", lifespan=lifespan)

allowed_origins = validate_cors_origins(
    [o.strip() for o in settings.cors_allowed_origins.split(",") if o.strip()],
    allow_credentials=False,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
)


@app.middleware("http")
async def enforce_request_size_limit(request: Request, call_next):
    max_bytes = get_settings().max_request_bytes
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > max_bytes:
                return JSONResponse(status_code=413, content={"detail": "Payload Too Large"})
        except ValueError:
            return JSONResponse(status_code=400, content={"detail": "Invalid Content-Length header"})
    body = await request.body()
    if len(body) > max_bytes:
        return JSONResponse(status_code=413, content={"detail": "Payload Too Large"})
    return await call_next(request)


@app.exception_handler(Exception)
async def safe_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error("Unhandled error on %s %s: %s", request.method, request.url.path, type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


def _assert_session_owner(session_id: Optional[str], principal: str) -> None:
    if not session_id:
        return
    owner = _session_owners.get(session_id)
    if owner is None:
        persisted = get_storage_backend().get_session(session_id)
        if persisted is not None:
            owner = persisted.get("owner_principal")
    if owner is not None and owner != principal:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: session belongs to another principal.",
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
            "cmms_mode": s.cmms_mode or "unconfigured",
            "auth_required": bool(s.demo_access_token),
        }
    )


@app.get("/health/live")
async def health_live() -> JSONResponse:
    """Liveness probe for Cloud Run."""
    return JSONResponse({"status": "alive", "service": "shiftvoice"})


@app.get("/health/ready")
async def health_ready() -> JSONResponse:
    """Readiness probe validating DB, outbox, search index, and config without exposing secrets."""
    s = get_settings()
    checks: dict[str, bool] = {
        "auth_config": False,
        "cmms_config": False,
        "database": False,
        "outbox": False,
        "search_index": False,
    }
    try:
        validate_auth_config(s)
        checks["auth_config"] = True
    except Exception:
        checks["auth_config"] = False

    try:
        validate_cmms_config(s)
        checks["cmms_config"] = True
    except Exception:
        checks["cmms_config"] = False

    try:
        conn = get_connection()
        try:
            conn.execute("SELECT 1").fetchone()
            checks["database"] = True
            ensure_outbox_table()
            conn.execute("SELECT 1 FROM cmms_outbox LIMIT 1").fetchone()
            checks["outbox"] = True
        finally:
            conn.close()
    except Exception:
        pass

    try:
        backend = get_search_backend()
        checks["search_index"] = len(getattr(backend, "meta", [])) > 0
    except Exception:
        checks["search_index"] = False

    ready = all(checks.values())
    status_code = 200 if ready else 503
    return JSONResponse(
        status_code=status_code,
        content={
            "status": "ready" if ready else "not_ready",
            "service": "shiftvoice",
            "cmms_mode": s.cmms_mode or "unconfigured",
            "noise_backend": get_noise_backend_name(
                s.noise_filter, sample_rate=s.input_sample_rate
            ),
            "checks": checks,
        },
    )


@app.post("/api/ws-ticket")
async def api_ws_ticket(principal: str = Depends(require_api_auth)) -> JSONResponse:
    ticket, expires_in = issue_ws_ticket(principal)
    return JSONResponse({"ticket": ticket, "expires_in": expires_in})


@app.get("/api/metrics")
async def api_metrics(
    session_id: Optional[str] = Query(default=None),
    principal: str = Depends(require_api_auth),
) -> JSONResponse:
    if session_id:
        _assert_session_owner(session_id, principal)
        return JSONResponse({"session_id": session_id, **get_session_metrics(session_id).snapshot()})
    return JSONResponse(get_aggregate_metrics())


@app.get("/api/floor-state")
async def api_floor_state(principal: str = Depends(require_api_auth)) -> JSONResponse:
    """Return real-time Line 3 equipment status, spare parts stock, and work orders from SQLite."""
    conn = get_connection()
    try:
        eq_rows = conn.execute("SELECT id, name, area, type FROM equipment ORDER BY id LIMIT 6").fetchall()
        open_handovers = conn.execute(
            "SELECT id, equipment_id, severity, issue, status FROM handovers WHERE status = 'open'"
        ).fetchall()
        wo_rows = conn.execute(
            "SELECT wo_id, equipment_id, summary, priority, due, status FROM work_orders ORDER BY created_at DESC LIMIT 5"
        ).fetchall()
        stock_rows = conn.execute(
            "SELECT part_id, name, qty, bin FROM stock ORDER BY qty ASC, part_id ASC LIMIT 6"
        ).fetchall()
        mutations = conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE event_type = 'confirm_executed'"
        ).fetchone()[0]

        sev_by_eq: dict[str, str] = {}
        for h in open_handovers:
            eq_id = h["equipment_id"]
            sev = str(h["severity"]).lower()
            rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
            if eq_id not in sev_by_eq or rank.get(sev, 9) < rank.get(sev_by_eq[eq_id], 9):
                sev_by_eq[eq_id] = sev

        equipment = [
            {
                "id": r["id"],
                "name": r["name"],
                "area": r["area"],
                "type": r["type"],
                "status": sev_by_eq.get(r["id"], "running").upper(),
            }
            for r in eq_rows
        ]
        stock = [dict(r) for r in stock_rows]
        work_orders = [dict(r) for r in wo_rows]
        return JSONResponse(
            {
                "equipment": equipment,
                "stock": stock,
                "work_orders": work_orders,
                "committed_mutations": int(mutations),
            }
        )
    finally:
        conn.close()


@app.post("/api/phase")
async def api_phase(
    req: PhaseRequest,
    principal: str = Depends(require_api_auth),
) -> JSONResponse:
    try:
        target = Phase(req.phase.upper())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid phase: {req.phase}")

    if req.session_id:
        _assert_session_owner(req.session_id, principal)
        if req.session_id not in _active_sessions:
            raise HTTPException(status_code=404, detail=f"Session '{req.session_id}' not found.")
        mgr, flow = _active_sessions[req.session_id]
        flow.transition(target, force=True)
        if req.listener_lang:
            flow.listener_lang = req.listener_lang
        get_storage_backend().upsert_session(
            req.session_id,
            principal,
            phase=flow.phase.value,
            listener_lang=flow.listener_lang,
            ttl_seconds=get_settings().session_ttl_seconds,
        )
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


@app.post("/api/confirm")
async def api_confirm(
    req: ConfirmRequest,
    principal: str = Depends(require_api_auth),
) -> JSONResponse:
    guard = get_action_guard()
    pending_sid = guard.get_pending_session_id(req.pending_id)
    _assert_session_owner(req.session_id, principal)
    _assert_session_owner(pending_sid, principal)
    sid = req.session_id or pending_sid or "default"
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


@app.post("/api/glossary/learn")
async def api_glossary_learn(
    req: GlossaryLearnRequest,
    principal: str = Depends(require_api_auth),
) -> JSONResponse:
    entry = get_glossary_resolver().learn_mapping(
        term=req.term,
        target_id=req.target_id,
        target_type=req.target_type,
        lang=req.lang,
    )
    log_audit(principal, "glossary_learned", payload=entry)
    return JSONResponse({"status": "learned", "entry": entry})


@app.websocket("/ws/voice")
async def ws_voice(
    websocket: WebSocket,
    lang: str = Query(default="hi-en"),
    ptt: bool = Query(default=False),
    ticket: Optional[str] = Query(default=None),
    token: Optional[str] = Query(default=None),
) -> None:
    s = get_settings()
    try:
        validate_auth_config(s)
    except RuntimeError:
        await websocket.close(code=1008, reason="Service misconfigured")
        return

    if not check_ws_rate_limit(get_client_ip(websocket), s):
        await websocket.close(code=1008, reason="Rate limit exceeded")
        return

    if token is not None:
        await websocket.close(code=1008, reason="Unauthorized")
        return

    principal: Optional[str] = None
    if ticket is not None:
        principal = verify_ws_ticket(ticket, s)
        if not principal:
            await websocket.close(code=1008, reason="Unauthorized")
            return
    else:
        bearer = extract_bearer_token(websocket.headers.get("authorization"))
        if bearer is not None:
            principal = authenticate_token(bearer, s)
            if not principal:
                await websocket.close(code=1008, reason="Unauthorized")
                return
        elif s.demo_access_token.strip():
            await websocket.close(code=1008, reason="Unauthorized")
            return
        else:
            principal = "dev-anonymous"

    await websocket.accept()
    session_id = f"sess-{secrets.token_urlsafe(12)}"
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
            get_storage_backend().upsert_session(
                session_id,
                principal,
                phase=flow.phase.value,
                listener_lang=flow.listener_lang,
                ttl_seconds=s.session_ttl_seconds,
            )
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
    _session_owners[mgr.session_id] = principal
    get_storage_backend().upsert_session(
        mgr.session_id,
        principal,
        phase=flow.phase.value,
        listener_lang=flow.listener_lang,
        ttl_seconds=s.session_ttl_seconds,
    )
    try:
        await mgr.run()
    finally:
        _active_sessions.pop(mgr.session_id, None)
        _session_owners.pop(mgr.session_id, None)


frontend_dir = ROOT_DIR / "frontend"
if frontend_dir.exists():
    app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")

"""Tool declarations, ADK FunctionTool wrappers, and guarded dispatcher.

Architecture note:
- Real-time bidirectional 16 kHz / 24 kHz PCM audio sessions in
  ``backend.app.live_session.LiveSessionManager`` use ``google-genai``'s
  ``client.aio.live.connect`` + ``dispatch_tool_call``.
- Text-mode agent orchestration and agent-level evaluation use Google ADK
  (``google.adk.agents.Agent`` + ``google.adk.runners.InMemoryRunner``) with
  ``build_adk_tools()`` and ``run_adk_turn()`` backed by ``TEXT_MODEL``
  (default ``gemini-2.5-flash``).
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Optional

from google.adk.agents import Agent
from google.adk.runners import InMemoryRunner
from google.adk.tools import FunctionTool
from google.genai import types

from backend.app.cmms import ENTITY_WORK_ORDER, FAILED_REQUIRES_REVIEW, enqueue_and_sync
from backend.app.config import get_settings
from backend.app.flow import FlowStateMachine, Phase
from backend.app.guard import get_action_guard
from backend.app.store.db import log_audit
from backend.app.tools.check_spare_stock import check_spare_stock
from backend.app.tools.create_work_order import create_work_order
from backend.app.tools.flag_safety_issue import flag_safety_issue
from backend.app.tools.get_briefing import get_briefing
from backend.app.tools.log_handover import log_handover
from backend.app.tools.lookup_equipment import lookup_equipment
from backend.app.tools.save_knowledge_entry import save_knowledge_entry
from backend.app.tools.search_knowledge import search_knowledge

WRITE_EXECUTORS = {
    "log_handover": lambda args, idempotency_key=None: log_handover(
        args,
        idempotency_key=idempotency_key,
    ),
    "create_work_order": lambda args, idempotency_key=None: create_work_order(
        equipment_id=args["equipment_id"],
        summary=args["summary"],
        priority=args["priority"],
        due=args["due"],
        idempotency_key=idempotency_key,
    ),
    "flag_safety_issue": lambda args, idempotency_key=None: flag_safety_issue(
        equipment_id=args["equipment_id"],
        description=args["description"],
        idempotency_key=idempotency_key,
    ),
    "save_knowledge_entry": lambda args, idempotency_key=None: save_knowledge_entry(
        equipment_id=args["equipment_id"],
        symptom=args["symptom"],
        cause=args["cause"],
        fix=args["fix"],
        source_handover_id=args.get("source_handover_id", "manual"),
        idempotency_key=idempotency_key,
    ),
}


def execute_write_tool(
    tool_name: str,
    args: dict[str, Any],
    idempotency_key: Optional[str] = None,
) -> dict[str, Any]:
    """Internal executor called ONLY by ActionGuard after valid confirmation."""
    fn = WRITE_EXECUTORS.get(tool_name)
    if fn is None:
        return {"error": f"Unknown write tool: {tool_name}"}
    effective_key = idempotency_key or args.get("_idempotency_key")
    clean_args = {k: v for k, v in args.items() if k != "_idempotency_key"} if "_idempotency_key" in args else args
    return fn(clean_args, effective_key)


def get_live_tool_declarations() -> list[types.Tool]:
    """Strict JSON-schema FunctionDeclarations for Gemini Live."""
    declarations = [
        types.FunctionDeclaration(
            name="lookup_equipment",
            description="Resolve spoken equipment or spare part name (English, Hindi, Tamil) to canonical equipment_id.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "term": types.Schema(type=types.Type.STRING, description="Spoken equipment or part term."),
                    "area": types.Schema(type=types.Type.STRING, description="Optional area such as Infeed, Outfeed, Sealing."),
                },
                required=["term"],
            ),
        ),
        types.FunctionDeclaration(
            name="search_knowledge",
            description="Search manuals, past tickets, handovers, and resolved knowledge entries.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "query": types.Schema(type=types.Type.STRING, description="Search query."),
                    "lang": types.Schema(type=types.Type.STRING, description="Optional language code."),
                    "top_k": types.Schema(type=types.Type.INTEGER, description="Max passages (1-4)."),
                },
                required=["query"],
            ),
        ),
        types.FunctionDeclaration(
            name="get_briefing",
            description="Get open handover and work order items sorted by severity for shift briefing.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "area": types.Schema(type=types.Type.STRING, description="Line or area, e.g., Line 3."),
                    "shift": types.Schema(type=types.Type.STRING, description="Shift name, e.g., Morning."),
                },
                required=["area", "shift"],
            ),
        ),
        types.FunctionDeclaration(
            name="check_spare_stock",
            description="Check spare part stock quantity and bin location.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "part_id": types.Schema(type=types.Type.STRING, description="Canonical part ID e.g. SEN-LBL-OPT."),
                },
                required=["part_id"],
            ),
        ),
        types.FunctionDeclaration(
            name="propose_action",
            description=(
                "Propose a write action (log_handover, create_work_order, flag_safety_issue, save_knowledge_entry). "
                "Does NOT execute yet; returns readback text to speak to the user for yes/no confirmation. "
                "Required args by tool: "
                "log_handover -> {record: {equipment_id, issue, action_taken, open_risk, follow_up_due (YYYY-MM-DD HH:MM), owner}}; "
                "create_work_order -> {equipment_id, summary, priority (low|medium|high|critical), due (YYYY-MM-DD HH:MM)}; "
                "flag_safety_issue -> {equipment_id, description}; "
                "save_knowledge_entry -> {equipment_id, symptom, cause, fix, source_handover_id}."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "tool": types.Schema(
                        type=types.Type.STRING,
                        enum=["log_handover", "create_work_order", "flag_safety_issue", "save_knowledge_entry"],
                        description="Target write tool name.",
                    ),
                    "args": types.Schema(
                        type=types.Type.OBJECT,
                        description="Arguments for the write tool.",
                    ),
                },
                required=["tool", "args"],
            ),
        ),
        types.FunctionDeclaration(
            name="confirm_action",
            description="Execute or cancel a previously proposed action after user says yes or no.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "pending_id": types.Schema(type=types.Type.STRING, description="Pending action ID from propose_action."),
                    "user_confirmed": types.Schema(type=types.Type.BOOLEAN, description="True if user confirmed yes, False if no."),
                },
                required=["pending_id", "user_confirmed"],
            ),
        ),
    ]
    return [types.Tool(function_declarations=declarations)]


async def dispatch_tool_call(
    session_id: str,
    tool_name: str,
    args: dict[str, Any],
    metrics: Optional[Any] = None,
    flow: Optional[Any] = None,
) -> dict[str, Any]:
    """Dispatch a tool call from Live API or ADK Runner, enforcing guardrails."""
    guard = get_action_guard()

    if tool_name == "lookup_equipment":
        res = lookup_equipment(term=str(args.get("term", "")), area=args.get("area"))
        log_audit(session_id, "tool_read", tool_name=tool_name, payload=args, result=res)
        return res

    if tool_name == "search_knowledge":
        res = await asyncio.to_thread(
            search_knowledge,
            query=str(args.get("query", "")),
            lang=args.get("lang"),
            top_k=int(args.get("top_k", 4)),
        )
        sources = [f"{p['source']}#{p['section']}" for p in res.get("passages", [])]
        if not res.get("found") and metrics:
            metrics.record_not_found()
        log_audit(session_id, "tool_read", tool_name=tool_name, payload=args, sources=sources, result={"found": res["found"], "top_score": res["top_score"]})
        return res

    if tool_name == "get_briefing":
        res = get_briefing(area=str(args.get("area", "Line 3")), shift=str(args.get("shift", "Morning")))
        sources = [i["source"] for i in res.get("items", [])]
        log_audit(session_id, "tool_read", tool_name=tool_name, payload=args, sources=sources, result={"count": res["count"]})
        return res

    if tool_name == "check_spare_stock":
        res = check_spare_stock(part_id=str(args.get("part_id", "")))
        log_audit(session_id, "tool_read", tool_name=tool_name, payload=args, result=res)
        return res

    if tool_name == "propose_action":
        if flow is not None and getattr(flow, "phase", None) == Phase.CONFIRM:
            active = guard.get_active_pending(session_id)
            if active is not None:
                return {
                    "accepted": False,
                    "error": (
                        f"Pending action '{active['pending_id']}' is already awaiting confirmation. "
                        "Call confirm_action instead of proposing a duplicate action."
                    ),
                    "existing_pending_id": active["pending_id"],
                    "readback": active["readback"],
                }
        target_tool = str(args.get("tool", ""))
        target_args = dict(args.get("args", {}))
        res = guard.propose_action(session_id=session_id, tool_name=target_tool, args=target_args)
        if res.get("accepted") and flow is not None:
            flow.transition("CONFIRM")
        return res

    if tool_name == "confirm_action":
        pending_id = str(args.get("pending_id", ""))
        user_confirmed = bool(args.get("user_confirmed", False))
        res = guard.confirm_action(
            session_id=session_id,
            pending_id=pending_id,
            user_confirmed=user_confirmed,
            executor=execute_write_tool,
        )
        if res.get("executed") and res.get("tool") == "create_work_order":
            settings = get_settings()
            if settings.cmms_mode != "disabled":
                wo_result = res.get("result") or {}
                wo_id = wo_result.get("wo_id")
                if wo_id:
                    action_info = guard.get_action_status(pending_id) or {}
                    wo_args = dict(action_info.get("args") or {})
                    wo_payload = {"wo_id": wo_id, **wo_args}
                    try:
                        outbox_res = enqueue_and_sync(
                            entity_type=ENTITY_WORK_ORDER,
                            local_id=str(wo_id),
                            payload=wo_payload,
                            idempotency_key=f"cmms-wo-{wo_id}",
                            correlation_id=pending_id,
                            session_id=session_id,
                        )
                        cmms_sync = {
                            "outbox_id": outbox_res.get("outbox_id"),
                            "status": outbox_res.get("status"),
                            "provider_mode": outbox_res.get("provider_mode"),
                            "external_id": outbox_res.get("external_id"),
                            "error": outbox_res.get("last_error"),
                        }
                    except Exception as exc:
                        cmms_sync = {
                            "outbox_id": None,
                            "status": FAILED_REQUIRES_REVIEW,
                            "provider_mode": settings.cmms_mode,
                            "external_id": None,
                            "error": f"CMMS sync error ({type(exc).__name__}).",
                        }
                    res["cmms_sync"] = cmms_sync
                    if isinstance(res.get("result"), dict):
                        res["result"]["cmms_sync"] = cmms_sync
        if metrics:
            if res.get("executed"):
                metrics.record_confirmation()
            else:
                metrics.record_rejection()
        if flow is not None:
            flow.transition("QUERY")
        return res

    # Direct write tool call attempted by model -> block!
    if tool_name in WRITE_EXECUTORS:
        err = f"Direct execution of '{tool_name}' is blocked. Call propose_action first."
        log_audit(session_id, "blocked_direct_write", tool_name=tool_name, payload=args, confirmed=False, result={"error": err})
        return {"error": err}

    return {"error": f"Unknown tool: {tool_name}"}


def build_adk_tools(
    session_id: str,
    metrics: Optional[Any] = None,
    flow: Optional[Any] = None,
) -> list[FunctionTool]:
    """Create Google ADK FunctionTool wrappers routed through dispatch_tool_call."""

    async def _lookup_equipment(term: str, area: str = "") -> dict[str, Any]:
        """Resolve spoken equipment or spare part name (English, Hindi, Tamil) to canonical equipment_id."""
        return await dispatch_tool_call(
            session_id=session_id,
            tool_name="lookup_equipment",
            args={"term": term, "area": area or None},
            metrics=metrics,
            flow=flow,
        )

    async def _search_knowledge(query: str, lang: str = "", top_k: int = 4) -> dict[str, Any]:
        """Search manuals, past tickets, handovers, and resolved knowledge entries."""
        return await dispatch_tool_call(
            session_id=session_id,
            tool_name="search_knowledge",
            args={"query": query, "lang": lang or None, "top_k": top_k},
            metrics=metrics,
            flow=flow,
        )

    async def _get_briefing(area: str = "Line 3", shift: str = "Morning") -> dict[str, Any]:
        """Get open handover and work order items sorted by severity for shift briefing."""
        return await dispatch_tool_call(
            session_id=session_id,
            tool_name="get_briefing",
            args={"area": area, "shift": shift},
            metrics=metrics,
            flow=flow,
        )

    async def _check_spare_stock(part_id: str) -> dict[str, Any]:
        """Check spare part stock quantity and bin location."""
        return await dispatch_tool_call(
            session_id=session_id,
            tool_name="check_spare_stock",
            args={"part_id": part_id},
            metrics=metrics,
            flow=flow,
        )

    async def _propose_action(tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """Propose a write action for user confirmation without executing it yet."""
        return await dispatch_tool_call(
            session_id=session_id,
            tool_name="propose_action",
            args={"tool": tool, "args": args},
            metrics=metrics,
            flow=flow,
        )

    async def _confirm_action(pending_id: str, user_confirmed: bool) -> dict[str, Any]:
        """Confirm or cancel a previously proposed pending write action."""
        return await dispatch_tool_call(
            session_id=session_id,
            tool_name="confirm_action",
            args={"pending_id": pending_id, "user_confirmed": user_confirmed},
            metrics=metrics,
            flow=flow,
        )

    _lookup_equipment.__name__ = "lookup_equipment"
    _search_knowledge.__name__ = "search_knowledge"
    _get_briefing.__name__ = "get_briefing"
    _check_spare_stock.__name__ = "check_spare_stock"
    _propose_action.__name__ = "propose_action"
    _confirm_action.__name__ = "confirm_action"

    return [
        FunctionTool(_lookup_equipment),
        FunctionTool(_search_knowledge),
        FunctionTool(_get_briefing),
        FunctionTool(_check_spare_stock),
        FunctionTool(_propose_action),
        FunctionTool(_confirm_action),
    ]


def _configure_adk_env() -> None:
    """Ensure ADK's underlying GenAI client inherits ShiftVoice Vertex/API settings."""
    settings = get_settings()
    if settings.google_genai_use_vertexai:
        os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "true")
        if settings.google_cloud_project:
            os.environ.setdefault("GOOGLE_CLOUD_PROJECT", settings.google_cloud_project)
        if settings.google_cloud_location:
            os.environ.setdefault("GOOGLE_CLOUD_LOCATION", settings.google_cloud_location)
    else:
        os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "false")
        if settings.gemini_api_key:
            os.environ.setdefault("GEMINI_API_KEY", settings.gemini_api_key)


def build_adk_agent(
    session_id: str,
    flow: Optional[FlowStateMachine] = None,
    metrics: Optional[Any] = None,
    model: Optional[str] = None,
) -> Agent:
    """Build a Google ADK Agent configured with ShiftVoice prompt cards and tools."""
    _configure_adk_env()
    settings = get_settings()
    active_flow = flow or FlowStateMachine(initial_phase=Phase.QUERY)
    return Agent(
        name="shiftvoice_agent",
        model=model or settings.text_model,
        instruction=active_flow.build_system_instruction(),
        tools=build_adk_tools(session_id=session_id, metrics=metrics, flow=active_flow),
    )


async def run_adk_turn(
    session_id: str,
    user_text: str,
    flow: Optional[FlowStateMachine] = None,
    metrics: Optional[Any] = None,
    model: Optional[str] = None,
    app_name: str = "shiftvoice_adk",
) -> dict[str, Any]:
    """Run one text-mode agentic turn via Google ADK Agent + InMemoryRunner."""
    settings = get_settings()
    selected_model = model or settings.text_model
    agent = build_adk_agent(
        session_id=session_id,
        flow=flow,
        metrics=metrics,
        model=selected_model,
    )
    runner = InMemoryRunner(agent=agent, app_name=app_name)
    adk_session = await runner.session_service.create_session(
        app_name=app_name,
        user_id=session_id,
    )

    t0 = time.perf_counter()
    tool_calls: list[dict[str, Any]] = []
    tool_responses: list[dict[str, Any]] = []
    text_parts: list[str] = []
    tokens_in = 0
    tokens_out = 0

    try:
        async for event in runner.run_async(
            user_id=session_id,
            session_id=adk_session.id,
            new_message=types.Content(
                role="user",
                parts=[types.Part.from_text(text=user_text)],
            ),
        ):
            usage = getattr(event, "usage_metadata", None)
            if usage is not None:
                tokens_in += int(getattr(usage, "prompt_token_count", 0) or 0)
                tokens_out += int(
                    getattr(usage, "candidates_token_count", None)
                    or getattr(usage, "response_token_count", 0)
                    or 0
                )
                if metrics is not None:
                    metrics.record_usage(usage)

            content = getattr(event, "content", None)
            parts = getattr(content, "parts", None) or []
            for part in parts:
                fc = getattr(part, "function_call", None)
                if fc is not None:
                    tool_calls.append({
                        "name": fc.name,
                        "args": dict(fc.args) if fc.args else {},
                    })
                fr = getattr(part, "function_response", None)
                if fr is not None:
                    tool_responses.append({
                        "name": fr.name,
                        "response": fr.response,
                    })
                part_text = getattr(part, "text", None)
                if part_text and getattr(event, "author", "") != "user":
                    text_parts.append(part_text)
    finally:
        await runner.close()

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "session_id": session_id,
        "model": selected_model,
        "text": "\n".join(text_parts).strip(),
        "tool_calls": tool_calls,
        "tool_responses": tool_responses,
        "latency_ms": latency_ms,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
    }


def validate_adk_model_access(model: Optional[str] = None) -> dict[str, Any]:
    """Validate TEXT_MODEL availability for Google ADK without silently switching models."""
    from google import genai as google_genai

    settings = get_settings()
    target_model = model or settings.text_model
    if settings.google_genai_use_vertexai:
        client = google_genai.Client(
            vertexai=True,
            project=settings.google_cloud_project or None,
            location=settings.google_cloud_location,
        )
    else:
        client = google_genai.Client(api_key=settings.gemini_api_key or None)

    try:
        client.models.generate_content(model=target_model, contents="ping")
        return {
            "ok": True,
            "model": target_model,
            "vertexai": settings.google_genai_use_vertexai,
            "project": settings.google_cloud_project,
            "location": settings.google_cloud_location,
        }
    except Exception as exc:
        raise RuntimeError(
            f"ADK TEXT_MODEL '{target_model}' is unavailable in project='{settings.google_cloud_project}' "
            f"location='{settings.google_cloud_location}' (vertexai={settings.google_genai_use_vertexai}): "
            f"{type(exc).__name__}: {exc}. Verify Vertex AI API enablement, IAM roles/aiplatform.user, "
            f"and publisher model access in the configured region."
        ) from exc


if __name__ == "__main__":
    import argparse
    import json as _json

    parser = argparse.ArgumentParser(description="ShiftVoice registry / ADK model diagnostic.")
    parser.add_argument("--check-adk", action="store_true", help="Validate TEXT_MODEL access for ADK.")
    args = parser.parse_args()
    if args.check_adk:
        try:
            print(_json.dumps(validate_adk_model_access(), indent=2))
        except Exception as err:
            print(f"ERROR: {err}")
            raise SystemExit(1)

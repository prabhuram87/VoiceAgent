"""Tool declarations, ADK FunctionTool wrappers, and guarded dispatcher."""

from __future__ import annotations

from typing import Any, Optional

from google.adk.tools import FunctionTool
from google.genai import types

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
    "log_handover": lambda args: log_handover(args),
    "create_work_order": lambda args: create_work_order(
        equipment_id=args["equipment_id"],
        summary=args["summary"],
        priority=args["priority"],
        due=args["due"],
    ),
    "flag_safety_issue": lambda args: flag_safety_issue(
        equipment_id=args["equipment_id"],
        description=args["description"],
    ),
    "save_knowledge_entry": lambda args: save_knowledge_entry(
        equipment_id=args["equipment_id"],
        symptom=args["symptom"],
        cause=args["cause"],
        fix=args["fix"],
        source_handover_id=args.get("source_handover_id", "manual"),
    ),
}


def execute_write_tool(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Internal executor called ONLY by ActionGuard after valid confirmation."""
    fn = WRITE_EXECUTORS.get(tool_name)
    if fn is None:
        return {"error": f"Unknown write tool: {tool_name}"}
    return fn(args)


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
                "Does NOT execute yet; returns readback text to speak to the user for yes/no confirmation."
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
        res = search_knowledge(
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


def build_adk_tools(session_id: str) -> list[FunctionTool]:
    """Create Google ADK FunctionTool wrappers for orchestration / eval."""

    def adk_lookup_equipment(term: str, area: str = "") -> dict[str, Any]:
        """Resolve spoken equipment or part name to equipment_id."""
        return lookup_equipment(term=term, area=area or None)

    def adk_search_knowledge(query: str, lang: str = "", top_k: int = 4) -> dict[str, Any]:
        """Search manuals, tickets, handovers, and knowledge entries."""
        return search_knowledge(query=query, lang=lang or None, top_k=top_k)

    def adk_get_briefing(area: str = "Line 3", shift: str = "Morning") -> dict[str, Any]:
        """Get open handover and work order items sorted by severity."""
        return get_briefing(area=area, shift=shift)

    def adk_check_spare_stock(part_id: str) -> dict[str, Any]:
        """Check spare part stock quantity and bin location."""
        return check_spare_stock(part_id=part_id)

    def adk_propose_action(tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """Propose a write action for user confirmation."""
        return get_action_guard().propose_action(session_id=session_id, tool_name=tool, args=args)

    def adk_confirm_action(pending_id: str, user_confirmed: bool) -> dict[str, Any]:
        """Confirm or cancel a pending write action."""
        return get_action_guard().confirm_action(
            session_id=session_id,
            pending_id=pending_id,
            user_confirmed=user_confirmed,
            executor=execute_write_tool,
        )

    return [
        FunctionTool(adk_lookup_equipment),
        FunctionTool(adk_search_knowledge),
        FunctionTool(adk_get_briefing),
        FunctionTool(adk_check_spare_stock),
        FunctionTool(adk_propose_action),
        FunctionTool(adk_confirm_action),
    ]

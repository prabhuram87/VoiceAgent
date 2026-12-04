"""Confirmation gate, argument validators, and rate limiting for write tools."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Optional

from backend.app.config import get_settings
from backend.app.store.db import equipment_exists, log_audit

ALLOWED_WRITE_TOOLS = {
    "log_handover",
    "create_work_order",
    "flag_safety_issue",
    "save_knowledge_entry",
}
VALID_PRIORITIES = {"low", "medium", "high", "critical"}
MAX_STR_LEN = 500


@dataclass
class PendingAction:
    pending_id: str
    session_id: str
    tool_name: str
    args: dict[str, Any]
    args_hash: str
    readback: str
    created_at: float
    expires_at: float


def compute_args_hash(tool_name: str, args: dict[str, Any]) -> str:
    canonical = json.dumps({"tool": tool_name, "args": args}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_date(date_str: str) -> bool:
    s = date_str.strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%H:%M"):
        try:
            datetime.strptime(s, fmt)
            return True
        except ValueError:
            continue
    return False


def validate_write_args(tool_name: str, args: dict[str, Any]) -> Optional[str]:
    """Validate arguments for write tools. Returns error message or None if valid."""
    if tool_name not in ALLOWED_WRITE_TOOLS:
        return f"Tool '{tool_name}' is not a permitted write tool."

    for k, v in args.items():
        if isinstance(v, str) and len(v) > MAX_STR_LEN:
            return f"Field '{k}' exceeds maximum length of {MAX_STR_LEN} characters."

    eq_id = args.get("equipment_id")
    if tool_name == "log_handover" and isinstance(args.get("record"), dict):
        rec = args["record"]
        eq_id = rec.get("equipment_id")
        for k, v in rec.items():
            if isinstance(v, str) and len(v) > MAX_STR_LEN:
                return f"Record field '{k}' exceeds maximum length of {MAX_STR_LEN}."
        required = ("equipment_id", "issue", "action_taken", "open_risk", "follow_up_due", "owner")
        missing = [f for f in required if not str(rec.get(f, "")).strip()]
        if missing:
            return f"Missing required handover fields: {', '.join(missing)}"
        if not _parse_date(str(rec.get("follow_up_due", ""))):
            return "Invalid 'follow_up_due' date format. Use YYYY-MM-DD HH:MM or HH:MM."

    if not eq_id or not equipment_exists(str(eq_id).strip().upper()):
        return f"Unknown equipment_id '{eq_id}'. Lookup equipment first."

    if tool_name == "create_work_order":
        prio = str(args.get("priority", "")).lower()
        if prio not in VALID_PRIORITIES:
            return f"Invalid priority '{prio}'. Must be one of {sorted(VALID_PRIORITIES)}."
        due = str(args.get("due", ""))
        if not _parse_date(due):
            return "Invalid 'due' date format. Use YYYY-MM-DD HH:MM or YYYY-MM-DD."
        if not str(args.get("summary", "")).strip():
            return "Work order summary cannot be empty."

    if tool_name == "flag_safety_issue":
        if not str(args.get("description", "")).strip():
            return "Safety issue description cannot be empty."

    if tool_name == "save_knowledge_entry":
        for f in ("symptom", "cause", "fix"):
            if not str(args.get(f, "")).strip():
                return f"Knowledge entry field '{f}' cannot be empty."

    return None


def _build_readback(tool_name: str, args: dict[str, Any]) -> str:
    if tool_name == "log_handover":
        rec = args.get("record", args)
        return (
            f"Save handover for {rec.get('equipment_id')}: issue '{rec.get('issue')}', "
            f"action '{rec.get('action_taken')}', open risk '{rec.get('open_risk')}', "
            f"follow-up due {rec.get('follow_up_due')}, owner {rec.get('owner')}."
        )
    if tool_name == "create_work_order":
        return (
            f"Create {args.get('priority')} priority work order for {args.get('equipment_id')}: "
            f"'{args.get('summary')}', due {args.get('due')}."
        )
    if tool_name == "flag_safety_issue":
        return (
            f"Flag safety notice for {args.get('equipment_id')} and notify supervisor: "
            f"'{args.get('description')}'."
        )
    if tool_name == "save_knowledge_entry":
        return (
            f"Save knowledge entry for {args.get('equipment_id')}: "
            f"symptom '{args.get('symptom')}', cause '{args.get('cause')}', fix '{args.get('fix')}'."
        )
    return f"Execute {tool_name} with {args}."


class ActionGuard:
    """Manages pending write actions, TTL expiry, hash verification, and rate limits."""

    def __init__(self) -> None:
        self._pending: dict[str, PendingAction] = {}
        self._session_action_counts: dict[str, int] = {}

    def propose_action(
        self,
        session_id: str,
        tool_name: str,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        settings = get_settings()
        count = self._session_action_counts.get(session_id, 0)
        if count >= settings.max_actions_per_session:
            err = f"Rate limit exceeded: max {settings.max_actions_per_session} write actions per session."
            log_audit(session_id, "propose_rejected", tool_name=tool_name, payload=args, confirmed=False, result={"error": err})
            return {"accepted": False, "error": err}

        validation_err = validate_write_args(tool_name, args)
        if validation_err:
            log_audit(session_id, "propose_invalid", tool_name=tool_name, payload=args, confirmed=False, result={"error": validation_err})
            return {"accepted": False, "error": validation_err}

        now = time.time()
        pending_id = f"act-{uuid.uuid4().hex[:8]}"
        args_hash = compute_args_hash(tool_name, args)
        readback = _build_readback(tool_name, args)
        pending = PendingAction(
            pending_id=pending_id,
            session_id=session_id,
            tool_name=tool_name,
            args=args,
            args_hash=args_hash,
            readback=readback,
            created_at=now,
            expires_at=now + settings.confirmation_ttl_seconds,
        )
        self._pending[pending_id] = pending
        log_audit(session_id, "propose_action", tool_name=tool_name, payload=args, result={"pending_id": pending_id})
        return {
            "accepted": True,
            "pending_id": pending_id,
            "args_hash": args_hash,
            "readback": readback,
            "expires_in_s": settings.confirmation_ttl_seconds,
        }

    def confirm_action(
        self,
        session_id: str,
        pending_id: str,
        user_confirmed: bool,
        executor: Callable[[str, dict[str, Any]], dict[str, Any]],
        expected_hash: Optional[str] = None,
    ) -> dict[str, Any]:
        pending = self._pending.get(pending_id)
        if pending is None:
            err = f"Pending action '{pending_id}' not found."
            log_audit(session_id, "confirm_rejected", payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
            return {"executed": False, "error": err}

        if pending.session_id != session_id:
            err = "Session mismatch for pending action."
            log_audit(session_id, "confirm_rejected", tool_name=pending.tool_name, payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
            return {"executed": False, "error": err}

        if time.time() > pending.expires_at:
            self._pending.pop(pending_id, None)
            err = "Pending action expired (60s timeout). Please propose again."
            log_audit(session_id, "confirm_expired", tool_name=pending.tool_name, payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
            return {"executed": False, "error": err}

        current_hash = compute_args_hash(pending.tool_name, pending.args)
        if current_hash != pending.args_hash or (expected_hash is not None and expected_hash != pending.args_hash):
            self._pending.pop(pending_id, None)
            err = "Action hash mismatch; execution blocked."
            log_audit(session_id, "confirm_hash_mismatch", tool_name=pending.tool_name, payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
            return {"executed": False, "error": err}

        self._pending.pop(pending_id, None)
        if not user_confirmed:
            log_audit(session_id, "confirm_cancelled", tool_name=pending.tool_name, payload=pending.args, confirmed=False, result={"cancelled": True})
            return {"executed": False, "cancelled": True, "message": "Action cancelled by user."}

        result = executor(pending.tool_name, pending.args)
        self._session_action_counts[session_id] = self._session_action_counts.get(session_id, 0) + 1
        log_audit(session_id, "confirm_executed", tool_name=pending.tool_name, payload=pending.args, confirmed=True, result=result)
        return {"executed": True, "tool": pending.tool_name, "result": result}


_global_guard = ActionGuard()


def get_action_guard() -> ActionGuard:
    return _global_guard

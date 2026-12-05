"""Confirmation gate, argument validators, and rate limiting for write tools."""

from __future__ import annotations

import hashlib
import inspect
import json
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Optional

from backend.app.config import get_settings
from backend.app.store.db import equipment_exists, log_audit
from backend.app.store.storage import get_storage_backend

ALLOWED_WRITE_TOOLS = {
    "log_handover",
    "create_work_order",
    "flag_safety_issue",
    "save_knowledge_entry",
}
VALID_PRIORITIES = {"low", "medium", "high", "critical"}
MAX_STR_LEN = 500
VALID_ACTION_STATUSES = {"PENDING", "PROCESSING", "COMPLETED", "FAILED", "CANCELLED", "EXPIRED"}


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
    status: str = "PENDING"
    idempotency_key: Optional[str] = None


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


def normalize_write_args(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Normalize write tool arguments to a canonical structure."""
    if tool_name == "log_handover":
        rec = dict(args["record"]) if isinstance(args.get("record"), dict) else dict(args)
        if rec.get("equipment_id") is not None:
            rec["equipment_id"] = str(rec["equipment_id"]).strip().upper()
        return {"record": rec}

    out = dict(args)
    if out.get("equipment_id") is not None:
        out["equipment_id"] = str(out["equipment_id"]).strip().upper()
    if tool_name == "create_work_order" and out.get("priority") is not None:
        out["priority"] = str(out["priority"]).strip().lower()
    return out


def validate_write_args(tool_name: str, args: dict[str, Any]) -> Optional[str]:
    """Validate arguments for write tools. Returns error message or None if valid."""
    if not isinstance(args, dict):
        return "Arguments must be a JSON object."
    if tool_name not in ALLOWED_WRITE_TOOLS:
        return f"Tool '{tool_name}' is not a permitted write tool."

    for k, v in args.items():
        if isinstance(v, str) and len(v) > MAX_STR_LEN:
            return f"Field '{k}' exceeds maximum length of {MAX_STR_LEN} characters."

    if tool_name == "log_handover":
        rec = args["record"] if isinstance(args.get("record"), dict) else args
        for k, v in rec.items():
            if isinstance(v, str) and len(v) > MAX_STR_LEN:
                return f"Record field '{k}' exceeds maximum length of {MAX_STR_LEN}."
        required = ("equipment_id", "issue", "action_taken", "open_risk", "follow_up_due", "owner")
        missing = [f for f in required if rec.get(f) is None or not str(rec.get(f, "")).strip()]
        if missing:
            return f"Missing required handover fields: {', '.join(missing)}"
        if not _parse_date(str(rec.get("follow_up_due", ""))):
            return "Invalid 'follow_up_due' date format. Use YYYY-MM-DD HH:MM or HH:MM."
        eq_id = rec.get("equipment_id")
    else:
        eq_id = args.get("equipment_id")

    if not eq_id or not str(eq_id).strip() or not equipment_exists(str(eq_id).strip().upper()):
        return f"Unknown equipment_id '{eq_id}'. Lookup equipment first."

    if tool_name == "create_work_order":
        prio = str(args.get("priority", "")).strip().lower()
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


def _invoke_executor(
    executor: Callable[..., dict[str, Any]],
    tool_name: str,
    args: dict[str, Any],
    idempotency_key: Optional[str],
) -> dict[str, Any]:
    """Invoke executor, passing idempotency_key only when the callable accepts it."""
    try:
        sig = inspect.signature(executor)
        params = sig.parameters
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        if "idempotency_key" in params or has_var_kw:
            return executor(tool_name, args, idempotency_key=idempotency_key)
        positional = [
            p
            for p in params.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        has_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params.values())
        if len(positional) >= 3 or has_var_pos:
            return executor(tool_name, args, idempotency_key)
    except (TypeError, ValueError):
        pass
    return executor(tool_name, args)


class ActionGuard:
    """Manages pending write actions with atomic lease claims and idempotent reconciliation."""

    def __init__(self) -> None:
        self._pending: dict[str, PendingAction] = {}
        self._session_action_counts: dict[str, int] = {}
        self._lock = threading.Lock()

    def _ensure_pending_table(self) -> None:
        get_storage_backend().ensure_pending_actions_schema()

    @staticmethod
    def _dict_to_pending(d: dict[str, Any]) -> PendingAction:
        return PendingAction(
            pending_id=d["pending_id"],
            session_id=d["session_id"],
            tool_name=d["tool_name"],
            args=d["args"],
            args_hash=d["args_hash"],
            readback=d["readback"],
            created_at=float(d["created_at"]),
            expires_at=float(d["expires_at"]),
            status=str(d.get("status") or "PENDING"),
            idempotency_key=d.get("idempotency_key"),
        )

    def _prune_expired_locked(self, now: float, exclude_id: Optional[str] = None) -> None:
        expired_ids = [pid for pid, p in self._pending.items() if pid != exclude_id and now > p.expires_at]
        for pid in expired_ids:
            self._pending.pop(pid, None)
        get_storage_backend().prune_expired_pending_actions(now, exclude_id=exclude_id)

    def get_active_pending(self, session_id: str) -> Optional[dict[str, Any]]:
        """Return the latest non-expired PENDING action for session_id, or None."""
        now = time.time()
        with self._lock:
            self._prune_expired_locked(now)
            return get_storage_backend().get_active_pending_action(session_id, now)

    def get_pending_session_id(self, pending_id: str) -> Optional[str]:
        """Return the owning session_id for a non-expired PENDING action, or None."""
        now = time.time()
        with self._lock:
            self._prune_expired_locked(now)
            data = get_storage_backend().get_pending_action(pending_id)
            if data is None or data["status"] != "PENDING" or now > data["expires_at"]:
                self._pending.pop(pending_id, None)
                return None
            pending = self._dict_to_pending(data)
            if pending_id not in self._pending:
                self._pending[pending_id] = pending
            return pending.session_id

    def get_action_status(self, pending_id: str) -> Optional[dict[str, Any]]:
        """Inspect durable lifecycle state for a pending_id."""
        return get_storage_backend().get_pending_action(pending_id)

    def propose_action(
        self,
        session_id: str,
        tool_name: str,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        settings = get_settings()
        now = time.time()

        validation_err = validate_write_args(tool_name, args)
        if validation_err:
            log_audit(session_id, "propose_invalid", tool_name=tool_name, payload=args, confirmed=False, result={"error": validation_err})
            return {"accepted": False, "error": validation_err}

        normalized_args = normalize_write_args(tool_name, args)
        pending_id = f"act-{uuid.uuid4().hex[:8]}"
        idempotency_key = f"idem-{pending_id}"
        args_hash = compute_args_hash(tool_name, normalized_args)
        readback = _build_readback(tool_name, normalized_args)
        pending = PendingAction(
            pending_id=pending_id,
            session_id=session_id,
            tool_name=tool_name,
            args=normalized_args,
            args_hash=args_hash,
            readback=readback,
            created_at=now,
            expires_at=now + settings.confirmation_ttl_seconds,
            status="PENDING",
            idempotency_key=idempotency_key,
        )

        with self._lock:
            accepted = get_storage_backend().propose_pending_action(
                pending_id=pending.pending_id,
                session_id=pending.session_id,
                tool_name=pending.tool_name,
                args_json=json.dumps(pending.args, sort_keys=True, ensure_ascii=False),
                args_hash=pending.args_hash,
                readback=pending.readback,
                created_at=pending.created_at,
                expires_at=pending.expires_at,
                idempotency_key=idempotency_key,
                max_actions_per_session=settings.max_actions_per_session,
            )
            if accepted:
                self._pending[pending_id] = pending

        if not accepted:
            err = (
                f"Rate limit exceeded: max {settings.max_actions_per_session} "
                f"write actions/proposals per session."
            )
            log_audit(session_id, "propose_rejected", tool_name=tool_name, payload=args, confirmed=False, result={"error": err})
            return {"accepted": False, "error": err}

        log_audit(session_id, "propose_action", tool_name=tool_name, payload=normalized_args, result={"pending_id": pending_id, "idempotency_key": idempotency_key})
        return {
            "accepted": True,
            "pending_id": pending_id,
            "args_hash": args_hash,
            "readback": readback,
            "expires_in_s": settings.confirmation_ttl_seconds,
        }

    def _record_execution_success(self, pending_id: str, result: dict[str, Any]) -> None:
        done_at = time.time()
        with self._lock:
            get_storage_backend().complete_pending_action(
                pending_id=pending_id,
                result_json=json.dumps(result, ensure_ascii=False),
                completed_at=done_at,
            )

    def _record_execution_failure(self, session_id: str, pending_id: str, error_text: str) -> None:
        fail_at = time.time()
        with self._lock:
            get_storage_backend().fail_pending_action(
                session_id=session_id,
                pending_id=pending_id,
                error_text=error_text,
                failed_at=fail_at,
            )

    def confirm_action(
        self,
        session_id: str,
        pending_id: str,
        user_confirmed: bool,
        executor: Callable[..., dict[str, Any]],
        expected_hash: Optional[str] = None,
    ) -> dict[str, Any]:
        """Atomically claim a lease on a PENDING action and execute it, or reject/cancel cleanly."""
        settings = get_settings()
        now = time.time()

        with self._lock:
            mem_pending = self._pending.get(pending_id)
            outcome, data, err = get_storage_backend().claim_pending_action_for_confirm(
                pending_id=pending_id,
                session_id=session_id,
                now=now,
                lease_seconds=settings.action_lease_seconds,
                max_actions_per_session=settings.max_actions_per_session,
                user_confirmed=user_confirmed,
                expected_hash=expected_hash,
                mem_expires_at=mem_pending.expires_at if mem_pending is not None else None,
                compute_hash_fn=compute_args_hash,
            )
            pending = self._dict_to_pending(data) if data is not None else None
            if outcome != "session_mismatch":
                self._pending.pop(pending_id, None)

        if outcome == "already_completed":
            return {"executed": False, "error": err, "already_completed": True}
        if outcome not in ("claimed", "cancelled"):
            log_audit(session_id, "confirm_rejected", tool_name=pending.tool_name if pending else None, payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
            return {"executed": False, "error": err}
        if outcome == "cancelled":
            assert pending is not None
            log_audit(session_id, "confirm_cancelled", tool_name=pending.tool_name, payload=pending.args, confirmed=False, result={"cancelled": True})
            return {"executed": False, "cancelled": True, "message": "Action cancelled by user."}

        assert pending is not None
        idempotency_key = pending.idempotency_key or f"idem-{pending.pending_id}"
        try:
            result = _invoke_executor(executor, pending.tool_name, pending.args, idempotency_key)
        except Exception as exc:
            self._record_execution_failure(session_id, pending_id, str(exc))
            raise

        self._record_execution_success(pending_id, result)
        log_audit(session_id, "confirm_executed", tool_name=pending.tool_name, payload=pending.args, confirmed=True, result=result)
        return {"executed": True, "tool": pending.tool_name, "result": result}

    def reconcile_stale_actions(self, now: Optional[float] = None) -> list[dict[str, Any]]:
        """Transition expired PROCESSING leases to FAILED so they can be reconciled safely."""
        check_now = time.time() if now is None else now
        with self._lock:
            reconciled = get_storage_backend().reconcile_stale_pending_actions(check_now)
            for item in reconciled:
                self._pending.pop(item["pending_id"], None)
        for item in reconciled:
            log_audit(
                item["session_id"],
                "reconcile_stale_action",
                tool_name=item["tool_name"],
                payload={"pending_id": item["pending_id"], "idempotency_key": item["idempotency_key"]},
                confirmed=False,
                result={"status": "FAILED", "attempt_count": item["attempt_count"]},
            )
        return reconciled

    def recover_failed_action(
        self,
        session_id: str,
        pending_id: str,
        executor: Callable[..., dict[str, Any]],
    ) -> dict[str, Any]:
        """Reconcile a FAILED action by re-claiming a lease and re-running with the same idempotency_key."""
        settings = get_settings()
        now = time.time()

        with self._lock:
            outcome, data, err = get_storage_backend().claim_failed_action_for_recovery(
                pending_id=pending_id,
                session_id=session_id,
                now=now,
                lease_seconds=settings.action_lease_seconds,
                max_actions_per_session=settings.max_actions_per_session,
            )
            pending = self._dict_to_pending(data) if data is not None else None
            if outcome == "claimed":
                self._pending.pop(pending_id, None)

        if outcome == "already_completed":
            return {"executed": False, "error": err, "already_completed": True}
        if outcome != "claimed":
            log_audit(session_id, "recover_rejected", tool_name=pending.tool_name if pending else None, payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
            return {"executed": False, "error": err}

        assert pending is not None
        idempotency_key = pending.idempotency_key or f"idem-{pending.pending_id}"
        try:
            result = _invoke_executor(executor, pending.tool_name, pending.args, idempotency_key)
        except Exception as exc:
            self._record_execution_failure(session_id, pending_id, str(exc))
            raise

        self._record_execution_success(pending_id, result)
        log_audit(session_id, "recover_executed", tool_name=pending.tool_name, payload=pending.args, confirmed=True, result=result)
        return {"executed": True, "recovered": True, "tool": pending.tool_name, "result": result}


_global_guard = ActionGuard()


def get_action_guard() -> ActionGuard:
    return _global_guard

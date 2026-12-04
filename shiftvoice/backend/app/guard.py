"""Confirmation gate, argument validators, and rate limiting for write tools."""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Optional

from backend.app.config import get_settings
from backend.app.store.db import equipment_exists, get_connection, log_audit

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


class ActionGuard:
    """Manages pending write actions, TTL expiry, hash verification, and rate limits."""

    def __init__(self) -> None:
        self._pending: dict[str, PendingAction] = {}
        self._session_action_counts: dict[str, int] = {}
        self._lock = threading.Lock()

    def _ensure_pending_table(self) -> None:
        conn = get_connection()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pending_actions (
                    pending_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    args_json TEXT NOT NULL,
                    args_hash TEXT NOT NULL,
                    readback TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS session_action_counts (
                    session_id TEXT PRIMARY KEY,
                    action_count INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def _save_pending_db(self, pending: PendingAction) -> None:
        self._ensure_pending_table()
        conn = get_connection()
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO pending_actions
                (pending_id, session_id, tool_name, args_json, args_hash, readback, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pending.pending_id,
                    pending.session_id,
                    pending.tool_name,
                    json.dumps(pending.args, sort_keys=True, ensure_ascii=False),
                    pending.args_hash,
                    pending.readback,
                    pending.created_at,
                    pending.expires_at,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def _load_pending_db(self, pending_id: str) -> Optional[PendingAction]:
        self._ensure_pending_table()
        conn = get_connection()
        try:
            row = conn.execute(
                "SELECT * FROM pending_actions WHERE pending_id = ?", (pending_id,)
            ).fetchone()
            if row is None:
                return None
            return PendingAction(
                pending_id=row["pending_id"],
                session_id=row["session_id"],
                tool_name=row["tool_name"],
                args=json.loads(row["args_json"]),
                args_hash=row["args_hash"],
                readback=row["readback"],
                created_at=float(row["created_at"]),
                expires_at=float(row["expires_at"]),
            )
        finally:
            conn.close()

    def _delete_pending_db(self, pending_id: str) -> None:
        self._ensure_pending_table()
        conn = get_connection()
        try:
            conn.execute("DELETE FROM pending_actions WHERE pending_id = ?", (pending_id,))
            conn.commit()
        finally:
            conn.close()

    def _prune_expired_locked(self, now: float, exclude_id: Optional[str] = None) -> None:
        expired_ids = [
            pid
            for pid, p in self._pending.items()
            if pid != exclude_id and now > p.expires_at
        ]
        for pid in expired_ids:
            self._pending.pop(pid, None)
        self._ensure_pending_table()
        conn = get_connection()
        try:
            if exclude_id:
                conn.execute(
                    "DELETE FROM pending_actions WHERE expires_at < ? AND pending_id != ?",
                    (now, exclude_id),
                )
            else:
                conn.execute("DELETE FROM pending_actions WHERE expires_at < ?", (now,))
            conn.commit()
        finally:
            conn.close()

    def get_pending_session_id(self, pending_id: str) -> Optional[str]:
        """Return the owning session_id for a non-expired pending action, or None."""
        now = time.time()
        with self._lock:
            self._prune_expired_locked(now)
            pending = self._pending.get(pending_id) or self._load_pending_db(pending_id)
            if pending is not None and pending_id not in self._pending:
                self._pending[pending_id] = pending
            return pending.session_id if pending is not None else None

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
        )

        self._ensure_pending_table()
        with self._lock:
            conn = get_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DELETE FROM pending_actions WHERE expires_at < ?", (now,))
                row_cnt = conn.execute(
                    "SELECT action_count FROM session_action_counts WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
                executed_count = int(row_cnt["action_count"]) if row_cnt else 0
                pending_for_session = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM pending_actions WHERE session_id = ?",
                        (session_id,),
                    ).fetchone()[0]
                )
                if executed_count + pending_for_session >= settings.max_actions_per_session:
                    conn.rollback()
                    err = (
                        f"Rate limit exceeded: max {settings.max_actions_per_session} "
                        f"write actions/proposals per session."
                    )
                    rate_limited = True
                else:
                    conn.execute(
                        """
                        INSERT INTO pending_actions
                        (pending_id, session_id, tool_name, args_json, args_hash, readback, created_at, expires_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            pending.pending_id,
                            pending.session_id,
                            pending.tool_name,
                            json.dumps(pending.args, sort_keys=True, ensure_ascii=False),
                            pending.args_hash,
                            pending.readback,
                            pending.created_at,
                            pending.expires_at,
                        ),
                    )
                    conn.commit()
                    self._pending[pending_id] = pending
                    rate_limited = False
                    err = ""
            finally:
                conn.close()

        if rate_limited:
            log_audit(session_id, "propose_rejected", tool_name=tool_name, payload=args, confirmed=False, result={"error": err})
            return {"accepted": False, "error": err}

        log_audit(session_id, "propose_action", tool_name=tool_name, payload=normalized_args, result={"pending_id": pending_id})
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
        settings = get_settings()
        now = time.time()
        self._ensure_pending_table()

        pending: Optional[PendingAction] = None
        outcome = "not_found"
        err = ""

        with self._lock:
            conn = get_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "DELETE FROM pending_actions WHERE expires_at < ? AND pending_id != ?",
                    (now, pending_id),
                )
                row = conn.execute(
                    "SELECT * FROM pending_actions WHERE pending_id = ?",
                    (pending_id,),
                ).fetchone()
                if row is None:
                    conn.commit()
                    self._pending.pop(pending_id, None)
                    outcome = "not_found"
                    err = f"Pending action '{pending_id}' not found."
                else:
                    pending = PendingAction(
                        pending_id=row["pending_id"],
                        session_id=row["session_id"],
                        tool_name=row["tool_name"],
                        args=json.loads(row["args_json"]),
                        args_hash=row["args_hash"],
                        readback=row["readback"],
                        created_at=float(row["created_at"]),
                        expires_at=float(row["expires_at"]),
                    )
                    mem_pending = self._pending.get(pending_id)
                    effective_expires = (
                        min(pending.expires_at, mem_pending.expires_at)
                        if mem_pending is not None
                        else pending.expires_at
                    )
                    if pending.session_id != session_id:
                        conn.commit()
                        outcome = "session_mismatch"
                        err = "Session mismatch for pending action."
                    elif now > effective_expires:
                        conn.execute("DELETE FROM pending_actions WHERE pending_id = ?", (pending_id,))
                        conn.commit()
                        self._pending.pop(pending_id, None)
                        ttl = max(1, int(round(effective_expires - pending.created_at)))
                        outcome = "expired"
                        err = f"Pending action expired ({ttl}s timeout). Please propose again."
                    else:
                        current_hash = compute_args_hash(pending.tool_name, pending.args)
                        if current_hash != pending.args_hash or (expected_hash is not None and expected_hash != pending.args_hash):
                            conn.execute("DELETE FROM pending_actions WHERE pending_id = ?", (pending_id,))
                            conn.commit()
                            self._pending.pop(pending_id, None)
                            outcome = "hash_mismatch"
                            err = "Action hash mismatch; execution blocked."
                        elif not user_confirmed:
                            cur = conn.execute(
                                "DELETE FROM pending_actions WHERE pending_id = ? AND session_id = ?",
                                (pending_id, session_id),
                            )
                            conn.commit()
                            self._pending.pop(pending_id, None)
                            outcome = "cancelled" if cur.rowcount == 1 else "not_found"
                            if outcome == "not_found":
                                err = f"Pending action '{pending_id}' not found."
                        else:
                            row_cnt = conn.execute(
                                "SELECT action_count FROM session_action_counts WHERE session_id = ?",
                                (session_id,),
                            ).fetchone()
                            count = int(row_cnt["action_count"]) if row_cnt else 0
                            if count >= settings.max_actions_per_session:
                                conn.commit()
                                outcome = "rate_limited"
                                err = f"Rate limit exceeded: max {settings.max_actions_per_session} write actions per session."
                            else:
                                cur = conn.execute(
                                    "DELETE FROM pending_actions WHERE pending_id = ? AND session_id = ?",
                                    (pending_id, session_id),
                                )
                                if cur.rowcount != 1:
                                    conn.commit()
                                    self._pending.pop(pending_id, None)
                                    outcome = "not_found"
                                    err = f"Pending action '{pending_id}' not found."
                                else:
                                    conn.execute(
                                        """
                                        INSERT INTO session_action_counts (session_id, action_count)
                                        VALUES (?, 1)
                                        ON CONFLICT(session_id) DO UPDATE SET action_count = action_count + 1
                                        """,
                                        (session_id,),
                                    )
                                    conn.commit()
                                    self._pending.pop(pending_id, None)
                                    outcome = "execute"
            finally:
                conn.close()

        if outcome == "not_found":
            log_audit(session_id, "confirm_rejected", payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
            return {"executed": False, "error": err}
        if outcome == "session_mismatch":
            log_audit(session_id, "confirm_rejected", tool_name=pending.tool_name if pending else None, payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
            return {"executed": False, "error": err}
        if outcome == "expired":
            log_audit(session_id, "confirm_expired", tool_name=pending.tool_name if pending else None, payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
            return {"executed": False, "error": err}
        if outcome == "hash_mismatch":
            log_audit(session_id, "confirm_hash_mismatch", tool_name=pending.tool_name if pending else None, payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
            return {"executed": False, "error": err}
        if outcome == "rate_limited":
            log_audit(session_id, "confirm_rejected", tool_name=pending.tool_name if pending else None, payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
            return {"executed": False, "error": err}
        if outcome == "cancelled":
            assert pending is not None
            log_audit(session_id, "confirm_cancelled", tool_name=pending.tool_name, payload=pending.args, confirmed=False, result={"cancelled": True})
            return {"executed": False, "cancelled": True, "message": "Action cancelled by user."}

        assert pending is not None
        try:
            result = executor(pending.tool_name, pending.args)
        except Exception:
            conn = get_connection()
            try:
                conn.execute(
                    "UPDATE session_action_counts SET action_count = MAX(0, action_count - 1) WHERE session_id = ?",
                    (session_id,),
                )
                conn.commit()
            finally:
                conn.close()
            raise
        log_audit(session_id, "confirm_executed", tool_name=pending.tool_name, payload=pending.args, confirmed=True, result=result)
        return {"executed": True, "tool": pending.tool_name, "result": result}


_global_guard = ActionGuard()


def get_action_guard() -> ActionGuard:
    return _global_guard

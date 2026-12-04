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
from backend.app.store.db import equipment_exists, get_connection, log_audit

ALLOWED_WRITE_TOOLS = {
    "log_handover",
    "create_work_order",
    "flag_safety_issue",
    "save_knowledge_entry",
}
VALID_PRIORITIES = {"low", "medium", "high", "critical"}
MAX_STR_LEN = 500
VALID_ACTION_STATUSES = {"PENDING", "PROCESSING", "COMPLETED", "FAILED", "CANCELLED", "EXPIRED"}

_PENDING_ACTION_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("status", "TEXT NOT NULL DEFAULT 'PENDING'"),
    ("processing_started_at", "REAL"),
    ("lease_expires_at", "REAL"),
    ("completed_at", "REAL"),
    ("attempt_count", "INTEGER NOT NULL DEFAULT 0"),
    ("idempotency_key", "TEXT"),
    ("result_json", "TEXT"),
    ("error_text", "TEXT"),
)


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
        conn = get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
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
                    expires_at REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    processing_started_at REAL,
                    lease_expires_at REAL,
                    completed_at REAL,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    idempotency_key TEXT,
                    result_json TEXT,
                    error_text TEXT
                )
                """
            )
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(pending_actions)").fetchall()
            }
            for col_name, col_def in _PENDING_ACTION_MIGRATIONS:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE pending_actions ADD COLUMN {col_name} {col_def}")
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

    def _row_to_pending(self, row: Any) -> PendingAction:
        keys = row.keys() if hasattr(row, "keys") else ()
        return PendingAction(
            pending_id=row["pending_id"],
            session_id=row["session_id"],
            tool_name=row["tool_name"],
            args=json.loads(row["args_json"]),
            args_hash=row["args_hash"],
            readback=row["readback"],
            created_at=float(row["created_at"]),
            expires_at=float(row["expires_at"]),
            status=str(row["status"]) if "status" in keys and row["status"] else "PENDING",
            idempotency_key=row["idempotency_key"] if "idempotency_key" in keys else None,
        )

    def _save_pending_db(self, pending: PendingAction) -> None:
        self._ensure_pending_table()
        conn = get_connection()
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO pending_actions
                (pending_id, session_id, tool_name, args_json, args_hash, readback, created_at, expires_at, status, idempotency_key)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    pending.status,
                    pending.idempotency_key or f"idem-{pending.pending_id}",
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
            return self._row_to_pending(row)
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
                    "UPDATE pending_actions SET status = 'EXPIRED', completed_at = ? WHERE status = 'PENDING' AND expires_at < ? AND pending_id != ?",
                    (now, now, exclude_id),
                )
            else:
                conn.execute(
                    "UPDATE pending_actions SET status = 'EXPIRED', completed_at = ? WHERE status = 'PENDING' AND expires_at < ?",
                    (now, now),
                )
            conn.commit()
        finally:
            conn.close()

    def get_active_pending(self, session_id: str) -> Optional[dict[str, Any]]:
        """Return the latest non-expired PENDING action for session_id, or None."""
        now = time.time()
        with self._lock:
            self._prune_expired_locked(now)
            conn = get_connection()
            try:
                row = conn.execute(
                    """
                    SELECT pending_id, tool_name, readback, expires_at
                    FROM pending_actions
                    WHERE session_id = ? AND status = 'PENDING' AND expires_at >= ?
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (session_id, now),
                ).fetchone()
                if row is None:
                    return None
                return {
                    "pending_id": row["pending_id"],
                    "tool_name": row["tool_name"],
                    "readback": row["readback"],
                    "expires_at": float(row["expires_at"]),
                }
            finally:
                conn.close()

    def get_pending_session_id(self, pending_id: str) -> Optional[str]:
        """Return the owning session_id for a non-expired PENDING action, or None."""
        now = time.time()
        with self._lock:
            self._prune_expired_locked(now)
            pending = self._load_pending_db(pending_id)
            if pending is None or pending.status != "PENDING" or now > pending.expires_at:
                self._pending.pop(pending_id, None)
                return None
            if pending_id not in self._pending:
                self._pending[pending_id] = pending
            return pending.session_id

    def get_action_status(self, pending_id: str) -> Optional[dict[str, Any]]:
        """Inspect durable lifecycle state for a pending_id."""
        self._ensure_pending_table()
        conn = get_connection()
        try:
            row = conn.execute(
                "SELECT * FROM pending_actions WHERE pending_id = ?",
                (pending_id,),
            ).fetchone()
            if row is None:
                return None
            return {
                "pending_id": row["pending_id"],
                "session_id": row["session_id"],
                "tool_name": row["tool_name"],
                "args": json.loads(row["args_json"]),
                "args_hash": row["args_hash"],
                "readback": row["readback"],
                "status": row["status"],
                "created_at": float(row["created_at"]),
                "expires_at": float(row["expires_at"]),
                "processing_started_at": float(row["processing_started_at"]) if row["processing_started_at"] is not None else None,
                "lease_expires_at": float(row["lease_expires_at"]) if row["lease_expires_at"] is not None else None,
                "completed_at": float(row["completed_at"]) if row["completed_at"] is not None else None,
                "attempt_count": int(row["attempt_count"] or 0),
                "idempotency_key": row["idempotency_key"],
                "result": json.loads(row["result_json"]) if row["result_json"] else None,
                "error_text": row["error_text"],
            }
        finally:
            conn.close()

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

        self._ensure_pending_table()
        with self._lock:
            conn = get_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "UPDATE pending_actions SET status = 'EXPIRED', completed_at = ? WHERE status = 'PENDING' AND expires_at < ?",
                    (now, now),
                )
                row_cnt = conn.execute(
                    "SELECT action_count FROM session_action_counts WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
                executed_count = int(row_cnt["action_count"]) if row_cnt else 0
                pending_for_session = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM pending_actions WHERE session_id = ? AND status = 'PENDING'",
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
                        (pending_id, session_id, tool_name, args_json, args_hash, readback, created_at, expires_at, status, attempt_count, idempotency_key)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, ?)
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
                            idempotency_key,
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
            conn = get_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    UPDATE pending_actions
                    SET status = 'COMPLETED', completed_at = ?, result_json = ?, error_text = NULL
                    WHERE pending_id = ? AND status = 'PROCESSING'
                    """,
                    (done_at, json.dumps(result, ensure_ascii=False), pending_id),
                )
                conn.commit()
            finally:
                conn.close()

    def _record_execution_failure(self, session_id: str, pending_id: str, error_text: str) -> None:
        fail_at = time.time()
        with self._lock:
            conn = get_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                cur = conn.execute(
                    """
                    UPDATE pending_actions
                    SET status = 'FAILED', completed_at = ?, error_text = ?
                    WHERE pending_id = ? AND status = 'PROCESSING'
                    """,
                    (fail_at, error_text, pending_id),
                )
                if cur.rowcount == 1:
                    conn.execute(
                        "UPDATE session_action_counts SET action_count = MAX(0, action_count - 1) WHERE session_id = ?",
                        (session_id,),
                    )
                conn.commit()
            finally:
                conn.close()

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
        self._ensure_pending_table()

        pending: Optional[PendingAction] = None
        outcome = "not_found"
        err = ""

        with self._lock:
            conn = get_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "UPDATE pending_actions SET status = 'EXPIRED', completed_at = ? WHERE status = 'PENDING' AND expires_at < ? AND pending_id != ?",
                    (now, now, pending_id),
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
                    pending = self._row_to_pending(row)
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
                    elif pending.status == "COMPLETED":
                        conn.commit()
                        self._pending.pop(pending_id, None)
                        outcome = "already_completed"
                        err = "Pending action already completed."
                    elif pending.status == "PROCESSING":
                        conn.commit()
                        self._pending.pop(pending_id, None)
                        outcome = "processing"
                        err = "Pending action is currently processing."
                    elif pending.status in ("FAILED", "CANCELLED", "EXPIRED"):
                        conn.commit()
                        self._pending.pop(pending_id, None)
                        outcome = f"terminal_{pending.status.lower()}"
                        err = f"Pending action cannot be confirmed (status: {pending.status})."
                    elif now > effective_expires:
                        conn.execute(
                            "UPDATE pending_actions SET status = 'EXPIRED', completed_at = ? WHERE pending_id = ? AND status = 'PENDING'",
                            (now, pending_id),
                        )
                        conn.commit()
                        self._pending.pop(pending_id, None)
                        ttl = max(1, int(round(effective_expires - pending.created_at)))
                        outcome = "expired"
                        err = f"Pending action expired ({ttl}s timeout). Please propose again."
                    else:
                        current_hash = compute_args_hash(pending.tool_name, pending.args)
                        if current_hash != pending.args_hash or (expected_hash is not None and expected_hash != pending.args_hash):
                            conn.execute(
                                "UPDATE pending_actions SET status = 'CANCELLED', completed_at = ?, error_text = ? WHERE pending_id = ? AND status = 'PENDING'",
                                (now, "Action hash mismatch; execution blocked.", pending_id),
                            )
                            conn.commit()
                            self._pending.pop(pending_id, None)
                            outcome = "hash_mismatch"
                            err = "Action hash mismatch; execution blocked."
                        elif not user_confirmed:
                            cur = conn.execute(
                                "UPDATE pending_actions SET status = 'CANCELLED', completed_at = ? WHERE pending_id = ? AND session_id = ? AND status = 'PENDING'",
                                (now, pending_id, session_id),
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
                                lease_expires_at = now + settings.action_lease_seconds
                                cur = conn.execute(
                                    """
                                    UPDATE pending_actions
                                    SET status = 'PROCESSING',
                                        processing_started_at = ?,
                                        lease_expires_at = ?,
                                        attempt_count = COALESCE(attempt_count, 0) + 1
                                    WHERE pending_id = ? AND session_id = ? AND status = 'PENDING'
                                    """,
                                    (now, lease_expires_at, pending_id, session_id),
                                )
                                if cur.rowcount != 1:
                                    conn.commit()
                                    self._pending.pop(pending_id, None)
                                    outcome = "already_claimed"
                                    err = f"Pending action '{pending_id}' could not be claimed."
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

        if outcome == "already_completed":
            log_audit(session_id, "confirm_rejected", tool_name=pending.tool_name if pending else None, payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
            return {"executed": False, "error": err, "already_completed": True}
        if outcome in ("not_found", "session_mismatch", "processing", "already_claimed", "rate_limited") or outcome.startswith("terminal_"):
            event = "confirm_rejected"
            log_audit(session_id, event, tool_name=pending.tool_name if pending else None, payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
            return {"executed": False, "error": err}
        if outcome == "expired":
            log_audit(session_id, "confirm_expired", tool_name=pending.tool_name if pending else None, payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
            return {"executed": False, "error": err}
        if outcome == "hash_mismatch":
            log_audit(session_id, "confirm_hash_mismatch", tool_name=pending.tool_name if pending else None, payload={"pending_id": pending_id}, confirmed=False, result={"error": err})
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
        self._ensure_pending_table()
        reconciled: list[dict[str, Any]] = []
        with self._lock:
            conn = get_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                rows = conn.execute(
                    """
                    SELECT pending_id, session_id, tool_name, lease_expires_at, attempt_count, idempotency_key
                    FROM pending_actions
                    WHERE status = 'PROCESSING' AND lease_expires_at IS NOT NULL AND lease_expires_at < ?
                    """,
                    (check_now,),
                ).fetchall()
                for row in rows:
                    cur = conn.execute(
                        """
                        UPDATE pending_actions
                        SET status = 'FAILED',
                            completed_at = ?,
                            error_text = 'Lease expired during processing; requires reconciliation.'
                        WHERE pending_id = ?
                          AND status = 'PROCESSING'
                          AND lease_expires_at IS NOT NULL
                          AND lease_expires_at < ?
                        """,
                        (check_now, row["pending_id"], check_now),
                    )
                    if cur.rowcount == 1:
                        conn.execute(
                            "UPDATE session_action_counts SET action_count = MAX(0, action_count - 1) WHERE session_id = ?",
                            (row["session_id"],),
                        )
                        self._pending.pop(row["pending_id"], None)
                        reconciled.append(
                            {
                                "pending_id": row["pending_id"],
                                "session_id": row["session_id"],
                                "tool_name": row["tool_name"],
                                "idempotency_key": row["idempotency_key"],
                                "attempt_count": int(row["attempt_count"] or 0),
                            }
                        )
                conn.commit()
            finally:
                conn.close()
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
        self._ensure_pending_table()

        pending: Optional[PendingAction] = None
        outcome = "not_found"
        err = ""

        with self._lock:
            conn = get_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT * FROM pending_actions WHERE pending_id = ?",
                    (pending_id,),
                ).fetchone()
                if row is None:
                    conn.commit()
                    outcome = "not_found"
                    err = f"Pending action '{pending_id}' not found."
                else:
                    pending = self._row_to_pending(row)
                    if pending.session_id != session_id:
                        conn.commit()
                        outcome = "session_mismatch"
                        err = "Session mismatch for pending action."
                    elif pending.status == "COMPLETED":
                        conn.commit()
                        outcome = "already_completed"
                        err = "Pending action already completed."
                    elif pending.status != "FAILED":
                        conn.commit()
                        outcome = "invalid_state"
                        err = f"Pending action is not in FAILED state (status: {pending.status})."
                    else:
                        current_hash = compute_args_hash(pending.tool_name, pending.args)
                        if current_hash != pending.args_hash:
                            conn.commit()
                            outcome = "hash_mismatch"
                            err = "Action hash mismatch; recovery blocked."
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
                                lease_expires_at = now + settings.action_lease_seconds
                                cur = conn.execute(
                                    """
                                    UPDATE pending_actions
                                    SET status = 'PROCESSING',
                                        processing_started_at = ?,
                                        lease_expires_at = ?,
                                        completed_at = NULL,
                                        error_text = NULL,
                                        attempt_count = COALESCE(attempt_count, 0) + 1
                                    WHERE pending_id = ? AND session_id = ? AND status = 'FAILED'
                                    """,
                                    (now, lease_expires_at, pending_id, session_id),
                                )
                                if cur.rowcount != 1:
                                    conn.commit()
                                    outcome = "invalid_state"
                                    err = f"Pending action '{pending_id}' could not be claimed for recovery."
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

        if outcome == "already_completed":
            return {"executed": False, "error": err, "already_completed": True}
        if outcome != "execute":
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

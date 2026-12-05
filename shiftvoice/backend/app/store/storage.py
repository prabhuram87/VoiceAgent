"""Unified StorageBackend abstraction for SQLite (demo) and Cloud SQL PostgreSQL (production)."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Optional, Protocol, runtime_checkable

from backend.app.config import Settings, get_settings
from backend.app.store.db import get_connection, init_db, utc_now_iso

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}

_OUTBOX_DDL_SQLITE = """
CREATE TABLE IF NOT EXISTS cmms_outbox (
    outbox_id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    local_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    correlation_id TEXT NOT NULL,
    provider_mode TEXT NOT NULL,
    status TEXT NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 3,
    next_retry_at REAL,
    claimed_at REAL,
    lease_expires_at REAL,
    worker_id TEXT,
    external_id TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    synced_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_cmms_outbox_status_retry ON cmms_outbox (status, next_retry_at);
"""


def _row_to_outbox_dict(row: Any) -> dict[str, Any]:
    keys = row.keys()
    return {
        "outbox_id": row["outbox_id"],
        "entity_type": row["entity_type"],
        "local_id": row["local_id"],
        "payload": json.loads(row["payload_json"]),
        "idempotency_key": row["idempotency_key"],
        "correlation_id": row["correlation_id"],
        "provider_mode": row["provider_mode"],
        "status": row["status"],
        "attempt_count": int(row["attempt_count"] or 0),
        "max_retries": int(row["max_retries"] or 0),
        "next_retry_at": float(row["next_retry_at"]) if row["next_retry_at"] is not None else None,
        "claimed_at": float(row["claimed_at"]) if "claimed_at" in keys and row["claimed_at"] is not None else None,
        "lease_expires_at": float(row["lease_expires_at"]) if "lease_expires_at" in keys and row["lease_expires_at"] is not None else None,
        "worker_id": row["worker_id"] if "worker_id" in keys else None,
        "external_id": row["external_id"],
        "last_error": row["last_error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "synced_at": row["synced_at"],
    }


def _row_to_pending_dict(row: Any) -> dict[str, Any]:
    keys = row.keys()
    return {
        "pending_id": row["pending_id"],
        "session_id": row["session_id"],
        "tool_name": row["tool_name"],
        "args": json.loads(row["args_json"]),
        "args_hash": row["args_hash"],
        "readback": row["readback"],
        "status": str(row["status"]) if "status" in keys and row["status"] else "PENDING",
        "created_at": float(row["created_at"]),
        "expires_at": float(row["expires_at"]),
        "processing_started_at": float(row["processing_started_at"]) if "processing_started_at" in keys and row["processing_started_at"] is not None else None,
        "lease_expires_at": float(row["lease_expires_at"]) if "lease_expires_at" in keys and row["lease_expires_at"] is not None else None,
        "completed_at": float(row["completed_at"]) if "completed_at" in keys and row["completed_at"] is not None else None,
        "attempt_count": int(row["attempt_count"] or 0) if "attempt_count" in keys else 0,
        "idempotency_key": row["idempotency_key"] if "idempotency_key" in keys else None,
        "result": json.loads(row["result_json"]) if "result_json" in keys and row["result_json"] else None,
        "error_text": row["error_text"] if "error_text" in keys else None,
    }


@runtime_checkable
class StorageBackend(Protocol):
    """Typed repository interface across SQLite and PostgreSQL backends."""

    backend_name: str

    def init_schema(self) -> None: ...
    def ping(self) -> bool: ...
    def check_readiness(self) -> dict[str, bool]: ...
    def seed_reference_data(
        self,
        equipment_list: list[dict[str, Any]],
        stock_list: list[dict[str, Any]],
        handovers_list: list[dict[str, Any]],
        force: bool = False,
    ) -> dict[str, int]: ...
    def equipment_exists(self, equipment_id: str) -> bool: ...
    def get_spare_stock(self, part_id: str) -> dict[str, Any]: ...
    def get_briefing_items(self, area: str = "Line 3", shift: str = "Morning") -> dict[str, Any]: ...
    def get_floor_state(self) -> dict[str, Any]: ...
    def insert_work_order(
        self, wo_id: str, equipment_id: str, summary: str, priority: str, due: str
    ) -> dict[str, Any]: ...
    def insert_handover(
        self,
        handover_id: str,
        shift: str,
        area: str,
        equipment_id: str,
        issue: str,
        action_taken: str,
        open_risk: str,
        follow_up_due: str,
        owner: str,
        severity: str,
        rec: dict[str, Any],
    ) -> dict[str, Any]: ...
    def insert_safety_notice(
        self, notice_id: str, equipment_id: str, description: str
    ) -> dict[str, Any]: ...
    def insert_knowledge_entry(
        self,
        entry_id: str,
        equipment_id: str,
        symptom: str,
        cause: str,
        fix: str,
        source_handover_id: str,
    ) -> dict[str, Any]: ...
    def log_audit(
        self,
        session_id: str,
        event_type: str,
        tool_name: Optional[str] = None,
        payload: Optional[dict[str, Any]] = None,
        sources: Optional[list[str]] = None,
        confirmed: Optional[bool] = None,
        result: Optional[dict[str, Any]] = None,
    ) -> None: ...
    def upsert_session(
        self,
        session_id: str,
        owner_principal: str,
        phase: str = "IDLE",
        listener_lang: str = "hi-en",
        pending_id: Optional[str] = None,
        ttl_seconds: int = 3600,
    ) -> dict[str, Any]: ...
    def get_session(self, session_id: str, now: Optional[float] = None) -> Optional[dict[str, Any]]: ...
    def expire_stale_sessions(self, now: Optional[float] = None) -> int: ...
    def consume_ws_nonce(self, nonce: str, principal: str, expires_at: float) -> bool: ...
    def sandbox_mirror_upsert(
        self,
        entity_type: str,
        local_id: str,
        idempotency_key: str,
        correlation_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]: ...
    def list_sandbox_mirror(self, entity_type: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]: ...
    def ensure_outbox_schema(self) -> None: ...
    def enqueue_outbox_item(
        self,
        *,
        outbox_id: str,
        entity_type: str,
        local_id: str,
        payload: dict[str, Any],
        idempotency_key: str,
        correlation_id: str,
        provider_mode: str,
        max_retries: int,
    ) -> tuple[bool, dict[str, Any]]: ...
    def claim_single_outbox_item(
        self,
        outbox_id: str,
        allowed_statuses: tuple[str, ...],
        worker_id: str,
        lease_seconds: float,
        now: float,
    ) -> Optional[dict[str, Any]]: ...
    def claim_due_outbox_items(
        self,
        limit: int,
        now: float,
        worker_id: str,
        lease_seconds: float,
    ) -> list[dict[str, Any]]: ...
    def finalize_outbox_item(
        self,
        *,
        outbox_id: str,
        worker_id: Optional[str],
        result_ok: bool,
        external_id: Optional[str],
        retryable: bool,
        error: Optional[str],
        retry_base_seconds: float,
        attempt_count: int,
        max_retries: int,
        now_ts: float,
    ) -> dict[str, Any]: ...
    def reconcile_stale_outbox_items(self, now: float) -> list[dict[str, Any]]: ...
    def get_outbox_item(self, outbox_id: str) -> Optional[dict[str, Any]]: ...
    def list_outbox_items(
        self,
        status: Optional[str] = None,
        entity_type: Optional[str] = None,
        local_id: Optional[str] = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]: ...


class SQLiteStorageBackend:
    """SQLite WAL storage backend for controlled single-instance demos."""

    backend_name = "sqlite"

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = db_path

    def init_schema(self) -> None:
        init_db(self.db_path)

    def ping(self) -> bool:
        conn = get_connection(self.db_path)
        try:
            conn.execute("SELECT 1").fetchone()
            return True
        finally:
            conn.close()

    def check_readiness(self) -> dict[str, bool]:
        checks = {"database": False, "outbox": False, "sessions": False}
        conn = get_connection(self.db_path)
        try:
            conn.execute("SELECT 1").fetchone()
            checks["database"] = True
            self.ensure_outbox_schema()
            conn.execute("SELECT 1 FROM cmms_outbox LIMIT 1").fetchone()
            checks["outbox"] = True
            self._ensure_sessions_table(conn)
            conn.execute("SELECT 1 FROM sessions LIMIT 1").fetchone()
            checks["sessions"] = True
        finally:
            conn.close()
        return checks

    def seed_reference_data(
        self,
        equipment_list: list[dict[str, Any]],
        stock_list: list[dict[str, Any]],
        handovers_list: list[dict[str, Any]],
        force: bool = False,
    ) -> dict[str, int]:
        init_db(self.db_path)
        conn = get_connection(self.db_path)
        counts = {"equipment": 0, "stock": 0, "handovers": 0}
        try:
            if force:
                conn.execute("DELETE FROM equipment")
                conn.execute("DELETE FROM stock")
                conn.execute("DELETE FROM handovers")
                conn.execute("DELETE FROM pending_actions")
                conn.execute("DELETE FROM session_action_counts")
                conn.commit()
            if conn.execute("SELECT COUNT(*) FROM equipment").fetchone()[0] == 0:
                for eq in equipment_list:
                    conn.execute(
                        "INSERT OR IGNORE INTO equipment (id, name, area, type, spare_parts_json) VALUES (?, ?, ?, ?, ?)",
                        (eq["id"], eq["name"], eq["area"], eq["type"], json.dumps(eq.get("spare_parts", []))),
                    )
                    counts["equipment"] += 1
            if conn.execute("SELECT COUNT(*) FROM stock").fetchone()[0] == 0:
                for sp in stock_list:
                    conn.execute(
                        "INSERT OR IGNORE INTO stock (part_id, name, qty, bin) VALUES (?, ?, ?, ?)",
                        (sp["part_id"], sp["name"], sp["qty"], sp["bin"]),
                    )
                    counts["stock"] += 1
            if conn.execute("SELECT COUNT(*) FROM handovers").fetchone()[0] == 0:
                for h in handovers_list:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO handovers
                        (id, shift, area, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity, status, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            h["id"], h["shift"], h["area"], h["equipment_id"],
                            h["issue"], h["action_taken"], h["open_risk"],
                            h["follow_up_due"], h["owner"], h.get("severity", "medium"),
                            h.get("status", "open"), h.get("created_at", utc_now_iso()),
                        ),
                    )
                    counts["handovers"] += 1
            conn.commit()
        finally:
            conn.close()
        return counts

    def equipment_exists(self, equipment_id: str) -> bool:
        conn = get_connection(self.db_path)
        try:
            row = conn.execute("SELECT 1 FROM equipment WHERE id = ?", (equipment_id,)).fetchone()
            return row is not None
        finally:
            conn.close()

    def get_spare_stock(self, part_id: str) -> dict[str, Any]:
        pid = part_id.strip().upper()
        conn = get_connection(self.db_path)
        try:
            row = conn.execute(
                "SELECT part_id, name, qty, bin FROM stock WHERE UPPER(part_id) = ?",
                (pid,),
            ).fetchone()
            if row is None:
                return {"found": False, "part_id": pid, "qty": 0, "bin": None}
            return {"found": True, "part_id": row["part_id"], "name": row["name"], "qty": row["qty"], "bin": row["bin"]}
        finally:
            conn.close()

    def get_briefing_items(self, area: str = "Line 3", shift: str = "Morning") -> dict[str, Any]:
        conn = get_connection(self.db_path)
        try:
            rows = conn.execute(
                """
                SELECT id, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity
                FROM handovers
                WHERE status = 'open' AND (area LIKE ? OR ? = '')
                """,
                (f"%{area}%", area),
            ).fetchall()
            items = [
                {
                    "id": r["id"],
                    "equipment_id": r["equipment_id"],
                    "summary": f"{r['issue']} — Risk: {r['open_risk']} (Due: {r['follow_up_due']})",
                    "severity": r["severity"],
                    "owner": r["owner"],
                    "follow_up_due": r["follow_up_due"],
                    "source": f"handovers.jsonl#{r['id']}",
                }
                for r in rows
            ]
            wo_rows = conn.execute(
                "SELECT wo_id, equipment_id, summary, priority, due FROM work_orders WHERE status = 'open'"
            ).fetchall()
            for r in wo_rows:
                items.append({
                    "id": r["wo_id"],
                    "equipment_id": r["equipment_id"],
                    "summary": f"Work Order: {r['summary']} (Due: {r['due']})",
                    "severity": r["priority"],
                    "owner": "Maintenance",
                    "follow_up_due": r["due"],
                    "source": f"work_orders#{r['wo_id']}",
                })
            items.sort(key=lambda x: SEVERITY_ORDER.get(str(x["severity"]).lower(), 99))
            return {"area": area, "shift": shift, "count": min(len(items), 5), "items": items[:5]}
        finally:
            conn.close()

    def get_floor_state(self) -> dict[str, Any]:
        conn = get_connection(self.db_path)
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
                if eq_id not in sev_by_eq or SEVERITY_ORDER.get(sev, 9) < SEVERITY_ORDER.get(sev_by_eq[eq_id], 9):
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
            return {
                "equipment": equipment,
                "stock": [dict(r) for r in stock_rows],
                "work_orders": [dict(r) for r in wo_rows],
                "committed_mutations": int(mutations),
            }
        finally:
            conn.close()

    def insert_work_order(
        self, wo_id: str, equipment_id: str, summary: str, priority: str, due: str
    ) -> dict[str, Any]:
        eq_id = equipment_id.upper()
        prio = priority.lower()
        conn = get_connection(self.db_path)
        try:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO work_orders (wo_id, equipment_id, summary, priority, due, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'open', ?)
                """,
                (wo_id, eq_id, summary, prio, due, utc_now_iso()),
            )
            conn.commit()
            if cur.rowcount == 0:
                existing = conn.execute(
                    "SELECT wo_id, equipment_id, summary, priority, due, status FROM work_orders WHERE wo_id = ?",
                    (wo_id,),
                ).fetchone()
                if existing is not None:
                    if (
                        existing["equipment_id"] != eq_id
                        or existing["summary"] != summary
                        or existing["priority"] != prio
                        or existing["due"] != due
                    ):
                        raise ValueError("Idempotency key reused with conflicting payload for create_work_order.")
                    return {
                        "wo_id": existing["wo_id"],
                        "equipment_id": existing["equipment_id"],
                        "priority": existing["priority"],
                        "status": existing["status"],
                        "deduplicated": True,
                    }
            return {"wo_id": wo_id, "equipment_id": eq_id, "priority": prio, "status": "open"}
        finally:
            conn.close()

    def insert_handover(
        self,
        handover_id: str,
        shift: str,
        area: str,
        equipment_id: str,
        issue: str,
        action_taken: str,
        open_risk: str,
        follow_up_due: str,
        owner: str,
        severity: str,
        rec: dict[str, Any],
    ) -> dict[str, Any]:
        conn = get_connection(self.db_path)
        try:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO handovers
                (id, shift, area, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)
                """,
                (handover_id, shift, area, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity, utc_now_iso()),
            )
            conn.commit()
            if cur.rowcount == 0:
                existing = conn.execute(
                    "SELECT id, shift, area, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity, status FROM handovers WHERE id = ?",
                    (handover_id,),
                ).fetchone()
                if existing is not None:
                    persisted_rec = {k: existing[k] for k in ("shift", "area", "equipment_id", "issue", "action_taken", "open_risk", "follow_up_due", "owner", "severity")}
                    if (
                        existing["equipment_id"] != equipment_id
                        or existing["issue"] != issue
                        or existing["action_taken"] != action_taken
                        or existing["open_risk"] != open_risk
                        or existing["follow_up_due"] != follow_up_due
                        or existing["owner"] != owner
                    ):
                        raise ValueError("Idempotency key reused with conflicting payload for log_handover.")
                    return {"id": handover_id, "status": existing["status"], "handover_draft": persisted_rec, "deduplicated": True}
            return {"id": handover_id, "status": "saved", "handover_draft": rec}
        finally:
            conn.close()

    def insert_safety_notice(
        self, notice_id: str, equipment_id: str, description: str
    ) -> dict[str, Any]:
        eq_id = equipment_id.upper()
        conn = get_connection(self.db_path)
        try:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO safety_notices (notice_id, equipment_id, description, supervisor_notified, status, created_at)
                VALUES (?, ?, ?, 1, 'open', ?)
                """,
                (notice_id, eq_id, description, utc_now_iso()),
            )
            conn.commit()
            if cur.rowcount == 0:
                existing = conn.execute(
                    "SELECT notice_id, equipment_id, description, supervisor_notified, status FROM safety_notices WHERE notice_id = ?",
                    (notice_id,),
                ).fetchone()
                if existing is not None:
                    if existing["equipment_id"] != eq_id or existing["description"] != description:
                        raise ValueError("Idempotency key reused with conflicting payload for flag_safety_issue.")
                    return {
                        "notice_id": existing["notice_id"],
                        "equipment_id": existing["equipment_id"],
                        "supervisor_notified": bool(existing["supervisor_notified"]),
                        "status": existing["status"],
                        "deduplicated": True,
                    }
            return {"notice_id": notice_id, "equipment_id": eq_id, "supervisor_notified": True, "status": "open"}
        finally:
            conn.close()

    def insert_knowledge_entry(
        self,
        entry_id: str,
        equipment_id: str,
        symptom: str,
        cause: str,
        fix: str,
        source_handover_id: str,
    ) -> dict[str, Any]:
        eq_id = equipment_id.upper()
        conn = get_connection(self.db_path)
        try:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO knowledge_entries
                (entry_id, equipment_id, symptom, cause, fix, source_handover_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (entry_id, eq_id, symptom, cause, fix, source_handover_id, utc_now_iso()),
            )
            conn.commit()
            if cur.rowcount == 0:
                existing = conn.execute(
                    "SELECT entry_id, equipment_id, symptom, cause, fix, source_handover_id FROM knowledge_entries WHERE entry_id = ?",
                    (entry_id,),
                ).fetchone()
                if existing is not None:
                    if (
                        existing["equipment_id"] != eq_id
                        or existing["symptom"] != symptom
                        or existing["cause"] != cause
                        or existing["fix"] != fix
                    ):
                        raise ValueError("Idempotency key reused with conflicting payload for save_knowledge_entry.")
                    return {
                        "entry_id": entry_id,
                        "source_handover_id": existing["source_handover_id"],
                        "deduplicated": True,
                    }
            return {"entry_id": entry_id, "source_handover_id": source_handover_id, "deduplicated": False}
        finally:
            conn.close()

    def log_audit(
        self,
        session_id: str,
        event_type: str,
        tool_name: Optional[str] = None,
        payload: Optional[dict[str, Any]] = None,
        sources: Optional[list[str]] = None,
        confirmed: Optional[bool] = None,
        result: Optional[dict[str, Any]] = None,
    ) -> None:
        conn = get_connection(self.db_path)
        try:
            conn.execute(
                """
                INSERT INTO audit_log (session_id, event_type, tool_name, payload_json, sources_json, confirmed, result_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    event_type,
                    tool_name,
                    json.dumps(payload, ensure_ascii=False) if payload is not None else None,
                    json.dumps(sources, ensure_ascii=False) if sources is not None else None,
                    1 if confirmed is True else (0 if confirmed is False else None),
                    json.dumps(result, ensure_ascii=False) if result is not None else None,
                    utc_now_iso(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def _ensure_sessions_table(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                owner_principal TEXT NOT NULL,
                phase TEXT NOT NULL DEFAULT 'IDLE',
                listener_lang TEXT NOT NULL DEFAULT 'hi-en',
                pending_id TEXT,
                updated_at REAL NOT NULL,
                expires_at REAL NOT NULL
            )
            """
        )

    def upsert_session(
        self,
        session_id: str,
        owner_principal: str,
        phase: str = "IDLE",
        listener_lang: str = "hi-en",
        pending_id: Optional[str] = None,
        ttl_seconds: int = 3600,
    ) -> dict[str, Any]:
        now_ts = time.time()
        exp_ts = now_ts + float(ttl_seconds)
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._ensure_sessions_table(conn)
            conn.execute(
                """
                INSERT INTO sessions (session_id, owner_principal, phase, listener_lang, pending_id, updated_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    owner_principal = excluded.owner_principal,
                    phase = excluded.phase,
                    listener_lang = excluded.listener_lang,
                    pending_id = COALESCE(excluded.pending_id, sessions.pending_id),
                    updated_at = excluded.updated_at,
                    expires_at = excluded.expires_at
                """,
                (session_id, owner_principal, phase, listener_lang, pending_id, now_ts, exp_ts),
            )
            conn.commit()
            return {
                "session_id": session_id,
                "owner_principal": owner_principal,
                "phase": phase,
                "listener_lang": listener_lang,
                "pending_id": pending_id,
                "updated_at": now_ts,
                "expires_at": exp_ts,
            }
        finally:
            conn.close()

    def get_session(self, session_id: str, now: Optional[float] = None) -> Optional[dict[str, Any]]:
        check_ts = time.time() if now is None else float(now)
        conn = get_connection(self.db_path)
        try:
            self._ensure_sessions_table(conn)
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ? AND expires_at >= ?",
                (session_id, check_ts),
            ).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def expire_stale_sessions(self, now: Optional[float] = None) -> int:
        check_ts = time.time() if now is None else float(now)
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._ensure_sessions_table(conn)
            cur = conn.execute("DELETE FROM sessions WHERE expires_at < ?", (check_ts,))
            conn.commit()
            return int(cur.rowcount or 0)
        finally:
            conn.close()

    def consume_ws_nonce(self, nonce: str, principal: str, expires_at: float) -> bool:
        now_ts = time.time()
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ws_used_nonces (
                    nonce TEXT PRIMARY KEY,
                    principal TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    used_at REAL NOT NULL
                )
                """
            )
            conn.execute("DELETE FROM ws_used_nonces WHERE expires_at < ?", (now_ts,))
            try:
                conn.execute(
                    "INSERT INTO ws_used_nonces (nonce, principal, expires_at, used_at) VALUES (?, ?, ?, ?)",
                    (nonce, principal, expires_at, now_ts),
                )
                conn.commit()
                return True
            except sqlite3.IntegrityError:
                conn.rollback()
                return False
        finally:
            conn.close()

    def sandbox_mirror_upsert(
        self,
        entity_type: str,
        local_id: str,
        idempotency_key: str,
        correlation_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        init_db(self.db_path)
        prefix = "CMMS-WO" if entity_type == "work_order" else "CMMS-RES"
        ext_id = f"{prefix}-{uuid.uuid5(uuid.NAMESPACE_URL, idempotency_key).hex[:8].upper()}"
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT OR IGNORE INTO cmms_sandbox_mirror (
                    external_id, entity_type, local_id, idempotency_key,
                    correlation_id, provider, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, 'sandbox', ?, ?)
                """,
                (ext_id, entity_type, local_id, idempotency_key, correlation_id, json.dumps(payload, sort_keys=True, ensure_ascii=False), utc_now_iso()),
            )
            row = conn.execute(
                "SELECT external_id FROM cmms_sandbox_mirror WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            conn.commit()
            return {"external_id": str(row["external_id"]) if row is not None else ext_id}
        finally:
            conn.close()

    def list_sandbox_mirror(self, entity_type: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        init_db(self.db_path)
        conn = get_connection(self.db_path)
        try:
            if entity_type:
                rows = conn.execute(
                    "SELECT * FROM cmms_sandbox_mirror WHERE entity_type = ? ORDER BY created_at DESC LIMIT ?",
                    (entity_type, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM cmms_sandbox_mirror ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [
                {
                    "external_id": row["external_id"],
                    "entity_type": row["entity_type"],
                    "local_id": row["local_id"],
                    "idempotency_key": row["idempotency_key"],
                    "correlation_id": row["correlation_id"],
                    "provider": row["provider"],
                    "payload": json.loads(row["payload_json"]),
                    "created_at": row["created_at"],
                }
                for row in rows
            ]
        finally:
            conn.close()

    def ensure_outbox_schema(self) -> None:
        conn = get_connection(self.db_path)
        try:
            conn.executescript(_OUTBOX_DDL_SQLITE)
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(cmms_outbox)").fetchall()}
            for col_name, col_def in (("claimed_at", "REAL"), ("lease_expires_at", "REAL"), ("worker_id", "TEXT")):
                if col_name not in cols:
                    conn.execute(f"ALTER TABLE cmms_outbox ADD COLUMN {col_name} {col_def}")
            conn.commit()
        finally:
            conn.close()

    def enqueue_outbox_item(
        self,
        *,
        outbox_id: str,
        entity_type: str,
        local_id: str,
        payload: dict[str, Any],
        idempotency_key: str,
        correlation_id: str,
        provider_mode: str,
        max_retries: int,
    ) -> tuple[bool, dict[str, Any]]:
        self.ensure_outbox_schema()
        now_iso = utc_now_iso()
        payload_json = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO cmms_outbox (
                    outbox_id, entity_type, local_id, payload_json, idempotency_key,
                    correlation_id, provider_mode, status, attempt_count, max_retries,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'SYNC_PENDING', 0, ?, ?, ?)
                """,
                (outbox_id, entity_type, local_id, payload_json, idempotency_key, correlation_id, provider_mode, max_retries, now_iso, now_iso),
            )
            inserted = cur.rowcount == 1
            row = conn.execute("SELECT * FROM cmms_outbox WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            conn.commit()
            return inserted, _row_to_outbox_dict(row)
        finally:
            conn.close()

    def claim_single_outbox_item(
        self,
        outbox_id: str,
        allowed_statuses: tuple[str, ...],
        worker_id: str,
        lease_seconds: float,
        now: float,
    ) -> Optional[dict[str, Any]]:
        self.ensure_outbox_schema()
        now_iso = utc_now_iso()
        lease_exp = now + lease_seconds
        placeholders = ", ".join("?" for _ in allowed_statuses)
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                f"""
                UPDATE cmms_outbox
                SET status = 'SYNCING', claimed_at = ?, lease_expires_at = ?, worker_id = ?,
                    attempt_count = COALESCE(attempt_count, 0) + 1, updated_at = ?
                WHERE outbox_id = ? AND status IN ({placeholders})
                """,
                (now, lease_exp, worker_id, now_iso, outbox_id, *allowed_statuses),
            )
            if cur.rowcount != 1:
                conn.commit()
                return None
            row = conn.execute("SELECT * FROM cmms_outbox WHERE outbox_id = ?", (outbox_id,)).fetchone()
            conn.commit()
            return _row_to_outbox_dict(row) if row is not None else None
        finally:
            conn.close()

    def claim_due_outbox_items(
        self,
        limit: int,
        now: float,
        worker_id: str,
        lease_seconds: float,
    ) -> list[dict[str, Any]]:
        self.ensure_outbox_schema()
        now_iso = utc_now_iso()
        lease_exp = now + lease_seconds
        claimed: list[dict[str, Any]] = []
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            candidates = conn.execute(
                """
                SELECT outbox_id FROM cmms_outbox
                WHERE status = 'SYNC_PENDING'
                   OR (status = 'RETRY_PENDING' AND (next_retry_at IS NULL OR next_retry_at <= ?))
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (now, int(limit)),
            ).fetchall()
            for cand in candidates:
                cur = conn.execute(
                    """
                    UPDATE cmms_outbox
                    SET status = 'SYNCING', claimed_at = ?, lease_expires_at = ?, worker_id = ?,
                        attempt_count = COALESCE(attempt_count, 0) + 1, updated_at = ?
                    WHERE outbox_id = ?
                      AND (status = 'SYNC_PENDING' OR (status = 'RETRY_PENDING' AND (next_retry_at IS NULL OR next_retry_at <= ?)))
                    """,
                    (now, lease_exp, worker_id, now_iso, cand["outbox_id"], now),
                )
                if cur.rowcount == 1:
                    row = conn.execute("SELECT * FROM cmms_outbox WHERE outbox_id = ?", (cand["outbox_id"],)).fetchone()
                    if row is not None:
                        claimed.append(_row_to_outbox_dict(row))
            conn.commit()
            return claimed
        finally:
            conn.close()

    def finalize_outbox_item(
        self,
        *,
        outbox_id: str,
        worker_id: Optional[str],
        result_ok: bool,
        external_id: Optional[str],
        retryable: bool,
        error: Optional[str],
        retry_base_seconds: float,
        attempt_count: int,
        max_retries: int,
        now_ts: float,
    ) -> dict[str, Any]:
        now_iso = utc_now_iso()
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            if result_ok:
                cur = conn.execute(
                    """
                    UPDATE cmms_outbox
                    SET status = 'SYNCED', external_id = ?, last_error = NULL, next_retry_at = NULL,
                        worker_id = NULL, lease_expires_at = NULL, updated_at = ?, synced_at = ?
                    WHERE outbox_id = ? AND status = 'SYNCING' AND worker_id = ?
                    """,
                    (external_id, now_iso, now_iso, outbox_id, worker_id),
                )
            else:
                if retryable and attempt_count < max_retries:
                    backoff = min(60.0, max(0.0, float(retry_base_seconds)) * (2 ** max(0, attempt_count - 1)))
                    next_retry_at: Optional[float] = now_ts + backoff
                    next_status = "RETRY_PENDING"
                else:
                    next_retry_at = None
                    next_status = "FAILED_REQUIRES_REVIEW"
                cur = conn.execute(
                    """
                    UPDATE cmms_outbox
                    SET status = ?, next_retry_at = ?, last_error = ?, worker_id = NULL,
                        lease_expires_at = NULL, updated_at = ?
                    WHERE outbox_id = ? AND status = 'SYNCING' AND worker_id = ?
                    """,
                    (next_status, next_retry_at, error, now_iso, outbox_id, worker_id),
                )
            if cur.rowcount != 1:
                conn.commit()
                row = conn.execute("SELECT * FROM cmms_outbox WHERE outbox_id = ?", (outbox_id,)).fetchone()
                latest = _row_to_outbox_dict(row) if row is not None else {"outbox_id": outbox_id}
                latest["fenced"] = True
                latest["finalized"] = False
                return latest
            conn.commit()
            row = conn.execute("SELECT * FROM cmms_outbox WHERE outbox_id = ?", (outbox_id,)).fetchone()
            return _row_to_outbox_dict(row)
        finally:
            conn.close()

    def reconcile_stale_outbox_items(self, now: float) -> list[dict[str, Any]]:
        self.ensure_outbox_schema()
        now_iso = utc_now_iso()
        recovered: list[dict[str, Any]] = []
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            stale_rows = conn.execute(
                "SELECT * FROM cmms_outbox WHERE status = 'SYNCING' AND (lease_expires_at IS NULL OR lease_expires_at <= ?)",
                (now,),
            ).fetchall()
            for row in stale_rows:
                oid = row["outbox_id"]
                attempt_count = int(row["attempt_count"] or 0)
                max_retries = int(row["max_retries"] or 0)
                if attempt_count >= max_retries:
                    next_status = "FAILED_REQUIRES_REVIEW"
                    next_retry_at: Optional[float] = None
                    err = "Worker lease expired after max attempts; manual reconciliation required."
                else:
                    next_status = "RETRY_PENDING"
                    next_retry_at = now
                    err = "Recovered from expired worker lease."
                cur = conn.execute(
                    """
                    UPDATE cmms_outbox
                    SET status = ?, next_retry_at = ?, worker_id = NULL, lease_expires_at = NULL,
                        last_error = ?, updated_at = ?
                    WHERE outbox_id = ? AND status = 'SYNCING'
                    """,
                    (next_status, next_retry_at, err, now_iso, oid),
                )
                if cur.rowcount == 1:
                    updated = conn.execute("SELECT * FROM cmms_outbox WHERE outbox_id = ?", (oid,)).fetchone()
                    if updated is not None:
                        recovered.append(_row_to_outbox_dict(updated))
            conn.commit()
            return recovered
        finally:
            conn.close()

    def get_outbox_item(self, outbox_id: str) -> Optional[dict[str, Any]]:
        self.ensure_outbox_schema()
        conn = get_connection(self.db_path)
        try:
            row = conn.execute("SELECT * FROM cmms_outbox WHERE outbox_id = ?", (outbox_id,)).fetchone()
            return _row_to_outbox_dict(row) if row is not None else None
        finally:
            conn.close()

    def list_outbox_items(
        self,
        status: Optional[str] = None,
        entity_type: Optional[str] = None,
        local_id: Optional[str] = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        self.ensure_outbox_schema()
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if entity_type:
            clauses.append("entity_type = ?")
            params.append(entity_type)
        if local_id:
            clauses.append("local_id = ?")
            params.append(local_id)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        conn = get_connection(self.db_path)
        try:
            rows = conn.execute(
                f"SELECT * FROM cmms_outbox {where_sql} ORDER BY created_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
            return [_row_to_outbox_dict(row) for row in rows]
        finally:
            conn.close()

    def ensure_pending_actions_schema(self) -> None:
        conn = get_connection(self.db_path)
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
            existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(pending_actions)").fetchall()}
            for col_name, col_def in (
                ("status", "TEXT NOT NULL DEFAULT 'PENDING'"),
                ("processing_started_at", "REAL"),
                ("lease_expires_at", "REAL"),
                ("completed_at", "REAL"),
                ("attempt_count", "INTEGER NOT NULL DEFAULT 0"),
                ("idempotency_key", "TEXT"),
                ("result_json", "TEXT"),
                ("error_text", "TEXT"),
            ):
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE pending_actions ADD COLUMN {col_name} {col_def}")
            conn.execute("CREATE TABLE IF NOT EXISTS session_action_counts (session_id TEXT PRIMARY KEY, action_count INTEGER NOT NULL DEFAULT 0)")
            conn.commit()
        finally:
            conn.close()

    def get_pending_action(self, pending_id: str) -> Optional[dict[str, Any]]:
        self.ensure_pending_actions_schema()
        conn = get_connection(self.db_path)
        try:
            row = conn.execute("SELECT * FROM pending_actions WHERE pending_id = ?", (pending_id,)).fetchone()
            return _row_to_pending_dict(row) if row is not None else None
        finally:
            conn.close()

    def get_active_pending_action(self, session_id: str, now: float) -> Optional[dict[str, Any]]:
        self.ensure_pending_actions_schema()
        conn = get_connection(self.db_path)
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
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def prune_expired_pending_actions(self, now: float, exclude_id: Optional[str] = None) -> None:
        self.ensure_pending_actions_schema()
        conn = get_connection(self.db_path)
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

    def propose_pending_action(
        self,
        *,
        pending_id: str,
        session_id: str,
        tool_name: str,
        args_json: str,
        args_hash: str,
        readback: str,
        created_at: float,
        expires_at: float,
        idempotency_key: str,
        max_actions_per_session: int,
    ) -> bool:
        self.ensure_pending_actions_schema()
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE pending_actions SET status = 'EXPIRED', completed_at = ? WHERE status = 'PENDING' AND expires_at < ?",
                (created_at, created_at),
            )
            row_cnt = conn.execute("SELECT action_count FROM session_action_counts WHERE session_id = ?", (session_id,)).fetchone()
            executed_count = int(row_cnt["action_count"]) if row_cnt else 0
            pending_for_session = int(conn.execute("SELECT COUNT(*) FROM pending_actions WHERE session_id = ? AND status = 'PENDING'", (session_id,)).fetchone()[0])
            if executed_count + pending_for_session >= max_actions_per_session:
                conn.rollback()
                return False
            conn.execute(
                """
                INSERT INTO pending_actions
                (pending_id, session_id, tool_name, args_json, args_hash, readback, created_at, expires_at, status, attempt_count, idempotency_key)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, ?)
                """,
                (pending_id, session_id, tool_name, args_json, args_hash, readback, created_at, expires_at, idempotency_key),
            )
            conn.commit()
            return True
        finally:
            conn.close()

    def claim_pending_action_for_confirm(
        self,
        *,
        pending_id: str,
        session_id: str,
        now: float,
        lease_seconds: float,
        max_actions_per_session: int,
        user_confirmed: bool,
        expected_hash: Optional[str],
        mem_expires_at: Optional[float],
        compute_hash_fn: Any,
    ) -> tuple[str, Optional[dict[str, Any]], str]:
        self.ensure_pending_actions_schema()
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE pending_actions SET status = 'EXPIRED', completed_at = ? WHERE status = 'PENDING' AND expires_at < ? AND pending_id != ?",
                (now, now, pending_id),
            )
            row = conn.execute("SELECT * FROM pending_actions WHERE pending_id = ?", (pending_id,)).fetchone()
            if row is None:
                conn.commit()
                return "not_found", None, f"Pending action '{pending_id}' not found."
            pending = _row_to_pending_dict(row)
            effective_expires = min(pending["expires_at"], mem_expires_at) if mem_expires_at is not None else pending["expires_at"]
            if pending["session_id"] != session_id:
                conn.commit()
                return "session_mismatch", pending, "Session mismatch for pending action."
            if pending["status"] == "COMPLETED":
                conn.commit()
                return "already_completed", pending, "Pending action already completed."
            if pending["status"] == "PROCESSING":
                conn.commit()
                return "processing", pending, "Pending action is currently processing."
            if pending["status"] in ("FAILED", "CANCELLED", "EXPIRED"):
                conn.commit()
                return f"terminal_{pending['status'].lower()}", pending, f"Pending action cannot be confirmed (status: {pending['status']})."
            if now > effective_expires:
                conn.execute("UPDATE pending_actions SET status = 'EXPIRED', completed_at = ? WHERE pending_id = ? AND status = 'PENDING'", (now, pending_id))
                conn.commit()
                ttl = max(1, int(round(effective_expires - pending["created_at"])))
                return "expired", pending, f"Pending action expired ({ttl}s timeout). Please propose again."
            current_hash = compute_hash_fn(pending["tool_name"], pending["args"])
            if current_hash != pending["args_hash"] or (expected_hash is not None and expected_hash != pending["args_hash"]):
                conn.execute("UPDATE pending_actions SET status = 'CANCELLED', completed_at = ?, error_text = ? WHERE pending_id = ? AND status = 'PENDING'", (now, "Action hash mismatch; execution blocked.", pending_id))
                conn.commit()
                return "hash_mismatch", pending, "Action hash mismatch; execution blocked."
            if not user_confirmed:
                cur = conn.execute("UPDATE pending_actions SET status = 'CANCELLED', completed_at = ? WHERE pending_id = ? AND session_id = ? AND status = 'PENDING'", (now, pending_id, session_id))
                conn.commit()
                return ("cancelled" if cur.rowcount == 1 else "not_found"), pending, ("" if cur.rowcount == 1 else f"Pending action '{pending_id}' not found.")
            row_cnt = conn.execute("SELECT action_count FROM session_action_counts WHERE session_id = ?", (session_id,)).fetchone()
            count = int(row_cnt["action_count"]) if row_cnt else 0
            if count >= max_actions_per_session:
                conn.commit()
                return "rate_limited", pending, f"Rate limit exceeded: max {max_actions_per_session} write actions per session."
            cur = conn.execute(
                """
                UPDATE pending_actions
                SET status = 'PROCESSING', processing_started_at = ?, lease_expires_at = ?,
                    attempt_count = COALESCE(attempt_count, 0) + 1
                WHERE pending_id = ? AND session_id = ? AND status = 'PENDING'
                """,
                (now, now + lease_seconds, pending_id, session_id),
            )
            if cur.rowcount != 1:
                conn.commit()
                return "race_lost", pending, "Pending action is no longer available for confirmation."
            conn.execute(
                "INSERT INTO session_action_counts (session_id, action_count) VALUES (?, 1) ON CONFLICT(session_id) DO UPDATE SET action_count = action_count + 1",
                (session_id,),
            )
            conn.commit()
            return "claimed", pending, ""
        finally:
            conn.close()

    def complete_pending_action(self, pending_id: str, result_json: str, completed_at: float) -> None:
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE pending_actions SET status = 'COMPLETED', completed_at = ?, result_json = ?, error_text = NULL WHERE pending_id = ? AND status = 'PROCESSING'",
                (completed_at, result_json, pending_id),
            )
            conn.commit()
        finally:
            conn.close()

    def fail_pending_action(self, session_id: str, pending_id: str, error_text: str, failed_at: float) -> None:
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "UPDATE pending_actions SET status = 'FAILED', completed_at = ?, error_text = ? WHERE pending_id = ? AND status = 'PROCESSING'",
                (failed_at, error_text, pending_id),
            )
            if cur.rowcount == 1:
                conn.execute("UPDATE session_action_counts SET action_count = MAX(0, action_count - 1) WHERE session_id = ?", (session_id,))
            conn.commit()
        finally:
            conn.close()

    def reconcile_stale_pending_actions(self, now: float) -> list[dict[str, Any]]:
        self.ensure_pending_actions_schema()
        reconciled: list[dict[str, Any]] = []
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT pending_id, session_id, tool_name, lease_expires_at, attempt_count, idempotency_key FROM pending_actions WHERE status = 'PROCESSING' AND lease_expires_at IS NOT NULL AND lease_expires_at < ?",
                (now,),
            ).fetchall()
            for row in rows:
                cur = conn.execute(
                    "UPDATE pending_actions SET status = 'FAILED', completed_at = ?, error_text = 'Lease expired during processing; requires reconciliation.' WHERE pending_id = ? AND status = 'PROCESSING' AND lease_expires_at IS NOT NULL AND lease_expires_at < ?",
                    (now, row["pending_id"], now),
                )
                if cur.rowcount == 1:
                    conn.execute("UPDATE session_action_counts SET action_count = MAX(0, action_count - 1) WHERE session_id = ?", (row["session_id"],))
                    reconciled.append({
                        "pending_id": row["pending_id"],
                        "session_id": row["session_id"],
                        "tool_name": row["tool_name"],
                        "idempotency_key": row["idempotency_key"],
                        "attempt_count": int(row["attempt_count"] or 0),
                    })
            conn.commit()
            return reconciled
        finally:
            conn.close()

    def claim_failed_action_for_recovery(
        self,
        *,
        pending_id: str,
        session_id: str,
        now: float,
        lease_seconds: float,
        max_actions_per_session: int,
    ) -> tuple[str, Optional[dict[str, Any]], str]:
        self.ensure_pending_actions_schema()
        conn = get_connection(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM pending_actions WHERE pending_id = ?", (pending_id,)).fetchone()
            if row is None:
                conn.commit()
                return "not_found", None, f"Pending action '{pending_id}' not found."
            pending = _row_to_pending_dict(row)
            if pending["session_id"] != session_id:
                conn.commit()
                return "session_mismatch", pending, "Session mismatch for pending action."
            if pending["status"] == "COMPLETED":
                conn.commit()
                return "already_completed", pending, "Action already completed."
            if pending["status"] != "FAILED":
                conn.commit()
                return "not_failed", pending, f"Action is in status '{pending['status']}' and cannot be recovered."
            row_cnt = conn.execute("SELECT action_count FROM session_action_counts WHERE session_id = ?", (session_id,)).fetchone()
            count = int(row_cnt["action_count"]) if row_cnt else 0
            if count >= max_actions_per_session:
                conn.commit()
                return "rate_limited", pending, f"Rate limit exceeded: max {max_actions_per_session} write actions per session."
            cur = conn.execute(
                "UPDATE pending_actions SET status = 'PROCESSING', processing_started_at = ?, lease_expires_at = ?, attempt_count = COALESCE(attempt_count, 0) + 1 WHERE pending_id = ? AND session_id = ? AND status = 'FAILED'",
                (now, now + lease_seconds, pending_id, session_id),
            )
            if cur.rowcount != 1:
                conn.commit()
                return "race_lost", pending, "Failed action is no longer available for recovery."
            conn.execute(
                "INSERT INTO session_action_counts (session_id, action_count) VALUES (?, 1) ON CONFLICT(session_id) DO UPDATE SET action_count = action_count + 1",
                (session_id,),
            )
            conn.commit()
            return "claimed", pending, ""
        finally:
            conn.close()


class PostgresStorageBackend:
    """PostgreSQL / Cloud SQL storage backend using explicit transactions & row-level locking."""

    backend_name = "postgres"

    def __init__(self, database_url: str) -> None:
        if not database_url.strip():
            raise ValueError("DATABASE_URL is required for PostgresStorageBackend.")
        self.database_url = database_url

    def _connect(self) -> Any:
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError(
                "psycopg is not installed. Install requirements-postgres.txt to use STORAGE_BACKEND=postgres."
            ) from exc
        return psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=5)

    def init_schema(self) -> None:
        migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"
                )
                for mf in migration_files:
                    version = mf.stem
                    cur.execute("SELECT 1 FROM schema_migrations WHERE version = %s", (version,))
                    if cur.fetchone() is None:
                        cur.execute(mf.read_text(encoding="utf-8"))
                        cur.execute("INSERT INTO schema_migrations (version) VALUES (%s) ON CONFLICT DO NOTHING", (version,))
            conn.commit()

    def ping(self) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                return cur.fetchone() is not None

    def check_readiness(self) -> dict[str, bool]:
        checks = {"database": False, "outbox": False, "sessions": False, "migrations": False}
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                checks["database"] = cur.fetchone() is not None
                cur.execute("SELECT 1 FROM schema_migrations LIMIT 1")
                checks["migrations"] = cur.fetchone() is not None
                cur.execute("SELECT 1 FROM cmms_outbox LIMIT 1")
                checks["outbox"] = True
                cur.execute("SELECT 1 FROM sessions LIMIT 1")
                checks["sessions"] = True
        return checks

    def seed_reference_data(
        self,
        equipment_list: list[dict[str, Any]],
        stock_list: list[dict[str, Any]],
        handovers_list: list[dict[str, Any]],
        force: bool = False,
    ) -> dict[str, int]:
        self.init_schema()
        counts = {"equipment": 0, "stock": 0, "handovers": 0}
        with self._connect() as conn:
            with conn.cursor() as cur:
                if force:
                    cur.execute("DELETE FROM equipment")
                    cur.execute("DELETE FROM stock")
                    cur.execute("DELETE FROM handovers")
                    cur.execute("DELETE FROM pending_actions")
                    cur.execute("DELETE FROM session_action_counts")
                cur.execute("SELECT COUNT(*) AS cnt FROM equipment")
                if int(cur.fetchone()["cnt"]) == 0:
                    for eq in equipment_list:
                        cur.execute(
                            "INSERT INTO equipment (id, name, area, type, spare_parts_json) VALUES (%s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                            (eq["id"], eq["name"], eq["area"], eq["type"], json.dumps(eq.get("spare_parts", []))),
                        )
                        counts["equipment"] += 1
                cur.execute("SELECT COUNT(*) AS cnt FROM stock")
                if int(cur.fetchone()["cnt"]) == 0:
                    for sp in stock_list:
                        cur.execute(
                            "INSERT INTO stock (part_id, name, qty, bin) VALUES (%s, %s, %s, %s) ON CONFLICT (part_id) DO NOTHING",
                            (sp["part_id"], sp["name"], sp["qty"], sp["bin"]),
                        )
                        counts["stock"] += 1
                cur.execute("SELECT COUNT(*) AS cnt FROM handovers")
                if int(cur.fetchone()["cnt"]) == 0:
                    for h in handovers_list:
                        cur.execute(
                            """
                            INSERT INTO handovers
                            (id, shift, area, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity, status, created_at)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (id) DO NOTHING
                            """,
                            (
                                h["id"], h["shift"], h["area"], h["equipment_id"],
                                h["issue"], h["action_taken"], h["open_risk"],
                                h["follow_up_due"], h["owner"], h.get("severity", "medium"),
                                h.get("status", "open"), h.get("created_at", utc_now_iso()),
                            ),
                        )
                        counts["handovers"] += 1
            conn.commit()
        return counts

    def equipment_exists(self, equipment_id: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM equipment WHERE id = %s", (equipment_id,))
                return cur.fetchone() is not None

    def get_spare_stock(self, part_id: str) -> dict[str, Any]:
        pid = part_id.strip().upper()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT part_id, name, qty, bin FROM stock WHERE UPPER(part_id) = %s", (pid,))
                row = cur.fetchone()
                if row is None:
                    return {"found": False, "part_id": pid, "qty": 0, "bin": None}
                return {"found": True, "part_id": row["part_id"], "name": row["name"], "qty": row["qty"], "bin": row["bin"]}

    def get_briefing_items(self, area: str = "Line 3", shift: str = "Morning") -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity
                    FROM handovers
                    WHERE status = 'open' AND (area ILIKE %s OR %s = '')
                    """,
                    (f"%{area}%", area),
                )
                rows = cur.fetchall()
                items = [
                    {
                        "id": r["id"],
                        "equipment_id": r["equipment_id"],
                        "summary": f"{r['issue']} — Risk: {r['open_risk']} (Due: {r['follow_up_due']})",
                        "severity": r["severity"],
                        "owner": r["owner"],
                        "follow_up_due": r["follow_up_due"],
                        "source": f"handovers.jsonl#{r['id']}",
                    }
                    for r in rows
                ]
                cur.execute("SELECT wo_id, equipment_id, summary, priority, due FROM work_orders WHERE status = 'open'")
                for r in cur.fetchall():
                    items.append({
                        "id": r["wo_id"],
                        "equipment_id": r["equipment_id"],
                        "summary": f"Work Order: {r['summary']} (Due: {r['due']})",
                        "severity": r["priority"],
                        "owner": "Maintenance",
                        "follow_up_due": r["due"],
                        "source": f"work_orders#{r['wo_id']}",
                    })
        items.sort(key=lambda x: SEVERITY_ORDER.get(str(x["severity"]).lower(), 99))
        return {"area": area, "shift": shift, "count": min(len(items), 5), "items": items[:5]}

    def get_floor_state(self) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, name, area, type FROM equipment ORDER BY id LIMIT 6")
                eq_rows = cur.fetchall()
                cur.execute("SELECT id, equipment_id, severity, issue, status FROM handovers WHERE status = 'open'")
                open_handovers = cur.fetchall()
                cur.execute("SELECT wo_id, equipment_id, summary, priority, due, status FROM work_orders ORDER BY created_at DESC LIMIT 5")
                wo_rows = cur.fetchall()
                cur.execute("SELECT part_id, name, qty, bin FROM stock ORDER BY qty ASC, part_id ASC LIMIT 6")
                stock_rows = cur.fetchall()
                cur.execute("SELECT COUNT(*) AS cnt FROM audit_log WHERE event_type = 'confirm_executed'")
                mutations = int(cur.fetchone()["cnt"])
        sev_by_eq: dict[str, str] = {}
        for h in open_handovers:
            eq_id = h["equipment_id"]
            sev = str(h["severity"]).lower()
            if eq_id not in sev_by_eq or SEVERITY_ORDER.get(sev, 9) < SEVERITY_ORDER.get(sev_by_eq[eq_id], 9):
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
        return {
            "equipment": equipment,
            "stock": [dict(r) for r in stock_rows],
            "work_orders": [dict(r) for r in wo_rows],
            "committed_mutations": mutations,
        }

    def insert_work_order(
        self, wo_id: str, equipment_id: str, summary: str, priority: str, due: str
    ) -> dict[str, Any]:
        eq_id = equipment_id.upper()
        prio = priority.lower()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO work_orders (wo_id, equipment_id, summary, priority, due, status, created_at)
                    VALUES (%s, %s, %s, %s, %s, 'open', %s)
                    ON CONFLICT (wo_id) DO NOTHING
                    """,
                    (wo_id, eq_id, summary, prio, due, utc_now_iso()),
                )
                if cur.rowcount == 0:
                    cur.execute("SELECT wo_id, equipment_id, summary, priority, due, status FROM work_orders WHERE wo_id = %s", (wo_id,))
                    existing = cur.fetchone()
                    if existing is not None:
                        if existing["equipment_id"] != eq_id or existing["summary"] != summary or existing["priority"] != prio or existing["due"] != due:
                            raise ValueError("Idempotency key reused with conflicting payload for create_work_order.")
                        conn.commit()
                        return {"wo_id": existing["wo_id"], "equipment_id": existing["equipment_id"], "priority": existing["priority"], "status": existing["status"], "deduplicated": True}
            conn.commit()
        return {"wo_id": wo_id, "equipment_id": eq_id, "priority": prio, "status": "open"}

    def insert_handover(
        self,
        handover_id: str,
        shift: str,
        area: str,
        equipment_id: str,
        issue: str,
        action_taken: str,
        open_risk: str,
        follow_up_due: str,
        owner: str,
        severity: str,
        rec: dict[str, Any],
    ) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO handovers
                    (id, shift, area, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity, status, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'open', %s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (handover_id, shift, area, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity, utc_now_iso()),
                )
                if cur.rowcount == 0:
                    cur.execute(
                        "SELECT id, shift, area, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity, status FROM handovers WHERE id = %s",
                        (handover_id,),
                    )
                    existing = cur.fetchone()
                    if existing is not None:
                        persisted_rec = {k: existing[k] for k in ("shift", "area", "equipment_id", "issue", "action_taken", "open_risk", "follow_up_due", "owner", "severity")}
                        if (
                            existing["equipment_id"] != equipment_id
                            or existing["issue"] != issue
                            or existing["action_taken"] != action_taken
                            or existing["open_risk"] != open_risk
                            or existing["follow_up_due"] != follow_up_due
                            or existing["owner"] != owner
                        ):
                            raise ValueError("Idempotency key reused with conflicting payload for log_handover.")
                        conn.commit()
                        return {"id": handover_id, "status": existing["status"], "handover_draft": persisted_rec, "deduplicated": True}
            conn.commit()
        return {"id": handover_id, "status": "saved", "handover_draft": rec}

    def insert_safety_notice(
        self, notice_id: str, equipment_id: str, description: str
    ) -> dict[str, Any]:
        eq_id = equipment_id.upper()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO safety_notices (notice_id, equipment_id, description, supervisor_notified, status, created_at)
                    VALUES (%s, %s, %s, TRUE, 'open', %s)
                    ON CONFLICT (notice_id) DO NOTHING
                    """,
                    (notice_id, eq_id, description, utc_now_iso()),
                )
                if cur.rowcount == 0:
                    cur.execute("SELECT notice_id, equipment_id, description, supervisor_notified, status FROM safety_notices WHERE notice_id = %s", (notice_id,))
                    existing = cur.fetchone()
                    if existing is not None:
                        if existing["equipment_id"] != eq_id or existing["description"] != description:
                            raise ValueError("Idempotency key reused with conflicting payload for flag_safety_issue.")
                        conn.commit()
                        return {
                            "notice_id": existing["notice_id"],
                            "equipment_id": existing["equipment_id"],
                            "supervisor_notified": bool(existing["supervisor_notified"]),
                            "status": existing["status"],
                            "deduplicated": True,
                        }
            conn.commit()
        return {"notice_id": notice_id, "equipment_id": eq_id, "supervisor_notified": True, "status": "open"}

    def insert_knowledge_entry(
        self,
        entry_id: str,
        equipment_id: str,
        symptom: str,
        cause: str,
        fix: str,
        source_handover_id: str,
    ) -> dict[str, Any]:
        eq_id = equipment_id.upper()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO knowledge_entries
                    (entry_id, equipment_id, symptom, cause, fix, source_handover_id, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (entry_id) DO NOTHING
                    """,
                    (entry_id, eq_id, symptom, cause, fix, source_handover_id, utc_now_iso()),
                )
                if cur.rowcount == 0:
                    cur.execute(
                        "SELECT entry_id, equipment_id, symptom, cause, fix, source_handover_id FROM knowledge_entries WHERE entry_id = %s",
                        (entry_id,),
                    )
                    existing = cur.fetchone()
                    if existing is not None:
                        if existing["equipment_id"] != eq_id or existing["symptom"] != symptom or existing["cause"] != cause or existing["fix"] != fix:
                            raise ValueError("Idempotency key reused with conflicting payload for save_knowledge_entry.")
                        conn.commit()
                        return {"entry_id": entry_id, "source_handover_id": existing["source_handover_id"], "deduplicated": True}
            conn.commit()
        return {"entry_id": entry_id, "source_handover_id": source_handover_id, "deduplicated": False}

    def log_audit(
        self,
        session_id: str,
        event_type: str,
        tool_name: Optional[str] = None,
        payload: Optional[dict[str, Any]] = None,
        sources: Optional[list[str]] = None,
        confirmed: Optional[bool] = None,
        result: Optional[dict[str, Any]] = None,
    ) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO audit_log (session_id, event_type, tool_name, payload_json, sources_json, confirmed, result_json, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        session_id,
                        event_type,
                        tool_name,
                        json.dumps(payload, ensure_ascii=False) if payload is not None else None,
                        json.dumps(sources, ensure_ascii=False) if sources is not None else None,
                        confirmed,
                        json.dumps(result, ensure_ascii=False) if result is not None else None,
                        utc_now_iso(),
                    ),
                )
            conn.commit()

    def upsert_session(
        self,
        session_id: str,
        owner_principal: str,
        phase: str = "IDLE",
        listener_lang: str = "hi-en",
        pending_id: Optional[str] = None,
        ttl_seconds: int = 3600,
    ) -> dict[str, Any]:
        now_ts = time.time()
        exp_ts = now_ts + float(ttl_seconds)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO sessions (session_id, owner_principal, phase, listener_lang, pending_id, updated_at, expires_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (session_id) DO UPDATE SET
                        owner_principal = EXCLUDED.owner_principal,
                        phase = EXCLUDED.phase,
                        listener_lang = EXCLUDED.listener_lang,
                        pending_id = COALESCE(EXCLUDED.pending_id, sessions.pending_id),
                        updated_at = EXCLUDED.updated_at,
                        expires_at = EXCLUDED.expires_at
                    """,
                    (session_id, owner_principal, phase, listener_lang, pending_id, now_ts, exp_ts),
                )
            conn.commit()
        return {
            "session_id": session_id,
            "owner_principal": owner_principal,
            "phase": phase,
            "listener_lang": listener_lang,
            "pending_id": pending_id,
            "updated_at": now_ts,
            "expires_at": exp_ts,
        }

    def get_session(self, session_id: str, now: Optional[float] = None) -> Optional[dict[str, Any]]:
        check_ts = time.time() if now is None else float(now)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM sessions WHERE session_id = %s AND expires_at >= %s", (session_id, check_ts))
                row = cur.fetchone()
                return dict(row) if row is not None else None

    def expire_stale_sessions(self, now: Optional[float] = None) -> int:
        check_ts = time.time() if now is None else float(now)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM sessions WHERE expires_at < %s", (check_ts,))
                count = int(cur.rowcount or 0)
            conn.commit()
            return count

    def consume_ws_nonce(self, nonce: str, principal: str, expires_at: float) -> bool:
        now_ts = time.time()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM ws_used_nonces WHERE expires_at < %s", (now_ts,))
                cur.execute(
                    "INSERT INTO ws_used_nonces (nonce, principal, expires_at, used_at) VALUES (%s, %s, %s, %s) ON CONFLICT (nonce) DO NOTHING",
                    (nonce, principal, expires_at, now_ts),
                )
                inserted = cur.rowcount == 1
            conn.commit()
            return inserted

    def sandbox_mirror_upsert(
        self,
        entity_type: str,
        local_id: str,
        idempotency_key: str,
        correlation_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        prefix = "CMMS-WO" if entity_type == "work_order" else "CMMS-RES"
        ext_id = f"{prefix}-{uuid.uuid5(uuid.NAMESPACE_URL, idempotency_key).hex[:8].upper()}"
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO cmms_sandbox_mirror (
                        external_id, entity_type, local_id, idempotency_key,
                        correlation_id, provider, payload_json, created_at
                    ) VALUES (%s, %s, %s, %s, %s, 'sandbox', %s, %s)
                    ON CONFLICT (idempotency_key) DO NOTHING
                    """,
                    (ext_id, entity_type, local_id, idempotency_key, correlation_id, json.dumps(payload, sort_keys=True, ensure_ascii=False), utc_now_iso()),
                )
                cur.execute("SELECT external_id FROM cmms_sandbox_mirror WHERE idempotency_key = %s", (idempotency_key,))
                row = cur.fetchone()
            conn.commit()
            return {"external_id": str(row["external_id"]) if row is not None else ext_id}

    def list_sandbox_mirror(self, entity_type: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                if entity_type:
                    cur.execute(
                        "SELECT * FROM cmms_sandbox_mirror WHERE entity_type = %s ORDER BY created_at DESC LIMIT %s",
                        (entity_type, limit),
                    )
                else:
                    cur.execute(
                        "SELECT * FROM cmms_sandbox_mirror ORDER BY created_at DESC LIMIT %s",
                        (limit,),
                    )
                return [
                    {
                        "external_id": row["external_id"],
                        "entity_type": row["entity_type"],
                        "local_id": row["local_id"],
                        "idempotency_key": row["idempotency_key"],
                        "correlation_id": row["correlation_id"],
                        "provider": row["provider"],
                        "payload": json.loads(row["payload_json"]),
                        "created_at": row["created_at"],
                    }
                    for row in cur.fetchall()
                ]

    def ensure_outbox_schema(self) -> None:
        self.init_schema()

    def enqueue_outbox_item(
        self,
        *,
        outbox_id: str,
        entity_type: str,
        local_id: str,
        payload: dict[str, Any],
        idempotency_key: str,
        correlation_id: str,
        provider_mode: str,
        max_retries: int,
    ) -> tuple[bool, dict[str, Any]]:
        now_iso = utc_now_iso()
        payload_json = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO cmms_outbox (
                        outbox_id, entity_type, local_id, payload_json, idempotency_key,
                        correlation_id, provider_mode, status, attempt_count, max_retries,
                        created_at, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'SYNC_PENDING', 0, %s, %s, %s)
                    ON CONFLICT (idempotency_key) DO NOTHING
                    """,
                    (outbox_id, entity_type, local_id, payload_json, idempotency_key, correlation_id, provider_mode, max_retries, now_iso, now_iso),
                )
                inserted = cur.rowcount == 1
                cur.execute("SELECT * FROM cmms_outbox WHERE idempotency_key = %s", (idempotency_key,))
                row = cur.fetchone()
            conn.commit()
            return inserted, _row_to_outbox_dict(row)

    def claim_single_outbox_item(
        self,
        outbox_id: str,
        allowed_statuses: tuple[str, ...],
        worker_id: str,
        lease_seconds: float,
        now: float,
    ) -> Optional[dict[str, Any]]:
        now_iso = utc_now_iso()
        lease_exp = now + lease_seconds
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE cmms_outbox
                    SET status = 'SYNCING', claimed_at = %s, lease_expires_at = %s, worker_id = %s,
                        attempt_count = COALESCE(attempt_count, 0) + 1, updated_at = %s
                    WHERE outbox_id = %s AND status = ANY(%s)
                    RETURNING *
                    """,
                    (now, lease_exp, worker_id, now_iso, outbox_id, list(allowed_statuses)),
                )
                row = cur.fetchone()
            conn.commit()
            return _row_to_outbox_dict(row) if row is not None else None

    def claim_due_outbox_items(
        self,
        limit: int,
        now: float,
        worker_id: str,
        lease_seconds: float,
    ) -> list[dict[str, Any]]:
        now_iso = utc_now_iso()
        lease_exp = now + lease_seconds
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    WITH due AS (
                        SELECT outbox_id
                        FROM cmms_outbox
                        WHERE status = 'SYNC_PENDING'
                           OR (status = 'RETRY_PENDING' AND (next_retry_at IS NULL OR next_retry_at <= %s))
                        ORDER BY created_at ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT %s
                    )
                    UPDATE cmms_outbox AS o
                    SET status = 'SYNCING', claimed_at = %s, lease_expires_at = %s, worker_id = %s,
                        attempt_count = COALESCE(o.attempt_count, 0) + 1, updated_at = %s
                    FROM due
                    WHERE o.outbox_id = due.outbox_id
                    RETURNING o.*
                    """,
                    (now, int(limit), now, lease_exp, worker_id, now_iso),
                )
                rows = [_row_to_outbox_dict(r) for r in cur.fetchall()]
            conn.commit()
            return rows

    def finalize_outbox_item(
        self,
        *,
        outbox_id: str,
        worker_id: Optional[str],
        result_ok: bool,
        external_id: Optional[str],
        retryable: bool,
        error: Optional[str],
        retry_base_seconds: float,
        attempt_count: int,
        max_retries: int,
        now_ts: float,
    ) -> dict[str, Any]:
        now_iso = utc_now_iso()
        with self._connect() as conn:
            with conn.cursor() as cur:
                if result_ok:
                    cur.execute(
                        """
                        UPDATE cmms_outbox
                        SET status = 'SYNCED', external_id = %s, last_error = NULL, next_retry_at = NULL,
                            worker_id = NULL, lease_expires_at = NULL, updated_at = %s, synced_at = %s
                        WHERE outbox_id = %s AND status = 'SYNCING' AND worker_id = %s
                        RETURNING *
                        """,
                        (external_id, now_iso, now_iso, outbox_id, worker_id),
                    )
                else:
                    if retryable and attempt_count < max_retries:
                        backoff = min(60.0, max(0.0, float(retry_base_seconds)) * (2 ** max(0, attempt_count - 1)))
                        next_retry_at: Optional[float] = now_ts + backoff
                        next_status = "RETRY_PENDING"
                    else:
                        next_retry_at = None
                        next_status = "FAILED_REQUIRES_REVIEW"
                    cur.execute(
                        """
                        UPDATE cmms_outbox
                        SET status = %s, next_retry_at = %s, last_error = %s, worker_id = NULL,
                            lease_expires_at = NULL, updated_at = %s
                        WHERE outbox_id = %s AND status = 'SYNCING' AND worker_id = %s
                        RETURNING *
                        """,
                        (next_status, next_retry_at, error, now_iso, outbox_id, worker_id),
                    )
                row = cur.fetchone()
                if row is None:
                    cur.execute("SELECT * FROM cmms_outbox WHERE outbox_id = %s", (outbox_id,))
                    latest_row = cur.fetchone()
                    conn.commit()
                    latest = _row_to_outbox_dict(latest_row) if latest_row is not None else {"outbox_id": outbox_id}
                    latest["fenced"] = True
                    latest["finalized"] = False
                    return latest
            conn.commit()
            return _row_to_outbox_dict(row)

    def reconcile_stale_outbox_items(self, now: float) -> list[dict[str, Any]]:
        now_iso = utc_now_iso()
        recovered: list[dict[str, Any]] = []
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM cmms_outbox WHERE status = 'SYNCING' AND (lease_expires_at IS NULL OR lease_expires_at <= %s) FOR UPDATE SKIP LOCKED",
                    (now,),
                )
                for row in cur.fetchall():
                    oid = row["outbox_id"]
                    attempt_count = int(row["attempt_count"] or 0)
                    max_retries = int(row["max_retries"] or 0)
                    if attempt_count >= max_retries:
                        next_status = "FAILED_REQUIRES_REVIEW"
                        next_retry_at: Optional[float] = None
                        err = "Worker lease expired after max attempts; manual reconciliation required."
                    else:
                        next_status = "RETRY_PENDING"
                        next_retry_at = now
                        err = "Recovered from expired worker lease."
                    cur.execute(
                        """
                        UPDATE cmms_outbox
                        SET status = %s, next_retry_at = %s, worker_id = NULL, lease_expires_at = NULL,
                            last_error = %s, updated_at = %s
                        WHERE outbox_id = %s AND status = 'SYNCING'
                        RETURNING *
                        """,
                        (next_status, next_retry_at, err, now_iso, oid),
                    )
                    upd = cur.fetchone()
                    if upd is not None:
                        recovered.append(_row_to_outbox_dict(upd))
            conn.commit()
        return recovered

    def get_outbox_item(self, outbox_id: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM cmms_outbox WHERE outbox_id = %s", (outbox_id,))
                row = cur.fetchone()
                return _row_to_outbox_dict(row) if row is not None else None

    def list_outbox_items(
        self,
        status: Optional[str] = None,
        entity_type: Optional[str] = None,
        local_id: Optional[str] = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = %s")
            params.append(status)
        if entity_type:
            clauses.append("entity_type = %s")
            params.append(entity_type)
        if local_id:
            clauses.append("local_id = %s")
            params.append(local_id)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT * FROM cmms_outbox {where_sql} ORDER BY created_at DESC LIMIT %s",
                    tuple(params),
                )
                return [_row_to_outbox_dict(r) for r in cur.fetchall()]

    def ensure_pending_actions_schema(self) -> None:
        self.init_schema()

    def get_pending_action(self, pending_id: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM pending_actions WHERE pending_id = %s", (pending_id,))
                row = cur.fetchone()
                return _row_to_pending_dict(row) if row is not None else None

    def get_active_pending_action(self, session_id: str, now: float) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pending_id, tool_name, readback, expires_at FROM pending_actions WHERE session_id = %s AND status = 'PENDING' AND expires_at >= %s ORDER BY created_at DESC LIMIT 1",
                    (session_id, now),
                )
                row = cur.fetchone()
                return dict(row) if row is not None else None

    def prune_expired_pending_actions(self, now: float, exclude_id: Optional[str] = None) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                if exclude_id:
                    cur.execute("UPDATE pending_actions SET status = 'EXPIRED', completed_at = %s WHERE status = 'PENDING' AND expires_at < %s AND pending_id != %s", (now, now, exclude_id))
                else:
                    cur.execute("UPDATE pending_actions SET status = 'EXPIRED', completed_at = %s WHERE status = 'PENDING' AND expires_at < %s", (now, now))
            conn.commit()

    def propose_pending_action(
        self,
        *,
        pending_id: str,
        session_id: str,
        tool_name: str,
        args_json: str,
        args_hash: str,
        readback: str,
        created_at: float,
        expires_at: float,
        idempotency_key: str,
        max_actions_per_session: int,
    ) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE pending_actions SET status = 'EXPIRED', completed_at = %s WHERE status = 'PENDING' AND expires_at < %s", (created_at, created_at))
                cur.execute("SELECT action_count FROM session_action_counts WHERE session_id = %s FOR UPDATE", (session_id,))
                row_cnt = cur.fetchone()
                executed_count = int(row_cnt["action_count"]) if row_cnt else 0
                cur.execute("SELECT COUNT(*) AS cnt FROM pending_actions WHERE session_id = %s AND status = 'PENDING'", (session_id,))
                pending_for_session = int(cur.fetchone()["cnt"])
                if executed_count + pending_for_session >= max_actions_per_session:
                    conn.rollback()
                    return False
                cur.execute(
                    """
                    INSERT INTO pending_actions
                    (pending_id, session_id, tool_name, args_json, args_hash, readback, created_at, expires_at, status, attempt_count, idempotency_key)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'PENDING', 0, %s)
                    """,
                    (pending_id, session_id, tool_name, args_json, args_hash, readback, created_at, expires_at, idempotency_key),
                )
            conn.commit()
            return True

    def claim_pending_action_for_confirm(
        self,
        *,
        pending_id: str,
        session_id: str,
        now: float,
        lease_seconds: float,
        max_actions_per_session: int,
        user_confirmed: bool,
        expected_hash: Optional[str],
        mem_expires_at: Optional[float],
        compute_hash_fn: Any,
    ) -> tuple[str, Optional[dict[str, Any]], str]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE pending_actions SET status = 'EXPIRED', completed_at = %s WHERE status = 'PENDING' AND expires_at < %s AND pending_id != %s", (now, now, pending_id))
                cur.execute("SELECT * FROM pending_actions WHERE pending_id = %s FOR UPDATE", (pending_id,))
                row = cur.fetchone()
                if row is None:
                    conn.commit()
                    return "not_found", None, f"Pending action '{pending_id}' not found."
                pending = _row_to_pending_dict(row)
                effective_expires = min(pending["expires_at"], mem_expires_at) if mem_expires_at is not None else pending["expires_at"]
                if pending["session_id"] != session_id:
                    conn.commit()
                    return "session_mismatch", pending, "Session mismatch for pending action."
                if pending["status"] == "COMPLETED":
                    conn.commit()
                    return "already_completed", pending, "Pending action already completed."
                if pending["status"] == "PROCESSING":
                    conn.commit()
                    return "processing", pending, "Pending action is currently processing."
                if pending["status"] in ("FAILED", "CANCELLED", "EXPIRED"):
                    conn.commit()
                    return f"terminal_{pending['status'].lower()}", pending, f"Pending action cannot be confirmed (status: {pending['status']})."
                if now > effective_expires:
                    cur.execute("UPDATE pending_actions SET status = 'EXPIRED', completed_at = %s WHERE pending_id = %s AND status = 'PENDING'", (now, pending_id))
                    conn.commit()
                    ttl = max(1, int(round(effective_expires - pending["created_at"])))
                    return "expired", pending, f"Pending action expired ({ttl}s timeout). Please propose again."
                current_hash = compute_hash_fn(pending["tool_name"], pending["args"])
                if current_hash != pending["args_hash"] or (expected_hash is not None and expected_hash != pending["args_hash"]):
                    cur.execute("UPDATE pending_actions SET status = 'CANCELLED', completed_at = %s, error_text = %s WHERE pending_id = %s AND status = 'PENDING'", (now, "Action hash mismatch; execution blocked.", pending_id))
                    conn.commit()
                    return "hash_mismatch", pending, "Action hash mismatch; execution blocked."
                if not user_confirmed:
                    cur.execute("UPDATE pending_actions SET status = 'CANCELLED', completed_at = %s WHERE pending_id = %s AND session_id = %s AND status = 'PENDING'", (now, pending_id, session_id))
                    rc = cur.rowcount
                    conn.commit()
                    return ("cancelled" if rc == 1 else "not_found"), pending, ("" if rc == 1 else f"Pending action '{pending_id}' not found.")
                cur.execute("SELECT action_count FROM session_action_counts WHERE session_id = %s FOR UPDATE", (session_id,))
                row_cnt = cur.fetchone()
                count = int(row_cnt["action_count"]) if row_cnt else 0
                if count >= max_actions_per_session:
                    conn.commit()
                    return "rate_limited", pending, f"Rate limit exceeded: max {max_actions_per_session} write actions per session."
                cur.execute(
                    "UPDATE pending_actions SET status = 'PROCESSING', processing_started_at = %s, lease_expires_at = %s, attempt_count = COALESCE(attempt_count, 0) + 1 WHERE pending_id = %s AND session_id = %s AND status = 'PENDING'",
                    (now, now + lease_seconds, pending_id, session_id),
                )
                if cur.rowcount != 1:
                    conn.commit()
                    return "race_lost", pending, "Pending action is no longer available for confirmation."
                cur.execute(
                    "INSERT INTO session_action_counts (session_id, action_count) VALUES (%s, 1) ON CONFLICT (session_id) DO UPDATE SET action_count = session_action_counts.action_count + 1",
                    (session_id,),
                )
            conn.commit()
            return "claimed", pending, ""

    def complete_pending_action(self, pending_id: str, result_json: str, completed_at: float) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE pending_actions SET status = 'COMPLETED', completed_at = %s, result_json = %s, error_text = NULL WHERE pending_id = %s AND status = 'PROCESSING'",
                    (completed_at, result_json, pending_id),
                )
            conn.commit()

    def fail_pending_action(self, session_id: str, pending_id: str, error_text: str, failed_at: float) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE pending_actions SET status = 'FAILED', completed_at = %s, error_text = %s WHERE pending_id = %s AND status = 'PROCESSING'",
                    (failed_at, error_text, pending_id),
                )
                if cur.rowcount == 1:
                    cur.execute("UPDATE session_action_counts SET action_count = GREATEST(0, action_count - 1) WHERE session_id = %s", (session_id,))
            conn.commit()

    def reconcile_stale_pending_actions(self, now: float) -> list[dict[str, Any]]:
        reconciled: list[dict[str, Any]] = []
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pending_id, session_id, tool_name, lease_expires_at, attempt_count, idempotency_key FROM pending_actions WHERE status = 'PROCESSING' AND lease_expires_at IS NOT NULL AND lease_expires_at < %s FOR UPDATE SKIP LOCKED",
                    (now,),
                )
                for row in cur.fetchall():
                    cur.execute(
                        "UPDATE pending_actions SET status = 'FAILED', completed_at = %s, error_text = 'Lease expired during processing; requires reconciliation.' WHERE pending_id = %s AND status = 'PROCESSING'",
                        (now, row["pending_id"]),
                    )
                    if cur.rowcount == 1:
                        cur.execute("UPDATE session_action_counts SET action_count = GREATEST(0, action_count - 1) WHERE session_id = %s", (row["session_id"],))
                        reconciled.append({
                            "pending_id": row["pending_id"],
                            "session_id": row["session_id"],
                            "tool_name": row["tool_name"],
                            "idempotency_key": row["idempotency_key"],
                            "attempt_count": int(row["attempt_count"] or 0),
                        })
            conn.commit()
            return reconciled

    def claim_failed_action_for_recovery(
        self,
        *,
        pending_id: str,
        session_id: str,
        now: float,
        lease_seconds: float,
        max_actions_per_session: int,
    ) -> tuple[str, Optional[dict[str, Any]], str]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM pending_actions WHERE pending_id = %s FOR UPDATE", (pending_id,))
                row = cur.fetchone()
                if row is None:
                    conn.commit()
                    return "not_found", None, f"Pending action '{pending_id}' not found."
                pending = _row_to_pending_dict(row)
                if pending["session_id"] != session_id:
                    conn.commit()
                    return "session_mismatch", pending, "Session mismatch for pending action."
                if pending["status"] == "COMPLETED":
                    conn.commit()
                    return "already_completed", pending, "Action already completed."
                if pending["status"] != "FAILED":
                    conn.commit()
                    return "not_failed", pending, f"Action is in status '{pending['status']}' and cannot be recovered."
                cur.execute("SELECT action_count FROM session_action_counts WHERE session_id = %s FOR UPDATE", (session_id,))
                row_cnt = cur.fetchone()
                count = int(row_cnt["action_count"]) if row_cnt else 0
                if count >= max_actions_per_session:
                    conn.commit()
                    return "rate_limited", pending, f"Rate limit exceeded: max {max_actions_per_session} write actions per session."
                cur.execute(
                    "UPDATE pending_actions SET status = 'PROCESSING', processing_started_at = %s, lease_expires_at = %s, attempt_count = COALESCE(attempt_count, 0) + 1 WHERE pending_id = %s AND session_id = %s AND status = 'FAILED'",
                    (now, now + lease_seconds, pending_id, session_id),
                )
                if cur.rowcount != 1:
                    conn.commit()
                    return "race_lost", pending, "Failed action is no longer available for recovery."
                cur.execute(
                    "INSERT INTO session_action_counts (session_id, action_count) VALUES (%s, 1) ON CONFLICT (session_id) DO UPDATE SET action_count = session_action_counts.action_count + 1",
                    (session_id,),
                )
            conn.commit()
            return "claimed", pending, ""


def get_storage_backend(
    settings: Optional[Settings] = None,
    db_path: Optional[Path] = None,
) -> StorageBackend:
    """Instantiate the configured storage backend ('sqlite' or 'postgres')."""
    if db_path is not None:
        return SQLiteStorageBackend(db_path=db_path)
    s = settings or get_settings()
    kind = s.storage_backend.strip().lower()
    if kind == "sqlite":
        return SQLiteStorageBackend()
    if kind == "postgres":
        return PostgresStorageBackend(s.database_url)
    raise ValueError(f"Unsupported storage_backend '{s.storage_backend}'. Must be 'sqlite' or 'postgres'.")

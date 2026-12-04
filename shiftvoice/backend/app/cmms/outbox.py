"""Durable SQLite transactional outbox for CMMS / ERP synchronization."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Optional

import httpx

from backend.app.cmms.base import (
    CMMSProvider,
    CMMSSyncResult,
    ENTITY_SPARE_RESERVATION,
    ENTITY_WORK_ORDER,
    FAILED_REQUIRES_REVIEW,
    LOCAL_COMMITTED,
    OUTBOX_CLAIMABLE_STATUSES,
    OUTBOX_RETRYABLE_STATUSES,
    RETRY_PENDING,
    SYNCED,
    SYNCING,
    SYNC_PENDING,
    VALID_ENTITY_TYPES,
)
from backend.app.cmms.rest import RestCMMSProvider
from backend.app.cmms.sandbox import SandboxCMMSProvider
from backend.app.config import get_settings
from backend.app.store.db import get_connection, log_audit, utc_now_iso

_OUTBOX_DDL = """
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

CREATE INDEX IF NOT EXISTS idx_cmms_outbox_status_retry
    ON cmms_outbox (status, next_retry_at);
"""

_OUTBOX_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("claimed_at", "REAL"),
    ("lease_expires_at", "REAL"),
    ("worker_id", "TEXT"),
)


def ensure_outbox_table(db_path: Optional[Path] = None) -> None:
    """Ensure the cmms_outbox table, lease columns, and index exist."""
    conn = get_connection(db_path)
    try:
        conn.executescript(_OUTBOX_DDL)
        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(cmms_outbox)").fetchall()
        }
        for col_name, col_def in _OUTBOX_MIGRATIONS:
            if col_name not in cols:
                conn.execute(f"ALTER TABLE cmms_outbox ADD COLUMN {col_name} {col_def}")
        conn.commit()
    finally:
        conn.close()


def get_cmms_provider(
    provider_mode: Optional[str] = None,
    transport: Optional[httpx.BaseTransport] = None,
    db_path: Optional[Path] = None,
) -> Optional[CMMSProvider]:
    """Instantiate the configured CMMS provider for the given or configured mode."""
    settings = get_settings()
    mode = (provider_mode or settings.cmms_mode).strip().lower()
    if mode == "disabled":
        return None
    if mode == "sandbox":
        return SandboxCMMSProvider(db_path=db_path)
    if mode == "live":
        return RestCMMSProvider(
            base_url=settings.cmms_base_url,
            api_key=settings.cmms_api_key,
            timeout_seconds=settings.cmms_timeout_seconds,
            transport=transport,
        )
    raise ValueError(f"Unsupported cmms_mode: '{mode}'. Must be disabled, sandbox, or live.")


def _row_to_dict(row: Any) -> dict[str, Any]:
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


def _dispatch_to_provider(
    provider: CMMSProvider,
    entity_type: str,
    payload: dict[str, Any],
    idempotency_key: str,
    correlation_id: str,
) -> CMMSSyncResult:
    try:
        if entity_type == ENTITY_WORK_ORDER:
            return provider.sync_work_order(payload, idempotency_key, correlation_id)
        if entity_type == ENTITY_SPARE_RESERVATION:
            return provider.reserve_spare_part(payload, idempotency_key, correlation_id)
        return CMMSSyncResult(
            ok=False,
            retryable=False,
            error=f"Unsupported entity_type: {entity_type}",
        )
    except Exception as exc:
        return CMMSSyncResult(
            ok=False,
            retryable=True,
            error=f"CMMS provider exception ({type(exc).__name__}).",
        )


def _finalize_sync_attempt(
    claimed: dict[str, Any],
    result: CMMSSyncResult,
    session_id: str,
    retry_base_seconds: float,
    db_path: Optional[Path] = None,
) -> dict[str, Any]:
    now_iso = utc_now_iso()
    now_ts = time.time()
    outbox_id = claimed["outbox_id"]
    worker_id = claimed.get("worker_id")
    attempt_count = int(claimed["attempt_count"])
    max_retries = int(claimed["max_retries"])

    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        if result.ok:
            cur = conn.execute(
                """
                UPDATE cmms_outbox
                SET status = ?,
                    external_id = ?,
                    last_error = NULL,
                    next_retry_at = NULL,
                    worker_id = NULL,
                    lease_expires_at = NULL,
                    updated_at = ?,
                    synced_at = ?
                WHERE outbox_id = ? AND status = ? AND worker_id = ?
                """,
                (SYNCED, result.external_id, now_iso, now_iso, outbox_id, SYNCING, worker_id),
            )
        else:
            if result.retryable and attempt_count < max_retries:
                backoff = min(60.0, max(0.0, float(retry_base_seconds)) * (2 ** max(0, attempt_count - 1)))
                next_retry_at: Optional[float] = now_ts + backoff
                next_status = RETRY_PENDING
            else:
                next_retry_at = None
                next_status = FAILED_REQUIRES_REVIEW

            cur = conn.execute(
                """
                UPDATE cmms_outbox
                SET status = ?,
                    next_retry_at = ?,
                    last_error = ?,
                    worker_id = NULL,
                    lease_expires_at = NULL,
                    updated_at = ?
                WHERE outbox_id = ? AND status = ? AND worker_id = ?
                """,
                (next_status, next_retry_at, result.error, now_iso, outbox_id, SYNCING, worker_id),
            )
        if cur.rowcount != 1:
            conn.commit()
            row = conn.execute("SELECT * FROM cmms_outbox WHERE outbox_id = ?", (outbox_id,)).fetchone()
            latest = _row_to_dict(row) if row is not None else {"outbox_id": outbox_id}
            latest["fenced"] = True
            latest["finalized"] = False
            log_audit(
                session_id,
                "cmms_fenced_finalize",
                tool_name="cmms_outbox",
                payload={"outbox_id": outbox_id, "stale_worker_id": worker_id},
                result={"status": latest.get("status")},
                db_path=db_path,
            )
            return latest

        conn.commit()
        row = conn.execute("SELECT * FROM cmms_outbox WHERE outbox_id = ?", (outbox_id,)).fetchone()
        updated = _row_to_dict(row)
    finally:
        conn.close()

    audit_payload = {
        "outbox_id": outbox_id,
        "entity_type": updated["entity_type"],
        "local_id": updated["local_id"],
        "correlation_id": updated["correlation_id"],
        "provider_mode": updated["provider_mode"],
        "attempt_count": updated["attempt_count"],
    }
    if updated["status"] == SYNCED:
        log_audit(
            session_id,
            "cmms_synced",
            tool_name="cmms_outbox",
            payload=audit_payload,
            result={"external_id": updated["external_id"], "status": SYNCED},
            db_path=db_path,
        )
    elif updated["status"] == RETRY_PENDING:
        log_audit(
            session_id,
            "cmms_retry_scheduled",
            tool_name="cmms_outbox",
            payload=audit_payload,
            result={
                "status": RETRY_PENDING,
                "next_retry_at": updated["next_retry_at"],
                "error": updated["last_error"],
            },
            db_path=db_path,
        )
    else:
        log_audit(
            session_id,
            "cmms_failed_review",
            tool_name="cmms_outbox",
            payload=audit_payload,
            result={"status": FAILED_REQUIRES_REVIEW, "error": updated["last_error"]},
            db_path=db_path,
        )

    return updated


def _claim_single_outbox_row(
    outbox_id: str,
    allowed_statuses: tuple[str, ...],
    worker_id: Optional[str] = None,
    lease_seconds: Optional[float] = None,
    now: Optional[float] = None,
    db_path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    now_iso = utc_now_iso()
    now_ts = time.time() if now is None else float(now)
    eff_lease = float(lease_seconds if lease_seconds is not None else get_settings().cmms_lease_seconds)
    eff_worker = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
    lease_exp = now_ts + eff_lease
    placeholders = ", ".join("?" for _ in allowed_statuses)
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            f"""
            UPDATE cmms_outbox
            SET status = ?,
                claimed_at = ?,
                lease_expires_at = ?,
                worker_id = ?,
                attempt_count = COALESCE(attempt_count, 0) + 1,
                updated_at = ?
            WHERE outbox_id = ? AND status IN ({placeholders})
            """,
            (SYNCING, now_ts, lease_exp, eff_worker, now_iso, outbox_id, *allowed_statuses),
        )
        if cur.rowcount != 1:
            conn.commit()
            return None
        row = conn.execute("SELECT * FROM cmms_outbox WHERE outbox_id = ?", (outbox_id,)).fetchone()
        conn.commit()
        return _row_to_dict(row) if row is not None else None
    finally:
        conn.close()


def enqueue_and_sync(
    *,
    entity_type: str,
    local_id: str,
    payload: dict[str, Any],
    idempotency_key: str,
    correlation_id: str,
    session_id: str = "system",
    provider: Optional[CMMSProvider] = None,
    provider_mode: Optional[str] = None,
    max_retries: Optional[int] = None,
    retry_base_seconds: float = 1.0,
    db_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Durably enqueue a CMMS event and attempt immediate synchronization."""
    if entity_type not in VALID_ENTITY_TYPES:
        raise ValueError(f"Invalid entity_type '{entity_type}'. Must be one of {VALID_ENTITY_TYPES}.")

    settings = get_settings()
    mode = (provider_mode or settings.cmms_mode).strip().lower()
    if mode == "disabled" and provider is None:
        return {
            "status": LOCAL_COMMITTED,
            "provider_mode": "disabled",
            "local_id": local_id,
            "skipped": True,
        }

    effective_max_retries = int(max_retries if max_retries is not None else settings.cmms_max_retries)
    effective_provider = provider if provider is not None else get_cmms_provider(mode, db_path=db_path)
    if effective_provider is None:
        return {
            "status": LOCAL_COMMITTED,
            "provider_mode": "disabled",
            "local_id": local_id,
            "skipped": True,
        }

    ensure_outbox_table(db_path)
    outbox_id = f"obx-{uuid.uuid4().hex[:12]}"
    now_iso = utc_now_iso()
    payload_json = json.dumps(payload, sort_keys=True, ensure_ascii=False)

    inserted = False
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO cmms_outbox (
                outbox_id, entity_type, local_id, payload_json, idempotency_key,
                correlation_id, provider_mode, status, attempt_count, max_retries,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (
                outbox_id,
                entity_type,
                local_id,
                payload_json,
                idempotency_key,
                correlation_id,
                mode,
                SYNC_PENDING,
                effective_max_retries,
                now_iso,
                now_iso,
            ),
        )
        inserted = cur.rowcount == 1
        row = conn.execute(
            "SELECT * FROM cmms_outbox WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        conn.commit()
        existing = _row_to_dict(row)
    finally:
        conn.close()

    if inserted:
        log_audit(
            session_id,
            "cmms_enqueued",
            tool_name="cmms_outbox",
            payload={
                "outbox_id": existing["outbox_id"],
                "entity_type": entity_type,
                "local_id": local_id,
                "correlation_id": correlation_id,
                "provider_mode": mode,
            },
            result={"status": SYNC_PENDING},
            db_path=db_path,
        )
    elif existing["status"] not in OUTBOX_CLAIMABLE_STATUSES:
        existing["deduplicated"] = True
        return existing

    claimed = _claim_single_outbox_row(existing["outbox_id"], OUTBOX_CLAIMABLE_STATUSES, db_path=db_path)
    if claimed is None:
        # Another worker claimed it concurrently; return latest persisted state.
        conn = get_connection(db_path)
        try:
            row = conn.execute(
                "SELECT * FROM cmms_outbox WHERE outbox_id = ?",
                (existing["outbox_id"],),
            ).fetchone()
            latest = _row_to_dict(row)
            latest["deduplicated"] = True
            return latest
        finally:
            conn.close()

    result = _dispatch_to_provider(
        effective_provider,
        entity_type=claimed["entity_type"],
        payload=claimed["payload"],
        idempotency_key=claimed["idempotency_key"],
        correlation_id=claimed["correlation_id"],
    )
    finalized = _finalize_sync_attempt(
        claimed,
        result,
        session_id=session_id,
        retry_base_seconds=retry_base_seconds,
        db_path=db_path,
    )
    if not inserted:
        finalized["deduplicated"] = True
    return finalized


def reconcile_stale_outbox(
    now: Optional[float] = None,
    session_id: str = "outbox_recovery",
    db_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Recover stale SYNCING outbox rows whose worker lease has expired."""
    ensure_outbox_table(db_path)
    check_ts = time.time() if now is None else float(now)
    now_iso = utc_now_iso()
    recovered: list[dict[str, Any]] = []

    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        stale_rows = conn.execute(
            """
            SELECT * FROM cmms_outbox
            WHERE status = ?
              AND (lease_expires_at IS NULL OR lease_expires_at <= ?)
            """,
            (SYNCING, check_ts),
        ).fetchall()

        for row in stale_rows:
            oid = row["outbox_id"]
            attempt_count = int(row["attempt_count"] or 0)
            max_retries = int(row["max_retries"] or 0)
            if attempt_count >= max_retries:
                next_status = FAILED_REQUIRES_REVIEW
                next_retry_at: Optional[float] = None
                err = "Worker lease expired after max attempts; manual reconciliation required."
            else:
                next_status = RETRY_PENDING
                next_retry_at = check_ts
                err = "Recovered from expired worker lease."

            cur = conn.execute(
                """
                UPDATE cmms_outbox
                SET status = ?,
                    next_retry_at = ?,
                    worker_id = NULL,
                    lease_expires_at = NULL,
                    last_error = ?,
                    updated_at = ?
                WHERE outbox_id = ? AND status = ?
                """,
                (next_status, next_retry_at, err, now_iso, oid, SYNCING),
            )
            if cur.rowcount == 1:
                updated = conn.execute("SELECT * FROM cmms_outbox WHERE outbox_id = ?", (oid,)).fetchone()
                if updated is not None:
                    recovered.append(_row_to_dict(updated))
        conn.commit()
    finally:
        conn.close()

    for item in recovered:
        log_audit(
            session_id,
            "cmms_outbox_recovered",
            tool_name="cmms_outbox",
            payload={
                "outbox_id": item["outbox_id"],
                "local_id": item["local_id"],
                "attempt_count": item["attempt_count"],
                "provider_mode": item["provider_mode"],
            },
            result={"status": item["status"], "error": item["last_error"]},
            db_path=db_path,
        )
    return recovered


def process_outbox_once(
    limit: int = 20,
    provider: Optional[CMMSProvider] = None,
    provider_mode: Optional[str] = None,
    session_id: str = "outbox_worker",
    retry_base_seconds: float = 1.0,
    now: Optional[float] = None,
    worker_id: Optional[str] = None,
    lease_seconds: Optional[float] = None,
    db_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Recover expired leases, atomically claim due items with a worker lease, and process them."""
    ensure_outbox_table(db_path)
    check_ts = time.time() if now is None else float(now)
    reconcile_stale_outbox(now=check_ts, session_id=session_id, db_path=db_path)

    settings = get_settings()
    eff_lease = float(lease_seconds if lease_seconds is not None else settings.cmms_lease_seconds)
    eff_worker = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
    lease_exp = check_ts + eff_lease
    now_iso = utc_now_iso()

    claimed_rows: list[dict[str, Any]] = []
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        candidates = conn.execute(
            """
            SELECT outbox_id
            FROM cmms_outbox
            WHERE status = ?
               OR (status = ? AND (next_retry_at IS NULL OR next_retry_at <= ?))
            ORDER BY created_at ASC
            LIMIT ?
            """,
            (SYNC_PENDING, RETRY_PENDING, check_ts, int(limit)),
        ).fetchall()

        for cand in candidates:
            oid = cand["outbox_id"]
            cur = conn.execute(
                """
                UPDATE cmms_outbox
                SET status = ?,
                    claimed_at = ?,
                    lease_expires_at = ?,
                    worker_id = ?,
                    attempt_count = COALESCE(attempt_count, 0) + 1,
                    updated_at = ?
                WHERE outbox_id = ?
                  AND (status = ? OR (status = ? AND (next_retry_at IS NULL OR next_retry_at <= ?)))
                """,
                (SYNCING, check_ts, lease_exp, eff_worker, now_iso, oid, SYNC_PENDING, RETRY_PENDING, check_ts),
            )
            if cur.rowcount == 1:
                row = conn.execute("SELECT * FROM cmms_outbox WHERE outbox_id = ?", (oid,)).fetchone()
                if row is not None:
                    claimed_rows.append(_row_to_dict(row))
        conn.commit()
    finally:
        conn.close()

    active_mode = (provider_mode or settings.cmms_mode).strip().lower()
    results: list[dict[str, Any]] = []
    for claimed in claimed_rows:
        if provider is None and claimed["provider_mode"] != active_mode:
            sync_res = CMMSSyncResult(
                ok=False,
                retryable=False,
                error=(
                    f"Provider mode mismatch: item queued under '{claimed['provider_mode']}', "
                    f"current mode is '{active_mode}'. Manual review required."
                ),
            )
        else:
            eff_provider = provider if provider is not None else get_cmms_provider(
                claimed["provider_mode"],
                db_path=db_path,
            )
            if eff_provider is None:
                sync_res = CMMSSyncResult(
                    ok=False,
                    retryable=True,
                    error="CMMS provider is disabled.",
                )
            else:
                sync_res = _dispatch_to_provider(
                    eff_provider,
                    entity_type=claimed["entity_type"],
                    payload=claimed["payload"],
                    idempotency_key=claimed["idempotency_key"],
                    correlation_id=claimed["correlation_id"],
                )
        results.append(
            _finalize_sync_attempt(
                claimed,
                sync_res,
                session_id=session_id,
                retry_base_seconds=retry_base_seconds,
                db_path=db_path,
            )
        )
    return results


def retry_outbox_item(
    outbox_id: str,
    provider: Optional[CMMSProvider] = None,
    provider_mode: Optional[str] = None,
    session_id: str = "outbox_manual_retry",
    retry_base_seconds: float = 1.0,
    db_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Manually retry a FAILED_REQUIRES_REVIEW or RETRY_PENDING outbox item."""
    ensure_outbox_table(db_path)
    claimed = _claim_single_outbox_row(outbox_id, OUTBOX_RETRYABLE_STATUSES, db_path=db_path)
    if claimed is None:
        conn = get_connection(db_path)
        try:
            row = conn.execute("SELECT * FROM cmms_outbox WHERE outbox_id = ?", (outbox_id,)).fetchone()
            if row is None:
                return {"outbox_id": outbox_id, "retried": False, "error": "Outbox item not found."}
            current = _row_to_dict(row)
            current["retried"] = False
            current["error"] = f"Outbox item is in status '{current['status']}' and cannot be retried."
            return current
        finally:
            conn.close()

    eff_provider = provider if provider is not None else get_cmms_provider(
        provider_mode or claimed["provider_mode"],
        db_path=db_path,
    )
    if eff_provider is None:
        sync_res = CMMSSyncResult(
            ok=False,
            retryable=False,
            error="CMMS provider is disabled.",
        )
    else:
        sync_res = _dispatch_to_provider(
            eff_provider,
            entity_type=claimed["entity_type"],
            payload=claimed["payload"],
            idempotency_key=claimed["idempotency_key"],
            correlation_id=claimed["correlation_id"],
        )
    finalized = _finalize_sync_attempt(
        claimed,
        sync_res,
        session_id=session_id,
        retry_base_seconds=retry_base_seconds,
        db_path=db_path,
    )
    finalized["retried"] = True
    return finalized


def list_outbox(
    status: Optional[str] = None,
    entity_type: Optional[str] = None,
    local_id: Optional[str] = None,
    limit: int = 50,
    db_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """List outbox entries with optional status, entity_type, and local_id filters."""
    ensure_outbox_table(db_path)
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

    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            f"SELECT * FROM cmms_outbox {where_sql} ORDER BY created_at DESC LIMIT ?",
            tuple(params),
        ).fetchall()
        return [_row_to_dict(row) for row in rows]
    finally:
        conn.close()

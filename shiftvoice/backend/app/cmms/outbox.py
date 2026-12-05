"""Durable transactional outbox for CMMS / ERP synchronization via StorageBackend."""

from __future__ import annotations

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
    SYNC_PENDING,
    VALID_ENTITY_TYPES,
)
from backend.app.cmms.rest import RestCMMSProvider
from backend.app.cmms.sandbox import SandboxCMMSProvider
from backend.app.config import get_settings
from backend.app.store.db import log_audit
from backend.app.store.storage import get_storage_backend


def ensure_outbox_table(db_path: Optional[Path] = None) -> None:
    """Ensure the cmms_outbox table, lease columns, and index exist."""
    get_storage_backend(db_path=db_path).ensure_outbox_schema()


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
        return CMMSSyncResult(ok=False, retryable=False, error=f"Unsupported entity_type: {entity_type}")
    except Exception as exc:
        return CMMSSyncResult(ok=False, retryable=True, error=f"CMMS provider exception ({type(exc).__name__}).")


def _finalize_sync_attempt(
    claimed: dict[str, Any],
    result: CMMSSyncResult,
    session_id: str,
    retry_base_seconds: float,
    db_path: Optional[Path] = None,
) -> dict[str, Any]:
    outbox_id = claimed["outbox_id"]
    worker_id = claimed.get("worker_id")
    updated = get_storage_backend(db_path=db_path).finalize_outbox_item(
        outbox_id=outbox_id,
        worker_id=worker_id,
        result_ok=result.ok,
        external_id=result.external_id,
        retryable=result.retryable,
        error=result.error,
        retry_base_seconds=retry_base_seconds,
        attempt_count=int(claimed["attempt_count"]),
        max_retries=int(claimed["max_retries"]),
        now_ts=time.time(),
    )
    if updated.get("fenced"):
        log_audit(
            session_id,
            "cmms_fenced_finalize",
            tool_name="cmms_outbox",
            payload={"outbox_id": outbox_id, "stale_worker_id": worker_id},
            result={"status": updated.get("status")},
            db_path=db_path,
        )
        return updated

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
    now_ts = time.time() if now is None else float(now)
    eff_lease = float(lease_seconds if lease_seconds is not None else get_settings().cmms_lease_seconds)
    eff_worker = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
    return get_storage_backend(db_path=db_path).claim_single_outbox_item(
        outbox_id=outbox_id,
        allowed_statuses=allowed_statuses,
        worker_id=eff_worker,
        lease_seconds=eff_lease,
        now=now_ts,
    )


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
        return {"status": LOCAL_COMMITTED, "provider_mode": "disabled", "local_id": local_id, "skipped": True}

    effective_max_retries = int(max_retries if max_retries is not None else settings.cmms_max_retries)
    effective_provider = provider if provider is not None else get_cmms_provider(mode, db_path=db_path)
    if effective_provider is None:
        return {"status": LOCAL_COMMITTED, "provider_mode": "disabled", "local_id": local_id, "skipped": True}

    outbox_id = f"obx-{uuid.uuid4().hex[:12]}"
    storage = get_storage_backend(db_path=db_path)
    inserted, existing = storage.enqueue_outbox_item(
        outbox_id=outbox_id,
        entity_type=entity_type,
        local_id=local_id,
        payload=payload,
        idempotency_key=idempotency_key,
        correlation_id=correlation_id,
        provider_mode=mode,
        max_retries=effective_max_retries,
    )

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
        latest = storage.get_outbox_item(existing["outbox_id"]) or existing
        latest["deduplicated"] = True
        return latest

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
    check_ts = time.time() if now is None else float(now)
    recovered = get_storage_backend(db_path=db_path).reconcile_stale_outbox_items(now=check_ts)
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
    check_ts = time.time() if now is None else float(now)
    reconcile_stale_outbox(now=check_ts, session_id=session_id, db_path=db_path)

    settings = get_settings()
    eff_lease = float(lease_seconds if lease_seconds is not None else settings.cmms_lease_seconds)
    eff_worker = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
    storage = get_storage_backend(db_path=db_path)
    claimed_rows = storage.claim_due_outbox_items(
        limit=limit,
        now=check_ts,
        worker_id=eff_worker,
        lease_seconds=eff_lease,
    )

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
                sync_res = CMMSSyncResult(ok=False, retryable=True, error="CMMS provider is disabled.")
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
    storage = get_storage_backend(db_path=db_path)
    claimed = _claim_single_outbox_row(outbox_id, OUTBOX_RETRYABLE_STATUSES, db_path=db_path)
    if claimed is None:
        current = storage.get_outbox_item(outbox_id)
        if current is None:
            return {"outbox_id": outbox_id, "retried": False, "error": "Outbox item not found."}
        current["retried"] = False
        current["error"] = f"Outbox item is in status '{current['status']}' and cannot be retried."
        return current

    eff_provider = provider if provider is not None else get_cmms_provider(
        provider_mode or claimed["provider_mode"],
        db_path=db_path,
    )
    if eff_provider is None:
        sync_res = CMMSSyncResult(ok=False, retryable=False, error="CMMS provider is disabled.")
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
    return get_storage_backend(db_path=db_path).list_outbox_items(
        status=status,
        entity_type=entity_type,
        local_id=local_id,
        limit=limit,
    )

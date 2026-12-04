"""Tests for CMMS outbox lease crash recovery, fencing, and deployment safety."""

from __future__ import annotations

import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from backend.app.cmms.base import (
    CMMSSyncResult,
    ENTITY_WORK_ORDER,
    FAILED_REQUIRES_REVIEW,
    LOCAL_COMMITTED,
    RETRY_PENDING,
    SYNCED,
    SYNCING,
    SYNC_PENDING,
)
from backend.app.cmms.outbox import (
    _claim_single_outbox_row,
    _finalize_sync_attempt,
    enqueue_and_sync,
    ensure_outbox_table,
    list_outbox,
    process_outbox_once,
    reconcile_stale_outbox,
)
from backend.app.config import Settings, validate_cmms_config
from backend.app.store.db import get_connection, init_db, utc_now_iso


class _IdempotentFakeProvider:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.created: dict[str, str] = {}

    def sync_work_order(self, wo_payload, idempotency_key: str, correlation_id: str) -> CMMSSyncResult:
        self.calls.append(idempotency_key)
        if idempotency_key not in self.created:
            self.created[idempotency_key] = f"CMMS-EXT-{len(self.created) + 1}"
        return CMMSSyncResult(ok=True, external_id=self.created[idempotency_key], status_code=201, provider="fake")

    def reserve_spare_part(self, part_payload, idempotency_key: str, correlation_id: str) -> CMMSSyncResult:
        return CMMSSyncResult(ok=True, external_id="SP-1", status_code=201, provider="fake")


def _insert_outbox_row(
    db_path: Path,
    *,
    outbox_id: str,
    status: str,
    provider_mode: str = "sandbox",
    attempt_count: int = 1,
    max_retries: int = 3,
    worker_id: str | None = "worker-old",
    claimed_at: float | None = None,
    lease_expires_at: float | None = None,
    idempotency_key: str | None = None,
) -> None:
    ensure_outbox_table(db_path)
    now_iso = utc_now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO cmms_outbox (
                outbox_id, entity_type, local_id, payload_json, idempotency_key,
                correlation_id, provider_mode, status, attempt_count, max_retries,
                claimed_at, lease_expires_at, worker_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                outbox_id,
                ENTITY_WORK_ORDER,
                "WO-1001",
                json.dumps({"wo_id": "WO-1001", "equipment_id": "MTR-L3-014"}),
                idempotency_key or f"idem-{outbox_id}",
                "corr-1",
                provider_mode,
                status,
                attempt_count,
                max_retries,
                claimed_at,
                lease_expires_at,
                worker_id,
                now_iso,
                now_iso,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def test_crash_after_claim_and_expired_lease_recovery(tmp_path: Path):
    db_path = tmp_path / "crash.db"
    init_db(db_path)
    now_ts = time.time()
    _insert_outbox_row(
        db_path,
        outbox_id="obx-crash-1",
        status=SYNCING,
        attempt_count=1,
        max_retries=3,
        worker_id="dead-worker",
        claimed_at=now_ts - 120.0,
        lease_expires_at=now_ts - 60.0,
    )

    provider = _IdempotentFakeProvider()
    # Unexpired check (before lease_expires_at) must NOT recover
    assert reconcile_stale_outbox(now=now_ts - 90.0, db_path=db_path) == []

    # At current time, lease is expired -> process_outbox_once recovers and syncs
    res = process_outbox_once(provider=provider, now=now_ts, worker_id="worker-2", db_path=db_path)
    assert len(res) == 1
    assert res[0]["status"] == SYNCED
    assert res[0]["external_id"] == "CMMS-EXT-1"
    assert res[0]["attempt_count"] == 2
    assert res[0]["worker_id"] is None


def test_crash_after_external_success_preserves_idempotency_key(tmp_path: Path):
    db_path = tmp_path / "ext_crash.db"
    init_db(db_path)
    provider = _IdempotentFakeProvider()
    now_ts = time.time()

    # Worker 1 creates external WO, then crashes before _finalize_sync_attempt
    _insert_outbox_row(
        db_path,
        outbox_id="obx-ext-crash",
        status=SYNCING,
        attempt_count=1,
        max_retries=3,
        worker_id="worker-crashed",
        claimed_at=now_ts - 100.0,
        lease_expires_at=now_ts - 10.0,
        idempotency_key="idem-wo-shared",
    )
    provider.sync_work_order({"wo_id": "WO-1001"}, "idem-wo-shared", "corr-1")
    assert len(provider.created) == 1

    # Recovery worker replays with the SAME idempotency_key -> zero duplicate external WOs
    res = process_outbox_once(provider=provider, now=now_ts, worker_id="worker-recovery", db_path=db_path)
    assert len(res) == 1
    assert res[0]["status"] == SYNCED
    assert res[0]["external_id"] == "CMMS-EXT-1"
    assert len(provider.created) == 1


def test_unexpired_lease_not_stolen_and_stale_worker_fenced(tmp_path: Path):
    db_path = tmp_path / "fence.db"
    init_db(db_path)
    now_ts = time.time()
    _insert_outbox_row(
        db_path,
        outbox_id="obx-fence-1",
        status=SYNC_PENDING,
        attempt_count=0,
        max_retries=3,
        worker_id=None,
    )

    # Worker 1 claims atomically with 10s lease
    claimed1 = _claim_single_outbox_row(
        "obx-fence-1",
        (SYNC_PENDING, RETRY_PENDING),
        worker_id="worker-1",
        lease_seconds=10.0,
        now=now_ts,
        db_path=db_path,
    )
    assert claimed1 is not None
    assert claimed1["worker_id"] == "worker-1"

    # Active lease cannot be recovered or stolen before expiry
    assert reconcile_stale_outbox(now=now_ts + 5.0, db_path=db_path) == []

    # After lease expires, Worker 2 recovers and completes it
    provider = _IdempotentFakeProvider()
    res2 = process_outbox_once(provider=provider, now=now_ts + 20.0, worker_id="worker-2", db_path=db_path)
    assert len(res2) == 1
    assert res2[0]["status"] == SYNCED
    assert res2[0]["external_id"] == "CMMS-EXT-1"

    # Now stale Worker 1 wakes up and tries to finalize with an error -> MUST be fenced!
    fenced = _finalize_sync_attempt(
        claimed1,
        CMMSSyncResult(ok=False, retryable=True, error="stale timeout"),
        session_id="stale",
        retry_base_seconds=1.0,
        db_path=db_path,
    )
    assert fenced.get("fenced") is True
    assert fenced.get("finalized") is False
    # Persisted row remains SYNCED with Worker 2's external_id
    persisted = list_outbox(db_path=db_path)[0]
    assert persisted["status"] == SYNCED
    assert persisted["external_id"] == "CMMS-EXT-1"


def test_two_workers_racing_to_recover_and_retry_exhaustion(tmp_path: Path):
    db_path = tmp_path / "race.db"
    init_db(db_path)
    now_ts = time.time()
    _insert_outbox_row(
        db_path,
        outbox_id="obx-race-1",
        status=SYNCING,
        attempt_count=1,
        max_retries=3,
        worker_id="dead-w",
        claimed_at=now_ts - 60.0,
        lease_expires_at=now_ts - 1.0,
    )
    provider = _IdempotentFakeProvider()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(process_outbox_once, provider=provider, now=now_ts, worker_id="w-a", db_path=db_path)
        f2 = pool.submit(process_outbox_once, provider=provider, now=now_ts, worker_id="w-b", db_path=db_path)
        r1, r2 = f1.result(), f2.result()

    assert len(r1) + len(r2) == 1
    assert len(provider.calls) == 1

    # Retry exhaustion: attempt_count == max_retries on expired lease -> FAILED_REQUIRES_REVIEW
    _insert_outbox_row(
        db_path,
        outbox_id="obx-exhaust-1",
        status=SYNCING,
        attempt_count=3,
        max_retries=3,
        worker_id="dead-w2",
        claimed_at=now_ts - 60.0,
        lease_expires_at=now_ts - 1.0,
    )
    recovered = reconcile_stale_outbox(now=now_ts, db_path=db_path)
    assert len(recovered) == 1
    assert recovered[0]["status"] == FAILED_REQUIRES_REVIEW


def test_schema_migration_adds_lease_columns_to_legacy_outbox(tmp_path: Path):
    db_path = tmp_path / "legacy_outbox.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE cmms_outbox (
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
            external_id TEXT,
            last_error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            synced_at TEXT
        )
        """
    )
    conn.commit()
    conn.close()

    ensure_outbox_table(db_path)
    conn = get_connection(db_path)
    try:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(cmms_outbox)").fetchall()}
        assert {"claimed_at", "lease_expires_at", "worker_id"}.issubset(cols)
    finally:
        conn.close()


def test_cmms_deployment_config_validation_and_provider_pinning(tmp_path: Path):
    # Production with missing CMMS_MODE must fail closed
    with pytest.raises(RuntimeError, match="CMMS_MODE"):
        validate_cmms_config(Settings(environment="production", cmms_mode=""))

    # Production with sandbox explicitly selected succeeds
    validate_cmms_config(Settings(environment="production", cmms_mode="sandbox"))

    # Production with disabled explicitly selected succeeds
    validate_cmms_config(Settings(environment="production", cmms_mode="disabled"))

    # Production with live mode and missing credentials fails without leaking secret
    with pytest.raises(RuntimeError, match="CMMS_BASE_URL"):
        validate_cmms_config(Settings(environment="production", cmms_mode="live", cmms_base_url="", cmms_api_key="supersecret"))
    with pytest.raises(RuntimeError, match="CMMS_API_KEY") as exc_info:
        validate_cmms_config(
            Settings(environment="production", cmms_mode="live", cmms_base_url="https://cmms.example.com", cmms_api_key="")
        )
    assert "supersecret" not in str(exc_info.value)

    # Production with valid live config succeeds
    validate_cmms_config(
        Settings(
            environment="production",
            cmms_mode="live",
            cmms_base_url="https://cmms.example.com",
            cmms_api_key="valid-token",
        )
    )

    # Disabled mode returns LOCAL_COMMITTED without enqueuing
    db_path = tmp_path / "pinning.db"
    init_db(db_path)
    dis = enqueue_and_sync(
        entity_type=ENTITY_WORK_ORDER,
        local_id="WO-DIS-1",
        payload={"wo_id": "WO-DIS-1"},
        idempotency_key="idem-dis-1",
        correlation_id="corr-dis-1",
        provider_mode="disabled",
        db_path=db_path,
    )
    assert dis["status"] == LOCAL_COMMITTED
    assert dis["skipped"] is True

    # Provider mode change does NOT silently reroute old queued items
    _insert_outbox_row(
        db_path,
        outbox_id="obx-pin-1",
        status=SYNC_PENDING,
        provider_mode="sandbox",
        attempt_count=0,
        max_retries=3,
        worker_id=None,
    )
    mismatched = process_outbox_once(provider_mode="live", db_path=db_path)
    assert len(mismatched) == 1
    assert mismatched[0]["status"] == FAILED_REQUIRES_REVIEW
    assert "Provider mode mismatch" in mismatched[0]["last_error"]

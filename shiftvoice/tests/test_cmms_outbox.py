"""Unit and integration tests for CMMS/ERP adapter and durable SQLite outbox."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import threading
import time
from typing import Any

import httpx
import pytest

from backend.app.cmms import (
    ENTITY_SPARE_RESERVATION,
    ENTITY_WORK_ORDER,
    FAILED_REQUIRES_REVIEW,
    RETRY_PENDING,
    RestCMMSProvider,
    SYNCED,
    SYNC_PENDING,
    SandboxCMMSProvider,
    enqueue_and_sync,
    ensure_outbox_table,
    list_outbox,
    process_outbox_once,
    retry_outbox_item,
)
from backend.app.config import get_settings
from backend.app.store.db import get_connection, utc_now_iso
from backend.app.store.seed import seed_database
from backend.app.tools.registry import dispatch_tool_call


@pytest.fixture(autouse=True)
def _seed_and_reset_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test_shiftvoice.db"))
    get_settings.cache_clear()
    seed_database(force=True)
    yield
    get_settings.cache_clear()


def _audit_events(event_type: str) -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM audit_log WHERE event_type = ? ORDER BY id ASC",
            (event_type,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def test_sandbox_mode_sync_work_order_and_spare_part():
    wo_res = enqueue_and_sync(
        entity_type=ENTITY_WORK_ORDER,
        local_id="WO-1001",
        payload={"wo_id": "WO-1001", "equipment_id": "MTR-L3-014", "summary": "Inspect bearing"},
        idempotency_key="idem-wo-1001",
        correlation_id="act-1001",
        session_id="s-sandbox",
        provider_mode="sandbox",
    )
    assert wo_res["status"] == SYNCED
    assert wo_res["provider_mode"] == "sandbox"
    assert wo_res["external_id"].startswith("CMMS-WO-")
    assert wo_res["attempt_count"] == 1

    part_res = enqueue_and_sync(
        entity_type=ENTITY_SPARE_RESERVATION,
        local_id="RES-2001",
        payload={"part_id": "SEN-LBL-OPT", "qty": 1, "wo_id": "WO-1001"},
        idempotency_key="idem-res-2001",
        correlation_id="act-1001",
        session_id="s-sandbox",
        provider_mode="sandbox",
    )
    assert part_res["status"] == SYNCED
    assert part_res["external_id"].startswith("CMMS-RES-")

    mirror = SandboxCMMSProvider().list_mirror()
    assert len(mirror) == 2
    assert all(item["provider"] == "sandbox" for item in mirror)
    assert len(_audit_events("cmms_enqueued")) == 2
    assert len(_audit_events("cmms_synced")) == 2


def test_rest_mode_201_success_and_secret_redaction():
    captured_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.update(dict(request.headers))
        assert request.url.path == "/api/v1/work-orders"
        return httpx.Response(201, json={"external_id": "SAP-WO-9001", "status": "created"})

    provider = RestCMMSProvider(
        base_url="https://cmms.example.internal/api/v1",
        api_key="super-secret-token-123",
        timeout_seconds=3.0,
        transport=httpx.MockTransport(handler),
    )
    assert "super-secret-token-123" not in repr(provider)

    res = enqueue_and_sync(
        entity_type=ENTITY_WORK_ORDER,
        local_id="WO-2001",
        payload={"wo_id": "WO-2001", "equipment_id": "MTR-L3-014"},
        idempotency_key="idem-rest-201",
        correlation_id="corr-201",
        provider=provider,
        provider_mode="live",
    )
    assert res["status"] == SYNCED
    assert res["external_id"] == "SAP-WO-9001"
    assert captured_headers["authorization"] == "Bearer super-secret-token-123"
    assert captured_headers["idempotency-key"] == "idem-rest-201"
    assert captured_headers["x-correlation-id"] == "corr-201"


def test_rest_mode_network_error_and_timeout_schedule_retry():
    def net_fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    net_provider = RestCMMSProvider(
        base_url="https://cmms.example.internal",
        api_key="secret-key",
        transport=httpx.MockTransport(net_fail),
    )
    net_res = enqueue_and_sync(
        entity_type=ENTITY_WORK_ORDER,
        local_id="WO-NET-1",
        payload={"wo_id": "WO-NET-1"},
        idempotency_key="idem-net-1",
        correlation_id="corr-net-1",
        provider=net_provider,
        provider_mode="live",
        retry_base_seconds=0.0,
    )
    assert net_res["status"] == RETRY_PENDING
    assert "secret-key" not in (net_res["last_error"] or "")

    def timeout_fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Read timed out", request=request)

    timeout_provider = RestCMMSProvider(
        base_url="https://cmms.example.internal",
        api_key="secret-key",
        transport=httpx.MockTransport(timeout_fail),
    )
    to_res = enqueue_and_sync(
        entity_type=ENTITY_WORK_ORDER,
        local_id="WO-TO-1",
        payload={"wo_id": "WO-TO-1"},
        idempotency_key="idem-to-1",
        correlation_id="corr-to-1",
        provider=timeout_provider,
        provider_mode="live",
        retry_base_seconds=0.0,
    )
    assert to_res["status"] == RETRY_PENDING
    assert len(_audit_events("cmms_retry_scheduled")) == 2


def test_rest_mode_503_retries_then_succeeds():
    calls = {"count": 0}

    def flaky_handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(503, json={"error": "Service unavailable"})
        return httpx.Response(201, json={"id": "ERP-WO-555"})

    provider = RestCMMSProvider(
        base_url="https://cmms.example.internal",
        api_key="k",
        transport=httpx.MockTransport(flaky_handler),
    )

    first = enqueue_and_sync(
        entity_type=ENTITY_WORK_ORDER,
        local_id="WO-503",
        payload={"wo_id": "WO-503"},
        idempotency_key="idem-503",
        correlation_id="corr-503",
        provider=provider,
        provider_mode="live",
        max_retries=3,
        retry_base_seconds=0.0,
    )
    assert first["status"] == RETRY_PENDING
    assert first["attempt_count"] == 1

    processed = process_outbox_once(
        provider=provider,
        retry_base_seconds=0.0,
        now=time.time() + 1.0,
    )
    assert len(processed) == 1
    assert processed[0]["status"] == SYNCED
    assert processed[0]["external_id"] == "ERP-WO-555"
    assert processed[0]["attempt_count"] == 2
    assert calls["count"] == 2


def test_rest_mode_400_permanent_failure_and_manual_retry():
    mode = {"fail": True}

    def handler(request: httpx.Request) -> httpx.Response:
        if mode["fail"]:
            return httpx.Response(400, json={"error": "Invalid equipment code"})
        return httpx.Response(201, json={"external_id": "ERP-WO-FIXED"})

    provider = RestCMMSProvider(
        base_url="https://cmms.example.internal",
        api_key="k",
        transport=httpx.MockTransport(handler),
    )

    res = enqueue_and_sync(
        entity_type=ENTITY_WORK_ORDER,
        local_id="WO-400",
        payload={"wo_id": "WO-400"},
        idempotency_key="idem-400",
        correlation_id="corr-400",
        provider=provider,
        provider_mode="live",
        max_retries=3,
    )
    assert res["status"] == FAILED_REQUIRES_REVIEW
    assert res["attempt_count"] == 1
    assert len(_audit_events("cmms_failed_review")) == 1

    # Automatic worker must NOT pick up FAILED_REQUIRES_REVIEW
    assert process_outbox_once(provider=provider, now=time.time() + 100.0) == []

    # Manual retry succeeds once upstream issue is fixed
    mode["fail"] = False
    retried = retry_outbox_item(res["outbox_id"], provider=provider)
    assert retried["retried"] is True
    assert retried["status"] == SYNCED
    assert retried["external_id"] == "ERP-WO-FIXED"

    # Retrying an already SYNCED item is rejected safely
    second_retry = retry_outbox_item(res["outbox_id"], provider=provider)
    assert second_retry["retried"] is False
    assert second_retry["status"] == SYNCED


def test_duplicate_enqueue_idempotency():
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(201, json={"external_id": "ERP-IDEM-1"})

    provider = RestCMMSProvider(
        base_url="https://cmms.example.internal",
        transport=httpx.MockTransport(handler),
    )

    first = enqueue_and_sync(
        entity_type=ENTITY_WORK_ORDER,
        local_id="WO-IDEM",
        payload={"wo_id": "WO-IDEM"},
        idempotency_key="idem-dup-key",
        correlation_id="corr-1",
        provider=provider,
        provider_mode="live",
    )
    second = enqueue_and_sync(
        entity_type=ENTITY_WORK_ORDER,
        local_id="WO-IDEM",
        payload={"wo_id": "WO-IDEM"},
        idempotency_key="idem-dup-key",
        correlation_id="corr-1",
        provider=provider,
        provider_mode="live",
    )

    assert first["outbox_id"] == second["outbox_id"]
    assert second["status"] == SYNCED
    assert second.get("deduplicated") is True
    assert calls["count"] == 1
    assert len(list_outbox(local_id="WO-IDEM")) == 1


def test_partial_work_order_and_spare_reservation_sync():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/work-orders":
            return httpx.Response(201, json={"external_id": "ERP-WO-PARTIAL"})
        return httpx.Response(503, json={"error": "Inventory service down"})

    provider = RestCMMSProvider(
        base_url="https://cmms.example.internal",
        transport=httpx.MockTransport(handler),
    )

    wo = enqueue_and_sync(
        entity_type=ENTITY_WORK_ORDER,
        local_id="WO-PARTIAL",
        payload={"wo_id": "WO-PARTIAL"},
        idempotency_key="idem-partial-wo",
        correlation_id="corr-partial",
        provider=provider,
        provider_mode="live",
    )
    part = enqueue_and_sync(
        entity_type=ENTITY_SPARE_RESERVATION,
        local_id="RES-PARTIAL",
        payload={"part_id": "SEN-LBL-OPT", "qty": 2},
        idempotency_key="idem-partial-res",
        correlation_id="corr-partial",
        provider=provider,
        provider_mode="live",
    )

    assert wo["status"] == SYNCED
    assert part["status"] == RETRY_PENDING
    assert len(list_outbox(status=SYNCED)) == 1
    assert len(list_outbox(status=RETRY_PENDING)) == 1


def test_concurrent_outbox_workers_claim_atomically():
    ensure_outbox_table()
    now_iso = utc_now_iso()
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT INTO cmms_outbox (
                outbox_id, entity_type, local_id, payload_json, idempotency_key,
                correlation_id, provider_mode, status, attempt_count, max_retries,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 3, ?, ?)
            """,
            (
                "obx-concurrent-1",
                ENTITY_WORK_ORDER,
                "WO-CONC-1",
                '{"wo_id": "WO-CONC-1"}',
                "idem-conc-1",
                "corr-conc-1",
                "live",
                SYNC_PENDING,
                now_iso,
                now_iso,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    lock = threading.Lock()
    call_count = {"n": 0}

    def slow_handler(request: httpx.Request) -> httpx.Response:
        time.sleep(0.05)
        with lock:
            call_count["n"] += 1
        return httpx.Response(201, json={"external_id": "ERP-CONC-1"})

    provider = RestCMMSProvider(
        base_url="https://cmms.example.internal",
        transport=httpx.MockTransport(slow_handler),
    )

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(process_outbox_once, provider=provider) for _ in range(6)]
        results = [f.result() for f in futures]

    processed_total = sum(len(r) for r in results)
    assert processed_total == 1
    assert call_count["n"] == 1
    rows = list_outbox(local_id="WO-CONC-1")
    assert len(rows) == 1
    assert rows[0]["status"] == SYNCED


@pytest.mark.asyncio
async def test_external_cmms_failure_does_not_fail_local_work_order_and_guard_cannot_be_bypassed(monkeypatch):
    # Direct CMMS or write tool execution via dispatch_tool_call is blocked.
    direct_wo = await dispatch_tool_call(
        "s-guard",
        "create_work_order",
        {"equipment_id": "MTR-L3-014", "summary": "Bypass", "priority": "high", "due": "2026-12-04 08:00"},
    )
    assert "error" in direct_wo and "blocked" in direct_wo["error"].lower()

    direct_cmms = await dispatch_tool_call("s-guard", "sync_work_order", {"wo_id": "WO-FAKE"})
    assert "error" in direct_cmms

    # Configure live mode pointing to an unreachable URL so external CMMS sync fails.
    monkeypatch.setenv("CMMS_MODE", "live")
    monkeypatch.setenv("CMMS_BASE_URL", "")
    get_settings.cache_clear()

    prop = await dispatch_tool_call(
        "s-guard",
        "propose_action",
        {
            "tool": "create_work_order",
            "args": {
                "equipment_id": "MTR-L3-014",
                "summary": "Replace conveyor bearing",
                "priority": "high",
                "due": "2026-12-04 14:00",
            },
        },
    )
    assert prop["accepted"] is True

    conf = await dispatch_tool_call(
        "s-guard",
        "confirm_action",
        {"pending_id": prop["pending_id"], "user_confirmed": True},
    )
    assert conf["executed"] is True
    assert conf["result"]["wo_id"].startswith("WO-")
    assert conf["cmms_sync"]["status"] == FAILED_REQUIRES_REVIEW
    assert conf["result"]["cmms_sync"]["status"] == FAILED_REQUIRES_REVIEW

    # Verify local work order is durably committed in SQLite despite CMMS failure.
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM work_orders WHERE wo_id = ?",
            (conf["result"]["wo_id"],),
        ).fetchone()
        assert row is not None
        assert row["equipment_id"] == "MTR-L3-014"
    finally:
        conn.close()

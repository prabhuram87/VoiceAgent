"""Tests for idempotent write tool verification and conflict detection."""

from __future__ import annotations

import pytest

from backend.app.config import get_settings
from backend.app.store.db import get_connection, init_db
from backend.app.tools.create_work_order import create_work_order
from backend.app.tools.flag_safety_issue import flag_safety_issue
from backend.app.tools.log_handover import log_handover


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    db_file = tmp_path / "idempotent_writes.db"
    settings = get_settings()
    monkeypatch.setattr(settings, "db_path", str(db_file))
    init_db()
    return db_file


def test_log_handover_idempotent_retry_and_conflict(isolated_db):
    record = {
        "shift": "Night->Morning",
        "area": "Line 3",
        "equipment_id": "sen-l3-019",
        "issue": "Bearing vibration spike",
        "action_taken": "Reduced line speed by 15%",
        "open_risk": "Potential seizure if uninspected",
        "follow_up_due": "08:00",
        "owner": "Maintenance Lead",
        "severity": "high",
    }

    first = log_handover(record, idempotency_key="handover-key-1")
    assert first["id"].startswith("HND-")
    assert first["status"] == "saved"
    assert "deduplicated" not in first

    # Retry with same idempotency_key (and normalized-equivalent equipment_id)
    retry_record = {**record, "equipment_id": "SEN-L3-019"}
    second = log_handover(retry_record, idempotency_key="handover-key-1")
    assert second["id"] == first["id"]
    assert second["deduplicated"] is True
    assert second["status"] == "open"
    assert second["handover_draft"] == {
        "shift": "Night->Morning",
        "area": "Line 3",
        "equipment_id": "SEN-L3-019",
        "issue": "Bearing vibration spike",
        "action_taken": "Reduced line speed by 15%",
        "open_risk": "Potential seizure if uninspected",
        "follow_up_due": "08:00",
        "owner": "Maintenance Lead",
        "severity": "high",
    }

    # Verify only 1 row in SQLite
    conn = get_connection()
    try:
        count = conn.execute("SELECT COUNT(*) FROM handovers WHERE id = ?", (first["id"],)).fetchone()[0]
        assert count == 1
    finally:
        conn.close()

    # Conflicting payload with same idempotency_key raises ValueError without modifying row
    conflicting = {**record, "issue": "Completely different issue"}
    with pytest.raises(ValueError, match="conflicting payload for log_handover"):
        log_handover(conflicting, idempotency_key="handover-key-1")

    conn = get_connection()
    try:
        row = conn.execute("SELECT issue FROM handovers WHERE id = ?", (first["id"],)).fetchone()
        assert row["issue"] == "Bearing vibration spike"
    finally:
        conn.close()


def test_create_work_order_idempotent_retry_and_conflict(isolated_db):
    first = create_work_order(
        equipment_id="pmp-l3-004",
        summary="Inspect seal leak",
        priority="HIGH",
        due="today 14:00",
        idempotency_key="wo-key-1",
    )
    assert first["wo_id"].startswith("WO-")
    assert first["equipment_id"] == "PMP-L3-004"
    assert first["priority"] == "high"
    assert first["status"] == "open"
    assert "deduplicated" not in first

    second = create_work_order(
        equipment_id="PMP-L3-004",
        summary="Inspect seal leak",
        priority="high",
        due="today 14:00",
        idempotency_key="wo-key-1",
    )
    assert second == {
        "wo_id": first["wo_id"],
        "equipment_id": "PMP-L3-004",
        "priority": "high",
        "status": "open",
        "deduplicated": True,
    }

    conn = get_connection()
    try:
        count = conn.execute("SELECT COUNT(*) FROM work_orders WHERE wo_id = ?", (first["wo_id"],)).fetchone()[0]
        assert count == 1
    finally:
        conn.close()

    with pytest.raises(ValueError, match="conflicting payload for create_work_order"):
        create_work_order(
            equipment_id="PMP-L3-004",
            summary="Different summary",
            priority="high",
            due="today 14:00",
            idempotency_key="wo-key-1",
        )

    conn = get_connection()
    try:
        row = conn.execute("SELECT summary FROM work_orders WHERE wo_id = ?", (first["wo_id"],)).fetchone()
        assert row["summary"] == "Inspect seal leak"
    finally:
        conn.close()


def test_flag_safety_issue_idempotent_retry_and_conflict(isolated_db):
    first = flag_safety_issue(
        equipment_id="cnv-l3-002",
        description="Guardrail loose near pinch point",
        idempotency_key="saf-key-1",
    )
    assert first["notice_id"].startswith("SAF-")
    assert first["equipment_id"] == "CNV-L3-002"
    assert first["supervisor_notified"] is True
    assert first["status"] == "open"
    assert "deduplicated" not in first

    second = flag_safety_issue(
        equipment_id="CNV-L3-002",
        description="Guardrail loose near pinch point",
        idempotency_key="saf-key-1",
    )
    assert second == {
        "notice_id": first["notice_id"],
        "equipment_id": "CNV-L3-002",
        "supervisor_notified": True,
        "status": "open",
        "deduplicated": True,
    }

    conn = get_connection()
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM safety_notices WHERE notice_id = ?", (first["notice_id"],)
        ).fetchone()[0]
        assert count == 1
    finally:
        conn.close()

    with pytest.raises(ValueError, match="conflicting payload for flag_safety_issue"):
        flag_safety_issue(
            equipment_id="CNV-L3-002",
            description="Different safety description",
            idempotency_key="saf-key-1",
        )

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT description FROM safety_notices WHERE notice_id = ?", (first["notice_id"],)
        ).fetchone()
        assert row["description"] == "Guardrail loose near pinch point"
    finally:
        conn.close()

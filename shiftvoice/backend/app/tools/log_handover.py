"""Write tool (gated): log_handover(record)."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any, Optional

from backend.app.store.db import get_connection, utc_now_iso


def log_handover(
    record: dict[str, Any],
    idempotency_key: Optional[str] = None,
) -> dict[str, Any]:
    """Persist a structured shift handover record in SQLite."""
    rec = record.get("record", record) if "record" in record and isinstance(record["record"], dict) else record
    if idempotency_key:
        digest = hashlib.sha256(f"log_handover:{idempotency_key}".encode("utf-8")).hexdigest()[:8].upper()
        handover_id = f"HND-{digest}"
    else:
        handover_id = f"HND-{uuid.uuid4().hex[:6].upper()}"
    shift = str(rec.get("shift", "Night->Morning"))
    area = str(rec.get("area", "Line 3"))
    equipment_id = str(rec["equipment_id"]).upper()
    issue = str(rec["issue"])
    action_taken = str(rec["action_taken"])
    open_risk = str(rec["open_risk"])
    follow_up_due = str(rec["follow_up_due"])
    owner = str(rec["owner"])
    severity = str(rec.get("severity", "high"))
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO handovers
            (id, shift, area, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)
            """,
            (
                handover_id,
                shift,
                area,
                equipment_id,
                issue,
                action_taken,
                open_risk,
                follow_up_due,
                owner,
                severity,
                utc_now_iso(),
            ),
        )
        conn.commit()
        if cur.rowcount == 0:
            existing = conn.execute(
                """
                SELECT id, shift, area, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity, status
                FROM handovers
                WHERE id = ?
                """,
                (handover_id,),
            ).fetchone()
            if existing is not None:
                persisted_rec = {
                    "shift": existing["shift"],
                    "area": existing["area"],
                    "equipment_id": existing["equipment_id"],
                    "issue": existing["issue"],
                    "action_taken": existing["action_taken"],
                    "open_risk": existing["open_risk"],
                    "follow_up_due": existing["follow_up_due"],
                    "owner": existing["owner"],
                    "severity": existing["severity"],
                }
                if (
                    existing["equipment_id"] != equipment_id
                    or existing["issue"] != issue
                    or existing["action_taken"] != action_taken
                    or existing["open_risk"] != open_risk
                    or existing["follow_up_due"] != follow_up_due
                    or existing["owner"] != owner
                ):
                    raise ValueError("Idempotency key reused with conflicting payload for log_handover.")
                return {
                    "id": handover_id,
                    "status": existing["status"],
                    "handover_draft": persisted_rec,
                    "deduplicated": True,
                }
        return {"id": handover_id, "status": "saved", "handover_draft": rec}
    finally:
        conn.close()

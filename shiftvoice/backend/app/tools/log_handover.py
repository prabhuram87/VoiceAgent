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
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO handovers
            (id, shift, area, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)
            """,
            (
                handover_id,
                str(rec.get("shift", "Night->Morning")),
                str(rec.get("area", "Line 3")),
                str(rec["equipment_id"]).upper(),
                str(rec["issue"]),
                str(rec["action_taken"]),
                str(rec["open_risk"]),
                str(rec["follow_up_due"]),
                str(rec["owner"]),
                str(rec.get("severity", "high")),
                utc_now_iso(),
            ),
        )
        conn.commit()
        return {"id": handover_id, "status": "saved", "handover_draft": rec}
    finally:
        conn.close()

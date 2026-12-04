"""Write tool (gated): create_work_order(equipment_id, summary, priority, due)."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any, Optional

from backend.app.store.db import get_connection, utc_now_iso


def create_work_order(
    equipment_id: str,
    summary: str,
    priority: str,
    due: str,
    idempotency_key: Optional[str] = None,
) -> dict[str, Any]:
    """Create a maintenance work order in SQLite."""
    if idempotency_key:
        digest = hashlib.sha256(f"create_work_order:{idempotency_key}".encode("utf-8")).hexdigest()[:8].upper()
        wo_id = f"WO-{digest}"
    else:
        wo_id = f"WO-{uuid.uuid4().hex[:6].upper()}"
    eq_id = equipment_id.upper()
    prio = priority.lower()
    conn = get_connection()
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
            row = conn.execute(
                "SELECT wo_id, equipment_id, priority, status FROM work_orders WHERE wo_id = ?",
                (wo_id,),
            ).fetchone()
            if row is not None:
                return {
                    "wo_id": row["wo_id"],
                    "equipment_id": row["equipment_id"],
                    "priority": row["priority"],
                    "status": row["status"],
                }
        return {"wo_id": wo_id, "equipment_id": eq_id, "priority": prio, "status": "open"}
    finally:
        conn.close()

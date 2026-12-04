"""Write tool (gated): create_work_order(equipment_id, summary, priority, due)."""

from __future__ import annotations

import uuid
from typing import Any

from backend.app.store.db import get_connection, utc_now_iso


def create_work_order(
    equipment_id: str,
    summary: str,
    priority: str,
    due: str,
) -> dict[str, Any]:
    """Create a maintenance work order in SQLite."""
    wo_id = f"WO-{uuid.uuid4().hex[:6].upper()}"
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT INTO work_orders (wo_id, equipment_id, summary, priority, due, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'open', ?)
            """,
            (wo_id, equipment_id.upper(), summary, priority.lower(), due, utc_now_iso()),
        )
        conn.commit()
        return {"wo_id": wo_id, "equipment_id": equipment_id.upper(), "priority": priority.lower(), "status": "open"}
    finally:
        conn.close()

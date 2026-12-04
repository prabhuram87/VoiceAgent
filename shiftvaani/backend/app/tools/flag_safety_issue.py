"""Write tool (gated): flag_safety_issue(equipment_id, description)."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from backend.app.store.db import get_connection, utc_now_iso

logger = logging.getLogger("shiftvaani.safety")


def flag_safety_issue(equipment_id: str, description: str) -> dict[str, Any]:
    """Log a safety notice and notify supervisor (mock)."""
    notice_id = f"SAF-{uuid.uuid4().hex[:6].upper()}"
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT INTO safety_notices (notice_id, equipment_id, description, supervisor_notified, status, created_at)
            VALUES (?, ?, ?, 1, 'open', ?)
            """,
            (notice_id, equipment_id.upper(), description, utc_now_iso()),
        )
        conn.commit()
        logger.warning("SAFETY NOTICE %s for %s: Supervisor notified.", notice_id, equipment_id.upper())
        return {
            "notice_id": notice_id,
            "equipment_id": equipment_id.upper(),
            "supervisor_notified": True,
            "status": "open",
        }
    finally:
        conn.close()

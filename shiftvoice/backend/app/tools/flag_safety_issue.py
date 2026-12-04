"""Write tool (gated): flag_safety_issue(equipment_id, description)."""

from __future__ import annotations

import hashlib
import logging
import uuid
from typing import Any, Optional

from backend.app.store.db import get_connection, utc_now_iso

logger = logging.getLogger("shiftvoice.safety")


def flag_safety_issue(
    equipment_id: str,
    description: str,
    idempotency_key: Optional[str] = None,
) -> dict[str, Any]:
    """Log a safety notice and notify supervisor (mock)."""
    if idempotency_key:
        digest = hashlib.sha256(f"flag_safety_issue:{idempotency_key}".encode("utf-8")).hexdigest()[:8].upper()
        notice_id = f"SAF-{digest}"
    else:
        notice_id = f"SAF-{uuid.uuid4().hex[:6].upper()}"
    eq_id = equipment_id.upper()
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO safety_notices (notice_id, equipment_id, description, supervisor_notified, status, created_at)
            VALUES (?, ?, ?, 1, 'open', ?)
            """,
            (notice_id, eq_id, description, utc_now_iso()),
        )
        conn.commit()
        if cur.rowcount == 0:
            existing = conn.execute(
                "SELECT notice_id, equipment_id, description, supervisor_notified, status FROM safety_notices WHERE notice_id = ?",
                (notice_id,),
            ).fetchone()
            if existing is not None:
                if (
                    existing["equipment_id"] != eq_id
                    or existing["description"] != description
                ):
                    raise ValueError("Idempotency key reused with conflicting payload for flag_safety_issue.")
                return {
                    "notice_id": existing["notice_id"],
                    "equipment_id": existing["equipment_id"],
                    "supervisor_notified": bool(existing["supervisor_notified"]),
                    "status": existing["status"],
                    "deduplicated": True,
                }
        logger.warning("SAFETY NOTICE %s for %s: Supervisor notified.", notice_id, eq_id)
        return {
            "notice_id": notice_id,
            "equipment_id": eq_id,
            "supervisor_notified": True,
            "status": "open",
        }
    finally:
        conn.close()

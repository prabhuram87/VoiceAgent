"""Write tool (gated): flag_safety_issue(equipment_id, description)."""

from __future__ import annotations

import hashlib
import logging
import uuid
from typing import Any, Optional

from backend.app.store.storage import get_storage_backend

logger = logging.getLogger("shiftvoice.safety")


def flag_safety_issue(
    equipment_id: str,
    description: str,
    idempotency_key: Optional[str] = None,
) -> dict[str, Any]:
    """Log a safety notice via StorageBackend and notify supervisor (mock)."""
    if idempotency_key:
        digest = hashlib.sha256(f"flag_safety_issue:{idempotency_key}".encode("utf-8")).hexdigest()[:8].upper()
        notice_id = f"SAF-{digest}"
    else:
        notice_id = f"SAF-{uuid.uuid4().hex[:6].upper()}"
    res = get_storage_backend().insert_safety_notice(
        notice_id=notice_id,
        equipment_id=equipment_id,
        description=description,
    )
    if not res.get("deduplicated"):
        logger.warning("SAFETY NOTICE %s for %s: Supervisor notified.", notice_id, equipment_id.upper())
    return res

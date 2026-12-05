"""Write tool (gated): create_work_order(equipment_id, summary, priority, due)."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any, Optional

from backend.app.store.storage import get_storage_backend


def create_work_order(
    equipment_id: str,
    summary: str,
    priority: str,
    due: str,
    idempotency_key: Optional[str] = None,
) -> dict[str, Any]:
    """Create a maintenance work order via the configured StorageBackend."""
    if idempotency_key:
        digest = hashlib.sha256(f"create_work_order:{idempotency_key}".encode("utf-8")).hexdigest()[:8].upper()
        wo_id = f"WO-{digest}"
    else:
        wo_id = f"WO-{uuid.uuid4().hex[:6].upper()}"
    return get_storage_backend().insert_work_order(
        wo_id=wo_id,
        equipment_id=equipment_id,
        summary=summary,
        priority=priority,
        due=due,
    )

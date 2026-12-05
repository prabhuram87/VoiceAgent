"""Write tool (gated): log_handover(record)."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any, Optional

from backend.app.store.storage import get_storage_backend


def log_handover(
    record: dict[str, Any],
    idempotency_key: Optional[str] = None,
) -> dict[str, Any]:
    """Persist a structured shift handover record via the configured StorageBackend."""
    rec = record.get("record", record) if "record" in record and isinstance(record["record"], dict) else record
    if idempotency_key:
        digest = hashlib.sha256(f"log_handover:{idempotency_key}".encode("utf-8")).hexdigest()[:8].upper()
        handover_id = f"HND-{digest}"
    else:
        handover_id = f"HND-{uuid.uuid4().hex[:6].upper()}"
    return get_storage_backend().insert_handover(
        handover_id=handover_id,
        shift=str(rec.get("shift", "Night->Morning")),
        area=str(rec.get("area", "Line 3")),
        equipment_id=str(rec["equipment_id"]).upper(),
        issue=str(rec["issue"]),
        action_taken=str(rec["action_taken"]),
        open_risk=str(rec["open_risk"]),
        follow_up_due=str(rec["follow_up_due"]),
        owner=str(rec["owner"]),
        severity=str(rec.get("severity", "high")),
        rec=rec,
    )

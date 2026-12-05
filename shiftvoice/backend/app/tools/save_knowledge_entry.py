"""Write tool (gated): save_knowledge_entry(equipment_id, symptom, cause, fix, source_handover_id)."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any, Optional

from backend.app.store.storage import get_storage_backend
from backend.app.tools.search_knowledge import get_search_backend


def save_knowledge_entry(
    equipment_id: str,
    symptom: str,
    cause: str,
    fix: str,
    source_handover_id: str = "manual",
    idempotency_key: Optional[str] = None,
) -> dict[str, Any]:
    """Save a resolved fault via StorageBackend and immediately index into search."""
    if idempotency_key:
        digest = hashlib.sha256(f"save_knowledge_entry:{idempotency_key}".encode("utf-8")).hexdigest()[:8].upper()
        entry_id = f"KB-{digest}"
    else:
        entry_id = f"KB-{uuid.uuid4().hex[:6].upper()}"
    eq_id = equipment_id.upper()
    persisted = get_storage_backend().insert_knowledge_entry(
        entry_id=entry_id,
        equipment_id=eq_id,
        symptom=symptom,
        cause=cause,
        fix=fix,
        source_handover_id=source_handover_id,
    )
    effective_source_handover = persisted.get("source_handover_id", source_handover_id)
    get_search_backend().add_entry(
        entry_id=entry_id,
        equipment_id=eq_id,
        symptom=symptom,
        cause=cause,
        fix=fix,
        source_handover_id=effective_source_handover,
    )
    res: dict[str, Any] = {
        "entry_id": entry_id,
        "equipment_id": eq_id,
        "indexed": True,
        "deduplicated": bool(persisted.get("deduplicated", False)),
        "source": f"knowledge_entries#{entry_id}",
    }
    return res

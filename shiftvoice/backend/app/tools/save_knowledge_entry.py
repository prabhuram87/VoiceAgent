"""Write tool (gated): save_knowledge_entry(equipment_id, symptom, cause, fix, source_handover_id)."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any, Optional

from backend.app.store.db import get_connection, utc_now_iso
from backend.app.tools.search_knowledge import get_search_backend


def save_knowledge_entry(
    equipment_id: str,
    symptom: str,
    cause: str,
    fix: str,
    source_handover_id: str = "manual",
    idempotency_key: Optional[str] = None,
) -> dict[str, Any]:
    """Save a resolved fault to SQLite and immediately index into search."""
    if idempotency_key:
        digest = hashlib.sha256(f"save_knowledge_entry:{idempotency_key}".encode("utf-8")).hexdigest()[:8].upper()
        entry_id = f"KB-{digest}"
    else:
        entry_id = f"KB-{uuid.uuid4().hex[:6].upper()}"
    eq_id = equipment_id.upper()
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO knowledge_entries
            (entry_id, equipment_id, symptom, cause, fix, source_handover_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (entry_id, eq_id, symptom, cause, fix, source_handover_id, utc_now_iso()),
        )
        conn.commit()
        inserted = cur.rowcount == 1
    finally:
        conn.close()

    if inserted:
        # Immediately index into vector search so subsequent queries retrieve it
        get_search_backend().add_entry(
            entry_id=entry_id,
            equipment_id=eq_id,
            symptom=symptom,
            cause=cause,
            fix=fix,
            source_handover_id=source_handover_id,
        )
    return {"entry_id": entry_id, "indexed": True, "source": f"knowledge_base#{entry_id}"}

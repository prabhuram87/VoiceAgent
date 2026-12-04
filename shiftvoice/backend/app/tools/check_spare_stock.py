"""Tool: check_spare_stock(part_id)."""

from __future__ import annotations

from typing import Any

from backend.app.store.db import get_connection


def check_spare_stock(part_id: str) -> dict[str, Any]:
    """Check spare part quantity and warehouse bin location."""
    conn = get_connection()
    try:
        pid = part_id.strip().upper()
        row = conn.execute(
            "SELECT part_id, name, qty, bin FROM stock WHERE UPPER(part_id) = ?",
            (pid,),
        ).fetchone()
        if row is None:
            return {"found": False, "part_id": pid, "qty": 0, "bin": None}
        return {
            "found": True,
            "part_id": row["part_id"],
            "name": row["name"],
            "qty": row["qty"],
            "bin": row["bin"],
        }
    finally:
        conn.close()

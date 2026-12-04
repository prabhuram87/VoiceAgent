"""Tool: get_briefing(area, shift)."""

from __future__ import annotations

from typing import Any

from backend.app.store.db import get_connection

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def get_briefing(area: str = "Line 3", shift: str = "Morning") -> dict[str, Any]:
    """Return up to 5 open handover and work-order items sorted by severity."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT id, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity
            FROM handovers
            WHERE status = 'open' AND (area LIKE ? OR ? = '')
            """,
            (f"%{area}%", area),
        ).fetchall()

        items = [
            {
                "id": r["id"],
                "equipment_id": r["equipment_id"],
                "summary": f"{r['issue']} — Risk: {r['open_risk']} (Due: {r['follow_up_due']})",
                "severity": r["severity"],
                "owner": r["owner"],
                "follow_up_due": r["follow_up_due"],
                "source": f"handovers.jsonl#{r['id']}",
            }
            for r in rows
        ]

        wo_rows = conn.execute(
            "SELECT wo_id, equipment_id, summary, priority, due FROM work_orders WHERE status = 'open'"
        ).fetchall()
        for r in wo_rows:
            items.append({
                "id": r["wo_id"],
                "equipment_id": r["equipment_id"],
                "summary": f"Work Order: {r['summary']} (Due: {r['due']})",
                "severity": r["priority"],
                "owner": "Maintenance",
                "follow_up_due": r["due"],
                "source": f"work_orders#{r['wo_id']}",
            })

        items.sort(key=lambda x: SEVERITY_ORDER.get(str(x["severity"]).lower(), 99))
        return {
            "area": area,
            "shift": shift,
            "count": min(len(items), 5),
            "items": items[:5],
        }
    finally:
        conn.close()

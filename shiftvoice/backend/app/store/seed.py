"""Seed SQLite database from synthetic JSON/JSONL files."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from backend.app.config import ROOT_DIR
from backend.app.store.db import get_connection, init_db

DATA_DIR = ROOT_DIR / "data"


def seed_database(db_path: Optional[Path] = None, force: bool = False) -> dict[str, int]:
    """Populate SQLite tables from data/ files if empty (or when force=True)."""
    init_db(db_path)
    conn = get_connection(db_path)
    counts = {"equipment": 0, "stock": 0, "handovers": 0}
    try:
        existing_eq = conn.execute("SELECT COUNT(*) FROM equipment").fetchone()[0]
        if existing_eq > 0 and not force:
            return counts

        if force:
            conn.execute("DELETE FROM equipment")
            conn.execute("DELETE FROM stock")
            conn.execute("DELETE FROM handovers")
            conn.execute("DELETE FROM pending_actions")
            conn.execute("DELETE FROM session_action_counts")

        eq_items = json.loads((DATA_DIR / "equipment.json").read_text(encoding="utf-8"))
        for item in eq_items:
            conn.execute(
                "INSERT OR REPLACE INTO equipment (id, name, area, type, spare_parts_json) VALUES (?, ?, ?, ?, ?)",
                (
                    item["id"],
                    item["name"],
                    item["area"],
                    item["type"],
                    json.dumps(item.get("spare_parts", [])),
                ),
            )
            counts["equipment"] += 1

        stock_items = json.loads((DATA_DIR / "stock.json").read_text(encoding="utf-8"))
        for item in stock_items:
            conn.execute(
                "INSERT OR REPLACE INTO stock (part_id, name, qty, bin) VALUES (?, ?, ?, ?)",
                (item["part_id"], item["name"], int(item["qty"]), item["bin"]),
            )
            counts["stock"] += 1

        handovers_file = DATA_DIR / "handovers.jsonl"
        if handovers_file.exists():
            for line in handovers_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                h = json.loads(line)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO handovers
                    (id, shift, area, equipment_id, issue, action_taken, open_risk, follow_up_due, owner, severity, status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        h["id"],
                        h.get("shift", "Night->Morning"),
                        h.get("area", "Line 3"),
                        h["equipment_id"],
                        h["issue"],
                        h["action_taken"],
                        h["open_risk"],
                        h["follow_up_due"],
                        h["owner"],
                        h.get("severity", "medium"),
                        h.get("status", "open"),
                        h.get("date", "2026-12-04"),
                    ),
                )
                counts["handovers"] += 1

        conn.commit()
        return counts
    finally:
        conn.close()


if __name__ == "__main__":
    print("Seeded:", seed_database(force=True))

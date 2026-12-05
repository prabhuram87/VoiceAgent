"""Seed database from synthetic JSON/JSONL files via StorageBackend."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from backend.app.config import ROOT_DIR
from backend.app.store.storage import get_storage_backend

DATA_DIR = ROOT_DIR / "data"


def seed_database(db_path: Optional[Path] = None, force: bool = False) -> dict[str, int]:
    """Populate database tables from data/ files if empty (or when force=True)."""
    eq_items = json.loads((DATA_DIR / "equipment.json").read_text(encoding="utf-8"))
    stock_items = json.loads((DATA_DIR / "stock.json").read_text(encoding="utf-8"))
    handovers_lines = (DATA_DIR / "handovers.jsonl").read_text(encoding="utf-8").splitlines()
    handovers_items = [json.loads(line) for line in handovers_lines if line.strip()]
    return get_storage_backend(db_path=db_path).seed_reference_data(
        equipment_list=eq_items,
        stock_list=stock_items,
        handovers_list=handovers_items,
        force=force,
    )

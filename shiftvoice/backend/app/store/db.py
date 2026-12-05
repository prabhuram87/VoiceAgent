"""SQLite database connection and helper queries."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend.app.config import get_settings

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    settings = get_settings()
    path = db_path or settings.resolve_path(settings.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db(db_path: Optional[Path] = None) -> None:
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()


def equipment_exists(equipment_id: str, db_path: Optional[Path] = None) -> bool:
    if db_path is None and get_settings().storage_backend.strip().lower() == "postgres":
        from backend.app.store.storage import get_storage_backend
        return get_storage_backend().equipment_exists(equipment_id)
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT 1 FROM equipment WHERE id = ?", (equipment_id,)).fetchone()
        return row is not None
    finally:
        conn.close()


def log_audit(
    session_id: str,
    event_type: str,
    tool_name: Optional[str] = None,
    payload: Optional[dict[str, Any]] = None,
    sources: Optional[list[str]] = None,
    confirmed: Optional[bool] = None,
    result: Optional[dict[str, Any]] = None,
    db_path: Optional[Path] = None,
) -> None:
    if db_path is None and get_settings().storage_backend.strip().lower() == "postgres":
        from backend.app.store.storage import get_storage_backend
        get_storage_backend().log_audit(
            session_id=session_id,
            event_type=event_type,
            tool_name=tool_name,
            payload=payload,
            sources=sources,
            confirmed=confirmed,
            result=result,
        )
        return
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO audit_log
            (session_id, event_type, tool_name, payload_json, sources_json, confirmed, result_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                event_type,
                tool_name,
                json.dumps(payload) if payload is not None else None,
                json.dumps(sources) if sources is not None else None,
                int(confirmed) if confirmed is not None else None,
                json.dumps(result) if result is not None else None,
                utc_now_iso(),
            ),
        )
        conn.commit()
    finally:
        conn.close()

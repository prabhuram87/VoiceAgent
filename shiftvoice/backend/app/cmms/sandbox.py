"""Local deterministic sandbox CMMS provider backed by SQLite mirror."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Optional

from backend.app.cmms.base import (
    CMMSSyncResult,
    ENTITY_SPARE_RESERVATION,
    ENTITY_WORK_ORDER,
)
from backend.app.store.db import get_connection, utc_now_iso

_SANDBOX_MIRROR_DDL = """
CREATE TABLE IF NOT EXISTS cmms_sandbox_mirror (
    external_id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    local_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    correlation_id TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'sandbox',
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def _deterministic_external_id(prefix: str, idempotency_key: str) -> str:
    digest = hashlib.sha256(f"{prefix}:{idempotency_key}".encode("utf-8")).hexdigest()[:10].upper()
    return f"{prefix}-{digest}"


class SandboxCMMSProvider:
    """Deterministic local CMMS mirror for offline/demo operation (provider='sandbox')."""

    provider_name: str = "sandbox"

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self._db_path = db_path

    def _ensure_table(self) -> None:
        conn = get_connection(self._db_path)
        try:
            conn.executescript(_SANDBOX_MIRROR_DDL)
            conn.commit()
        finally:
            conn.close()

    def _upsert_mirror(
        self,
        *,
        entity_type: str,
        prefix: str,
        local_id: str,
        payload: dict[str, Any],
        idempotency_key: str,
        correlation_id: str,
    ) -> CMMSSyncResult:
        self._ensure_table()
        external_id = _deterministic_external_id(prefix, idempotency_key)
        payload_json = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        conn = get_connection(self._db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT external_id FROM cmms_sandbox_mirror WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                conn.commit()
                return CMMSSyncResult(
                    ok=True,
                    external_id=str(existing["external_id"]),
                    retryable=False,
                    error=None,
                    status_code=200,
                    provider=self.provider_name,
                )

            conn.execute(
                """
                INSERT INTO cmms_sandbox_mirror (
                    external_id, entity_type, local_id, idempotency_key,
                    correlation_id, provider, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    external_id,
                    entity_type,
                    local_id,
                    idempotency_key,
                    correlation_id,
                    self.provider_name,
                    payload_json,
                    utc_now_iso(),
                ),
            )
            conn.commit()
            return CMMSSyncResult(
                ok=True,
                external_id=external_id,
                retryable=False,
                error=None,
                status_code=201,
                provider=self.provider_name,
            )
        finally:
            conn.close()

    def sync_work_order(
        self,
        wo_payload: dict[str, Any],
        idempotency_key: str,
        correlation_id: str,
    ) -> CMMSSyncResult:
        local_id = str(wo_payload.get("wo_id") or wo_payload.get("local_id") or idempotency_key)
        return self._upsert_mirror(
            entity_type=ENTITY_WORK_ORDER,
            prefix="CMMS-WO",
            local_id=local_id,
            payload=wo_payload,
            idempotency_key=idempotency_key,
            correlation_id=correlation_id,
        )

    def reserve_spare_part(
        self,
        part_payload: dict[str, Any],
        idempotency_key: str,
        correlation_id: str,
    ) -> CMMSSyncResult:
        local_id = str(
            part_payload.get("reservation_id")
            or part_payload.get("part_id")
            or part_payload.get("local_id")
            or idempotency_key
        )
        return self._upsert_mirror(
            entity_type=ENTITY_SPARE_RESERVATION,
            prefix="CMMS-RES",
            local_id=local_id,
            payload=part_payload,
            idempotency_key=idempotency_key,
            correlation_id=correlation_id,
        )

    def list_mirror(self, entity_type: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        self._ensure_table()
        conn = get_connection(self._db_path)
        try:
            if entity_type:
                rows = conn.execute(
                    "SELECT * FROM cmms_sandbox_mirror WHERE entity_type = ? ORDER BY created_at DESC LIMIT ?",
                    (entity_type, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM cmms_sandbox_mirror ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [
                {
                    "external_id": row["external_id"],
                    "entity_type": row["entity_type"],
                    "local_id": row["local_id"],
                    "idempotency_key": row["idempotency_key"],
                    "correlation_id": row["correlation_id"],
                    "provider": row["provider"],
                    "payload": json.loads(row["payload_json"]),
                    "created_at": row["created_at"],
                }
                for row in rows
            ]
        finally:
            conn.close()

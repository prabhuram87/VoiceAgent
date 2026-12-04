"""Base contracts and lifecycle constants for CMMS / ERP integration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Protocol, runtime_checkable

# Outbox / sync lifecycle states
LOCAL_COMMITTED = "LOCAL_COMMITTED"
SYNC_PENDING = "SYNC_PENDING"
SYNCING = "SYNCING"
SYNCED = "SYNCED"
RETRY_PENDING = "RETRY_PENDING"
FAILED_REQUIRES_REVIEW = "FAILED_REQUIRES_REVIEW"

OUTBOX_ACTIVE_STATUSES = (SYNC_PENDING, RETRY_PENDING, SYNCING)
OUTBOX_CLAIMABLE_STATUSES = (SYNC_PENDING, RETRY_PENDING)
OUTBOX_RETRYABLE_STATUSES = (RETRY_PENDING, FAILED_REQUIRES_REVIEW)

# Supported outbox entity types
ENTITY_WORK_ORDER = "work_order"
ENTITY_SPARE_RESERVATION = "spare_reservation"
VALID_ENTITY_TYPES = (ENTITY_WORK_ORDER, ENTITY_SPARE_RESERVATION)


@dataclass(frozen=True)
class CMMSSyncResult:
    """Normalized outcome from a CMMS provider sync attempt."""

    ok: bool
    external_id: Optional[str] = None
    retryable: bool = False
    error: Optional[str] = None
    status_code: Optional[int] = None
    provider: Optional[str] = None


@runtime_checkable
class CMMSProvider(Protocol):
    """Provider interface for syncing ShiftVoice records to an external CMMS/ERP."""

    def sync_work_order(
        self,
        wo_payload: dict[str, Any],
        idempotency_key: str,
        correlation_id: str,
    ) -> CMMSSyncResult:
        """Create or reconcile a work order in the external CMMS."""
        ...

    def reserve_spare_part(
        self,
        part_payload: dict[str, Any],
        idempotency_key: str,
        correlation_id: str,
    ) -> CMMSSyncResult:
        """Reserve a spare part in the external CMMS/ERP inventory."""
        ...

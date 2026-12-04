"""CMMS / ERP integration adapter and durable SQLite outbox."""

from backend.app.cmms.base import (
    CMMSProvider,
    CMMSSyncResult,
    ENTITY_SPARE_RESERVATION,
    ENTITY_WORK_ORDER,
    FAILED_REQUIRES_REVIEW,
    LOCAL_COMMITTED,
    OUTBOX_ACTIVE_STATUSES,
    OUTBOX_CLAIMABLE_STATUSES,
    OUTBOX_RETRYABLE_STATUSES,
    RETRY_PENDING,
    SYNCED,
    SYNCING,
    SYNC_PENDING,
    VALID_ENTITY_TYPES,
)
from backend.app.cmms.outbox import (
    enqueue_and_sync,
    ensure_outbox_table,
    get_cmms_provider,
    list_outbox,
    process_outbox_once,
    reconcile_stale_outbox,
    retry_outbox_item,
)
from backend.app.cmms.rest import RestCMMSProvider
from backend.app.cmms.sandbox import SandboxCMMSProvider

__all__ = [
    "CMMSProvider",
    "CMMSSyncResult",
    "ENTITY_SPARE_RESERVATION",
    "ENTITY_WORK_ORDER",
    "FAILED_REQUIRES_REVIEW",
    "LOCAL_COMMITTED",
    "OUTBOX_ACTIVE_STATUSES",
    "OUTBOX_CLAIMABLE_STATUSES",
    "OUTBOX_RETRYABLE_STATUSES",
    "RETRY_PENDING",
    "RestCMMSProvider",
    "SYNCED",
    "SYNCING",
    "SYNC_PENDING",
    "SandboxCMMSProvider",
    "VALID_ENTITY_TYPES",
    "enqueue_and_sync",
    "ensure_outbox_table",
    "get_cmms_provider",
    "list_outbox",
    "process_outbox_once",
    "retry_outbox_item",
]

"""Tool: check_spare_stock(part_id)."""

from __future__ import annotations

from typing import Any

from backend.app.store.storage import get_storage_backend


def check_spare_stock(part_id: str) -> dict[str, Any]:
    """Check spare part quantity and warehouse bin location."""
    return get_storage_backend().get_spare_stock(part_id)

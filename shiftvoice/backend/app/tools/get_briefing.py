"""Tool: get_briefing(area, shift)."""

from __future__ import annotations

from typing import Any

from backend.app.store.storage import get_storage_backend


def get_briefing(area: str = "Line 3", shift: str = "Morning") -> dict[str, Any]:
    """Return up to 5 open handover and work-order items sorted by severity."""
    return get_storage_backend().get_briefing_items(area=area, shift=shift)

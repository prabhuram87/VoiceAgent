"""Tool: lookup_equipment(term, area?)."""

from __future__ import annotations

from typing import Any, Optional

from backend.app.rag.glossary import GlossaryResolver

_resolver: Optional[GlossaryResolver] = None


def get_glossary_resolver() -> GlossaryResolver:
    global _resolver
    if _resolver is None:
        _resolver = GlossaryResolver()
    return _resolver


def lookup_equipment(term: str, area: Optional[str] = None) -> dict[str, Any]:
    """Resolve a spoken equipment or part term using glossary and fuzzy matching.

    If confidence < 0.8 or 2+ candidates exist, the agent must ask the user to confirm.
    """
    return get_glossary_resolver().resolve(term=term, area=area)

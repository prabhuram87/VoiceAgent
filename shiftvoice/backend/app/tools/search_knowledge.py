"""Tool: search_knowledge(query, lang?, top_k=4)."""

from __future__ import annotations

from typing import Any, Optional

from backend.app.config import get_settings
from backend.app.rag.search import LocalKnowledgeSearch

_search_backend: Optional[LocalKnowledgeSearch] = None


def get_search_backend() -> LocalKnowledgeSearch:
    global _search_backend
    if _search_backend is None:
        _search_backend = LocalKnowledgeSearch()
    return _search_backend


def search_knowledge(
    query: str,
    lang: Optional[str] = None,
    top_k: int = 4,
) -> dict[str, Any]:
    """Search manuals, past tickets, handovers, and resolved knowledge entries."""
    settings = get_settings()
    k = max(1, min(int(top_k), 4))
    backend = get_search_backend()
    passages = backend.search(query=query, lang=lang, top_k=k)
    top_score = passages[0]["score"] if passages else 0.0
    is_local_fallback = backend.index_info.get("backend") == "local_hash_fallback"
    effective_min_score = (
        min(settings.min_score, 0.35)
        if is_local_fallback
        else max(settings.min_score, 0.74)
    )
    found = bool(passages and top_score >= effective_min_score)
    return {
        "found": found,
        "min_score": effective_min_score,
        "top_score": top_score,
        "passages": passages if found else [],
    }

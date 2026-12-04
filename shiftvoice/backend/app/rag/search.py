"""Vector search interface and local cosine-similarity implementation."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

import numpy as np

from backend.app.config import get_settings
from backend.app.rag.glossary import GlossaryResolver
from backend.app.rag.ingest import (
    _build_index_unlocked,
    _local_hash_embed,
    build_index,
    embed_texts,
    embed_texts_with_info,
    index_file_lock,
    info_path_for,
    save_index_atomic,
)

logger = logging.getLogger("shiftvoice.rag.search")

_PHRASE_EXPANSIONS: dict[str, str] = {
    "ottuthu": "sticking",
    "enna solli irukku": "manual procedure",
    "garam ho raha": "overheating hot",
    "kammi ah irukku": "low",
    "enna check pannanum": "what to check",
    "kaise kare": "how to",
    "kaise set kare": "how to adjust",
    "ek taraf khisak raha": "drifting one side",
    "dull ah varuthu": "faint dull",
    "pichle": "past previous",
}

_MANUAL_HINTS = (
    "manual",
    "procedure",
    "torque",
    "limit",
    "calibrate",
    "policy",
    "bypass",
    "kaise",
    "solli irukku",
    "ottuthu",
)
_TICKET_HINTS = ("ticket", "past ticket", "pichle")

_glossary_resolver: Optional[GlossaryResolver] = None


def _get_glossary() -> GlossaryResolver:
    global _glossary_resolver
    if _glossary_resolver is None:
        _glossary_resolver = GlossaryResolver()
    return _glossary_resolver


def normalize_query(query: str) -> str:
    """Expand Hinglish/Tanglish maintenance phrases and slang equipment names non-destructively."""
    extras: list[str] = []
    q_lower = query.lower()
    for phrase, english in _PHRASE_EXPANSIONS.items():
        if phrase in q_lower:
            extras.append(english)

    resolved = _get_glossary().resolve(query)
    eq_id = resolved.get("equipment_id")
    if eq_id and eq_id not in query.upper():
        candidates = resolved.get("candidates") or []
        name = candidates[0].get("name", "") if candidates else ""
        extras.append(f"{eq_id} {name}".strip())

    if not extras:
        return query
    return f"{query} {' '.join(extras)}"


class KnowledgeSearchBackend(Protocol):
    """Interface allowing drop-in replacement with Vertex AI Vector Search / RAG."""

    def search(self, query: str, lang: Optional[str] = None, top_k: int = 4) -> list[dict[str, Any]]:
        ...

    def add_entry(
        self,
        entry_id: str,
        equipment_id: str,
        symptom: str,
        cause: str,
        fix: str,
        source_handover_id: str,
    ) -> None:
        ...


class LocalKnowledgeSearch:
    """In-memory + persisted numpy cosine search backend."""

    def __init__(self, embeddings_path: Optional[Path] = None) -> None:
        settings = get_settings()
        self.emb_path = embeddings_path or settings.resolve_path(settings.embeddings_path)
        self.meta_path = self.emb_path.with_suffix(".json")
        self.info_path = info_path_for(self.emb_path)
        self.meta: list[dict[str, Any]] = []
        self.vectors: np.ndarray = np.zeros((0, 256), dtype=np.float32)
        self.index_info: dict[str, Any] = {}
        self._load_or_build()

    def _is_index_compatible(self, info: dict[str, Any], vectors: np.ndarray, meta: list[dict[str, Any]]) -> bool:
        """Check whether persisted index matches dimensions, chunk count, and configured backend."""
        if not info or vectors.ndim != 2 or vectors.shape[0] != len(meta):
            return False
        if info.get("dimensions") != int(vectors.shape[1]):
            return False

        settings = get_settings()
        backend = info.get("backend")
        use_api = bool(
            (settings.google_genai_use_vertexai and settings.google_cloud_project)
            or settings.gemini_api_key
        )
        if settings.require_vertex_embeddings and backend not in (
            "vertex_gemini_embedding",
            "gemini_api_embedding",
        ):
            logger.warning("Index backend '%s' incompatible with require_vertex_embeddings=True.", backend)
            return False
        if use_api and backend == "local_hash_fallback":
            logger.warning("Cached index uses local_hash_fallback while API is configured; rebuilding.")
            return False
        if backend in ("vertex_gemini_embedding", "gemini_api_embedding"):
            if info.get("model_id") != settings.embedding_model:
                logger.warning(
                    "Index model_id '%s' does not match configured '%s'; rebuilding.",
                    info.get("model_id"),
                    settings.embedding_model,
                )
                return False
        return True

    def _load_from_disk_unlocked(self) -> Optional[tuple[np.ndarray, list[dict[str, Any]], dict[str, Any]]]:
        if not (self.emb_path.exists() and self.meta_path.exists() and self.info_path.exists()):
            return None
        with np.load(str(self.emb_path)) as data:
            vectors = data["vectors"]
        meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
        info = json.loads(self.info_path.read_text(encoding="utf-8"))
        return vectors, meta, info

    def _load_or_build(self) -> None:
        if self.emb_path.exists() and self.meta_path.exists() and self.info_path.exists():
            try:
                with index_file_lock(self.emb_path, shared=True):
                    loaded = self._load_from_disk_unlocked()
                if loaded is not None:
                    vectors, meta, info = loaded
                    if self._is_index_compatible(info, vectors, meta):
                        self.vectors = vectors
                        self.meta = meta
                        self.index_info = info
                        return
            except Exception as exc:
                logger.warning("Failed loading cached embeddings (%s); rebuilding.", exc)
        self._rebuild()

    def _rebuild(self, locked: bool = False) -> None:
        if locked:
            self.meta, self.vectors = _build_index_unlocked(embeddings_path=self.emb_path)
        else:
            self.meta, self.vectors = build_index(embeddings_path=self.emb_path)
        if self.info_path.exists():
            self.index_info = json.loads(self.info_path.read_text(encoding="utf-8"))
        else:
            self.index_info = {}

    def search(self, query: str, lang: Optional[str] = None, top_k: int = 4) -> list[dict[str, Any]]:
        if len(self.meta) == 0:
            return []
        q_norm = normalize_query(query)
        q_vecs, q_info = embed_texts_with_info([q_norm], task_type="RETRIEVAL_QUERY")
        q_vec = q_vecs[0]
        if q_vec.shape[0] != self.vectors.shape[1]:
            if (
                self.index_info.get("backend") in ("vertex_gemini_embedding", "gemini_api_embedding")
                and q_info.get("backend") == "local_hash_fallback"
            ):
                # Do not clobber a persisted Vertex AI index when querying offline
                temp_vecs = _local_hash_embed([item["text"] for item in self.meta])
                scores = temp_vecs @ q_vec
            else:
                # Dimension mismatch (e.g., upgraded model); rebuild index cleanly
                self._rebuild()
                q_vec = embed_texts([q_norm], task_type="RETRIEVAL_QUERY")[0]
                scores = self.vectors @ q_vec
        else:
            scores = self.vectors @ q_vec
        q_lower = query.lower()
        q_upper = q_norm.upper()
        wants_manual = any(hint in q_lower for hint in _MANUAL_HINTS)
        wants_ticket = any(hint in q_lower for hint in _TICKET_HINTS) or "TKT-" in q_upper

        boosted = scores.copy()
        id_tokens = [tok.strip("?,.:;()[]") for tok in q_upper.split() if "-" in tok]
        for idx, item in enumerate(self.meta):
            text_upper = item["text"].upper()
            matches_id = any(tok in text_upper for tok in id_tokens)
            if matches_id:
                boosted[idx] += 0.08
            if wants_manual and item["source"].endswith(".md") and (not id_tokens or matches_id):
                boosted[idx] += 0.06
            elif wants_ticket and not wants_manual and item["source"] == "tickets.jsonl":
                boosted[idx] += 0.06

        top_indices = np.argsort(boosted)[::-1][:top_k]
        results: list[dict[str, Any]] = []
        for idx in top_indices:
            item = self.meta[int(idx)]
            results.append({
                "id": item["id"],
                "source": item["source"],
                "section": item["section"],
                "text": item["text"],
                "score": round(float(boosted[int(idx)]), 4),
            })
        return results

    def add_entry(
        self,
        entry_id: str,
        equipment_id: str,
        symptom: str,
        cause: str,
        fix: str,
        source_handover_id: str,
    ) -> None:
        """Immediately index a newly resolved knowledge entry into search."""
        entry_key = f"kb#{entry_id}"
        text = (
            f"[{equipment_id}] Symptom: {symptom} | Cause: {cause} | "
            f"Fix: {fix} (from {source_handover_id})"
        )

        with index_file_lock(self.emb_path):
            try:
                loaded = self._load_from_disk_unlocked()
                if loaded is not None:
                    vectors, meta, info = loaded
                    if self._is_index_compatible(info, vectors, meta):
                        self.vectors = vectors
                        self.meta = meta
                        self.index_info = info
            except Exception as exc:
                logger.warning("Failed reloading index in add_entry (%s); using in-memory state.", exc)

            if any(item.get("id") == entry_key for item in self.meta):
                return

            new_vec, vec_info = embed_texts_with_info([text], task_type="RETRIEVAL_DOCUMENT")
            if len(self.vectors) == 0:
                self.vectors = new_vec
                self.index_info = {
                    **vec_info,
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                }
            elif new_vec.shape[1] == self.vectors.shape[1]:
                self.vectors = np.vstack([self.vectors, new_vec])
                if not self.index_info.get("backend"):
                    self.index_info = {
                        **vec_info,
                        "generated_at": datetime.now(timezone.utc).isoformat(),
                    }
            else:
                self._rebuild(locked=True)
                new_vec, vec_info = embed_texts_with_info([text], task_type="RETRIEVAL_DOCUMENT")
                self.vectors = np.vstack([self.vectors, new_vec])
                self.index_info = {
                    **vec_info,
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                }

            self.meta.append({
                "id": entry_key,
                "source": "knowledge_base",
                "section": entry_id,
                "text": text,
                "lang": "en",
            })
            self.index_info["chunk_count"] = len(self.meta)
            save_index_atomic(self.emb_path, self.meta, self.vectors, self.index_info)

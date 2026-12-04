"""Vector search interface and local cosine-similarity implementation."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional, Protocol

import numpy as np

from backend.app.config import get_settings
from backend.app.rag.ingest import build_index, embed_texts

logger = logging.getLogger("shiftvaani.rag.search")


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
        self.meta: list[dict[str, Any]] = []
        self.vectors: np.ndarray = np.zeros((0, 256), dtype=np.float32)
        self._load_or_build()

    def _load_or_build(self) -> None:
        if self.emb_path.exists() and self.meta_path.exists():
            try:
                data = np.load(str(self.emb_path))
                self.vectors = data["vectors"]
                self.meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
                return
            except Exception as exc:
                logger.warning("Failed loading cached embeddings (%s); rebuilding.", exc)
        self.meta, self.vectors = build_index(embeddings_path=self.emb_path)

    def search(self, query: str, lang: Optional[str] = None, top_k: int = 4) -> list[dict[str, Any]]:
        if len(self.meta) == 0:
            return []
        q_vec = embed_texts([query])[0]
        if q_vec.shape[0] != self.vectors.shape[1]:
            # Dimension mismatch (e.g., offline vs API); rebuild index cleanly
            self.meta, self.vectors = build_index(embeddings_path=self.emb_path)
            q_vec = embed_texts([query])[0]

        scores = self.vectors @ q_vec
        # Lightweight lexical boost for exact equipment IDs / part numbers
        q_upper = query.upper()
        boosted = scores.copy()
        for idx, item in enumerate(self.meta):
            for token in q_upper.split():
                if "-" in token and token in item["text"].upper():
                    boosted[idx] += 0.25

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
        text = (
            f"[{equipment_id}] Symptom: {symptom} | Cause: {cause} | "
            f"Fix: {fix} (from {source_handover_id})"
        )
        new_vec = embed_texts([text])
        if len(self.vectors) == 0:
            self.vectors = new_vec
        elif new_vec.shape[1] == self.vectors.shape[1]:
            self.vectors = np.vstack([self.vectors, new_vec])
        else:
            self.meta, self.vectors = build_index(embeddings_path=self.emb_path)
            new_vec = embed_texts([text])
            self.vectors = np.vstack([self.vectors, new_vec])

        self.meta.append({
            "id": f"kb#{entry_id}",
            "source": "knowledge_base",
            "section": entry_id,
            "text": text,
            "lang": "en",
        })
        np.savez_compressed(str(self.emb_path), vectors=self.vectors)
        self.meta_path.write_text(json.dumps(self.meta, indent=2, ensure_ascii=False), encoding="utf-8")

"""PostgreSQL + pgvector RAG search backend with hybrid full-text search."""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any, Optional

from backend.app.config import get_settings
from backend.app.rag.ingest import embed_texts_with_info, load_corpus_chunks
from backend.app.rag.search import _EXPLICIT_EQ_ID_RE, _TICKET_HANDOVER_RE, analyze_query

logger = logging.getLogger("shiftvoice.rag.pgvector")


def _vec_literal(vec: Any) -> str:
    return "[" + ",".join(f"{float(x):.6f}" for x in vec) + "]"


class PostgresPgvectorSearch:
    """Durable PostgreSQL pgvector + PostgreSQL FTS hybrid knowledge backend."""

    backend_name = "pgvector"

    def __init__(self, database_url: str) -> None:
        if not database_url.strip():
            raise ValueError("DATABASE_URL is required for PostgresPgvectorSearch.")
        self.database_url = database_url
        self.index_info: dict[str, Any] = {}
        self._known_corpus_ids: set[str] = set()
        self._ensure_ready_or_build()

    def _connect(self) -> Any:
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError(
                "psycopg is not installed. Install requirements-postgres.txt to use pgvector."
            ) from exc
        return psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=5)

    def _ensure_ready_or_build(self) -> None:
        settings = get_settings()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) AS cnt, MAX(embedding_model) AS model, MAX(embedding_dimensions) AS dims FROM knowledge_vectors"
                )
                row = cur.fetchone()
                cnt = int(row["cnt"] or 0) if row else 0
                model = row["model"] if row else None
                dims = int(row["dims"] or 0) if row and row["dims"] else 0

                if cnt > 0:
                    use_api = bool(
                        (settings.google_genai_use_vertexai and settings.google_cloud_project)
                        or settings.gemini_api_key
                    )
                    if settings.require_vertex_embeddings and model == "local_hash_256":
                        raise RuntimeError("pgvector index uses local_hash_256 while require_vertex_embeddings=True.")
                    if not (use_api and model == "local_hash_256") and (
                        not use_api or model == settings.embedding_model
                    ):
                        self.index_info = {
                            "backend": "pgvector",
                            "model_id": model,
                            "dimensions": dims,
                            "chunk_count": cnt,
                        }
                        cur.execute("SELECT text FROM knowledge_vectors")
                        known: set[str] = set()
                        for r in cur.fetchall():
                            known.update(_EXPLICIT_EQ_ID_RE.findall(str(r["text"]).upper()))
                        self._known_corpus_ids = known
                        return

        self.rebuild()

    def rebuild(self) -> None:
        """Rebuild all corpus chunks into PostgreSQL knowledge_vectors atomically."""
        chunks = load_corpus_chunks()
        texts = [c["text"] for c in chunks]
        vectors, info = embed_texts_with_info(texts, task_type="RETRIEVAL_DOCUMENT")
        dims = int(vectors.shape[1]) if vectors.ndim == 2 else 0
        model_id = str(info.get("model_id", "local_hash_256"))

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM knowledge_vectors")
                for chunk, vec in zip(chunks, vectors):
                    cid = hashlib.sha256(f"{chunk['source']}#{chunk['section']}".encode("utf-8")).hexdigest()[:16]
                    eq_ids = _EXPLICIT_EQ_ID_RE.findall(chunk["text"].upper())
                    eq_id = eq_ids[0] if eq_ids else None
                    cur.execute(
                        """
                        INSERT INTO knowledge_vectors
                        (chunk_id, entry_id, equipment_id, source, section, text, lang, embedding, embedding_model, embedding_dimensions, version)
                        VALUES (%s, NULL, %s, %s, %s, %s, %s, %s::vector, %s, %s, 1)
                        ON CONFLICT (chunk_id) DO UPDATE SET
                            text = EXCLUDED.text,
                            embedding = EXCLUDED.embedding,
                            embedding_model = EXCLUDED.embedding_model,
                            embedding_dimensions = EXCLUDED.embedding_dimensions,
                            version = knowledge_vectors.version + 1,
                            updated_at = NOW()
                        """,
                        (cid, eq_id, chunk["source"], chunk["section"], chunk["text"], chunk.get("lang", "en"), _vec_literal(vec), model_id, dims),
                    )
            conn.commit()
        self.index_info = {
            "backend": "pgvector",
            "model_id": model_id,
            "dimensions": dims,
            "chunk_count": len(chunks),
        }
        known: set[str] = set()
        for c in chunks:
            known.update(_EXPLICIT_EQ_ID_RE.findall(c["text"].upper()))
        self._known_corpus_ids = known

    def check_ready(self) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS cnt FROM knowledge_vectors")
                row = cur.fetchone()
                return bool(row and int(row["cnt"] or 0) > 0)

    def search(
        self,
        query: str,
        lang: Optional[str] = None,
        top_k: int = 4,
        mode: str = "hybrid",
        alpha: float = 0.85,
    ) -> list[dict[str, Any]]:
        analysis = analyze_query(query)
        q_norm = analysis["normalized_query"]
        q_vecs, _ = embed_texts_with_info([q_norm], task_type="RETRIEVAL_QUERY")
        q_vec = q_vecs[0]
        expected_dims = int(self.index_info.get("dimensions") or q_vec.shape[0])
        if int(q_vec.shape[0]) != expected_dims:
            raise ValueError(
                f"Query embedding dimension {q_vec.shape[0]} does not match pgvector index dimension {expected_dims}."
            )

        vec_lit = _vec_literal(q_vec)
        q_upper = q_norm.upper()
        explicit_ids = set(analysis["explicit_eq_ids"])
        if explicit_ids and self._known_corpus_ids and explicit_ids.isdisjoint(self._known_corpus_ids):
            return []

        alarm_codes = analysis["alarm_codes"]
        ticket_ids = analysis["ticket_handover_ids"]
        negated_terms = analysis["negated_terms"]
        positive_terms = analysis["positive_terms"]
        fts_query = " ".join(positive_terms) if positive_terms else q_norm

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        chunk_id,
                        source,
                        section,
                        text,
                        lang,
                        (1.0 - (embedding <=> %s::vector)) AS vec_score,
                        ts_rank_cd(to_tsvector('simple', text), plainto_tsquery('simple', %s)) AS fts_score
                    FROM knowledge_vectors
                    WHERE embedding_dimensions = %s
                    ORDER BY (1.0 - (embedding <=> %s::vector)) DESC
                    LIMIT 30
                    """,
                    (vec_lit, fts_query, expected_dims, vec_lit),
                )
                rows = cur.fetchall()

        scored: list[tuple[float, dict[str, Any]]] = []
        for r in rows:
            vec_s = max(0.0, float(r["vec_score"] or 0.0))
            fts_raw = max(0.0, float(r["fts_score"] or 0.0))
            fts_s = fts_raw / (1.0 + fts_raw)
            if mode == "embedding":
                score = vec_s
            elif mode == "bm25":
                score = fts_s
            else:
                score = float(alpha) * vec_s + (1.0 - float(alpha)) * fts_s

            text_upper = str(r["text"]).upper()
            text_lower = str(r["text"]).lower()
            for eq_id in explicit_ids:
                if eq_id in text_upper:
                    score += 0.12
            if alarm_codes and any(re.search(rf"(?<![A-Z0-9]){re.escape(c)}(?![A-Z0-9])", text_upper) for c in alarm_codes):
                score += 0.14
            if ticket_ids and any(tid in text_upper or tid == str(r["section"]).upper() for tid in ticket_ids):
                score += 0.16
            if lang and r["lang"] == lang:
                score += 0.04
            if negated_terms and not positive_terms:
                if any(term in text_lower for term in negated_terms):
                    score -= 0.08
            scored.append((min(1.0, max(0.0, score)), r))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            {
                "source": r["source"],
                "section": r["section"],
                "text": r["text"],
                "lang": r["lang"],
                "score": round(float(s), 4),
            }
            for s, r in scored[:top_k]
        ]

    def add_entry(
        self,
        entry_id: str,
        equipment_id: str,
        symptom: str,
        cause: str,
        fix: str,
        source_handover_id: str,
    ) -> dict[str, Any]:
        text = (
            f"Resolved Entry {entry_id} for {equipment_id} (from {source_handover_id}): "
            f"Symptom: {symptom}. Root cause: {cause}. Verified fix: {fix}."
        )
        vecs, info = embed_texts_with_info([text], task_type="RETRIEVAL_DOCUMENT")
        vec = vecs[0]
        dims = int(vec.shape[0])
        model_id = str(info.get("model_id", "local_hash_256"))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO knowledge_vectors
                    (chunk_id, entry_id, equipment_id, source, section, text, lang, embedding, embedding_model, embedding_dimensions, version)
                    VALUES (%s, %s, %s, 'knowledge_entries', %s, %s, 'en', %s::vector, %s, %s, 1)
                    ON CONFLICT (chunk_id) DO UPDATE SET
                        text = EXCLUDED.text,
                        embedding = EXCLUDED.embedding,
                        embedding_model = EXCLUDED.embedding_model,
                        embedding_dimensions = EXCLUDED.embedding_dimensions,
                        version = knowledge_vectors.version + 1,
                        updated_at = NOW()
                    """,
                    (entry_id, entry_id, equipment_id.upper(), entry_id, text, _vec_literal(vec), model_id, dims),
                )
            conn.commit()
        self._known_corpus_ids.add(equipment_id.upper())
        return {"source": "knowledge_entries", "section": entry_id, "text": text, "lang": "en"}

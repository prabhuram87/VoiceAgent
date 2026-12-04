"""Vector search interface and local cosine-similarity implementation."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

import numpy as np

from backend.app.config import get_settings
from backend.app.rag.glossary import NEGATION_TOKENS, GlossaryResolver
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
    "soodu aagiduchu": "overheating hot temperature",
    "soodu": "overheating hot",
    "kammi ah irukku": "low",
    "enna check pannanum": "what to check",
    "kaise kare": "how to",
    "kaise set kare": "how to adjust",
    "ek taraf khisak raha": "drifting one side",
    "khisak raha": "drifting",
    "dull ah varuthu": "faint dull",
    "dhundla": "faint blurry dull",
    "pichle": "past previous",
    "chipak raha": "sticking",
    "chipak rahi": "sticking",
    "jal gaya": "scorched burnt",
    "sound jaasthi": "high noise vibration",
    "shake aaguthu": "vibration shaking loose",
    "dhila": "loose",
    "jam aaguthu": "jammed",
    "atak gaya": "jammed stalled",
    "band ho gaya": "stopped tripped",
    "trip ho raha": "tripping thermal trip",
    "galat reading": "wrong reading zero drift",
    "edukka maatenguthu": "fails to pick vacuum",
    "detect nahi ho raha": "not detecting gap sensor",
    "crooked ah ottuthu": "skew crooked",
    "kya fix": "root cause fix",
    "enna fix": "root cause fix",
    "sollunga": "briefing procedure",
    "kharab": "faulty damaged",
    "karab": "faulty damaged",
    "toot gaya": "broken damaged",
    "leak ho raha": "air leak",
    "loto": "lockout tagout safety",
    "tag out": "lockout tagout",
    "suraksha": "safety",
    "paathukaappu": "safety",
}

_CLAUSE_SPLIT_RE = re.compile(r"[,;]+|\b(?:but|lekin|aana|par)\b", re.IGNORECASE)
_STOPWORDS_FOR_NEG = frozenset(
    {
        "hai",
        "hain",
        "ho",
        "raha",
        "rahi",
        "tha",
        "thi",
        "ah",
        "la",
        "le",
        "lo",
        "ka",
        "ki",
        "ke",
        "ko",
        "me",
        "mein",
        "pe",
        "se",
        "irukku",
        "aaguthu",
        "is",
        "are",
        "was",
        "were",
        "do",
        "does",
        "did",
        "karo",
        "kya",
        "enna",
    }
)
_ALARM_CODE_RE = re.compile(r"\b(E\d{2,4}|ALM-?\d+|ALARM\s+\d+)\b", re.IGNORECASE)
_EXPLICIT_EQ_ID_RE = re.compile(r"\b([A-Z]{2,4}-L\d+-\d{3}|INVALID-[A-Z0-9-]+)\b")
_TICKET_HANDOVER_RE = re.compile(r"\b((?:TKT|HND)-\d+)\b", re.IGNORECASE)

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


def analyze_query(query: str) -> dict[str, Any]:
    """Analyze query for negations, vernacular expansions, equipment IDs, and alarm codes."""
    clauses = _CLAUSE_SPLIT_RE.split(query)
    negated_terms: list[str] = []
    negated_tokens_found: list[str] = []
    positive_terms: list[str] = []
    extras: list[str] = []

    for clause in clauses:
        clause_lower = clause.lower().strip()
        if not clause_lower:
            continue
        tokens = re.findall(r"[a-z0-9-]+", clause_lower)
        neg_indices = [i for i, tok in enumerate(tokens) if tok in NEGATION_TOKENS]
        if neg_indices:
            for ni in neg_indices:
                negated_tokens_found.append(tokens[ni])
                # Look behind (Hinglish/Tanglish post-verbal negation) and ahead (English pre-verbal)
                window_indices = list(range(max(0, ni - 2), ni)) + list(
                    range(ni + 1, min(len(tokens), ni + 3))
                )
                for wi in window_indices:
                    cand = tokens[wi]
                    if (
                        cand not in NEGATION_TOKENS
                        and cand not in _STOPWORDS_FOR_NEG
                        and len(cand) >= 3
                        and not _EXPLICIT_EQ_ID_RE.match(cand.upper())
                    ):
                        if cand not in negated_terms:
                            negated_terms.append(cand)
        else:
            for tok in tokens:
                if tok not in _STOPWORDS_FOR_NEG and len(tok) >= 3:
                    positive_terms.append(tok)
            for phrase, english in _PHRASE_EXPANSIONS.items():
                if phrase in clause_lower:
                    extras.append(english)

    resolved = _get_glossary().resolve(query)
    eq_id = resolved.get("equipment_id")
    if eq_id and eq_id not in query.upper():
        candidates = resolved.get("candidates") or []
        name = candidates[0].get("name", "") if candidates else ""
        extras.append(f"{eq_id} {name}".strip())

    normalized = query if not extras else f"{query} {' '.join(dict.fromkeys(extras))}"
    q_upper = normalized.upper()
    alarm_codes: list[str] = []
    for m in _ALARM_CODE_RE.findall(q_upper):
        code = m.strip()
        alarm_codes.append(code)
        if code.startswith("ALARM "):
            num = code.split()[-1]
            alarm_codes.extend([num, f"ALM-{num}"])

    return {
        "normalized_query": normalized,
        "negated_tokens": list(dict.fromkeys(negated_tokens_found)),
        "negated_terms": negated_terms,
        "positive_terms": list(dict.fromkeys(positive_terms)),
        "alarm_codes": list(dict.fromkeys(alarm_codes)),
        "explicit_eq_ids": list(dict.fromkeys(_EXPLICIT_EQ_ID_RE.findall(q_upper))),
        "ticket_handover_ids": list(dict.fromkeys(_TICKET_HANDOVER_RE.findall(q_upper))),
        "resolved_equipment_id": eq_id,
    }


def normalize_query(query: str) -> str:
    """Expand Hinglish/Tanglish maintenance phrases and slang equipment names non-destructively."""
    return analyze_query(query)["normalized_query"]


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


_FTS_STOPWORDS = frozenset(
    {
        "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
        "of", "for", "to", "in", "on", "at", "by", "with", "from", "and", "or",
        "what", "which", "who", "how", "when", "where", "why", "can", "we", "do",
        "does", "did", "if", "it", "its", "this", "that", "my", "our", "your",
        "ka", "ki", "ke", "ko", "me", "mein", "pe", "par", "se", "hai", "hain",
        "ho", "raha", "rahi", "tha", "thi", "kya", "aur", "la", "le", "lo",
        "ah", "irukku", "enna", "aaguthu",
    }
)


class SQLiteFTS5Index:
    """Complementary in-memory SQLite FTS5/BM25 lexical index over loaded chunks."""

    def __init__(self) -> None:
        self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        self._conn.execute(
            "CREATE VIRTUAL TABLE chunks_fts USING fts5(idx UNINDEXED, text, tokenize='unicode61')"
        )
        self._size = 0

    def rebuild(self, meta: list[dict[str, Any]]) -> None:
        self._conn.execute("DELETE FROM chunks_fts")
        if meta:
            self._conn.executemany(
                "INSERT INTO chunks_fts(idx, text) VALUES (?, ?)",
                [(i, item["text"]) for i, item in enumerate(meta)],
            )
        self._conn.commit()
        self._size = len(meta)

    def add(self, idx: int, text: str) -> None:
        self._conn.execute("INSERT INTO chunks_fts(idx, text) VALUES (?, ?)", (idx, text))
        self._conn.commit()
        self._size = max(self._size, idx + 1)

    def score_all(self, query: str) -> np.ndarray:
        scores = np.zeros(self._size, dtype=np.float32)
        if self._size == 0:
            return scores
        raw_tokens = list(dict.fromkeys(re.findall(r"[a-z0-9]+", query.lower())))
        tokens = [t for t in raw_tokens if t not in _FTS_STOPWORDS and len(t) >= 2]
        if not tokens:
            tokens = raw_tokens
        if not tokens:
            return scores
        fts_query = " OR ".join(f'"{tok}"' for tok in tokens)
        try:
            rows = self._conn.execute(
                "SELECT idx, bm25(chunks_fts) AS rank FROM chunks_fts WHERE chunks_fts MATCH ?",
                (fts_query,),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            logger.warning("FTS5 query failed (%s); returning zero BM25 scores.", exc)
            return scores
        for row_idx, bm25_val in rows:
            idx = int(row_idx)
            if 0 <= idx < self._size:
                raw = max(0.0, -float(bm25_val))
                scores[idx] = raw / (4.0 + raw)
        return scores


class LocalKnowledgeSearch:
    """In-memory + persisted numpy cosine search backend with complementary FTS5/BM25."""

    def __init__(self, embeddings_path: Optional[Path] = None) -> None:
        settings = get_settings()
        self.emb_path = embeddings_path or settings.resolve_path(settings.embeddings_path)
        self.meta_path = self.emb_path.with_suffix(".json")
        self.info_path = info_path_for(self.emb_path)
        self.meta: list[dict[str, Any]] = []
        self.vectors: np.ndarray = np.zeros((0, 256), dtype=np.float32)
        self.index_info: dict[str, Any] = {}
        self._fts_index = SQLiteFTS5Index()
        self._known_corpus_ids: set[str] = set()
        self._query_vec_cache: dict[tuple[str, str], np.ndarray] = {}
        self._load_or_build()
        self._refresh_aux_indexes()

    def _refresh_aux_indexes(self) -> None:
        self._fts_index.rebuild(self.meta)
        known: set[str] = set()
        for item in self.meta:
            known.update(_EXPLICIT_EQ_ID_RE.findall(item.get("text", "").upper()))
        self._known_corpus_ids = known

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

    def _embed_scores(self, q_norm: str) -> np.ndarray:
        cache_key = (str(self.index_info.get("model_id", "")), q_norm)
        cached = self._query_vec_cache.get(cache_key)
        if cached is not None and cached.shape[0] == self.vectors.shape[1]:
            return self.vectors @ cached

        q_vecs, q_info = embed_texts_with_info([q_norm], task_type="RETRIEVAL_QUERY")
        q_vec = q_vecs[0]
        if q_vec.shape[0] != self.vectors.shape[1]:
            if (
                self.index_info.get("backend") in ("vertex_gemini_embedding", "gemini_api_embedding")
                and q_info.get("backend") == "local_hash_fallback"
            ):
                # Do not clobber a persisted Vertex AI index when querying offline
                temp_vecs = _local_hash_embed([item["text"] for item in self.meta])
                return temp_vecs @ q_vec
            # Dimension mismatch (e.g., upgraded model); rebuild index cleanly
            self._rebuild()
            self._refresh_aux_indexes()
            q_vec = embed_texts([q_norm], task_type="RETRIEVAL_QUERY")[0]
            return self.vectors @ q_vec
        if len(self._query_vec_cache) >= 256:
            self._query_vec_cache.pop(next(iter(self._query_vec_cache)))
        self._query_vec_cache[cache_key] = q_vec
        return self.vectors @ q_vec

    def search(
        self,
        query: str,
        lang: Optional[str] = None,
        top_k: int = 4,
        mode: str = "hybrid",
        alpha: float = 0.85,
    ) -> list[dict[str, Any]]:
        if len(self.meta) == 0:
            return []
        analysis = analyze_query(query)
        q_norm = analysis["normalized_query"]

        if mode == "bm25":
            base_scores = self._fts_index.score_all(q_norm)
        elif mode == "embedding":
            base_scores = self._embed_scores(q_norm)
        elif mode == "hybrid":
            embed_scores = self._embed_scores(q_norm)
            bm25_scores = self._fts_index.score_all(q_norm)
            base_scores = alpha * embed_scores + (1.0 - alpha) * bm25_scores
        else:
            raise ValueError(f"Unsupported search mode: {mode}")

        q_lower = query.lower()
        q_upper = q_norm.upper()
        wants_manual = any(hint in q_lower for hint in _MANUAL_HINTS)
        wants_ticket = any(hint in q_lower for hint in _TICKET_HINTS) or "TKT-" in q_upper

        explicit_eq_ids: list[str] = analysis["explicit_eq_ids"]
        has_unknown_eq_id = bool(
            explicit_eq_ids
            and not any(eid in self._known_corpus_ids for eid in explicit_eq_ids)
        )
        alarm_codes: list[str] = analysis["alarm_codes"]
        tkt_hnd_ids: list[str] = analysis["ticket_handover_ids"]
        negated_terms: list[str] = analysis["negated_terms"]
        positive_terms: list[str] = analysis["positive_terms"]

        boosted = base_scores.copy()
        id_tokens = [tok.strip("?,.:;()[]") for tok in q_upper.split() if "-" in tok]
        for idx, item in enumerate(self.meta):
            text_upper = item["text"].upper()
            text_lower = item["text"].lower()
            section_upper = item.get("section", "").upper()

            if has_unknown_eq_id:
                boosted[idx] -= 0.25
                continue

            matches_id = any(tok in text_upper for tok in id_tokens)
            if matches_id:
                boosted[idx] += 0.08

            # Exact alarm code or ticket/handover ID boost
            matches_alarm = any(
                re.search(rf"\b{re.escape(code)}\b", text_upper) for code in alarm_codes
            )
            matches_tkt_hnd = any(
                tid == section_upper or tid in text_upper for tid in tkt_hnd_ids
            )
            if matches_alarm or matches_tkt_hnd:
                boosted[idx] += 0.14

            if wants_manual and item["source"].endswith(".md") and (not id_tokens or matches_id):
                boosted[idx] += 0.06
            elif wants_ticket and not wants_manual and item["source"] == "tickets.jsonl":
                boosted[idx] += 0.06

            # Negation-aware adjustment: down-weight chunks that match negated symptom
            # while missing active positive symptoms (never penalize safety policy docs).
            if negated_terms and positive_terms and item["source"] != "SAF-01.md":
                if "never" not in text_lower and "must never" not in text_lower:
                    hits_neg = any(nt in text_lower for nt in negated_terms)
                    hits_pos = any(pt in text_lower for pt in positive_terms)
                    if hits_neg and not hits_pos:
                        boosted[idx] -= 0.08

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
            self._fts_index.add(len(self.meta) - 1, text)
            self._known_corpus_ids.update(_EXPLICIT_EQ_ID_RE.findall(text.upper()))

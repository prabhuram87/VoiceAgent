"""Document chunking and multilingual embedding ingestion."""

from __future__ import annotations

try:
    import fcntl
except ImportError:
    fcntl = None
import hashlib
import json
import logging
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

import numpy as np

from backend.app.config import ROOT_DIR, get_settings

logger = logging.getLogger("shiftvoice.rag.ingest")

DATA_DIR = ROOT_DIR / "data"
EMBED_BATCH_SIZE = 100


def info_path_for(embeddings_path: Path) -> Path:
    """Return the index metadata file path paired with an embeddings .npz file."""
    return embeddings_path.with_name(f"{embeddings_path.stem}_info.json")


def lock_path_for(embeddings_path: Path) -> Path:
    """Return the advisory file-lock path paired with an embeddings .npz file."""
    return Path(f"{embeddings_path}.lock")



@contextmanager
def index_file_lock(embeddings_path: Path, shared: bool = False) -> Iterator[None]:
    """Acquire an advisory fcntl.flock around index reads/writes (no-op on Windows)."""
    embeddings_path.parent.mkdir(parents=True, exist_ok=True)
    if fcntl is None:
        yield
        return
    lock_path = lock_path_for(embeddings_path)
    mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), mode)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _atomic_write_json(target_path: Path, payload: Any) -> None:
    """Atomically write JSON to target_path via a same-directory temp file + os.replace."""
    fd, tmp_str = tempfile.mkstemp(
        prefix=f".{target_path.stem}.",
        suffix=".tmp.json",
        dir=str(target_path.parent),
    )
    tmp_path = Path(tmp_str)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(payload, indent=2, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def save_index_atomic(
    emb_path: Path,
    meta: list[dict[str, Any]],
    vectors: np.ndarray,
    info: dict[str, Any],
) -> None:
    """Atomically persist embeddings.npz, embeddings.json, and embeddings_info.json."""
    emb_path.parent.mkdir(parents=True, exist_ok=True)
    meta_path = emb_path.with_suffix(".json")
    info_path = info_path_for(emb_path)

    tmp_emb_fd, tmp_emb_str = tempfile.mkstemp(
        prefix=f".{emb_path.stem}.",
        suffix=".tmp.npz",
        dir=str(emb_path.parent),
    )
    os.close(tmp_emb_fd)
    tmp_emb_path = Path(tmp_emb_str)
    try:
        np.savez_compressed(str(tmp_emb_path), vectors=vectors)
        os.replace(tmp_emb_path, emb_path)
    except Exception:
        tmp_emb_path.unlink(missing_ok=True)
        raise

    _atomic_write_json(meta_path, meta)
    _atomic_write_json(info_path, info)


@dataclass
class KnowledgeChunk:
    id: str
    source: str
    section: str
    text: str
    lang: str = "en"


def _local_hash_embed(texts: list[str], dim: int = 256) -> np.ndarray:
    """Deterministic lightweight char-ngram + word fallback embedder for offline mode."""
    vecs = np.zeros((len(texts), dim), dtype=np.float32)
    for row_idx, text in enumerate(texts):
        cleaned = re.sub(r"[^a-z0-9\u0900-\u097f\u0b80-\u0bff\s-]", " ", text.lower())
        tokens = cleaned.split()
        features: list[str] = list(tokens)
        for tok in tokens:
            if len(tok) >= 3:
                for i in range(len(tok) - 2):
                    features.append(tok[i : i + 3])
        for feat in features:
            h = int(hashlib.md5(feat.encode("utf-8")).hexdigest()[:8], 16)
            vecs[row_idx, h % dim] += 1.0
        norm = np.linalg.norm(vecs[row_idx])
        if norm > 0:
            vecs[row_idx] /= norm
    return vecs


def embed_texts_with_info(
    texts: list[str],
    task_type: str = "RETRIEVAL_DOCUMENT",
) -> tuple[np.ndarray, dict[str, Any]]:
    """Embed texts using Vertex AI / Gemini embedding model and return vectors + index metadata."""
    settings = get_settings()
    use_api = bool(
        (settings.google_genai_use_vertexai and settings.google_cloud_project)
        or settings.gemini_api_key
    )
    if not texts:
        dim = 3072 if use_api else 256
        return np.zeros((0, dim), dtype=np.float32), {
            "model_id": settings.embedding_model if use_api else "local_hash_256",
            "dimensions": dim,
            "backend": "vertex_gemini_embedding" if use_api else "local_hash_fallback",
        }

    if use_api:
        try:
            from google import genai
            from google.genai import types

            client = (
                genai.Client(
                    vertexai=True,
                    project=settings.google_cloud_project,
                    location=settings.google_cloud_location,
                )
                if settings.google_genai_use_vertexai
                else genai.Client(api_key=settings.gemini_api_key)
            )
            all_vecs: list[list[float]] = []
            for start in range(0, len(texts), EMBED_BATCH_SIZE):
                batch = texts[start : start + EMBED_BATCH_SIZE]
                res = client.models.embed_content(
                    model=settings.embedding_model,
                    contents=batch,
                    config=types.EmbedContentConfig(task_type=task_type),
                )
                all_vecs.extend(e.values for e in res.embeddings)
            arr = np.array(all_vecs, dtype=np.float32)
            norms = np.linalg.norm(arr, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            backend = (
                "vertex_gemini_embedding"
                if settings.google_genai_use_vertexai
                else "gemini_api_embedding"
            )
            return arr / norms, {
                "model_id": settings.embedding_model,
                "dimensions": int(arr.shape[1]),
                "backend": backend,
            }
        except Exception as exc:
            if settings.require_vertex_embeddings:
                raise RuntimeError(
                    f"Vertex AI embeddings required (REQUIRE_VERTEX_EMBEDDINGS=true), "
                    f"but embedding API call failed: {exc}"
                ) from exc
            logger.warning("Embedding API unavailable (%s); using local fallback embedder.", exc)
    elif settings.require_vertex_embeddings:
        raise RuntimeError(
            "Vertex AI embeddings required (REQUIRE_VERTEX_EMBEDDINGS=true), "
            "but Google Cloud project / Gemini API key is not configured."
        )

    vecs = _local_hash_embed(texts)
    return vecs, {
        "model_id": "local_hash_256",
        "dimensions": int(vecs.shape[1]),
        "backend": "local_hash_fallback",
    }


def embed_texts(texts: list[str], task_type: str = "RETRIEVAL_DOCUMENT") -> np.ndarray:
    """Embed texts using Vertex AI / Gemini embedding model, with optional offline fallback."""
    vecs, _ = embed_texts_with_info(texts, task_type=task_type)
    return vecs


def load_all_chunks(data_dir: Optional[Path] = None) -> list[KnowledgeChunk]:
    """Chunk manuals by section, tickets, and handovers into KnowledgeChunks."""
    d = data_dir or DATA_DIR
    chunks: list[KnowledgeChunk] = []

    # 1. Manuals
    manuals_dir = d / "manuals"
    if manuals_dir.exists():
        for md_file in sorted(manuals_dir.glob("*.md")):
            content = md_file.read_text(encoding="utf-8")
            title_match = re.search(r"(?m)^#\s+(.+)$", content)
            doc_title = title_match.group(1).strip() if title_match else md_file.stem
            eq_ids = sorted(set(re.findall(r"\b[A-Z]{2,4}-L\d+-\d+\b", content)))
            prefix = f"[{doc_title}" + (f" | {', '.join(eq_ids)}" if eq_ids else "") + "]"
            sections = re.split(r"(?m)^##\s+", content)
            for sec in sections:
                sec = sec.strip()
                if not sec or sec.startswith("# "):
                    continue
                lines = sec.splitlines()
                header = lines[0].strip()
                sec_id = header.split()[0] if header else "S1"
                body = "\n".join(lines[1:]).strip()
                chunks.append(
                    KnowledgeChunk(
                        id=f"{md_file.stem}#{sec_id}",
                        source=md_file.name,
                        section=sec_id,
                        text=f"{prefix} {header}: {body}",
                        lang="en",
                    )
                )

    # 2. Tickets
    tickets_file = d / "tickets.jsonl"
    if tickets_file.exists():
        for line in tickets_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            t = json.loads(line)
            chunks.append(
                KnowledgeChunk(
                    id=f"tickets#{t['id']}",
                    source="tickets.jsonl",
                    section=t["id"],
                    text=f"[{t['equipment_id']}] Symptom: {t['symptom']} | Cause: {t['root_cause']} | Fix: {t['fix']}",
                    lang=t.get("lang", "en"),
                )
            )

    # 3. Handovers
    handovers_file = d / "handovers.jsonl"
    if handovers_file.exists():
        for line in handovers_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            h = json.loads(line)
            chunks.append(
                KnowledgeChunk(
                    id=f"handovers#{h['id']}",
                    source="handovers.jsonl",
                    section=h["id"],
                    text=f"[{h['equipment_id']}] Issue: {h['issue']} | Action: {h['action_taken']} | Risk: {h['open_risk']}",
                    lang="en",
                )
            )

    return chunks


def _build_index_unlocked(
    data_dir: Optional[Path] = None,
    embeddings_path: Optional[Path] = None,
) -> tuple[list[dict[str, Any]], np.ndarray]:
    """Build and atomically persist the vector index without acquiring the file lock."""
    settings = get_settings()
    emb_path = embeddings_path or settings.resolve_path(settings.embeddings_path)
    emb_path.parent.mkdir(parents=True, exist_ok=True)

    chunks = load_all_chunks(data_dir)
    texts = [c.text for c in chunks]
    vectors, info = embed_texts_with_info(texts, task_type="RETRIEVAL_DOCUMENT")
    meta = [
        {"id": c.id, "source": c.source, "section": c.section, "text": c.text, "lang": c.lang}
        for c in chunks
    ]
    info["generated_at"] = datetime.now(timezone.utc).isoformat()
    info["chunk_count"] = len(meta)
    save_index_atomic(emb_path, meta, vectors, info)
    logger.info(
        "Indexed %d knowledge chunks to %s (backend=%s, model=%s, dim=%s)",
        len(meta),
        emb_path,
        info["backend"],
        info["model_id"],
        info["dimensions"],
    )
    return meta, vectors


def build_index(
    data_dir: Optional[Path] = None,
    embeddings_path: Optional[Path] = None,
) -> tuple[list[dict[str, Any]], np.ndarray]:
    """Build and persist the vector index and its metadata under an advisory file lock."""
    settings = get_settings()
    emb_path = embeddings_path or settings.resolve_path(settings.embeddings_path)
    with index_file_lock(emb_path):
        return _build_index_unlocked(data_dir=data_dir, embeddings_path=emb_path)


if __name__ == "__main__":
    m, v = build_index()
    print(f"Indexed {len(m)} chunks, shape={v.shape}")

"""RAG quality, multilingual normalization, fallback control, and index integrity tests."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from backend.app.config import get_settings
from backend.app.rag.ingest import build_index, embed_texts_with_info, info_path_for
from backend.app.rag.search import LocalKnowledgeSearch, normalize_query
from backend.app.tools import search_knowledge as sk_mod


def _clear_settings_cache() -> None:
    get_settings.cache_clear()


def test_normalize_query_hinglish_tanglish_and_slang():
    q_hi = normalize_query("Parchi machine ka gap sensor calibrate kaise kare?")
    assert "LBL-L3-002" in q_hi
    assert "how to" in q_hi

    q_ta = normalize_query("SLR-L3-004 jaw la panni ottuthu, manual la enna solli irukku?")
    assert "SLR-L3-004" in q_ta
    assert "sticking" in q_ta
    assert "manual procedure" in q_ta

    # Ambiguous term ("sealer") should not force a single equipment ID
    q_ambig = normalize_query("sealer jaw issue")
    assert "SLR-L3-004" not in q_ambig
    assert "SLR-L3-005" not in q_ambig


def test_offline_index_metadata_and_citation_retrieval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "false")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("REQUIRE_VERTEX_EMBEDDINGS", "false")
    _clear_settings_cache()
    try:
        emb_path = tmp_path / "embeddings.npz"
        backend = LocalKnowledgeSearch(embeddings_path=emb_path)
        info_path = info_path_for(emb_path)
        assert info_path.exists()
        info = json.loads(info_path.read_text(encoding="utf-8"))
        assert info["backend"] == "local_hash_fallback"
        assert info["dimensions"] == 256
        assert info["chunk_count"] == len(backend.meta)
        assert "generated_at" in info

        # English manual citation
        res_en = backend.search("recalibrate optical gap sensor SEN-LBL-OPT", top_k=4)
        assert any(f"{r['source']}#{r['section']}" == "LBL-01.md#S3.2" for r in res_en)

        # Hinglish slang + manual citation
        res_hi = backend.search("Parchi machine gap sensor calibrate kaise kare?", top_k=4)
        assert any(f"{r['source']}#{r['section']}" == "LBL-01.md#S3.2" for r in res_hi)

        # Tanglish manual citation
        res_ta = backend.search("SLR-L3-004 jaw la panni ottuthu, manual la enna solli irukku?", top_k=4)
        assert any(r["source"] == "SLR-01.md" for r in res_ta)
    finally:
        _clear_settings_cache()


def test_low_confidence_refusal_on_unanswerable_query(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "false")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("REQUIRE_VERTEX_EMBEDDINGS", "false")
    _clear_settings_cache()
    old_backend = sk_mod._search_backend
    try:
        emb_path = tmp_path / "embeddings.npz"
        sk_mod._search_backend = LocalKnowledgeSearch(embeddings_path=emb_path)
        res = sk_mod.search_knowledge("Canteen la innaiku lunch menu enna?")
        assert res["found"] is False
        assert res["passages"] == []
        assert res["top_score"] < res["min_score"]
    finally:
        sk_mod._search_backend = old_backend
        _clear_settings_cache()


def test_add_entry_immediate_retrieval_and_metadata_update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "false")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("REQUIRE_VERTEX_EMBEDDINGS", "false")
    _clear_settings_cache()
    try:
        emb_path = tmp_path / "embeddings.npz"
        backend = LocalKnowledgeSearch(embeddings_path=emb_path)
        initial_count = len(backend.meta)

        backend.add_entry(
            entry_id="KB-TEST-99",
            equipment_id="CHK-L3-007",
            symptom="Checkweigher oscillating +/-15g on 500g pack",
            cause="Loose conveyor belt tensioner bracket",
            fix="Torqued bracket bolts and re-zeroed load cell LC-5KG-01",
            source_handover_id="HND-TEST-99",
        )
        assert len(backend.meta) == initial_count + 1
        info = json.loads(info_path_for(emb_path).read_text(encoding="utf-8"))
        assert info["chunk_count"] == initial_count + 1

        hits = backend.search("Checkweigher oscillating bracket bolts LC-5KG-01", top_k=4)
        assert any(h["section"] == "KB-TEST-99" and h["source"] == "knowledge_base" for h in hits)
    finally:
        _clear_settings_cache()


def test_require_vertex_embeddings_fails_clearly_when_unconfigured(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "false")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("REQUIRE_VERTEX_EMBEDDINGS", "true")
    _clear_settings_cache()
    try:
        with pytest.raises(RuntimeError, match="REQUIRE_VERTEX_EMBEDDINGS=true"):
            embed_texts_with_info(["test query"], task_type="RETRIEVAL_QUERY")
    finally:
        _clear_settings_cache()


def test_require_vertex_embeddings_fails_clearly_on_api_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "dummy-project")
    monkeypatch.setenv("REQUIRE_VERTEX_EMBEDDINGS", "true")
    _clear_settings_cache()

    import google.genai as genai

    def _boom(*args, **kwargs):
        raise ConnectionError("Simulated Vertex AI outage")

    monkeypatch.setattr(genai, "Client", _boom)
    try:
        with pytest.raises(RuntimeError, match="embedding API call failed"):
            build_index(embeddings_path=tmp_path / "embeddings.npz")
    finally:
        _clear_settings_cache()


def test_stale_or_incompatible_index_detection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "false")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("REQUIRE_VERTEX_EMBEDDINGS", "false")
    _clear_settings_cache()
    try:
        emb_path = tmp_path / "embeddings.npz"
        backend = LocalKnowledgeSearch(embeddings_path=emb_path)
        assert backend.index_info["backend"] == "local_hash_fallback"

        # 1. Corrupt dimensions in info file -> should rebuild
        info_path = info_path_for(emb_path)
        info = json.loads(info_path.read_text(encoding="utf-8"))
        info["dimensions"] = 9999
        info_path.write_text(json.dumps(info), encoding="utf-8")

        rebuilt = LocalKnowledgeSearch(embeddings_path=emb_path)
        assert rebuilt.index_info["dimensions"] == 256

        # 2. Local hash index + require_vertex_embeddings=True -> incompatible, raises RuntimeError
        monkeypatch.setenv("REQUIRE_VERTEX_EMBEDDINGS", "true")
        _clear_settings_cache()
        with pytest.raises(RuntimeError, match="REQUIRE_VERTEX_EMBEDDINGS=true"):
            LocalKnowledgeSearch(embeddings_path=emb_path)
    finally:
        _clear_settings_cache()


@pytest.mark.vertex_integration
def test_persisted_repo_index_is_real_vertex_gemini_embedding():
    """Verify the persisted data/embeddings.npz uses real 3072-dim gemini-embedding-001 when available."""
    import os

    if os.getenv("CI") == "true":
        pytest.skip("Skipped in CI: Vertex AI integration test requires authenticated Vertex credentials and persisted index.")

    settings = get_settings()
    emb_path = settings.resolve_path(settings.embeddings_path)
    info_path = info_path_for(emb_path)
    if not emb_path.exists() or not info_path.exists():
        pytest.skip("Skipped: persisted embeddings index not present (Vertex AI integration not verified).")

    vecs = np.load(str(emb_path))["vectors"]
    info = json.loads(info_path.read_text(encoding="utf-8"))
    if info.get("backend") == "local_hash_fallback":
        pytest.skip("Skipped: persisted index uses local_hash_fallback, not Vertex AI embeddings (Vertex AI integration not verified).")

    assert info["backend"] == "vertex_gemini_embedding"
    assert info["model_id"] == "gemini-embedding-001"
    assert info["dimensions"] == 3072
    assert vecs.shape == (info["chunk_count"], 3072)

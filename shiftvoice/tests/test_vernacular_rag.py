"""Unit tests for vernacular RAG query normalization, negation handling, FTS5/BM25, and hybrid search."""

from pathlib import Path

from backend.app.rag.glossary import GlossaryResolver
from backend.app.rag.search import LocalKnowledgeSearch, analyze_query


def test_negation_preserved_and_excluded_from_positive_expansion():
    info = analyze_query("coolant low nahi hai, PMP-L3-011 vacuum kammi ah irukku")
    assert "nahi" in info["negated_tokens"]
    assert "coolant" in info["negated_terms"]
    assert "coolant" not in info["positive_terms"]
    assert "PMP-L3-011" in info["explicit_eq_ids"]


def test_bm25_and_hybrid_modes_return_cited_passages(tmp_path: Path):
    search = LocalKnowledgeSearch(embeddings_path=tmp_path / "emb.npz")
    bm25_hits = search.search("E04 pressure fault COD-L3-008", mode="bm25", top_k=3)
    assert len(bm25_hits) >= 1
    assert bm25_hits[0]["source"] == "tickets.jsonl"
    assert bm25_hits[0]["section"] == "TKT-116"

    hybrid_hits = search.search("MTR-L3-014 vibration limit torque spec", mode="hybrid", top_k=3)
    assert len(hybrid_hits) >= 1
    assert any(h["source"] == "MTR-01.md" and h["section"] == "S1.2" for h in hybrid_hits)


def test_glossary_resolves_hinglish_tanglish_and_ambiguous_terms():
    g = GlossaryResolver()
    assert g.resolve("dabba sealer")["equipment_id"] == "SLR-L3-004"
    assert g.resolve("mudal motor")["equipment_id"] == "MTR-L3-014"
    amb = g.resolve("conveyor motor")
    assert amb["needs_confirmation"] is True
    assert len(amb["candidates"]) >= 2

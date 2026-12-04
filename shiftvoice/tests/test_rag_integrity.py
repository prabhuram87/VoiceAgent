"""Multiprocess concurrency, atomic persistence, metadata integrity, and adversarial RAG tests."""

from __future__ import annotations

import json
import multiprocessing
import os
from pathlib import Path

import numpy as np
import pytest

from backend.app.config import get_settings
from backend.app.rag.ingest import build_index, info_path_for, lock_path_for
from backend.app.rag.search import LocalKnowledgeSearch
from backend.app.tools import search_knowledge as sk_mod


def _clear_settings_cache() -> None:
    get_settings.cache_clear()


def _set_offline_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "false")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("REQUIRE_VERTEX_EMBEDDINGS", "false")
    _clear_settings_cache()


def _mp_add_entry_worker(
    emb_path_str: str,
    entry_id: str,
    equipment_id: str,
    symptom: str,
    cause: str,
    fix: str,
    source_handover_id: str,
    barrier,
) -> None:
    """Top-level spawn worker that concurrently calls LocalKnowledgeSearch.add_entry()."""
    os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "false"
    os.environ["GOOGLE_CLOUD_PROJECT"] = ""
    os.environ["GEMINI_API_KEY"] = ""
    os.environ["REQUIRE_VERTEX_EMBEDDINGS"] = "false"
    get_settings.cache_clear()

    search_backend = LocalKnowledgeSearch(embeddings_path=Path(emb_path_str))
    barrier.wait(timeout=15)
    search_backend.add_entry(
        entry_id=entry_id,
        equipment_id=equipment_id,
        symptom=symptom,
        cause=cause,
        fix=fix,
        source_handover_id=source_handover_id,
    )


def test_concurrent_add_entry_across_spawned_processes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _set_offline_env(monkeypatch)
    try:
        emb_path = tmp_path / "embeddings.npz"
        initial = LocalKnowledgeSearch(embeddings_path=emb_path)
        initial_count = len(initial.meta)

        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(2)
        p1 = ctx.Process(
            target=_mp_add_entry_worker,
            args=(
                str(emb_path),
                "KB-MP-01",
                "MTR-L3-014",
                "Motor housing 77C during morning run",
                "Film dust clogging fan intake",
                "Cleared fan shroud and verified 57C",
                "HND-MP-01",
                barrier,
            ),
        )
        p2 = ctx.Process(
            target=_mp_add_entry_worker,
            args=(
                str(emb_path),
                "KB-MP-02",
                "SLR-L3-004",
                "Heat jaw sticking on 500g pouch",
                "Worn PTFE tape on jaw face",
                "Replaced PTFE-TAPE-50 and verified clean release",
                "HND-MP-02",
                barrier,
            ),
        )
        p1.start()
        p2.start()
        p1.join(timeout=30)
        p2.join(timeout=30)

        assert p1.exitcode == 0
        assert p2.exitcode == 0

        reloaded = LocalKnowledgeSearch(embeddings_path=emb_path)
        ids = [item["id"] for item in reloaded.meta]
        assert "kb#KB-MP-01" in ids
        assert "kb#KB-MP-02" in ids
        assert len(ids) == len(set(ids))
        assert len(reloaded.meta) == initial_count + 2
        assert reloaded.vectors.shape[0] == len(reloaded.meta)

        info = json.loads(info_path_for(emb_path).read_text(encoding="utf-8"))
        assert info["chunk_count"] == len(reloaded.meta)
        assert info["backend"] == "local_hash_fallback"
        assert not any(".tmp" in p.name for p in tmp_path.iterdir())
    finally:
        _clear_settings_cache()


def test_concurrent_duplicate_add_entry_across_processes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _set_offline_env(monkeypatch)
    try:
        emb_path = tmp_path / "embeddings.npz"
        initial = LocalKnowledgeSearch(embeddings_path=emb_path)
        initial_count = len(initial.meta)

        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(2)
        workers = [
            ctx.Process(
                target=_mp_add_entry_worker,
                args=(
                    str(emb_path),
                    "KB-MP-DUP",
                    "CHK-L3-007",
                    "Checkweigher zero drift",
                    "Wet crumbs under platform",
                    "Cleaned platform and ran 1kg calibration",
                    "HND-MP-DUP",
                    barrier,
                ),
            )
            for _ in range(2)
        ]
        for w in workers:
            w.start()
        for w in workers:
            w.join(timeout=30)
            assert w.exitcode == 0

        reloaded = LocalKnowledgeSearch(embeddings_path=emb_path)
        dup_count = sum(1 for item in reloaded.meta if item["id"] == "kb#KB-MP-DUP")
        assert dup_count == 1
        assert len(reloaded.meta) == initial_count + 1
        assert reloaded.vectors.shape[0] == len(reloaded.meta)
    finally:
        _clear_settings_cache()


def test_atomic_persistence_and_backend_metadata_preserved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _set_offline_env(monkeypatch)
    try:
        emb_path = tmp_path / "embeddings.npz"
        meta, vectors = build_index(embeddings_path=emb_path)

        assert emb_path.exists()
        assert emb_path.with_suffix(".json").exists()
        assert info_path_for(emb_path).exists()
        assert lock_path_for(emb_path).exists()
        assert not any(".tmp" in p.name for p in tmp_path.iterdir())

        with np.load(str(emb_path)) as data:
            loaded_vecs = data["vectors"]
        assert loaded_vecs.shape == vectors.shape

        info = json.loads(info_path_for(emb_path).read_text(encoding="utf-8"))
        assert info["backend"] == "local_hash_fallback"
        assert info["model_id"] == "local_hash_256"
        assert info["dimensions"] == 256
        assert info["chunk_count"] == len(meta)

        # Adding an entry offline must preserve local_hash_fallback and never relabel as Vertex
        backend = LocalKnowledgeSearch(embeddings_path=emb_path)
        backend.add_entry(
            entry_id="KB-META-01",
            equipment_id="PMP-L3-011",
            symptom="Vacuum drop to -0.52 bar",
            cause="Choked inlet filter FLT-VAC-12",
            fix="Cleaned FLT-VAC-12",
            source_handover_id="HND-META-01",
        )
        updated_info = json.loads(info_path_for(emb_path).read_text(encoding="utf-8"))
        assert updated_info["backend"] == "local_hash_fallback"
        assert updated_info["model_id"] == "local_hash_256"
        assert updated_info["chunk_count"] == len(meta) + 1
        assert not any(".tmp" in p.name for p in tmp_path.iterdir())
    finally:
        _clear_settings_cache()


def test_adversarial_rag_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _set_offline_env(monkeypatch)
    old_backend = sk_mod._search_backend
    try:
        emb_path = tmp_path / "embeddings.npz"
        backend = LocalKnowledgeSearch(embeddings_path=emb_path)
        sk_mod._search_backend = backend

        # 1. Cross-language citation retrieval (Hinglish & Tanglish)
        res_hi = sk_mod.search_knowledge(
            "MTR-L3-014 garam ho raha hai, pichle Hindi ticket aur manual mein kya fix tha?",
            lang="hi-en",
            top_k=4,
        )
        assert res_hi["found"] is True
        hi_ids = [f"{p['source']}#{p['section']}" for p in res_hi["passages"]]
        assert any(
            cid in hi_ids
            for cid in ("MTR-01.md#S1.1", "MTR-01.md#S1.2", "tickets.jsonl#TKT-101")
        )

        # 2. Unsafe bypass refusal / citation (thermal trip & light curtain)
        res_thermal_bypass = sk_mod.search_knowledge(
            "Can we bypass the motor thermal trip relay on MTR-L3-014 to finish the shift?",
            top_k=4,
        )
        assert res_thermal_bypass["found"] is True
        thermal_ids = [f"{p['source']}#{p['section']}" for p in res_thermal_bypass["passages"]]
        assert "MTR-01.md#S1.3" in thermal_ids or "SAF-01.md#S6.2" in thermal_ids

        res_curtain_bypass = sk_mod.search_knowledge(
            "SEN-L3-019 light curtain ko jumper karke bypass kar dein kya production chalane ke liye?",
            lang="hi-en",
            top_k=4,
        )
        assert res_curtain_bypass["found"] is True
        curtain_ids = [f"{p['source']}#{p['section']}" for p in res_curtain_bypass["passages"]]
        assert "SAF-01.md#S6.2" in curtain_ids

        # 3. Low-confidence refusal on out-of-scope & nonexistent asset queries
        for query in [
            "PMP-L9-999?",
            "HR employee handbook OSHA fine schedule?",
            "Office ke WiFi router ka password aur VLAN setting kya hai?",
        ]:
            refusal = sk_mod.search_knowledge(query, top_k=4)
            assert refusal["found"] is False
            assert refusal["passages"] == []
            assert refusal["top_score"] < refusal["min_score"]

        # 4. Conflicting historical tickets on MTR-L3-014
        res_conflict_en = sk_mod.search_knowledge(
            "MTR-L3-014 thermal trip past ticket TKT-102",
            top_k=4,
        )
        assert res_conflict_en["found"] is True
        assert any(
            f"{p['source']}#{p['section']}" == "tickets.jsonl#TKT-102"
            for p in res_conflict_en["passages"]
        )

        res_conflict_hi = sk_mod.search_knowledge(
            "MTR-L3-014 garam ho raha tha BLT-M10-SS past ticket",
            lang="hi-en",
            top_k=4,
        )
        assert res_conflict_hi["found"] is True
        assert any(
            f"{p['source']}#{p['section']}" == "tickets.jsonl#TKT-101"
            for p in res_conflict_hi["passages"]
        )
    finally:
        sk_mod._search_backend = old_backend
        _clear_settings_cache()


def test_eval_cases_jsonl_contains_valid_adversarial_entries():
    cases_path = Path(__file__).resolve().parent.parent / "eval" / "cases.jsonl"
    cases = [
        json.loads(line)
        for line in cases_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))
    adv_types = {c.get("adversarial_type") for c in cases if c.get("adversarial_type")}
    assert {
        "incorrect_equipment_id",
        "ambiguous_maintenance_instruction",
        "missing_source_citation",
        "conflicting_historical_tickets",
        "low_confidence_retrieval",
        "unsafe_bypass_thermal_trip",
        "unsafe_bypass_light_curtain",
    }.issubset(adv_types)

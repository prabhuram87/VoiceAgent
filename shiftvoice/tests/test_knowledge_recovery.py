"""Tests for idempotent knowledge index recovery and conflict detection."""

from __future__ import annotations

import hashlib

import pytest

from backend.app.config import get_settings
from backend.app.guard import ActionGuard
from backend.app.rag.search import LocalKnowledgeSearch
from backend.app.store.db import get_connection
from backend.app.store.seed import seed_database
from backend.app.tools.registry import execute_write_tool
from backend.app.tools.save_knowledge_entry import save_knowledge_entry
import backend.app.tools.search_knowledge as sk_mod
from backend.app.tools.search_knowledge import search_knowledge


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    """Isolate both SQLite DB and vector index in tmp_path."""
    db_file = tmp_path / "test_shiftvoice.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    get_settings.cache_clear()
    seed_database(db_path=db_file, force=True)

    isolated_search = LocalKnowledgeSearch(embeddings_path=tmp_path / "test_emb.npz")
    monkeypatch.setattr(sk_mod, "_search_backend", isolated_search)
    yield isolated_search
    get_settings.cache_clear()


def test_add_entry_idempotent_no_duplicate_vectors(isolated_env):
    search_backend = isolated_env
    initial_count = len(search_backend.meta)
    initial_vec_rows = search_backend.vectors.shape[0]
    assert initial_count == initial_vec_rows

    search_backend.add_entry(
        entry_id="KB-IDEM01",
        equipment_id="CHK-L3-007",
        symptom="Checkweigher oscillating +/-15g",
        cause="Loose belt tensioner",
        fix="Torqued bracket bolts",
        source_handover_id="HND-001",
    )
    assert len(search_backend.meta) == initial_count + 1
    assert search_backend.vectors.shape[0] == initial_vec_rows + 1

    # Second call with same entry_id must be a no-op
    search_backend.add_entry(
        entry_id="KB-IDEM01",
        equipment_id="CHK-L3-007",
        symptom="Checkweigher oscillating +/-15g",
        cause="Loose belt tensioner",
        fix="Torqued bracket bolts",
        source_handover_id="HND-001",
    )
    assert len(search_backend.meta) == initial_count + 1
    assert search_backend.vectors.shape[0] == initial_vec_rows + 1
    assert sum(1 for item in search_backend.meta if item.get("id") == "kb#KB-IDEM01") == 1


def test_recovery_restores_vector_index_after_post_commit_failure(isolated_env, monkeypatch):
    search_backend = isolated_env
    guard = ActionGuard()
    args = {
        "equipment_id": "CHK-L3-007",
        "symptom": "Checkweigher drift 18g on 500g pack",
        "cause": "Loose conveyor tensioner bracket",
        "fix": "Torqued bracket bolts and re-zeroed load cell LC-5KG-99",
        "source_handover_id": "HND-REC-01",
    }
    prop = guard.propose_action("s-recover", "save_knowledge_entry", args)
    assert prop["accepted"] is True
    pending_id = prop["pending_id"]
    idem_key = f"idem-{pending_id}"
    expected_digest = hashlib.sha256(f"save_knowledge_entry:{idem_key}".encode("utf-8")).hexdigest()[:8].upper()
    expected_entry_id = f"KB-{expected_digest}"

    real_add_entry = search_backend.add_entry
    initial_count = len(search_backend.meta)

    def fail_once(*a, **kw):
        raise RuntimeError("Simulated vector index write failure")

    monkeypatch.setattr(search_backend, "add_entry", fail_once)

    with pytest.raises(RuntimeError, match="Simulated vector index write failure"):
        guard.confirm_action("s-recover", pending_id, True, executor=execute_write_tool)

    status = guard.get_action_status(pending_id)
    assert status is not None
    assert status["status"] == "FAILED"

    # SQLite row must exist while vector index does not have kb#<entry_id>
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT entry_id, equipment_id, symptom, cause, fix FROM knowledge_entries WHERE entry_id = ?",
            (expected_entry_id,),
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    assert row["entry_id"] == expected_entry_id
    assert not any(item.get("id") == f"kb#{expected_entry_id}" for item in search_backend.meta)
    assert len(search_backend.meta) == initial_count

    # Restore add_entry and recover the failed action with the same idempotency_key
    monkeypatch.setattr(search_backend, "add_entry", real_add_entry)
    rec = guard.recover_failed_action("s-recover", pending_id, executor=execute_write_tool)
    assert rec["executed"] is True
    assert rec["result"]["entry_id"] == expected_entry_id
    assert rec["result"]["indexed"] is True
    assert rec["result"]["deduplicated"] is True

    # Vector index is restored with no duplicates
    assert sum(1 for item in search_backend.meta if item.get("id") == f"kb#{expected_entry_id}") == 1
    assert len(search_backend.meta) == initial_count + 1
    assert search_backend.vectors.shape[0] == len(search_backend.meta)

    # search_knowledge now finds the recovered entry
    found = search_knowledge("Checkweigher drift bracket bolts LC-5KG-99")
    assert found["found"] is True
    assert any(p["section"] == expected_entry_id for p in found["passages"])


def test_conflicting_idempotency_key_raises_value_error(isolated_env):
    first = save_knowledge_entry(
        equipment_id="CHK-L3-007",
        symptom="Oscillating weight reading",
        cause="Loose bracket",
        fix="Tightened bracket",
        source_handover_id="HND-100",
        idempotency_key="idem-conflict-1",
    )
    assert first["deduplicated"] is False
    assert first["indexed"] is True

    # Identical payload with same idempotency_key succeeds and deduplicates
    repeat = save_knowledge_entry(
        equipment_id="CHK-L3-007",
        symptom="Oscillating weight reading",
        cause="Loose bracket",
        fix="Tightened bracket",
        source_handover_id="HND-100",
        idempotency_key="idem-conflict-1",
    )
    assert repeat["deduplicated"] is True
    assert repeat["entry_id"] == first["entry_id"]

    # Conflicting payload with same idempotency_key raises ValueError
    with pytest.raises(
        ValueError,
        match="Idempotency key reused with conflicting payload for save_knowledge_entry.",
    ):
        save_knowledge_entry(
            equipment_id="CHK-L3-007",
            symptom="Different symptom",
            cause="Loose bracket",
            fix="Tightened bracket",
            source_handover_id="HND-100",
            idempotency_key="idem-conflict-1",
        )

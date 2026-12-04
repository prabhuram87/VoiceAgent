# RAG, Knowledge Quality & Index Integrity Report

**Branch:** `feature/production-hardening`  
**Files:** `shiftvoice/backend/app/rag/ingest.py`, `search.py`, `eval/cases.jsonl`, `tests/test_rag_integrity.py`, `test_rag_quality.py`, `test_knowledge_recovery.py`

---

## 1. Index Integrity & Concurrency Hardening
- **Advisory File Locking (`ingest.py:index_file_lock`):** `fcntl.flock` (`LOCK_EX` for writes/rebuilds, `LOCK_SH` for reads) serializes concurrent process access via `<emb_path>.lock`.
- **Atomic Persistence (`save_index_atomic`, `_atomic_write_json`):** Writes `.tmp.npz` / `.tmp.json` in the same directory, `os.fsync`s, and atomically swaps via `os.replace()`.
- **Concurrent `add_entry()` Safety:** Reloads latest `vectors`, `meta`, and `embeddings_info.json` from disk under `LOCK_EX` before checking `kb#{entry_id}` duplicates, preventing lost updates or duplicate vectors across processes.
- **Metadata Honesty:** Preserves `vertex_gemini_embedding` (`3072`-dim `gemini-embedding-001`) vs `local_hash_fallback` (`256`-dim) without ever relabeling fallback vectors as Vertex embeddings.

## 2. Adversarial Cases & Verification
- Added 8 adversarial cases (`ADV01`–`ADV08`) to `shiftvoice/eval/cases.jsonl` covering wrong equipment IDs, ambiguous instructions, missing citations, conflicting historical tickets, low-confidence retrieval, and unsafe bypass recommendations.
- **Tests:** `test_rag_integrity.py` (`5 passed`), `test_rag_quality.py` (`8 passed` with Vertex ADC; `7 passed, 1 deselected` in offline CI), `test_knowledge_recovery.py` (`3 passed`).

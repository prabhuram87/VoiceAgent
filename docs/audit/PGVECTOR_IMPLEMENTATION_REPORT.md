# pgvector Implementation & RAG Benchmark Report

- **Base Commit SHA (`main`):** `367d9125370c56ce51b323bf33f59fe07c4c5749`
- **Branch:** `feature/complete-postgres-migration`

## 1. Implementation Summary
- **Migration:** `shiftvoice/backend/app/store/migrations/0002_pgvector.sql` (`CREATE EXTENSION IF NOT EXISTS vector`, `knowledge_vectors` table with `chunk_id`, `entry_id`, `equipment_id`, `source`, `section`, `text`, `lang`, `embedding vector`, `embedding_model`, `embedding_dimensions`, `version`, `created_at`, `updated_at`, plus GIN FTS index and `equipment_id` index).
- **Backend:** `shiftvoice/backend/app/rag/pgvector_search.py` (`PostgresPgvectorSearch`) wired into `get_search_backend()` when `STORAGE_BACKEND=postgres`.
- **Preserved Guardrails:** Uses `analyze_query()` (English/Hinglish/Tanglish normalization, negation exclusion, equipment ID & alarm code exact-match boosts), validates dimensions and `embedding_model`, and refuses `local_hash_256` when `require_vertex_embeddings=True`.

## 2. Benchmark & Test Status
- **Local SQLite (`LocalKnowledgeSearch`, offline `local_hash_fallback`):** `eval.vernacular_benchmark --offline` previously measured `hybrid(alpha=0.75)` Top-1 `87.1% (27/31)`, Top-3 `100.0% (31/31)`, Refusal `100.0% (4/4)`, P50 `0.34 ms`.
- **`PostgresPgvectorSearch` Live Benchmark:** **NOT RUN locally** (requires `pgvector/pgvector:pg16` + `psycopg`); DDL syntax verified offline and live integration test wired into GitHub Actions `postgres-ci`.

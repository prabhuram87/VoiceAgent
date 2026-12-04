# Durable Vector Storage Decision

## 1. Options Evaluated
| Option | Operational Complexity | Cost | Production Fit |
|---|---|---|---|
| **Local `embeddings.npz` (Current Demo)** | Very Low | \$0 | Single-instance demo only (ephemeral on Cloud Run replacement) |
| **GCS Immutable Versioned Index Artifacts** | Low | Very Low (<\$1/mo) | Good for read-heavy static manuals + periodic rebuilds |
| **Cloud SQL `pgvector`** | Medium (bundled with Cloud SQL) | Included in Cloud SQL instance | **Recommended** when migrating transactional state to Cloud SQL PostgreSQL |
| **Vertex AI Vector Search** | High | High (always-on index endpoints) | Overkill for ShiftVoice's small plant corpus (~30–500 passages) |

## 2. Decision
- **Single-Instance Demo:** Retain `LocalKnowledgeSearch` (`embeddings.npz` + `.json` metadata + `.info.json` model/dimension manifest) with file locking (`index_file_lock`), model version checks (`embedding_model`), dimension validation, and `REQUIRE_VERTEX_EMBEDDINGS=true` in production (never silently falling back to hash embeddings).
- **Multi-Instance Production:** Use **Cloud SQL `pgvector`** alongside PostgreSQL transactional tables so `knowledge_entries` and their embeddings commit/recover together without operating a separate Vertex AI Vector Search endpoint.
- **Measured Retrieval Latency:** Offline `local_hash_fallback` P50 `0.26–0.66 ms`; live Vertex AI `gemini-embedding-001` cold query P50 `~2.4s` (warm cache hits return in `<1 ms`).

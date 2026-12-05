-- ShiftVoice pgvector migration (0002_pgvector)
-- Requires PostgreSQL with pgvector extension installed (e.g. pgvector/pgvector:pg16 or Cloud SQL pgvector).

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS knowledge_vectors (
    chunk_id TEXT PRIMARY KEY,
    entry_id TEXT,
    equipment_id TEXT,
    source TEXT NOT NULL,
    section TEXT NOT NULL,
    text TEXT NOT NULL,
    lang TEXT NOT NULL DEFAULT 'en',
    embedding vector NOT NULL,
    embedding_model TEXT NOT NULL,
    embedding_dimensions INTEGER NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_knowledge_vectors_fts
    ON knowledge_vectors USING GIN (to_tsvector('simple', text));

CREATE INDEX IF NOT EXISTS idx_knowledge_vectors_equipment
    ON knowledge_vectors (equipment_id);

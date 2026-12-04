-- ShiftVoice PostgreSQL initial schema migration (0001_initial)
-- Compatible with Cloud SQL for PostgreSQL 15/16+.

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS equipment (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    area TEXT NOT NULL,
    type TEXT NOT NULL,
    spare_parts_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stock (
    part_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    qty INTEGER NOT NULL,
    bin TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS handovers (
    id TEXT PRIMARY KEY,
    shift TEXT NOT NULL,
    area TEXT NOT NULL,
    equipment_id TEXT NOT NULL,
    issue TEXT NOT NULL,
    action_taken TEXT NOT NULL,
    open_risk TEXT NOT NULL,
    follow_up_due TEXT NOT NULL,
    owner TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'medium',
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS work_orders (
    wo_id TEXT PRIMARY KEY,
    equipment_id TEXT NOT NULL,
    summary TEXT NOT NULL,
    priority TEXT NOT NULL,
    due TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS safety_notices (
    notice_id TEXT PRIMARY KEY,
    equipment_id TEXT NOT NULL,
    description TEXT NOT NULL,
    supervisor_notified BOOLEAN NOT NULL DEFAULT TRUE,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS knowledge_entries (
    entry_id TEXT PRIMARY KEY,
    equipment_id TEXT NOT NULL,
    symptom TEXT NOT NULL,
    cause TEXT NOT NULL,
    fix TEXT NOT NULL,
    source_handover_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id BIGSERIAL PRIMARY KEY,
    session_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    tool_name TEXT,
    payload_json TEXT,
    sources_json TEXT,
    confirmed BOOLEAN,
    result_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    owner_principal TEXT NOT NULL,
    phase TEXT NOT NULL DEFAULT 'IDLE',
    listener_lang TEXT NOT NULL DEFAULT 'hi-en',
    pending_id TEXT,
    updated_at DOUBLE PRECISION NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_actions (
    pending_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    args_json TEXT NOT NULL,
    args_hash TEXT NOT NULL,
    readback TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    processing_started_at DOUBLE PRECISION,
    lease_expires_at DOUBLE PRECISION,
    completed_at DOUBLE PRECISION,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    idempotency_key TEXT,
    result_json TEXT,
    error_text TEXT
);

CREATE TABLE IF NOT EXISTS session_action_counts (
    session_id TEXT PRIMARY KEY,
    action_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ws_used_nonces (
    nonce TEXT PRIMARY KEY,
    principal TEXT NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    used_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS cmms_outbox (
    outbox_id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    local_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    correlation_id TEXT NOT NULL,
    provider_mode TEXT NOT NULL,
    status TEXT NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 3,
    next_retry_at DOUBLE PRECISION,
    claimed_at DOUBLE PRECISION,
    lease_expires_at DOUBLE PRECISION,
    worker_id TEXT,
    external_id TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    synced_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_cmms_outbox_status_retry
    ON cmms_outbox (status, next_retry_at);

CREATE TABLE IF NOT EXISTS cmms_sandbox_mirror (
    external_id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    local_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    correlation_id TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'sandbox',
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

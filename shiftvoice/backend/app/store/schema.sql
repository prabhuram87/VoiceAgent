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
    supervisor_notified INTEGER NOT NULL DEFAULT 1,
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
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    tool_name TEXT,
    payload_json TEXT,
    sources_json TEXT,
    confirmed INTEGER,
    result_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_actions (
    pending_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    args_json TEXT NOT NULL,
    args_hash TEXT NOT NULL,
    readback TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    processing_started_at REAL,
    lease_expires_at REAL,
    completed_at REAL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    idempotency_key TEXT,
    result_json TEXT,
    error_text TEXT
);

CREATE TABLE IF NOT EXISTS session_action_counts (
    session_id TEXT PRIMARY KEY,
    action_count INTEGER NOT NULL DEFAULT 0
);

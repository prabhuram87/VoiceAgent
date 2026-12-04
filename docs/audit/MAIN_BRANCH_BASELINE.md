# Main Branch Baseline (`948d371`)

**Branch Inspected:** `main` (`948d371c8fa4807731705994b2844b1940750374` — PR #3 `feature/production-hardening` merged)  
**Working Branch:** `feature/vernacular-intelligence-cmms-upgrade`

---

## 1. Baseline Test & Evaluation Status (Before Modification)
- **Offline Pytest (`-m "not vertex_integration"`):** **77 passed, 7 deselected in 7.34s** (`test_live_integration.py` (6) and `test_persisted_repo_index_is_real_vertex_gemini_embedding` (1) deselected in offline mode).
- **Deterministic Component Eval (`eval/report.md`):** **49/50 (98.0%)**, `p50 = 2440.5 ms`, `p95 = 2729.34 ms` (`ADV02` failed).
- **Authenticated Agent Eval (`eval/agent_report.md`):**
  - ADK `InMemoryRunner` (`gemini-2.5-flash`): **`NOT RUN`** (`404 NOT_FOUND` on `buildwithgemini-516708`).
  - Gemini Live (`gemini-live-2.5-flash-native-audio`): **13/15 (86.7%)** (`100%` citation, `100%` refusal, `83.3%` tool accuracy; `H01` and `C01-confirm` failed).

## 2. Verified Present on `main`
- Fail-closed production auth (`auth.py`, `POST /api/ws-ticket` 30s single-use HMAC ticket, principal-bound sessions).
- SQLite WAL mode + `ActionGuard` durable lifecycle (`PENDING -> PROCESSING -> COMPLETED / FAILED`) + startup reconciliation + idempotent writes.
- Atomic `fcntl.flock` + `os.replace()` RAG index persistence (`gemini-embedding-001`, 3072-dim).
- Shop-Floor HUD (`frontend/index.html`, `login.html`, `styles.css`, `app.js`, `/api/floor-state`).

## 3. Target Upgrade Gaps (This Sprint)
1. **Transcript Normalization:** `live_session.py` currently forwards raw ASR transcriptions without domain-aware equipment/alarm/SKU/phonetic normalization or raw-vs-normalized telemetry.
2. **Vernacular RAG & Negation:** No negation-aware query normalization, no alarm-code exact boost, no hybrid FTS5/BM25 vs embedding evaluation benchmark.
3. **CMMS / ERP Outbox Adapter:** Work orders and spare reservations are local SQLite only; no durable outbox (`LOCAL_COMMITTED -> SYNC_PENDING -> SYNCING -> SYNCED / RETRY_PENDING / FAILED_REQUIRES_REVIEW`) or sandbox/live REST adapter.
4. **Live Agent Eval Failures:** `H01` (handover tool selection) and `C01-confirm` (2-turn confirmation) failed in `eval/agent_report.md`.
5. **Field Benchmark & Telemetry:** Need a 30+ scenario ShiftVoice field benchmark and CMMS/retrieval/tool telemetry.

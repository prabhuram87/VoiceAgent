# Final Production Readiness Report — ShiftVoice

**Branch:** `feature/production-hardening` (from `main` `3dbd367`)  
**PR Target:** `main` (do not push directly to `main`; do not auto-merge)

---

## 1. Current Architecture
- **Voice Pipeline:** Browser `AudioWorklet` (16 kHz PCM in / 24 kHz PCM out) <-> FastAPI `/ws/voice` (ticket-authenticated) <-> Vertex AI `gemini-live-2.5-flash-native-audio` (`google-genai` Live API) with server-side semantic VAD, barge-in audio flush, and spectral-gate noise filtering.
- **Orchestration & Guardrails:** Server-side `FlowStateMachine` (`IDLE -> CAPTURE -> BRIEF -> QUERY -> CONFIRM`), `ActionGuard` (`PENDING -> PROCESSING -> COMPLETED / FAILED / CANCELLED / EXPIRED` in SQLite WAL with `BEGIN IMMEDIATE` lease claims and startup reconciliation), and deterministic `idempotency_key` business writes.
- **Knowledge & RAG:** `LocalKnowledgeSearch` (`gemini-embedding-001`, 3072-dim) with `fcntl.flock` file locking, atomic `os.replace()` persistence, and `min_score=0.74` refusal gating.

## 2. P0 / P1 / P2 Issues Discovered & Closed

| Priority | Issue | Status | Fix / Evidence |
| --- | --- | --- | --- |
| **P0** | Unauthenticated `/api/*` & `/ws/voice` in production; raw token in WS URL | **FIXED** | Fail-closed `validate_auth_config()`, `POST /api/ws-ticket` (30s single-use HMAC ticket), principal-bound session ownership (`tests/test_auth_and_security.py`: 8 passed). |
| **P1** | SQLite lock/concurrency & Cloud Run single-instance documentation | **FIXED** | `PRAGMA journal_mode=WAL; busy_timeout=5000;` in `db.py`; `deploy.sh` fail-closed + `--max-instances 1`; `CLOUD_RUN_ARCHITECTURE_AUDIT.md`. |
| **P1** | Unverified live Gemini Live PCM & `propose_action` schema ambiguity | **FIXED** | `registry.py` `propose_action` field schema added; `tests/test_live_integration.py` **6/6 passed** on Vertex AI. |
| **P1** | Concurrent RAG index corruption risk & missing adversarial cases | **FIXED** | `fcntl.flock` + atomic `os.replace()` in `ingest.py`/`search.py`; 8 adversarial cases (`ADV01`–`ADV08`); `tests/test_rag_integrity.py` **5/5 passed**. |
| **P1** | Layer 2 agent-level evaluation (`404` on `gemini-2.5-flash`) | **PARTIAL / HONEST** | `gemini-2.5-flash` `404` on `buildwithgemini-516708` (`ADK` `NOT RUN`); added real `gemini-live-2.5-flash-native-audio` agent eval (**13/15 = 86.7%**, 100% citation, 100% refusal). |
| **P2** | CI `dev` branch, `pip check`, summary & UI/docs accessibility | **FIXED** | Updated `.github/workflows/ci.yml`, `CI_CD_RELEASE_AUDIT.md`, `.env.example`, `index.html` ARIA, `styles.css`, `README.md`. |

## 3. Mandatory Test Matrix (Passed / Failed / Skipped / Not Run)

| Category | Passed | Failed | Skipped / Deselected | Not Run | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| **1. Full Offline Pytest (`-m "not vertex_integration"`)** | **76** | 0 | **7 deselected** | 0 | `7.30s` with `GOOGLE_GENAI_USE_VERTEXAI=false` (does not mark Vertex tests as passed). |
| **2. Full Authenticated Pytest (Vertex ADC)** | **83** | 0 | 0 | 0 | `171.07s` — includes all unit, migration, multiprocess, recovery, auth, RAG, and Live tests. |
| **3. SQLite Migration & Recovery (`test_guard_recovery.py`)** | **4** | 0 | 0 | 0 | Legacy `ALTER TABLE`, startup `lifespan`, concurrent `recover_failed_action`. |
| **4. Multiprocess Concurrency (`test_guard_multiprocess.py`)** | **4** | 0 | 0 | 0 | `spawn` processes + shared SQLite DB, crash-before-write & crash-before-complete. |
| **5. Auth & Security (`test_auth_and_security.py` + `test_security_and_persistence.py`)** | **13** | 0 | 0 | 0 | Fail-closed prod, single-use WS tickets, `403`, `413`, `429`/`1008`, CORS. |
| **6. Frontend Syntax & Contract (`node --check` + `test_frontend_contract.py`)** | **6 + JS** | 0 | 0 | 0 | ES syntax valid + 6 contract tests passed. |
| **7. Component Evaluation (`eval/run_eval.py --component-only`)** | **49/50** | 1 | 0 | 0 | `98.0%` (`p50=2440.5 ms`, `p95=2729.34 ms`) with Vertex `gemini-embedding-001`. |
| **8. Vertex Embedding Integration (`test_persisted_repo_index...`)** | **1** | 0 | 0 | 0 | `3072`-dim `gemini-embedding-001` verified under Vertex ADC. |
| **9. Gemini Live Integration (`test_live_integration.py`)** | **6** | 0 | 0 | 0 | Real 16kHz/24kHz PCM, tool calling, EN/HI/TA, phase update, interruption. |
| **10. Layer 2 Agent Eval (`eval/run_eval.py --agent-only`)** | **13/15** (Live) | 2 (Live) | 0 | **ADK (`NOT RUN`)** | Live `gemini-live-2.5-flash-native-audio`: `86.7%`; ADK `gemini-2.5-flash`: `404 NOT_FOUND`. |
| **11. Cloud Run `/health` Smoke Test** | **1** | 0 | 0 | 0 | `200 OK` on existing `https://shiftvoice-929502934701.us-central1.run.app/health` (pre-PR revision). |

## 4. Remaining Risks, Technical Debt & Rollback
- **Technical Debt / Remaining Blockers:**
  1. `gemini-2.5-flash` (`TEXT_MODEL`) returns `404 NOT_FOUND` on `buildwithgemini-516708` (blocking ADK `InMemoryRunner` eval).
  2. SQLite + local `.npz` index require `--max-instances 1` on Cloud Run; multi-instance scale requires Cloud SQL PostgreSQL + Vertex AI Vector Search.
  3. Existing live Cloud Run revision has not yet been redeployed with `feature/production-hardening` (redeploy after PR review/merge with `DEMO_ACCESS_TOKEN` set).
- **Rollback Instructions:**
  - Code rollback: `git revert <merge-commit-sha>` or `git checkout main`.
  - Cloud Run rollback: `gcloud run services update-traffic shiftvoice --region us-central1 --to-revisions=shiftvoice-00002-rhq=100`.

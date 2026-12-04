# Final PR Readiness Report (`fix/ci-and-transactional-guard`)

**Branch:** `fix/ci-and-transactional-guard` (base: `main`, do not push directly to `main`)  
**PR URL:** https://github.com/sakthinathan/VoiceAgent/pull/new/fix/ci-and-transactional-guard

---

## 1. Validation Summary (Passed vs. Skipped Explicitly Separated)

| Check | Command | Passed | Skipped / Deselected | Notes |
| --- | --- | --- | --- | --- |
| **Offline CI Pytest** | `GOOGLE_GENAI_USE_VERTEXAI=false .venv/bin/python -m pytest -v -m "not vertex_integration"` | **53 passed** (`6.59s`) | **1 deselected** (`test_persisted_repo_index_is_real_vertex_gemini_embedding`) | Simulates GitHub Actions without GCP credentials; does not claim Vertex integration passed. |
| **Full Authenticated Pytest** | `.venv/bin/python -m pytest -v` (with Vertex AI ADC) | **54 passed** (`74.28s`) | **0 skipped** | Includes `test_persisted_repo_index_is_real_vertex_gemini_embedding` (`3072`-dim `gemini-embedding-001`). |
| **Multiprocess Concurrency Suite** | `.venv/bin/python -m pytest tests/test_guard_multiprocess.py -v` | **4 passed** (`5.85s`) | **0 skipped** | Shared SQLite DB (`spawn` processes), crash-before-execution, crash-after-execution idempotency. |
| **Security & Persistence Suite** | Included in full suite (`tests/test_security_and_persistence.py`) | **5 passed** | **0 skipped** | API/WS auth, CORS, SQLite persistence, spectral-gate truthfulness. |
| **Component Evaluation** | `PYTHONPATH=. .venv/bin/python -m eval.run_eval --component-only` | **42/42 (100%)** | **0 skipped** | `p50=2376.48 ms`, `p95=2498.68 ms` with Vertex AI `gemini-embedding-001`. |
| **Frontend JS Syntax** | `node --check frontend/app.js` | **Passed** (exit 0) | — | Validated ES syntax. |

## 2. Vertex AI Integration Test Status
- `test_persisted_repo_index_is_real_vertex_gemini_embedding` (`@pytest.mark.vertex_integration`): **PASSED** locally with Vertex AI ADC (`shape=(50, 3072)`, `backend="vertex_gemini_embedding"`), and **explicitly deselected/skipped** in offline GitHub Actions CI.
- `eval/agent_report.md`: **`NOT RUN`** (`gemini-2.5-flash` returned `404 NOT_FOUND` on project `buildwithgemini-516708`).

## 3. Action Execution & Recovery Guarantees
- **Atomic Lease Claim:** `ActionGuard.confirm_action()` uses SQLite `BEGIN IMMEDIATE` (`PENDING -> PROCESSING` with `lease_expires_at` and `attempt_count`), guaranteeing at most one winner across concurrent threads/processes sharing SQLite.
- **Idempotent Business Writes:** All 4 write tools (`log_handover`, `create_work_order`, `flag_safety_issue`, `save_knowledge_entry`) derive deterministic IDs from `idempotency_key` and use `INSERT OR IGNORE` + existing-row lookup.
- **Reconciliation:** `reconcile_stale_actions()` transitions expired `PROCESSING` leases to `FAILED`, and `recover_failed_action()` retries with the original `idempotency_key` without duplicating SQLite rows.
- **Known Limitation:** Business writes and `pending_actions` state updates use separate SQLite connections (no cross-DB 2PC), so a crash between business write commit and `COMPLETED` recording requires `reconcile_stale_actions()` + `recover_failed_action()` to reconcile.

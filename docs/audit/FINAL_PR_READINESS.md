# Final PR Readiness Report (`fix/ci-and-transactional-guard`)

**Branch:** `fix/ci-and-transactional-guard` (base: `main`; `main` untouched)  
**PR URL:** https://github.com/sakthinathan/VoiceAgent/pull/new/fix/ci-and-transactional-guard

---

## 1. Execution Matrix (Local vs. GitHub Actions vs. Skipped vs. Unexecuted)

| Category | Check / Suite | Result |
| --- | --- | --- |
| **Local Offline CI** | `node --check frontend/app.js` | **PASSED** (exit 0) |
| **Local Offline CI** | `GOOGLE_GENAI_USE_VERTEXAI=false .venv/bin/python -m pytest -v -m "not vertex_integration"` | **63 passed, 1 deselected** (`6.47s`) |
| **Local Authenticated (Vertex ADC)** | `.venv/bin/python -m pytest -v` | **64 passed, 0 skipped** (`97.87s`) |
| **Local Authenticated (Vertex ADC)** | `PYTHONPATH=. .venv/bin/python -m eval.run_eval --component-only` | **42/42 (100%)** (`p50=2023.57 ms`, `p95=2544.65 ms`) |
| **GitHub Actions** | `.github/workflows/ci.yml` on `fix/ci-and-transactional-guard` | **Pending remote runner** upon push (not observed locally) |
| **Skipped / Deselected** | `test_persisted_repo_index_is_real_vertex_gemini_embedding` in offline CI | **Deselected** (`-m "not vertex_integration"`) |
| **Unexecuted (`NOT RUN`)** | Layer 2 ADK Agent Eval (`shiftvoice/eval/agent_report.md`) | **`NOT RUN`** (`gemini-2.5-flash` `404 NOT_FOUND` on `buildwithgemini-516708`) |

## 2. Completion Criteria Checklist
- **Knowledge indexing recovery:** `save_knowledge_entry` + `LocalKnowledgeSearch.add_entry` restore missing vector entries idempotently without duplicates (`tests/test_knowledge_recovery.py`: `3 passed`).
- **Idempotent write retries & conflict detection:** All 4 write tools return consistent persisted records and reject conflicting `idempotency_key` payloads with `ValueError` (`tests/test_idempotent_writes.py`: `3 passed`).
- **Recovery operations:** Startup `reconcile_stale_actions()`, atomic `recover_failed_action()`, and `ALTER TABLE` migration verified (`tests/test_guard_recovery.py`: `4 passed`; `tests/test_guard_multiprocess.py`: `4 passed`).
- **PR Diff Hygiene:** `git diff main...fix/ci-and-transactional-guard --stat` contains only ActionGuard, idempotency, knowledge recovery, CI, tests, and audit/README docs (no unrelated changes).

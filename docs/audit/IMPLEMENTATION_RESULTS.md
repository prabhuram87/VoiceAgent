# ShiftVoice — Implementation Results (`feature/hackathon-score-improvements`)

**Branch:** `feature/hackathon-score-improvements`  
**Scope:** Waves 1–5 score-improvement sprint (without touching `main`).

---

## 1. Features Fixed & Added

### Wave 1 — P0 Demo-Blocking Fixes
- **Frontend Handover, Briefing, Noise & WS Resilience (`frontend/app.js`, `index.html`, `styles.css`):**
  - Fixed `extractHandoverDraft()` to handle both nested `confirm_action` / `/api/confirm` (`result.handover_draft`) and top-level payloads, keeping all 6 handover fields updated after confirmation.
  - Fixed `Start Briefing` to call `POST /api/phase` (`BRIEF`, `session_id`, `listener_lang`) before sending the briefing prompt, and sorted `#briefing-list` by severity (`critical` > `high` > `medium` > `low`).
  - Synced noise filter state truthfully from `/health` (`noise_filter` + `noise_backend`), displaying `spectral-gate` instead of mislabeling fallback processing as native `RNNoise`.
  - Added duplicate-connection guard, exponential-backoff WS auto-reconnect, mic stream preservation across PTT mode switches, pointer-cancel/leave PTT safety, and `#m-flush` (`Audio Flush` ms) telemetry.
- **Backend Session Isolation, Confirmation Flow & Guard Validation (`backend/app/main.py`, `guard.py`, `metrics.py`, `config.py`, `audio/noise.py`):**
  - Removed cross-session `POST /api/phase` mutation; scoped `MetricsCollector` and `ActionGuard` per `session_id`.
  - Synchronized `/api/confirm` with the active Gemini Live session via `inject_text_turn()` and enforced atomic pop-before-execution lock in `ActionGuard.confirm_action()` so concurrent confirmations execute at most once.
  - Fixed `validate_write_args()` to validate both flat and nested `log_handover` payloads; set configurable `CONFIRMATION_TTL_SECONDS=120`.
  - Added `noise_backend` to `/health`.

### Wave 2 — Real Vertex AI Embeddings & Retrieval Quality
- **3072-Dim `gemini-embedding-001` Index (`backend/app/rag/ingest.py`, `search.py`, `tools/search_knowledge.py`, `config.py`):**
  - Rebuilt `data/embeddings.npz` (`shape=(50, 3072)`) and `data/embeddings_info.json` (`backend="vertex_gemini_embedding"`, `model_id="gemini-embedding-001"`, `dimensions=3072`) using `RETRIEVAL_DOCUMENT` and `RETRIEVAL_QUERY` task types.
  - Added `REQUIRE_VERTEX_EMBEDDINGS` (`require_vertex_embeddings`) fail-fast flag and stale/incompatible index detection.
  - Added Hinglish/Tanglish `normalize_query()`, manual title/equipment enrichment in chunks, tuned lexical boost (`+0.08` ID / `+0.06` intent), and calibrated `min_score=0.74` for Vertex AI embeddings.

### Wave 3 — Honest Agent Architecture, Live Verification & Two-Layer Evaluation
- **ADK & Gemini Live (`backend/app/tools/registry.py`, `live_session.py`, `eval/run_eval.py`):**
  - Implemented `build_adk_agent()` and `run_adk_turn()` using `google.adk.agents.Agent` + `InMemoryRunner` for text-mode agent evaluation, while documenting accurately that real-time bidirectional 16kHz/24kHz PCM audio uses `google-genai` Live API.
  - Live Vertex AI smoke test (`gemini-live-2.5-flash-native-audio`) discovered `1007 context_update is not enabled for the project`; updated `live_session.py:update_system_instruction()` to use `send_client_content(..., turn_complete=False)`, then verified Live connect (`3068.5 ms`), `check_spare_stock('SEN-LBL-OPT')` tool call, and real `usage_metadata` (`409` total tokens).
  - Separated `eval/run_eval.py` into **Layer 1: Component/Deterministic Evaluation (`eval/report.md` -> 42/42 = 100.0%)** and **Layer 2: Agent-Level Evaluation (`eval/agent_report.md` -> honestly marked `NOT RUN` due to `404 NOT_FOUND` on `gemini-2.5-flash` in `buildwithgemini-516708`)**.

### Wave 4 — Prototype Business-Impact Benchmark
- Created `shiftvoice/eval/business_benchmark.py` and `docs/audit/BUSINESS_IMPACT_BENCHMARK.md` comparing manual linear/unvalidated workflows against ShiftVoice across 5 dimensions (10 scenarios each).

---

## 2. Exact Test & Eval Results Observed
- `pytest -v` (`.venv/bin/python -m pytest -v` with Vertex AI ADC): **45/45 passed in 67.86s** (`test_agent_eval.py`, `test_api_and_rag.py`, `test_flow.py`, `test_frontend_contract.py`, `test_glossary.py`, `test_guard.py`, `test_rag_quality.py`, `test_session_isolation.py`).
- `node --check frontend/app.js`: **passed (exit code 0)**.
- Component Eval (`eval/report.md`): **42/42 (100.0%)** (`knowledge` 12/12, `cross-language` 6/6, `slang` 8/8, `handover` 6/6, `actions` 6/6, `unanswerable` 4/4).
- Agent Eval (`eval/agent_report.md`): **`NOT RUN`** (`gemini-2.5-flash` returned `404 NOT_FOUND` on `buildwithgemini-516708`).
- Business Benchmark (`eval/business_benchmark.py`): `100%` completeness enforcement vs `50%` unvalidated, `100%` critical risk recall (`HND-201` #1) vs `0%` tail-5 scan, `100%` Hit@4 cross-language (`MRR 0.95`).

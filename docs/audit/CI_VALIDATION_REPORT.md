# CI Validation Report

**Workflow File:** `.github/workflows/ci.yml`  
**Branch:** `fix/ci-and-transactional-guard`

---

## 1. Locally Executed Tests (Separated by Mode)
- **Offline CI Simulation (No GCP Credentials):**
  - `node --check frontend/app.js`: **PASSED** (exit code 0)
  - `GOOGLE_GENAI_USE_VERTEXAI=false .venv/bin/python -m pytest -v -m "not vertex_integration"`: **63 passed, 1 deselected in 6.47s** (`test_persisted_repo_index_is_real_vertex_gemini_embedding` deselected).
- **Authenticated Vertex AI Local Run (With ADC):**
  - `.venv/bin/python -m pytest -v`: **64 passed, 0 skipped in 97.87s**.
  - `PYTHONPATH=. .venv/bin/python -m eval.run_eval --component-only`: **42/42 (100%)** (`p50=2023.57 ms`, `p95=2544.65 ms`).

## 2. GitHub Actions Results
- **Remote CI Status:** Workflow `.github/workflows/ci.yml` is configured and triggered on push to `fix/ci-and-transactional-guard` (remote GitHub Actions runner results are not directly polled from this local terminal).

## 3. Skipped / Deselected & Unexecuted Tests
- **Deselected in Offline CI:** `test_persisted_repo_index_is_real_vertex_gemini_embedding` (`@pytest.mark.vertex_integration`) — explicitly deselected so offline CI never falsely claims Vertex integration passed.
- **Unexecuted (`NOT RUN`):** Layer 2 ADK Agent-Level Evaluation (`shiftvoice/eval/agent_report.md`) — `gemini-2.5-flash` returned `404 NOT_FOUND` on project `buildwithgemini-516708`.

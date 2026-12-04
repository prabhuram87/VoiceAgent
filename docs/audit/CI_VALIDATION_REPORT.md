# CI Validation Report

**Workflow File:** `.github/workflows/ci.yml`  
**Branch:** `fix/ci-and-transactional-guard`

---

## 1. CI Fixes Applied
1. Removed invalid `python-version: "20"` input from `actions/setup-node@v4` (kept `node-version: "20"`).
2. Registered `@pytest.mark.vertex_integration` in `shiftvoice/pyproject.toml` and marked `test_persisted_repo_index_is_real_vertex_gemini_embedding` in `shiftvoice/tests/test_rag_quality.py`.
3. Configured `.github/workflows/ci.yml` to run offline-safe checks (`node --check frontend/app.js`, `python -m pytest -v -m "not vertex_integration"`, `PYTHONPATH=. python -m eval.run_eval --component-only` with `GOOGLE_GENAI_USE_VERTEXAI=false`), keeping authenticated Vertex AI integration tests separate so CI never falsely reports skipped Vertex integration as passed.
4. Fixed `shiftvoice/backend/app/rag/search.py` so offline queries never overwrite a persisted `vertex_gemini_embedding` index on disk with `local_hash_fallback`.

## 2. Offline CI Simulation Results (No GCP Credentials)
- `node --check frontend/app.js`: **PASSED** (exit code 0)
- `GOOGLE_GENAI_USE_VERTEXAI=false .venv/bin/python -m pytest -v -m "not vertex_integration"`: **53 passed, 1 deselected in 6.59s**
- `GOOGLE_GENAI_USE_VERTEXAI=false PYTHONPATH=. .venv/bin/python -m eval.run_eval --component-only`: **PASSED** (exit code 0; local hash fallback mode)

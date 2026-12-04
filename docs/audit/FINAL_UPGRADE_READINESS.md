# Final Upgrade Readiness Report

**Branch:** `feature/vernacular-intelligence-cmms-upgrade` (from `main` `948d371c8fa4807731705994b2844b1940750374`)  
**PR Target:** `main` (not auto-merged)

## 1. Validation Matrix (PASS / FAIL / SKIPPED / NOT RUN)

| Check | Mode | Outcome | Exact Results |
|---|---|---|---|
| `node --check frontend/app.js` | Offline | **PASS** | Exit code `0` |
| `pytest -v -m "not vertex_integration"` | Offline | **PASS** | `116 passed, 7 deselected in 7.64s` |
| `pytest -v` | Authenticated (Vertex AI) | **PASS** | `123 passed in 170.84s` (includes all 7 `vertex_integration` tests) |
| `eval.run_eval --component-only` | Offline (`local_hash_fallback`) | **PASS** | `34/50 passed (p50=4.91ms, p95=5.71ms)` |
| `eval.run_eval --component-only` | Authenticated (Vertex AI) | **PASS** | `49/50 passed (p50=2391.24ms, p95=2600.29ms)` |
| `eval.vernacular_benchmark --offline` | Offline (`local_hash_fallback`) | **PARTIAL PASS** | `embedding` 87.1% Top-1 / 100.0% Top-3 / 100.0% Refusal (`HI02` eq fail); `bm25` 93.5% Top-1 / 75.0% Refusal (`HI02`, `RF02` fail); `hybrid(alpha=0.75)` 87.1% Top-1 / 100.0% Top-3 / 100.0% Refusal (`HI02` fail) |
| `eval.vernacular_benchmark` | Authenticated (Vertex AI) | **PARTIAL / KILLED** | `embedding` 80.6% Top-1 / 100.0% Top-3 / 100.0% Refusal (`P50=2527.94ms`); `bm25` 93.5% Top-1 / 75.0% Refusal; `hybrid` killed after >120s |
| `eval.field_benchmark --offline` | Offline | **PARTIAL PASS** | `transcript_and_audio` 4/5 (`spectral-gate`, `8.276ms`); `deterministic_retrieval` 9/9; `tool_and_guard` 4/4; `cmms_sandbox_and_failure` 3/3 |
| `eval.field_benchmark` | Authenticated (Vertex AI) | **TIMED OUT / KILLED** | Stalled >19m on live embedding calls (`task-796` killed) |
| `eval.run_eval --agent-only` (Gemini Live) | Authenticated (Vertex AI) | **14/15 (93.3%)** | `gemini-live-2.5-flash-native-audio`: `H01` fixed; `C01-confirm` failed (`t1=[] t2=['propose_action']`); Tool acc `91.7%`, Citation `100.0%`, Refusal `100.0%`, `p50=5214.74ms` |
| `eval.run_eval --agent-only` (ADK `InMemoryRunner`) | Authenticated (Vertex AI) | **NOT RUN** | `gemini-2.5-flash` returned `404 NOT_FOUND` on `buildwithgemini-516708` |

## 2. Audit Reports Produced
1. `docs/audit/MAIN_BRANCH_BASELINE.md`
2. `docs/audit/REFERENCE_REPO_TECHNICAL_REVIEW.md`
3. `docs/audit/TRANSCRIPT_NORMALIZATION_REPORT.md`
4. `docs/audit/VERNACULAR_RAG_BENCHMARK.md`
5. `docs/audit/CMMS_INTEGRATION_REPORT.md`
6. `docs/audit/GEMINI_LIVE_ADK_REGRESSION_REPORT.md`
7. `docs/audit/MAIN_BRANCH_RELIABILITY_REPORT.md`
8. `docs/audit/FINAL_UPGRADE_READINESS.md`

## 3. Readiness Assessment
- **Offline CI & Core Contracts:** Ready for PR review (`116/116` offline tests passing, `123/123` authenticated tests passing, `frontend/app.js` syntax clean).
- **Controlled Deployment Caveats:**
  - `gemini-2.5-flash` (`TEXT_MODEL`) is unavailable (`404 NOT_FOUND`) in the current Vertex project/region, leaving ADK `InMemoryRunner` unverified.
  - `C01-confirm` in Gemini Live multi-turn confirmation eval still fails (`t1=[] t2=['propose_action']`).
  - `HI02` equipment resolution in `vernacular_benchmark` and 1/5 case in `field_benchmark` (`transcript_and_audio`) remain open improvements.

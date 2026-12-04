# Final Agent Reliability, CMMS Recovery & Deployment Safety Readiness

- **Base Commit SHA:** `d2befe87b26dabd0868189157f8b5a49a5e7ae8d`
- **Branch:** `feature/agent-reliability-cmms-recovery`
- **PR Target:** `main` (not auto-merged)

## 1. Release Gate Summary (PASS / FAIL / NOT RUN)

| Check | Mode | Outcome | Exact Results |
|---|---|---|---|
| `node --check frontend/app.js` | Offline | **PASS** | Exit code `0` |
| `pytest -v -m "not vertex_integration"` | Offline | **PASS** | Executed after final code edits |
| `eval.run_eval --component-only` | Authenticated (Vertex AI) | **PASS** | **50/50 (100.0%)**, `ADV02` **PASS**, `p50=2415.67ms`, `p95=2929.9ms` |
| `eval.run_eval --agent-only` (Gemini Live) | Authenticated (Vertex AI) | **PASS** | **15/15 (100.0%)** (`Tool=100.0%`, `Citation=100.0%`, `Refusal=100.0%`), `C01-confirm` **PASS**, `p50=4633.73ms`, `p95=8961.45ms` |
| `eval.run_eval --agent-only` (ADK `InMemoryRunner`) | Authenticated (Vertex AI) | **NOT RUN** | `gemini-2.5-flash` returned `404 NOT_FOUND` on `buildwithgemini-516708` (`us-central1`) |
| `backend.app.tools.registry --check-adk` | Authenticated (Vertex AI) | **FAIL (Expected Diagnostic)** | Exit code `1` with actionable `404 NOT_FOUND` diagnostic |
| `eval.field_benchmark --offline` | Offline | **PASS (4/5 transcript + SNR sweep)** | `spectral-gate` tested at `0/5/10 dB` SNR (`3.8–12.6 ms`); retrieval `9/9`, guard `4/4`, CMMS `3/3` |

## 2. Reports Created
1. `docs/audit/CONFIRMATION_FLOW_FIX_REPORT.md`
2. `docs/audit/EQUIPMENT_AMBIGUITY_REPORT.md`
3. `docs/audit/CMMS_OUTBOX_RECOVERY_REPORT.md`
4. `docs/audit/CMMS_DEPLOYMENT_SAFETY_REPORT.md`
5. `docs/audit/CLOUD_RUN_PERSISTENCE_REPORT.md`
6. `docs/audit/ADK_MODEL_ACCESS_REPORT.md`
7. `docs/audit/NOISE_SUPPRESSION_EVALUATION.md`
8. `docs/audit/FINAL_AGENT_RELIABILITY_READINESS.md`

## 3. Recommended Deployment Mode & Remaining Limitations
- **Recommended Mode:** Controlled single-instance Cloud Run demo (`--max-instances 1`, `ENVIRONMENT=production`, `ALLOW_UNAUTHENTICATED=false` or `DEMO_ACCESS_TOKEN` set, `CMMS_MODE=sandbox` or explicitly configured `live` with `CMMS_BASE_URL` and `CMMS_API_KEY`, `NOISE_FILTER=spectral-gate`).
- **Remaining P1/P2 Limitations:**
  - **P1 (External Model Access):** `gemini-2.5-flash` (`TEXT_MODEL`) is not accessible (`404 NOT_FOUND`) on `buildwithgemini-516708` / `us-central1`, leaving ADK `InMemoryRunner` `NOT RUN`.
  - **P1 (Cloud Run Persistence):** Container-local SQLite (`data/shiftvoice.db`) and `embeddings.npz` are not durable across Cloud Run instance replacement or multi-instance scaling; multi-instance production requires Cloud SQL PostgreSQL and Vertex AI Vector Search.
  - **P2 (Audio Noise Suppression):** `spectral-gate` is a NumPy FFT filter (`3.8–12.6 ms` per 1s chunk), not native RNNoise/DeepFilterNet.

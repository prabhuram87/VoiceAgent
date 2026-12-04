# Main Branch Reliability & Field Benchmark Report

## 1. Observability & Metrics Upgrade
- **Module:** `shiftvoice/backend/app/metrics.py` (`MetricsCollector`)
- **Added Telemetry:**
  - `tool_latencies_ms`
  - `retrieval_latencies_ms`
  - `transcript_turns`
  - `transcript_corrections`
  - `errors`
  - `last_cmms_status`
- Exposed through `MetricsCollector.snapshot()`.

## 2. Field Benchmark Results (`shiftvoice/eval/field_benchmark.py`)

### Offline Run (`--offline`)
Command: `GOOGLE_GENAI_USE_VERTEXAI=false PYTHONPATH=. .venv/bin/python -m eval.field_benchmark --offline`
- **`transcript_and_audio`:** `4/5` passed (`noise_backend='spectral-gate'`, `snr5_rms_before=0.1779`, `snr5_rms_after=0.1461`, `filter_latency_ms=8.276`)
- **`deterministic_retrieval`:** `9/9` passed (`backend='local_hash_fallback'`, `p50_ms=0.61`, `p95_ms=0.73`)
- **`tool_and_guard`:** `4/4` passed
- **`cmms_sandbox_and_failure`:** `3/3` passed

### Authenticated Run
- `PYTHONPATH=. .venv/bin/python -m eval.field_benchmark` (Vertex AI live embeddings) was terminated after >19 minutes without progress (`task-796` killed); authenticated retrieval coverage is verified instead via `pytest -v` (`123 passed`, including all 7 `vertex_integration` tests) and `eval.run_eval --component-only` (`49/50 passed`, `p50=2391.24ms`, `p95=2600.29ms`).

## 3. Existing Hardening Controls Verified Intact
All existing security, `ActionGuard`, SQLite WAL, knowledge recovery, and frontend contract tests passed in both offline (`116 passed, 7 deselected`) and authenticated (`123 passed`) pytest runs.

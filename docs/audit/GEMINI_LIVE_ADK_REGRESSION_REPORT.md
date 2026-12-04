# Gemini Live & ADK Regression Report

## 1. Changes Made
- **Prompt Update:** `shiftvoice/backend/app/prompts/capture.md`
- **Eval Harness Fix:** `shiftvoice/eval/run_eval.py` — synced `CONFIRM` phase instruction before Turn 2 in `_run_live_confirmation_case`.

## 2. Live Agent Evaluation Results (`eval/run_eval.py --agent-only`)
Recorded in `shiftvoice/eval/agent_report.md`:

| Suite / Model | Status | Pass Rate | Details |
|---|---|---|---|
| **ADK `InMemoryRunner` (`gemini-2.5-flash`)** | **NOT RUN** | N/A | Vertex AI returned `404 NOT_FOUND` for `gemini-2.5-flash` on project `buildwithgemini-516708`. |
| **Gemini Live (`gemini-live-2.5-flash-native-audio`)** | **EXECUTED** | **14/15 (93.3%)** | `H01` now **PASSED**; only `C01-confirm` failed (`t1=[] t2=['propose_action']`). |

### Observed Gemini Live Metrics
- **Tool Accuracy:** `91.7%`
- **Citation Rate:** `100.0%`
- **Refusal Accuracy:** `100.0%`
- **Latency:** `p50 = 5214.74ms`, `p95 = 8521.39ms`
- **Usage:** `tokens_in = 18511`, `tokens_out = 4739`, `audio_bytes = 6949258`

## 3. Known Limitations & Remaining Failure
1. **ADK Text Model Availability:** `gemini-2.5-flash` (`TEXT_MODEL`) is not accessible (`404 NOT_FOUND`) on the configured Vertex AI project/region (`buildwithgemini-516708`), so the ADK `InMemoryRunner` suite remains **NOT RUN**.
2. **`C01-confirm` Multi-Turn Confirmation:** Turn 1 returned `t1=[]` and Turn 2 called `propose_action` (`t2=['propose_action']`) instead of completing the expected confirmation sequence.

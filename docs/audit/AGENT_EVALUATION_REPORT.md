# Agent-Level Evaluation Report

**Branch:** `feature/production-hardening`  
**Evaluator:** `shiftvoice/eval/run_eval.py` -> `shiftvoice/eval/agent_report.md`

---

## 1. Layer 2 Status Separation
1. **ADK `InMemoryRunner` (`gemini-2.5-flash`, `us-central1`):** **`NOT RUN`** (`n = 0`) — `ClientError: 404 NOT_FOUND` for `projects/buildwithgemini-516708/locations/us-central1/publishers/google/models/gemini-2.5-flash`. Model access is not enabled on `buildwithgemini-516708` for `generate_content` publisher models.
2. **Authenticated Gemini Live Agent Eval (`gemini-live-2.5-flash-native-audio`, `us-central1`):** **`COMPLETED`** (`n = 15` turns using `get_live_tool_declarations()` and `dispatch_tool_call()`):
   - **Overall Pass Rate:** **13/15 (86.7%)**
   - **Tool Accuracy:** **83.3%**
   - **Citation Accuracy:** **100.0%**
   - **Refusal Accuracy:** **100.0%**
   - **Latency:** `p50 = 5979.17 ms`, `p95 = 8867.96 ms`
   - **Token Usage:** `tokens_in = 16,862`, `tokens_out = 4,928`, `audio_out = 7,435,018` bytes
   - **Failures (2/15):** `H01` (single-turn handover called `lookup_equipment` before `propose_action`) and `C01-confirm` (2-turn `propose_action` -> `confirm_action` did not complete confirmation in turn 2).

## 2. Reproducing
```bash
cd shiftvoice
PYTHONPATH=. .venv/bin/python -m eval.run_eval --agent-only
```
*(Requires GCP ADC on a project with Vertex AI Live API access.)*

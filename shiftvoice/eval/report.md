# ShiftVoice Component/Deterministic Evaluation Report (No LLM)

> **Scope:** Deterministic component & regression checks for guardrails, bilingual glossary, RAG retrieval, flow state machine, and noise suppression. **No LLM calls are made in this layer.** See [agent_report.md](agent_report.md) for real Gemini ADK agent-level evaluation.

- **Total cases:** 42
- **Overall pass:** 42/42 (100.0%)
- **Component latency:** p50 = 1764.58 ms, p95 = 2552.73 ms (n=42)
- **Retrieval backend:** `LocalKnowledgeSearch`
- **Flow state machine check:** PASS (final_phase=QUERY)

## Results by Category

| Category | Passed | Total | Accuracy |
| --- | ---: | ---: | ---: |
| knowledge | 12 | 12 | 100.0% |
| cross-language | 6 | 6 | 100.0% |
| slang | 8 | 8 | 100.0% |
| handover | 6 | 6 | 100.0% |
| actions | 6 | 6 | 100.0% |
| unanswerable | 4 | 4 | 100.0% |

## Noise Handling Benchmark (SNR 5 dB Plant Noise)

| Condition | Noise RMS | Filter Latency (ms) |
| --- | ---: | ---: |
| SNR 5 dB (Filter OFF) | 0.1779 | 0.0 |
| SNR 5 dB (RNNoise Fallback ON) | 0.1461 | 9.798 |

## Top Failures

No failures in this run.

# ShiftVoice Component/Deterministic Evaluation Report (No LLM)

> **Scope:** Deterministic component & regression checks for guardrails, bilingual glossary, RAG retrieval, flow state machine, and noise suppression. **No LLM calls are made in this layer.** See [agent_report.md](agent_report.md) for real Gemini ADK agent-level evaluation.

- **Total cases:** 50
- **Overall pass:** 49/50 (98.0%)
- **Component latency:** p50 = 2391.24 ms, p95 = 2600.29 ms (n=50)
- **Retrieval backend:** `LocalKnowledgeSearch`
- **Flow state machine check:** PASS (final_phase=QUERY)

## Results by Category

| Category | Passed | Total | Accuracy |
| --- | ---: | ---: | ---: |
| knowledge | 14 | 14 | 100.0% |
| cross-language | 6 | 6 | 100.0% |
| slang | 8 | 9 | 88.9% |
| handover | 6 | 6 | 100.0% |
| actions | 7 | 7 | 100.0% |
| unanswerable | 8 | 8 | 100.0% |

## Noise Handling Benchmark (SNR 5 dB Plant Noise)

| Condition | Noise RMS | Filter Latency (ms) |
| --- | ---: | ---: |
| SNR 5 dB (Filter OFF) | 0.1779 | 0.0 |
| SNR 5 dB (RNNoise Fallback ON) | 0.1461 | 8.998 |

## Top Failures

- **ADV02 (slang, en)**: got={'equipment_id': 'MTR-L3-014', 'confidence': 0.855, 'candidates': [{'id': 'MTR-L3-014', 'name': 'Line 3 Infeed Conveyor Motor', 'area': 'Line 3 - Infeed'}], 'matched_term': 'infeed motor', 'needs_confirmation': False}

# ShiftVoice Evaluation Report

- **Total cases:** 42
- **Overall pass:** 37/42 (88.1%)
- **Pipeline latency:** p50 = 0.08 ms, p95 = 0.79 ms

## Results by Category

| Category | Passed | Total | Accuracy |
| --- | ---: | ---: | ---: |
| knowledge | 11 | 12 | 91.7% |
| cross-language | 4 | 6 | 66.7% |
| slang | 8 | 8 | 100.0% |
| handover | 6 | 6 | 100.0% |
| actions | 6 | 6 | 100.0% |
| unanswerable | 2 | 4 | 50.0% |

## Noise Handling Benchmark (SNR 5 dB Plant Noise)

| Condition | Noise RMS | Filter Latency (ms) |
| --- | ---: | ---: |
| SNR 5 dB (Filter OFF) | 0.1779 | 0.0 |
| SNR 5 dB (RNNoise Fallback ON) | 0.1461 | 4.92 |

## Top Failures

- **K01 (knowledge, en)**: found=True top_score=0.781 got=['handovers.jsonl#HND-202', 'tickets.jsonl#TKT-101', 'MTR-01.md#S1.1', 'tickets.jsonl#TKT-102'] expected=['MTR-01.md#S1.2']
- **X02 (cross-language, ta-en)**: found=True top_score=0.6928 got=['tickets.jsonl#TKT-104', 'tickets.jsonl#TKT-105', 'handovers.jsonl#HND-203', 'tickets.jsonl#TKT-123'] expected=['SLR-01.md#S2.2']
- **X03 (cross-language, hi-en)**: found=True top_score=0.8424 got=['tickets.jsonl#TKT-108', 'handovers.jsonl#HND-201', 'tickets.jsonl#TKT-109', 'LBL-01.md#S3.1'] expected=['LBL-01.md#S3.2']

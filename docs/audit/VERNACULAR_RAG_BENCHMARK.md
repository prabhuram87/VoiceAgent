# Vernacular RAG & Hybrid FTS5 Benchmark Report

## 1. Implementation Summary
- **Files Modified/Added:**
  - `shiftvoice/backend/app/rag/glossary.py`
  - `shiftvoice/backend/app/rag/search.py` (`analyze_query`, SQLite FTS5/BM25 index, hybrid fusion, negation exclusion)
  - `shiftvoice/eval/vernacular_benchmark.py` (37 scenarios across English, Hinglish, Tanglish, mixed, negated, alarm codes, and refusal cases)
  - `shiftvoice/tests/test_vernacular_rag.py` (3 unit tests covering negation preservation/exclusion, BM25 & hybrid cited passages, and glossary resolution)

## 2. Offline Benchmark Results (`local_hash_fallback` / `local_hash_256`)
Command: `GOOGLE_GENAI_USE_VERTEXAI=false PYTHONPATH=. .venv/bin/python -m eval.vernacular_benchmark --offline`

| Mode | Top-1 | Top-3 | Eq Resolution | Negation | Refusal | P50 Latency | P95 Latency |
|---|---|---|---|---|---|---|---|
| `embedding` | 87.1% (27/31) | 100.0% (31/31) | 96.7% (29/30) | 100.0% (5/5) | 100.0% (4/4) | 0.26 ms | 0.71 ms |
| `bm25` | 93.5% (29/31) | 100.0% (31/31) | 96.7% (29/30) | 100.0% (5/5) | 75.0% (3/4) | 0.26 ms | 0.79 ms |
| `hybrid(alpha=0.85)` | 83.9% (26/31) | 100.0% (31/31) | 96.7% (29/30) | 100.0% (5/5) | 100.0% (4/4) | 0.31 ms | 0.86 ms |
| `hybrid(alpha=0.75)` | 87.1% (27/31) | 100.0% (31/31) | 96.7% (29/30) | 100.0% (5/5) | 100.0% (4/4) | 0.34 ms | 0.84 ms |

**Observed Failures (Offline):**
- `HI02`: equipment resolution expected `SLR-L3-004`, got `None` across all modes.
- `RF02` (`bm25` only): expected refusal, got `found=True score=0.4374 top1=PMP-01.md#S5.1`. Hybrid modes (`alpha=0.85` and `alpha=0.75`) restored `100.0% (4/4)` refusal accuracy.

## 3. Authenticated Vertex AI Benchmark Results (`gemini-embedding-001`)
Command: `PYTHONPATH=. .venv/bin/python -m eval.vernacular_benchmark` (partial run; process timed out/killed during `hybrid` evaluation after 120s+):
- `embedding`: Top-1 `80.6% (25/31)`, Top-3 `100.0% (31/31)`, Eq `96.7% (29/30)`, Neg `100.0% (5/5)`, Refusal `100.0% (4/4)`, `P50=2527.94ms`, `P95=2741.2ms`.
- `bm25`: Top-1 `93.5% (29/31)`, Refusal `75.0% (3/4)`, `P50=0.47ms`, `P95=1.89ms`.
- `hybrid` (Vertex AI live): **NOT COMPLETED** in that run due to >120s API latency across 37 queries x multiple alpha sweeps.

## 4. Unit Test Verification
- `tests/test_vernacular_rag.py` (3/3 passed in latest offline pytest run):
  - `test_negation_preserved_and_excluded_from_positive_expansion`
  - `test_bm25_and_hybrid_modes_return_cited_passages`
  - `test_glossary_resolves_hinglish_tanglish_and_ambiguous_terms`

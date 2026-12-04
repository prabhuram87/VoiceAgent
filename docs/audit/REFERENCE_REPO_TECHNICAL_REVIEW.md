# Reference Repository Technical Review (`Gupta-4388/yantravani-gemini-live`)

## 1. Repository Metadata & Licensing Assessment
- **Repository:** `https://github.com/Gupta-4388/yantravani-gemini-live`
- **License:** `None` (no open-source license declared in repository metadata).
- **Compliance Decision:** Because licensing is unclear (`license: None`), all architectural ideas were implemented independently in ShiftVoice without copying reference source files or code.

## 2. Observed Structure
- **Backend files:** `.env.example`, `app`, `cmms_client.py`, `data`, `db.py`, `live_adapter.py`, `main.py`, `pytest.ini`, `requirements.txt`, `smoke_test_live.py`, `tests`, `tools.py`, `transliterator.py`
- **Documentation files:** `01_ps_deep_research.md`, `02_selected_solution_blueprint.md`, `03_hack2skill_idea_submission.md`, `04_linkedin_ugc_post.md`, `05_stage2_field_validation.md`, `ppt_assets`

## 3. Architectural Patterns Evaluated & Adapted to ShiftVoice
| Capability Area | Reference Inspiration | Independent ShiftVoice Implementation |
|---|---|---|
| **Domain-Aware Transcript Normalization** | `live_adapter.py`, `transliterator.py` | Created `shiftvoice/backend/app/asr_normalizer.py` (`NormalizationResult`, `TranscriptNormalizer`, `normalize_transcript`) and wired it into `live_session.py` while preserving raw vs. normalized transcripts, negations, units, and ambiguity. |
| **Vernacular & Hybrid Retrieval** | Bilingual shop-floor query handling & FTS5/BM25 retrieval | Updated `shiftvoice/backend/app/rag/glossary.py` and `shiftvoice/backend/app/rag/search.py` (`analyze_query`, SQLite FTS5/BM25 index, hybrid fusion, negation exclusion). |
| **CMMS / ERP Integration** | `cmms_client.py` (sandbox + REST adapter pattern) | Created `shiftvoice/backend/app/cmms/` (`base.py`, `sandbox.py`, `rest.py`, `outbox.py`) backed by a durable SQLite outbox table so external CMMS outages never break local ActionGuard commits. |
| **Shop-Floor Observability & Benchmarks** | Field validation telemetry & noisy shop-floor evaluation | Extended `shiftvoice/backend/app/metrics.py` and added `shiftvoice/eval/vernacular_benchmark.py` and `shiftvoice/eval/field_benchmark.py`. |

## 4. Safety & Production-Hardening Guardrails Preserved
ShiftVoice did **not** weaken any existing production-hardening controls during this upgrade:
- `ActionGuard` atomic SQLite lifecycle (`PENDING` → `PROCESSING` → `COMPLETED` / `FAILED`) and confirmation TTL remain mandatory for all write tools.
- Fail-closed authentication, single-use WebSocket tickets, and session ownership remain enforced.
- SQLite WAL mode and outbox durability prevent external CMMS failures from failing local transactions.

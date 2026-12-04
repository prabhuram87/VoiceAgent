# ShiftVoice Prototype Business-Impact Benchmark

> [!IMPORTANT]
> **Synthetic Prototype Evaluation — No Production Savings Claimed**
> All measurements below were collected on a controlled, synthetic 10-scenario-per-dimension benchmark in a local development environment. **Do NOT extrapolate these numbers to production factory time savings, ROI, or OEE improvements.** See [Limitations](#limitations) and [What Remains Unvalidated in a Real Factory](#what-remains-unvalidated-in-a-real-factory) for details.

## 1. Test Setup

- **Repository / Branch**: `ShiftVoice` (`feature/hackathon-score-improvements`)
- **Benchmark Script**: [`shiftvoice/eval/business_benchmark.py`](file:///Users/sakthi/Documents/Voice_Agent/shiftvoice/eval/business_benchmark.py)
- **Command Executed**:
  ```bash
  cd shiftvoice && .venv/bin/python -m eval.business_benchmark
  ```
- **ShiftVoice Components Under Test**:
  - `guard.py` (`ActionGuard`: 6-field handover validation, equipment existence check, date format check, SHA-256 hash-gated confirmation)
  - `get_briefing.py` (`get_briefing`: SQLite query over open handovers and work orders sorted by severity `critical -> high -> medium -> low`, capped at top 5)
  - `search_knowledge.py` (`search_knowledge`: `LocalKnowledgeSearch` backed by `vertex_gemini_embedding` / `gemini-embedding-001`, 3072 dimensions, 50 indexed chunks, plus bilingual phrase/slang query normalization)
  - `lookup_equipment.py` (`GlossaryResolver`: English / Hinglish / Tanglish equipment slang resolution)
- **Database Isolation**: Runs against a fresh temporary SQLite database (`tempfile.TemporaryDirectory` via `DB_PATH` + `seed_database(force=True)`) so production/dev `shiftvoice.db` state is untouched.
- **Embedding Index**: `vertex_gemini_embedding` (`gemini-embedding-001`, `3072` dims, `50` chunks, index warmup `3.51 ms`).

## 2. Number of Scenarios

Each of the 5 evaluation dimensions was tested on **10 controlled synthetic scenarios** (50 scenario evaluations total across the 5 dimensions):

1. **Handover Capture & Validation Latency (`CAPTURE_SCENARIOS`)**: 10 Line 3 equipment handover records (`MTR-L3-014`, `LBL-L3-002`, `SLR-L3-004`, `SLR-L3-005`, `PMP-L3-011`, `MTR-L3-015`, `PRS-L3-006`, `CHK-L3-007`, `COD-L3-008`, `SEN-L3-019`) with spoken slang terms.
2. **Handover Field Completeness (`COMPLETENESS_SCENARIOS`)**: 10 handover inputs — 5 complete structured records and 5 incomplete/invalid free-text-derived records (missing `open_risk`, `follow_up_due`, `owner`, `action_taken`, unverified slang `equipment_id`, or invalid date `"tomorrow"`).
3. **Open Safety Risk Detection (`benchmark_dim3_safety_risk_detection`)**: 10 repeated runs against the seeded `handovers.jsonl` dataset (10 handovers, including `HND-201` critical and `HND-202` high open risks).
4. **Maintenance Procedure Lookup (`PROCEDURE_SCENARIOS`)**: 10 English queries targeting specific sections across `MTR-01.md`, `SLR-01.md`, `LBL-01.md`, `CNV-01.md`, `PMP-01.md`, and `SAF-01.md`.
5. **Cross-Language Fault Retrieval (`CROSS_LANG_SCENARIOS`)**: 10 romanized Hinglish (`hi`, 5 queries) and Tanglish (`ta`, 5 queries) fault queries mapped to expected English manual sections and past tickets.

## 3. Measurement Method

- **Wall-clock latency** was measured in Python using `time.perf_counter()` (reported in milliseconds: `mean`, `p50`, `p95`, `min`, `max`).
- **Dimension 1 (Capture & Validation)**: Compared `lookup_equipment` + `ActionGuard.propose_action` + `ActionGuard.confirm_action` + `log_handover` (SQLite insert + audit log) against a simulated manual baseline that linearly scans `equipment.json` and appends an unvalidated JSONL line to disk.
- **Dimension 2 (Completeness)**: Checked presence of all 6 required handover fields (`equipment_id`, `issue`, `action_taken`, `open_risk`, `follow_up_due`, `owner`) in an unvalidated free-text baseline vs `ActionGuard` rejection rate on incomplete inputs and persisted field completeness.
- **Dimension 3 (Safety Risk Detection)**: Compared `get_briefing("Line 3", "Morning")` top-5 output against (a) a simulated chronological tail-5 raw log scan of `handovers.jsonl` (`HND-206..HND-210`) and (b) a full linear scan of `handovers.jsonl`. Measured top-5 recall of critical/high open risks (`HND-201`, `HND-202`) and `HND-201` rank.
- **Dimension 4 & 5 (Retrieval)**: Compared `search_knowledge(..., top_k=4)` (plus `lookup_equipment` for Dim 5) against `_linear_keyword_scan` (reading `8,003` bytes of `manuals/*.md` and `tickets.jsonl` from disk per query and ranking by case-insensitive token overlap). Measured `Hit@4`, Mean Reciprocal Rank (`MRR`), `mean_top_score`, and latency. In Dim 5, also measured `Hit@4` when restricted to English manuals only (`manuals/*.md`).

## 4. Actual Measured Results

### Summary Table

| Dimension | Metric | Simulated Manual Baseline | ShiftVoice Pipeline |
|---|---|---|---|
| **1. Capture & Validation Latency** (n=10) | Mean / p50 / p95 (ms) | `0.068` / `0.06` / `0.132` ms | `1.498` / `1.305` / `3.044` ms |
| **2. Required Field Completeness** (n=10) | Fully Complete Records (6/6) | `50.0%` (5/10); mean fields `83.3%` | `100.0%` persisted (`5/5` incomplete rejected) |
| **3. Open Safety Risk Detection** (n=10) | Critical/High Top-5 Recall | `0.0%` (tail-5 scan; `HND-201` absent) | `100.0%` (`HND-201` at rank `#1`, `HND-202` `#2`) |
| **3. Open Safety Risk Latency** (n=10) | Mean / p50 / p95 (ms) | `0.035` / `0.034` / `0.045` ms (tail-5) | `0.122` / `0.119` / `0.149` ms |
| **4. Procedure Lookup** (n=10, EN) | Hit@4 / MRR | `100.0%` (10/10) / `0.9` | `100.0%` (10/10) / `0.8333` (`top_score` `0.9218`) |
| **4. Procedure Lookup Latency** (n=10) | Mean / p50 / p95 (ms) | `2.207` / `1.784` / `5.321` ms | `2636.996` / `2559.044` / `3254.791` ms |
| **5. Cross-Language Retrieval** (n=10, HI/TA) | Hit@4 / MRR (full corpus) | `100.0%` (10/10) / `1.0` | `100.0%` (10/10) / `0.95` (`top_score` `0.9068`) |
| **5. Cross-Language -> English Manual** (n=10) | Hit@4 (`manuals/*.md` only) | `80.0%` (8/10) | `80.0%` (8/10) |
| **5. Cross-Language Latency** (n=10) | Mean / p50 / p95 (ms) | `1.681` / `1.791` / `1.952` ms | `2316.564` / `2462.887` / `3194.519` ms |

### Key Observations from Measured Data

1. **Deterministic Validation Overhead is Negligible (`~1.43 ms`)**: `ActionGuard` + `GlossaryResolver` + SQLite persistence adds ~1.43 ms mean latency over raw unvalidated JSONL file append (`1.498 ms` vs `0.068 ms`), while blocking 100% (`5/5`) of incomplete or invalid handovers before persistence.
2. **Severity-Sorted Briefing Prevents Tail-Scan Blind Spots**: A chronological tail-5 scan of `handovers.jsonl` returns `HND-206..HND-210` and misses both `HND-201` (critical) and `HND-202` (high) (`0.0%` recall). `get_briefing` surfaces `HND-201` at rank `#1` and `HND-202` at rank `#2` in `0.122 ms` mean latency.
3. **Vertex Embedding Latency vs Small-Corpus Keyword Scan**: Because `search_knowledge` makes a remote Vertex AI `gemini-embedding-001` API call per query, mean lookup latency is `2.32s–2.64s` vs `1.68–2.21 ms` for an in-process linear scan over an `8,003`-byte corpus. On this small 50-chunk corpus, shared English loanwords (`motor`, `sealer`, `jam`, `vacuum`, `sticker`) also allowed the naive keyword scan to match `8/10` English manual targets and `10/10` overall (via Hinglish/Tanglish `tickets.jsonl`). Semantic embeddings primarily add value when queries paraphrase symptoms without shared loanwords or when corpus size grows beyond simple keyword scanning.

## 5. Limitations

- **Synthetic, Small-Scale Corpus**: Only 10 scenarios per dimension, 6 short manuals (`8,003` bytes total with `tickets.jsonl`), and 10 seeded handovers. Linear file scanning appears artificially fast (`~2 ms`) at `8 KB` and would degrade as logs/manuals scale to thousands of pages.
- **No End-to-End LLM / Voice Turn in This Benchmark**: `business_benchmark.py` evaluates deterministic backend components (`guard.py`, `get_briefing.py`, `search_knowledge.py`, `lookup_equipment.py`) directly, excluding Gemini Live audio streaming, VAD, TTS readback, and LLM tool-calling latency.
- **Simulated Manual Baseline**: The manual baseline models programmatic file reads/writes in Python rather than human typing, paper logbook handwriting, or walking to a binder/terminal.
- **Shared Loanwords in Romanized Queries**: Romanized Hinglish/Tanglish maintenance queries naturally contain English technical loanwords (`motor`, `sealer`, `vacuum`, `jam`, `sticker`), which inflates naive keyword-scan recall on a small corpus.

## 6. What Remains Unvalidated in a Real Factory

- **Real Technician Speaking Speed & Turn-Taking**: Actual voice capture duration, pauses, code-switching mid-sentence, and confirmation friction during live shift handovers.
- **Ambient >85 dB Acoustic WER**: Speech recognition accuracy on real shop-floor machinery noise (conveyors, pneumatics, sealers) with standard headsets or mobile mics.
- **CMMS / ERP Integration (SAP PM / IBM Maximo)**: Bidirectional sync, work-order schema mapping, master-data governance, and authentication with plant maintenance systems.
- **Shift Adoption & Operational Behavior**: Whether technicians trust voice readback confirmations, complete all 6 fields under time pressure, and act on `get_briefing` alerts across consecutive shifts.
- **Scale & Network Resilience**: `gemini-embedding-001` latency and fallback behavior on intermittent plant Wi-Fi/LTE and with thousands of historical work orders and multi-hundred-page OEM PDFs.

# Equipment Ambiguity & Resolution Report (`ADV02`)

- **Base Commit SHA:** `d2befe87b26dabd0868189157f8b5a49a5e7ae8d`
- **Branch:** `feature/agent-reliability-cmms-recovery`

## 1. Root Cause
In `shiftvoice/backend/app/rag/glossary.py`:
1. Generic equipment terms (`"motor"`, `"packaging machine"`) were missing from `shiftvoice/data/glossary.json`.
2. Step 3 fuzzy fallback scored `"motor overheating"` against `"infeed motor"` using `rapidfuzz.fuzz.WRatio` alone, producing `0.855` (`>= 0.80` auto-select threshold) even though `"infeed"` was absent from the query.
3. Conflicting multiple equipment IDs in one query (e.g., `"MTR-L3-014 and MTR-L3-015"`) fell through to fuzzy matching instead of returning `needs_confirmation=True`.

## 2. Fix Implemented
- **`shiftvoice/data/glossary.json`:** Added ambiguous entries `"motor"` (`["MTR-L3-014", "MTR-L3-015"]`) and `"packaging machine"` (`["MTR-L3-014", "MTR-L3-015", "SLR-L3-004", "SLR-L3-005", "LBL-L3-002", "LBL-L3-003"]`), plus unique aliases `"first motor"` (`["MTR-L3-014"]`) and `"last motor"` (`["MTR-L3-015"]`).
- **`shiftvoice/backend/app/rag/glossary.py`:**
  - Conflicting known IDs (`len(known_ids) > 1`) immediately return `equipment_id=None`, `needs_confirmation=True`, and all matching candidates.
  - Substring matching prefers the longest/most specific boundary-matched glossary term so `"infeed motor"` takes precedence over `"motor"`.
  - Fuzzy fallback caps `fuzz.WRatio` at `0.75` (`needs_confirmation=True`) unless `fuzz.token_sort_ratio >= 78`.

## 3. Tests & Verification
- **`shiftvoice/tests/test_glossary.py`:** `5/5` passed (`test_equipment_ambiguity_and_precision_cases` covers `motor overheating`, `conveyor motor`, `infeed motor`, `outfeed motor`, `first motor`, `last motor`, `sealer`, `packaging machine`, `MTR-L3-014`, `MTR-L3-999`, `MTR-L3-014 and MTR-L3-015`, `machine 04`).
- **Component Eval (`eval.run_eval --component-only`):** **50/50 (100.0%)** passed (`ADV02` **PASS**; `p50=2415.67ms`, `p95=2929.9ms`).
- **Remaining Limitations:** Novel generic descriptions not in `glossary.json` or `equipment.json` still rely on the `< 0.80` confirmation gate; `needs_confirmation=True` is returned whenever confidence `< 0.80` or multiple candidates match.

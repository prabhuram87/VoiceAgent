# Transcript Normalization Report

## 1. Implementation Summary
- **Module:** `shiftvoice/backend/app/asr_normalizer.py`
- **Public API:** `NormalizationResult`, `TranscriptNormalizer`, `normalize_transcript`
- **Live Session Wiring:** Integrated into `shiftvoice/backend/app/live_session.py` (`input_transcription` sends both raw and normalized transcripts without mutating the original user speech).

## 2. Capabilities Implemented
- **Canonical Equipment ID Normalization:** Normalizes ASR phonetic variations (e.g., `VMC-04`, `MTR-L3-014`).
- **Alarm Code Normalization:** Normalizes spoken alarm codes (e.g., `"alarm four zero one two on VMC 04"` → `Alarm 4012`, `"alarm forty twelve popped up"` → `Alarm 4012`, `"showing E zero four error"` → `E04`).
- **Spare Part SKU Normalization:** Normalizes spaced/phonetic SKUs (e.g., `"S K F six two zero five two R S"` → `SKF-6205-2RS`, `"B R G 6205 2RS"` → `BRG-6205-2RS`, `"S E N L B L opt"` → `SEN-LBL-OPT`).
- **Vernacular & Configurable Vocabulary:** Handles English, Hinglish, and Tanglish phonetic maintenance transcripts and supports custom vocabulary dictionaries.

## 3. Safety & Determinism Guarantees
- **Raw vs. Normalized Separation:** Original user transcript is preserved unaltered.
- **Negation Preservation:** Negation tokens (`nahi`, `illa`, `not`) are preserved (e.g., `"coolant low nahi hai"`, `"vibration illa"`, `"do not bypass LOTO interlock"`).
- **Safety-Critical Terms & Units:** Safety-critical instructions (e.g., LOTO interlocks) and measurement units are never silently altered.
- **Ambiguity & Conflict Handling:** Ambiguous equipment mentions (`"conveyor motor making noise"`, `"sealer not heating"`, `"labeller jamming"`) and conflicting equipment IDs or measurements are surfaced for clarification rather than collapsed into a single equipment ID.

## 4. Test Verification
- **Test File:** `shiftvoice/tests/test_transcript_normalization.py`
- **Latest Offline Pytest Run:** Included in `116 passed, 7 deselected in 7.64s` (covering 27 normalization test cases across equipment IDs, alarm codes, SKUs, Tamil/Hindi phonetics, custom vocabulary, negations, safety terms, units, ambiguity, conflicts, and `live_session.py` wiring).

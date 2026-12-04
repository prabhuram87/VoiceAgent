# Confirmation Flow Fix Report (`C01-confirm`)

- **Base Commit SHA:** `d2befe87b26dabd0868189157f8b5a49a5e7ae8d`
- **Branch:** `feature/agent-reliability-cmms-recovery`

## 1. Root Cause
In `shiftvoice/eval/agent_report.md` (`C01-confirm`), `gemini-live-2.5-flash-native-audio` started in `Phase.QUERY` (`query.md`). Because neither `base.md` nor `query.md` explicitly required calling `propose_action` immediately for write requests, Turn 1 could respond verbally without calling `propose_action` (`t1=[]`), causing Turn 2 (`"Yes, please confirm and execute that work order."`) to call `propose_action` instead of `confirm_action`. Additionally, `dispatch_tool_call` in `registry.py` did not block a duplicate `propose_action` while in `Phase.CONFIRM`, and `[Phase Update]` in `eval/run_eval.py` did not surface the active `pending_id`.

## 2. Fix Implemented
- **`shiftvoice/backend/app/prompts/base.md` & `query.md`:** Explicitly instruct the model to call `propose_action` immediately for write requests and read back the proposal for explicit yes/no confirmation.
- **`shiftvoice/backend/app/prompts/confirm.md`:** Explicitly instruct the model not to call `propose_action` again while confirming or rejecting.
- **`shiftvoice/backend/app/guard.py`:** Added `ActionGuard.get_active_pending(session_id)` to query the latest non-expired `PENDING` action from SQLite (surviving reconnects).
- **`shiftvoice/backend/app/tools/registry.py`:** In `Phase.CONFIRM`, `dispatch_tool_call("propose_action", ...)` refuses duplicate proposals when an active `PENDING` action exists and returns `existing_pending_id`.
- **`shiftvoice/eval/run_eval.py`:** Surfaces `Active pending_id awaiting confirmation: <pending_id>` in the `[Phase Update]` context when transitioning to `CONFIRM`.

## 3. Tests & Verification
- **`shiftvoice/tests/test_confirmation_flow.py`:** `3/3` passed (two-turn confirmation, duplicate `propose_action` blocked in `CONFIRM`, duplicate `confirm_action` blocked, explicit rejection, wrong-session isolation, reconnect recovery, expired pending action).
- **`shiftvoice/tests/test_guard.py`:** `11/11` passed.
- **Real Gemini Live Evaluation (`eval.run_eval --agent-only` at `2026-12-04T16:25:59Z`):** **15/15 (100.0%)** passed; `C01-confirm` **PASS** (`propose_action, confirm_action`, `6830.08 ms`, `"Work order WO-0A8E1DA9 has been created for MTR-L3-014 to check the fan belt."`).
- **Remaining Limitations:** Live model tool invocation remains subject to LLM non-determinism across runs; `ActionGuard` enforces confirmation server-side regardless of model behavior.

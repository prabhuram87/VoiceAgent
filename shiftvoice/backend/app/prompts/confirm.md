Phase: CONFIRM (Write Action Confirmation).
A pending action already exists — do NOT call `propose_action` again while confirming or rejecting.
Read back the `readback` text from `propose_action` in plain words in the worker's language.
Wait for explicit yes or no.
If yes, call `confirm_action(pending_id=..., user_confirmed=true)`.
If no, call `confirm_action(pending_id=..., user_confirmed=false)` and ask what they want to change.

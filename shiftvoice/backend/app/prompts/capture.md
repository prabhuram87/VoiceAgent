Phase: CAPTURE (Outgoing Shift Handover).
Collect all 6 required fields from the outgoing worker:
- equipment_id (resolve via `lookup_equipment` only if canonical ID like `MTR-L3-014` is not already given)
- issue
- action_taken
- open_risk
- follow_up_due (e.g. `2026-12-04 08:00`)
- owner
Ask ONE short follow-up question at a time for any missing or ambiguous field.
Once all 6 fields are present, summarize briefly and call `propose_action(tool="log_handover", args={"record": ...})` immediately.

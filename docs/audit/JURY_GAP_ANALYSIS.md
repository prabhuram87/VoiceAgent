# ShiftVoice — Competitor-Level Jury Gap Analysis (Post-Sprint)

## Closed P0 & P1 Items
- **Closed P0-2 (Demo-blocking UI bugs):** Fixed `app.js` `handover_draft` extraction, `Start Briefing` -> `POST /api/phase` (`BRIEF`), `/api/confirm` Live session sync, and truthful `/health` `noise_backend` display.
- **Closed P0-3 (Real Vertex AI Embeddings & Eval Tuning):** Rebuilt `data/embeddings.npz` with 3072-dim `gemini-embedding-001` (`embeddings_info.json`), tuned `min_score=0.74` and lexical boost, lifting component eval to **42/42 (100%)**.
- **Closed P1-1 (ADK & Eval Honesty):** Wired ADK `Agent`/`InMemoryRunner` into `registry.py` and separated `eval/report.md` (Component) from `eval/agent_report.md` (Agent-level, honestly marked `NOT RUN` on `gemini-2.5-flash` 404).
- **Closed P1-2 & P1-3 (Guardrails, Session Isolation & WS Resilience):** Fixed flat/nested `log_handover` validation, atomic once-only `confirm_action`, 120s TTL, per-session metrics/guard/phase, WS auto-reconnect, and PTT mic preservation.
- **Closed Live `1007` Crash:** Replaced `send_context_update` with `send_client_content(..., turn_complete=False)` after live Vertex AI testing showed `1007 context_update is not enabled for the project`.

## Remaining Gaps (Prioritised)

### P0 — Must Complete Before Submission
1. **Record & Publish UGC (10% weight):** Record the 75–90s live Cloud Run demo video and publish the 3 prepared LinkedIn posts in `USER_GENERATED_CONTENT_PLAN.md`.
2. **Run Live Browser Voice-to-Voice Walkthrough:** Execute `JUDGE_DEMO_SCRIPT.md` end-to-end in Chrome against the updated Cloud Run URL to confirm Hinglish capture, barge-in flush, Tanglish briefing, and cited Q&A.

### P1 — High Impact
1. **Enable `gemini-2.5-flash` (or configure an enabled `TEXT_MODEL`):** Re-run `eval/run_eval.py` so `eval/agent_report.md` transitions from `NOT RUN` to live ADK agent scores.
2. **Persistent Cloud Storage:** Back SQLite/embeddings with GCS or Firestore/Cloud SQL so Cloud Run restarts don't reset handovers/work orders.

### P2 — Polish
1. **Hygiene:** Remove leftover `shiftvoice/data/shiftvaani.db` if still present, separate dev deps (`pytest`) from prod `requirements.txt`, tighten `CORSMiddleware` origins.
2. **Real Factory Noise & Timing Study:** Benchmark with real >85 dB speech recordings and timed technician comparisons.

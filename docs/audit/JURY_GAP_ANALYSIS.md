# ShiftVoice — Competitor-Level Jury Gap Analysis

## 1. What Makes ShiftVoice Memorable to Google Cloud Judges
1. **Real-Time Industrial Voice UX, Not a Text Wrapper:** Native 16 kHz/24 kHz PCM bidirectional streaming with Vertex AI `gemini-live-2.5-flash-native-audio`, server-side semantic VAD, and instant client-side audio queue flush (`flushAudioPlayback()` in `frontend/app.js:76-90`) on barge-in.
2. **Authentic Shop-Floor Code-Switching:** Handles Hinglish (`dabba sealer`, `shuru wala motor`), Tanglish (`mudal motor`, `kaathu pump`), and English while keeping canonical asset/part IDs (`MTR-L3-014`, `SEN-LBL-OPT`) in English.
3. **Zero-Trust Write Governance (`ActionGuard`):** Voice AI cannot mutate plant records directly (`registry.py:204-208` hard-blocks direct write calls). Every write requires `propose_action` -> spoken read-back -> `confirm_action` with SHA-256 `args_hash` + 60s TTL + SQLite `audit_log`.
4. **Closed-Loop Knowledge Flywheel:** Confirming `save_knowledge_entry` persists to SQLite and immediately indexes into vector search (`LocalKnowledgeSearch.add_entry`), making newly resolved fixes retrievable on the very next query.

## 2. The One Demonstration That Makes Judges Understand Value Immediately
**A 30-second Hinglish handover + barge-in + safety-first Tanglish briefing:**
An outgoing technician speaks Hinglish over line noise (*"Line 3 ka conveyor motor garam ho raha tha..."*); ShiftVoice catches the ambiguity (`MTR-L3-014` vs `MTR-L3-015`), reads back the structured 6-field handover, gets interrupted mid-sentence (*"Haan, confirm karo"*), flushes audio instantly, logs the record, and then briefs the incoming Tanglish technician starting with the critical bypassed safety sensor (`SEN-LBL-OPT`, `handovers.jsonl#HND-201`).

## 3. Biggest Reasons ShiftVoice Might Lose Today
1. **Zero UGC Score (0 / 10 points):** No demo video, no LinkedIn posts, no technical write-up.
2. **Unsupported Architecture Claims:** `README.md` claims Google ADK and `gemini-embedding-001`, but `build_adk_tools()` is dead code and `data/embeddings.npz` on disk is 256-dim local hash fallback.
3. **Visible Live-Demo Bugs:** `app.js:234` fails to populate the "Handover Record (Live)" card on `confirm_action`; `Start Briefing` doesn't switch phase to `BRIEF`; `noiseMode` defaults to `"off"` overriding Cloud Run's `NOISE_FILTER=rnnoise`.
4. **Weak Eval Rigor & Thresholds:** `eval/run_eval.py` hardcodes Python calls for `handover`/`actions` instead of testing an agent, `unanswerable` refusal is 50% (2/4), and `cross-language` is 66.7% (4/6).
5. **Ephemeral Cloud Run State:** Local SQLite and `.npz` lose all data on container restart/scale-to-zero.

## 4. Unnecessary Distractions to Avoid
- Do **not** build custom VAD (Gemini Live's built-in semantic VAD is the right choice).
- Do **not** build a full SAP PM / Maximo connector before fixing P0 demo bugs, real embeddings, and UGC.
- Do **not** add complex multi-page dashboards; the single-page 3-column layout is ideal for a 2-minute judge demo.

---

## 5. Prioritised Gaps (P0 / P1 / P2)

### P0 — Must Fix Before Judging / Demo
- **P0-1 (UGC = 10% weight):** Record a 75–90s live demo video and publish LinkedIn + technical write-up posts.
- **P0-2 (Demo-breaking UI bugs):** Fix `app.js:234` (`msg.result.result?.handover_draft`), `/api/confirm` -> Live session sync (`inject_text_turn`), `Start Briefing` -> `POST /api/phase` (`BRIEF`), and `noiseMode` sync from `/health`.
- **P0-3 (Real Vertex AI Embeddings & Eval Tuning):** Rebuild `data/embeddings.npz` using `gemini-embedding-001` (3072-dim), tune `min_score` and lexical boost (`+0.25` in `search.py:74`) to lift `cross-language` and `unanswerable` above 85%.
- **P0-4 (Live E2E Voice Verification):** Run and record an end-to-end live audio test on Cloud Run covering Hinglish capture, barge-in, Tanglish briefing, and knowledge write-back.

### P1 — High Impact (Credibility & Architecture)
- **P1-1 (ADK Honesty / Wiring):** Either wire `google-adk` `Runner` into `eval/run_eval.py` (replacing hardcoded `handover`/`actions` calls) and runtime orchestration, or remove the ADK claim from `README.md`.
- **P1-2 (Guardrail & Session Isolation):** Fix `guard.py:64-76` flat-args `log_handover` validation bypass; raise confirmation TTL to 120–180s for live Q&A; scope `ActionGuard`, `MetricsCollector`, and `POST /api/phase` per `session_id`.
- **P1-3 (Resilience):** Add WebSocket auto-reconnect in `app.js` and preserve mic stream when toggling Push-to-Talk.
- **P1-4 (Persistent Cloud Storage):** Back SQLite/embeddings with GCS / Firestore / Vertex AI Vector Search (or pin `--max-instances=1` + Cloud Storage sync for hackathon demo).

### P2 — Polish & Enterprise Hardening
- **P2-1 (Hygiene):** Remove leftover `shiftvoice/data/shiftvaani.db`, fix `.venv/bin/pytest` shebang, separate dev/test deps (`pytest`) from prod `requirements.txt`, tighten `CORSMiddleware` origins.
- **P2-2 (Noise Filter Accuracy):** Label the spectral-gate suppressor honestly in UI/docs (or install real `pyrnnoise`), and benchmark with real speech + plant noise instead of a 440 Hz sine wave.
- **P2-3 (Enterprise Auth & Webhook):** Add Cloud Run IAP/auth or demo token and a real webhook/email adapter for `flag_safety_issue`.

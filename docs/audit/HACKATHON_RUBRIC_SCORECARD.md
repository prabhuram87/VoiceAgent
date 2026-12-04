# ShiftVoice — Hackathon Rubric Scorecard

**Evaluation Target:** `/Users/sakthi/Documents/Voice_Agent/shiftvoice` (originally specified as ShiftVaani)  
**Benchmark Criteria:** Build with Google Gemini 2026 Judging Rubric  
**Audit Mode:** Read-only evidence-based assessment (no code modified)  
**Overall Weighted Score:** **50.30 / 100**  
**Final Verdict:** **Competitive with major improvements**

---

## Weighted Scorecard

| Criterion | Weight | Score (0–5) | Weighted (/100) | Verified Evidence | Key Gaps |
|---|---:|---:|---:|---|---|
| **Gemini Enterprise capability** | 25% | **2.5** | **12.50** | Real Vertex AI Gemini Live (`gemini-live-2.5-flash-native-audio`) 16kHz/24kHz PCM streaming, VAD, barge-in (`interrupted`), transcriptions, `send_tool_response`, mid-session `send_context_update` (`live_session.py`); `gemini-embedding-001` API path (`ingest.py:74-77`); live Cloud Run service (`/health` 200 OK). | `google-adk` is dead code (`build_adk_tools` in `registry.py:213-252` is never called); `TEXT_MODEL` (`gemini-2.5-flash`) is unused; `data/embeddings.npz` on disk is 256-dim `_local_hash_embed` fallback, not 3072-dim `gemini-embedding-001`; no Vertex AI Search / RAG Engine / Vector Search; `--allow-unauthenticated` (no IAM/auth); ephemeral SQLite/`.npz` on Cloud Run; `flag_safety_issue` is a mock. |
| **Product quality & execution** | 25% | **2.2** | **11.00** | Clean FastAPI + `AudioWorklet` pipeline; `15/15` unit/integration tests pass (`python -m pytest -v`); `ActionGuard` enforces SHA-256 `args_hash`, 60s TTL, rate limit, and SQLite `audit_log`; `eval/report.md` shows `37/42` (88.1%) offline pass. | Live E2E voice-to-voice audio (Hinglish/Tanglish/barge-in) is **UNVERIFIED** in automated tests; `app.js:234` checks `msg.result.handover_draft` instead of `msg.result.result?.handover_draft` (live handover card stays blank); `/api/confirm` does not notify Gemini Live; `app.js:11,189` overrides Cloud Run `NOISE_FILTER=rnnoise` to `"off"`; `pyrnnoise`/`df` are absent & stubbed (`noise.py:54-58`); `eval/run_eval.py` hardcodes Python calls for `handover`/`actions`; `cross-language` 66.7% & `unanswerable` 50.0%; global `_global_metrics`/`_global_guard`/`POST /api/phase` mutate all sessions; no WS auto-reconnect; `guard.py` flat-args bypass; leftover `shiftvaani.db`. |
| **Use case & business impact** | 20% | **3.5** | **14.00** | Realistic Packaging Line 3 maintenance domain (`equipment.json`: 12 assets, `stock.json`: 26 parts, `glossary.json`: 45 EN/HI/TA terms, 6 SOPs, `tickets.jsonl`: 25 tickets, `handovers.jsonl`: 10 handovers with critical hidden risk `HND-201` bypassed `SEN-LBL-OPT`); 6-field schema gate + severity-sorted briefing + knowledge write-back flywheel. | 100% synthetic data; no SAP PM / Maximo / SCADA integration; mocked supervisor notifications (`flag_safety_issue.py:15`); no timed technician baseline study yet. |
| **Innovation & presentation** | 20% | **3.2** | **12.80** | Strong differentiation vs. text chatbots: hands-free code-switched voice (EN/HI/TA), instant client-side `flushAudioPlayback()` on barge-in, ambiguity clarification (`MTR-L3-014` vs `MTR-L3-015`), cryptographic `ActionGuard` gate, live knowledge write-back (`save_knowledge_entry`). | Live-demo risks: `app.js:234` handover card won't populate, `Start Briefing` button (`app.js:358`) doesn't switch phase to `BRIEF`, 60s TTL can expire during judge Q&A, `min_score=0.35` permits false-positive RAG hits (`U01`, `U04`). |
| **User Generated Content** | 10% | **0.0** | **0.00** | Root `README.md` (157 lines) and `eval/report.md` exist in the repository. | **0** published LinkedIn/X posts, **0** demo videos/GIFs, **0** technical blog posts, **0** measurable engagement metrics in the repo. |
| **Total** | **100%** | — | **50.30 / 100** | | |

---

## Score Justification & Verification Commands

- **Unit & Integration Tests:** `.venv/bin/python -m pytest -v` inside `shiftvoice/` -> **15 passed in 0.61s** (`test_guard.py`, `test_glossary.py`, `test_flow.py`, `test_api_and_rag.py`).
- **ADK Usage Check:** `grep -rn "build_adk_tools\|google\.adk" backend/` -> only `backend/app/tools/registry.py:7,213` (unused at runtime).
- **Cloud Run Health:** `curl -sS https://shiftvoice-929502934701.us-central1.run.app/health` -> `200 OK` (`{"status":"ok","service":"shiftvoice","live_model":"gemini-live-2.5-flash-native-audio","noise_filter":"rnnoise"}`).
- **Embeddings Index Inspection:** `shiftvoice/data/embeddings.npz` shape `(53, 256)` (`_local_hash_embed` fallback, not 3072-dim `gemini-embedding-001`).
- **Offline Evaluation:** `shiftvoice/eval/report.md` -> **37/42 (88.1%)**, with `cross-language` **4/6 (66.7%)** and `unanswerable` **2/4 (50.0%)**.

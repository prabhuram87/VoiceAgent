# ShiftVoice — Hackathon Rubric Scorecard (Post-Sprint)

**Evaluation Target:** `/Users/sakthi/Documents/Voice_Agent/shiftvoice` on branch `feature/hackathon-score-improvements`  
**Benchmark Criteria:** Build with Google Gemini 2026 Judging Rubric  
**Overall Weighted Score:** **68.60 / 100** (up from **50.30 / 100**)  
**Verdict:** **Strong contender**

---

## Weighted Scorecard

| Criterion | Weight | Score (0–5) | Weighted (/100) | Verified Evidence | Remaining Gaps |
|---|---:|---:|---:|---|---|
| **Gemini Enterprise capability** | 25% | **3.4** | **17.00** | Verified Vertex AI `gemini-live-2.5-flash-native-audio` (`3068.5 ms` connect, `check_spare_stock` tool call, `409` tokens `usage_metadata`, `send_client_content` phase-update fix); real 3072-dim `gemini-embedding-001` index (`data/embeddings.npz` + `embeddings_info.json`) with `REQUIRE_VERTEX_EMBEDDINGS` guard; Google ADK `Agent`/`InMemoryRunner` wired in `registry.py` & `eval/run_eval.py`. | `gemini-2.5-flash` returned `404 NOT_FOUND` on `buildwithgemini-516708` (`eval/agent_report.md` = `NOT RUN`); no Vertex AI Search / RAG Engine; Cloud Run `--allow-unauthenticated`; ephemeral SQLite. |
| **Product quality & execution** | 25% | **3.8** | **19.00** | **45/45** pytest tests passing; **42/42 (100%)** component evals passing (`eval/report.md`); fixed `app.js` handover card, `Start Briefing` phase switch, truthful `/health` `noise_backend`, WS auto-reconnect, PTT mic preservation, per-session `ActionGuard`/`Metrics`/phase isolation, atomic once-only `confirm_action` + Live sync, 120s TTL, flat & nested `log_handover` validation. | Agent-level eval `NOT RUN` (404); automated browser audio E2E not yet run; `pyrnnoise`/`df` absent (spectral-gate fallback). |
| **Use case & business impact** | 20% | **4.0** | **16.00** | Realistic Packaging Line 3 domain + reproducible `eval/business_benchmark.py` (`BUSINESS_IMPACT_BENCHMARK.md`): `100%` completeness enforcement vs `50%` baseline, `100%` critical risk recall (`HND-201` #1) vs `0%` tail-5 scan, `100%` Hit@4 cross-language (`MRR 0.95`). | Synthetic dataset only; no real factory acoustic/human timing study or CMMS/SCADA integration. |
| **Innovation & presentation** | 20% | **3.9** | **15.60** | Live-demo blockers resolved (`handover_draft`, `Start Briefing`, `1007` phase crash, 120s TTL, truthful noise UI, `Audio Flush` metric); updated `JUDGE_DEMO_SCRIPT.md`. | 75–90s demo video not yet recorded/uploaded. |
| **User Generated Content** | 10% | **0.5** | **1.00** | 3 ready-to-publish LinkedIn posts (`@GoogleCloud`, `@YourStory`, `@Hack2skill`, `#BuildwithGemini`) + 75–90s shot list in `USER_GENERATED_CONTENT_PLAN.md`. | **0** published URLs, **0** recorded videos, **0** engagement metrics yet. |
| **Total** | **100%** | — | **68.60 / 100** | | |

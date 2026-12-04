# ShiftVoice — User Generated Content (UGC) Plan

**Current Audit Status:** **3 ready-to-publish LinkedIn post drafts** and a **75–90s demo video shot list** are prepared below. **0 posts are published yet** (`0` live URLs, `0` views/reactions/reposts — never fabricated). Publish only after verifying the live Cloud Run demo recording.

---

## 1. 75–90s Demo Video Shot List (1080p Screen + Mic + System Audio)

| Timestamp | Visual / UI Focus | Action / Spoken Script | Value Shown |
| :--- | :--- | :--- | :--- |
| **0:00–0:15** | Full browser at `https://shiftvoice-929502934701.us-central1.run.app` | Click **Connect** -> **Start Mic** -> toggle **Noise Filter: ON (spectral-gate)** -> `Phase: CAPTURE`. **VO:** *"Factory shift handovers fail when technicians speak Hinglish or Tanglish over machine noise. Meet ShiftVoice."* | Live Cloud Run URL, 3-column UI, truthful noise status. |
| **0:15–0:42** | **Live Transcript**, **Understood As**, **Action Confirmation**, **Handover Record (Live)** | Speak Hinglish handover -> clarify `MTR-L3-014, owner Ramesh` -> **barge-in** mid-readback (*"Haan, confirm karo"*). | Ambiguity resolution, instant audio flush (`Audio Flush` ms + `Interruptions`), 6-field handover persisted & audited. |
| **0:42–1:05** | **Briefing Items** + **Listener: Tanglish** | Switch to **Tanglish** -> click **Start Briefing**. | Auto `BRIEF` phase, safety-first Tanglish summary, `SEN-LBL-OPT` critical alert (`HND-201`). |
| **1:05–1:25** | **Sources & Citations** + Footer Metrics | Ask `MTR-L3-014` overheating fix -> show `MTR-01.md#S1.2` + `tickets.jsonl#TKT-101` + footer latency/tokens/cost. | 3072-dim `gemini-embedding-001` RAG + real-time telemetry. |

---

## 2. Ready-to-Publish LinkedIn Posts (Publish Only After Recording Video)

### Post 1 — Launch & Live Demo (Attach 75–90s Demo Video)
> On a noisy packaging line, nobody stops to type a 6-field maintenance form in English. Technicians speak Hinglish or Tanglish hands-free.
>
> We built **ShiftVoice** using **Gemini Live (`gemini-live-2.5-flash-native-audio`)** and **Vertex AI (`gemini-embedding-001`)** on **Google Cloud Run** to turn shop-floor voice into structured, safety-gated handovers:
> - Real-time 16 kHz/24 kHz PCM voice streaming with instant barge-in audio flush
> - Hinglish & Tanglish slang resolution (`dabba sealer`, `mudal motor`) with ambiguity clarification
> - `ActionGuard` (`propose_action` -> spoken read-back -> 120s TTL + SHA-256 `confirm_action`) so voice AI never mutates plant records unconfirmed
> - 42/42 deterministic component evals passing and 45/45 unit/integration tests passing
>
> Live demo: https://shiftvoice-929502934701.us-central1.run.app
> GitHub: https://github.com/sakthinathan/VoiceAgent
>
> @Google Cloud @YourStory @Hack2skill #BuildwithGemini #GoogleCloud #GeminiLive #VoiceAI

### Post 2 — Engineering Deep-Dive: Why Voice Agents Need Deterministic Guardrails
> Giving an LLM voice agent direct write access to factory maintenance logs is a safety hazard.
>
> In **ShiftVoice**, we separated conversational audio from state-mutating writes:
> 1. A server-side phase state machine (`IDLE -> CAPTURE -> BRIEF -> QUERY -> CONFIRM`) controls prompt cards mid-session.
> 2. Direct write tools (`log_handover`, `create_work_order`, `flag_safety_issue`, `save_knowledge_entry`) are hard-blocked at the dispatcher.
> 3. Every write must pass `ActionGuard`: schema validation + SHA-256 argument hash + 120s server-side TTL + explicit spoken or UI confirmation, with at-most-once atomic execution and SQLite audit logging.
>
> Code: https://github.com/sakthinathan/VoiceAgent/tree/feature/hackathon-score-improvements
>
> @Google Cloud @YourStory @Hack2skill #BuildwithGemini #AIEngineering #VoiceAI

### Post 3 — Honest Benchmarks & Retrieval Tuning
> We benchmarked **ShiftVoice** across 42 deterministic component cases and a 10-scenario prototype workflow comparison:
> - Switching from a 256-dim offline hash fallback to real 3072-dim `gemini-embedding-001` (`RETRIEVAL_DOCUMENT` / `RETRIEVAL_QUERY`) lifted component evaluation to **42/42 (100%)**, including **6/6** cross-language (Hinglish/Tanglish -> English manuals) and **4/4** unanswerable refusals.
> - In our synthetic handover benchmark, `ActionGuard` blocked **100% (5/5)** incomplete handovers vs **50%** completeness in unvalidated free-text, and severity-sorted briefings surfaced the critical bypassed-sensor risk (`HND-201`) at rank #1 (`100%` recall vs `0%` in an unsorted tail-5 scan).
> - Next up: real factory acoustic testing (>85 dB WER) and persistent Cloud SQL/GCS backing.
>
> Repo & evals: https://github.com/sakthinathan/VoiceAgent
>
> @Google Cloud @YourStory @Hack2skill #BuildwithGemini #VertexAI #RAG

---

## 3. Measurable Engagement Tracker (Populate Only After Publishing)

| Artifact ID | Channel | Type | Status | Publish Date | URL | Impressions | Views | Reactions | Comments | Reposts |
| :--- | :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `UGC-01` | GitHub `README.md` | Demo GIF + Video Link | Planned | — | — | — | — | — | — | — |
| `UGC-02` | LinkedIn | Post 1 (Launch + Video) | Draft Ready | — | — | — | — | — | — | — |
| `UGC-03` | LinkedIn | Post 2 (Guardrails Deep-Dive) | Draft Ready | — | — | — | — | — | — | — |
| `UGC-04` | LinkedIn | Post 3 (Honest Benchmarks) | Draft Ready | — | — | — | — | — | — | — |

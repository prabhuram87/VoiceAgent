# ShiftVoice — User Generated Content (UGC) Plan

**Current Audit Status:** **0 published UGC artifacts** exist in the repository (`0` social posts, `0` demo videos/GIFs, `0` blog posts, `0` tracked engagement metrics). Because UGC accounts for **10% of the Build with Google Gemini 2026 score**, executing this plan is a **P0 priority**.

---

## 1. 75–85s Demo Video Shot List (1080p Screen + Mic + System Audio)

| Timestamp | Visual / UI Focus | Action / Spoken Script | Value Shown |
| :--- | :--- | :--- | :--- |
| **0:00–0:10** | Full browser at `https://shiftvoice-929502934701.us-central1.run.app` | **VO:** *"Factory shift handovers fail when technicians speak Hinglish or Tanglish over 85 dB machine noise. Meet ShiftVoice—a Gemini Live voice agent."* | Live Cloud Run URL, 3-column UI, metrics footer. |
| **0:10–0:28** | Click **Connect** -> **Noise Filter: RNNOISE** -> `Phase: CAPTURE` -> **Start Mic** | **Speak (Hinglish):** *"Line 3 ka conveyor motor garam ho raha tha, maine bolt tight kiya, 08:00 baje vibration dobara check karna."* | `Live Transcript`, `Understood As` ambiguity (`MTR-L3-014` vs `MTR-L3-015`). |
| **0:28–0:42** | Center **Action Confirmation Required** + Right **Action & Audit Log** | Clarify `MTR-L3-014, owner Ramesh`, then confirm via voice or **YES — Confirm**. | `ActionGuard` 60s TTL + SHA-256 read-back + audited write. |
| **0:42–0:55** | Switch `Listener: Tanglish` + `Phase: BRIEF` -> **Start Briefing** | **Barge-in mid-reply:** Speak over agent to interrupt. | Instant audio flush, `Interruptions` counter increments, `SEN-LBL-OPT` critical alert (`HND-201`). |
| **0:55–1:12** | Center **Sources & Citations** + Footer metrics | Ask about `MTR-L3-014` overheating; show `MTR-01.md#S1.2` + `tickets.jsonl#TKT-101`. | Cross-language cited RAG + `p50`/`p95` latency & cost. |
| **1:12–1:20** | Quick cut to `eval/report.md` & GitHub repo overlay | **VO:** *"15/15 unit tests, 37/42 offline evals, deployed on Cloud Run. Try the live link below."* | Technical credibility + CTA. |

*Bonus:* Export a 10-second `.gif` of the Hinglish capture + `ActionGuard` confirmation card and embed it in root `README.md`.

---

## 2. LinkedIn Post Series (3 Posts)

### Post 1 — Launch & Problem Hook (Publish with 75s Demo Video)
- **Hook:** *"On a noisy packaging line, nobody types a 6-field maintenance form in English. They speak Hinglish or Tanglish."*
- **Body:** Introduce ShiftVoice (Vertex AI `gemini-live-2.5-flash-native-audio` + FastAPI WebSocket + SQLite). Highlight: (1) server-side noise filtering, (2) 45-term multilingual slang resolution (*dabba sealer*, *mudal motor*), (3) `ActionGuard` (`propose_action` -> 60s TTL + SHA-256 -> `confirm_action`) so voice AI never mutates plant records unconfirmed.
- **CTA:** Live Cloud Run URL + GitHub repo (`https://github.com/sakthinathan/VoiceAgent`).
- **Tags:** `#GeminiLive #GoogleCloud #VoiceAI #BuildInPublic #BuildWithGemini`

### Post 2 — Engineering Deep-Dive: Deterministic Guardrails for Voice AI
- **Hook:** *"Giving an LLM voice agent direct write access to factory maintenance logs is a safety hazard."*
- **Body:** Share the Mermaid architecture diagram and explain the `IDLE -> CAPTURE -> BRIEF -> QUERY -> CONFIRM` state machine (`flow.py`) with mid-session `send_context_update` prompt cards, plus SHA-256 argument hashing and SQLite `audit_log` in `guard.py`.
- **CTA:** Link to `shiftvoice/backend/app/guard.py` and `flow.py`.

### Post 3 — Honest Benchmarks & Failure Modes
- **Hook:** *"We benchmarked our multilingual voice RAG across 42 cases and 5 dB plant noise. Here is what passed—and what still needs work."*
- **Body:** Share real numbers from `eval/report.md` (**37/42 = 88.1%** overall, **8/8** slang, **6/6** handover, **6/6** actions, **4/6** cross-language, **2/4** unanswerable; SNR 5 dB noise RMS `0.1779 -> 0.1461` at `4.92 ms`), and explain the next step of switching the disk index to 3072-dim `gemini-embedding-001`.
- **CTA:** Link to `shiftvoice/eval/report.md`.

---

## 3. Technical Write-Up Outline (Dev.to / Medium)
1. **Problem:** High-noise industrial handovers, code-switching, and silent safety hazards.
2. **Real-Time Audio Pipeline:** Browser `AudioWorklet` (16 kHz in / 24 kHz out) -> FastAPI `/ws/voice` -> Vertex AI Gemini Live with barge-in flush.
3. **Server-Side Flow State Machine (`flow.py`)** & mid-session `send_context_update`.
4. **Multilingual Glossary + RAG (`glossary.py`, `search.py`)** & live `save_knowledge_entry` write-back.
5. **Confirmation Gate (`guard.py`)** & audit logging.
6. **Evaluation (`eval/report.md`)** & Cloud Run deployment (`deploy.sh`).

---

## 4. Measurable Engagement Tracker (Populate Only After Publishing)

| Artifact ID | Channel | Type | Status | Publish Date | URL | Impressions | Video Views | Reactions | Comments | Reposts |
| :--- | :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `UGC-01` | GitHub `README.md` | Demo GIF + Video Link | Planned | — | — | — | — | — | — | — |
| `UGC-02` | LinkedIn | Post 1 (Launch + Video) | Planned | — | — | — | — | — | — | — |
| `UGC-03` | LinkedIn | Post 2 (Architecture/Guardrails) | Planned | — | — | — | — | — | — | — |
| `UGC-04` | LinkedIn | Post 3 (Eval Benchmarks) | Planned | — | — | — | — | — | — | — |
| `UGC-05` | Dev.to / Medium | Technical Architecture Post | Planned | — | — | — | — | — | — | — |

# ShiftVoice — Real-Time Voice Shift-Handover & Maintenance Agent

**ShiftVoice** is a real-time, voice-to-voice shift-handover and plant maintenance knowledge agent built on **Gemini Live (Vertex AI)**, **FastAPI**, **Google ADK**, and **SQLite** for Packaging Line 3 technicians. It supports **English**, **Hinglish** (Hindi-English), and **Tanglish** (Tamil-English).

- **Live Demo (Cloud Run):** https://shiftvoice-929502934701.us-central1.run.app
- **Health Endpoint:** https://shiftvoice-929502934701.us-central1.run.app/health

---

## Key Features

1. **Real-Time Bidirectional Voice (Gemini Live API):**
   - 16 kHz mono 16-bit PCM input from browser `AudioWorklet` -> FastAPI WebSocket (`/ws/voice`) -> Vertex AI `gemini-live-2.5-flash-native-audio`.
   - 24 kHz PCM audio playback with instant client-side queue flush on barge-in/interruption.
   - Built-in server-side semantic VAD, live input/output audio transcriptions, and optional **Push-to-Talk** mode.
2. **Server-Side Phase State Machine (`flow.py`):**
   - Deterministic transitions: `IDLE -> CAPTURE -> BRIEF -> QUERY -> CONFIRM -> QUERY`, with mid-session `send_context_update` prompt card switching.
   - **CAPTURE:** Collects all 6 required handover fields (`equipment_id`, `issue`, `action_taken`, `open_risk`, `follow_up_due`, `owner`) one follow-up at a time.
   - **BRIEF:** Delivers up to 5 open items safety-first with `source#section` citations (including hidden-risk items such as bypassed sensors).
3. **Multilingual Glossary & Cross-Language RAG:**
   - Resolves 44+ English/Hindi/Tamil slang terms (e.g., *dabba sealer*, *mudal motor*, *conveyor motor*) via exact, normalized, and `rapidfuzz` matching; triggers clarification when ambiguous (`confidence < 0.8` or 2+ candidates).
   - Indexes manuals, past tickets, and handovers using `gemini-embedding-001` (with offline hash-embedding fallback) and enforces `MIN_SCORE` refusal when no verified match exists.
   - **Knowledge Write-Back:** Resolved faults saved via `save_knowledge_entry` are immediately indexed into vector search for instant re-query.
4. **Durable Confirmation Guardrails (`guard.py`):**
   - Write tools (`log_handover`, `create_work_order`, `flag_safety_issue`, `save_knowledge_entry`) never execute directly.
   - Enforces `propose_action` -> spoken read-back -> `confirm_action` with 120s TTL, SHA-256 argument hash verification, input validation, per-session rate limiting, and SQLite `audit_log`.
   - Persists a durable action lifecycle (`PENDING -> PROCESSING -> COMPLETED / FAILED / CANCELLED / EXPIRED`) in SQLite `pending_actions` using `BEGIN IMMEDIATE` atomic lease claims (`action_lease_seconds=30`), deterministic `idempotency_key` business writes, and `reconcile_stale_actions()` / `recover_failed_action()` for crash recovery.
   - **Guarantee & Limitation:** Provides atomic single-winner lease claims and idempotent SQLite business writes on reconciliation, rather than distributed 2PC exactly-once guarantees across external systems.
5. **Noise Handling, Normalization & Live Metrics:**
   - Domain-aware ASR transcript normalizer (`asr_normalizer.py`) for equipment IDs, alarm codes, SKUs, and Hinglish/Tanglish phonetics while preserving `raw_text`, negations, and safety-critical terms.
   - Pluggable server-side noise suppressor (`off | spectral-gate`) with per-chunk latency tracking.
   - Real-time telemetry and `GET /api/metrics` (turn latency p50/p95, tool/retrieval latencies, transcript corrections, CMMS sync status, interruptions, token usage, configurable cost).
6. **CMMS / ERP Outbox Adapter (`cmms/`):**
   - `SandboxCMMSProvider` (local development default) and `RestCMMSProvider` (`httpx`) backed by a durable SQLite `cmms_outbox` with lease-based crash recovery and worker fencing (`LOCAL_COMMITTED -> SYNC_PENDING -> SYNCING -> SYNCED / RETRY_PENDING / FAILED_REQUIRES_REVIEW`) invoked only after `ActionGuard` confirmation. Production deployments require explicit `CMMS_MODE` (`disabled`, `sandbox`, or `live`).

---

## Architecture

```mermaid
flowchart LR
    Browser["Browser UI (AudioWorklet 16kHz PCM In / 24kHz PCM Out)"] <-->|WebSocket /ws/voice| FastAPI["FastAPI Server (main.py)"]
    FastAPI --> Noise["Noise Suppressor (off / spectral-gate)"]
    Noise --> Live["Gemini Live Session (live_session.py)"]
    FastAPI --> Flow["Phase State Machine (IDLE -> CAPTURE -> BRIEF -> QUERY -> CONFIRM)"]
    Live <-->|Function Calls| Registry["Tool Registry & ADK Tools"]
    Registry --> ReadTools["Read Tools: lookup_equipment, search_knowledge, get_briefing, check_spare_stock"]
    Registry --> Guard["ActionGuard (propose_action -> 120s TTL + SHA-256 -> confirm_action)"]
    Guard --> WriteTools["Write Tools: log_handover, create_work_order, flag_safety_issue, save_knowledge_entry"]
    ReadTools --> SQLite["SQLite + Vector Index (data/shiftvoice.db, embeddings.npz)"]
    WriteTools --> SQLite
```

---

## Repository Structure

```text
shiftvoice/
├── backend/app/
│   ├── main.py              # FastAPI app, /ws/voice, /api/*, /health
│   ├── live_session.py      # Gemini Live session manager
│   ├── flow.py              # Server-side phase state machine
│   ├── guard.py             # Confirmation gate, validators, rate limits
│   ├── metrics.py           # p50/p95 latency, usage, cost tracking
│   ├── audio/noise.py       # Pluggable noise suppressor
│   ├── prompts/             # Compact phase prompt cards (.md)
│   ├── rag/                 # ingest.py, search.py, glossary.py
│   ├── store/               # db.py, schema.sql, seed.py
│   └── tools/               # Read/write tools + registry.py
├── data/                    # Equipment, stock, glossary, manuals, tickets, handovers
├── frontend/                # index.html, app.js, audio-worklet.js, styles.css
├── eval/                    # cases.jsonl (50 cases), run_eval.py, vernacular_benchmark.py, field_benchmark.py, report.md
├── tests/                   # Unit & integration tests (pytest)
├── Dockerfile
├── deploy.sh
├── requirements.txt
└── .env.example
```

---

## Local Setup (Under 10 Steps)

1. **Clone and enter the project directory:**
   ```bash
   git clone https://github.com/sakthinathan/VoiceAgent.git
   cd VoiceAgent/shiftvoice
   ```
2. **Create a virtual environment and install dependencies:**
   ```bash
   uv venv .venv && source .venv/bin/activate
   uv pip install -r requirements.txt
   ```
3. **Configure environment variables:**
   ```bash
   cp .env.example .env
   # Set GOOGLE_CLOUD_PROJECT and GOOGLE_CLOUD_LOCATION=us-central1
   ```
4. **Authenticate with Google Cloud (Vertex AI):**
   ```bash
   gcloud auth application-default login
   gcloud auth application-default set-quota-project YOUR_GCP_PROJECT_ID
   ```
5. **Seed SQLite & build the knowledge vector index:**
   ```bash
   PYTHONPATH=. python -m backend.app.store.seed
   PYTHONPATH=. python -m backend.app.rag.ingest
   ```
6. **Start the server:**
   ```bash
   uvicorn backend.app.main:app --host 0.0.0.0 --port 8080 --reload
   ```
7. **Open in Chrome:** Navigate to `http://localhost:8080`, click **Connect**, then **Start Mic**.

---

## Cloud Run Deployment

See `shiftvoice/deploy.sh` (`ENVIRONMENT=production`, `--max-instances 1`, `--no-allow-unauthenticated` by default).

## Security, Persistence & Deployment Notes

- **Fail-Closed Production Auth:** When `ENVIRONMENT=production`, `main.py` refuses to start unless `DEMO_ACCESS_TOKEN` is configured (`ALLOW_DEV_AUTH_BYPASS=true` is rejected in production). WebSocket connections authenticate via short-lived (`30s` TTL), single-use HMAC-signed tickets from `POST /api/ws-ticket` (no long-lived tokens in URL query parameters). Sessions and pending actions are bound to the authenticated principal.
- **SQLite WAL & Single-Instance Cloud Run:** `db.py` enables `PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;` and `deploy.sh` pins `--max-instances 1` with `REQUIRE_VERTEX_EMBEDDINGS=true`. **Container-local SQLite and `embeddings.npz` files are not durable across Cloud Run instance replacement or redeployment.** Session affinity is best-effort routing only; durable multi-instance production requires Cloud SQL PostgreSQL and Vertex AI Vector Search.
- **Explicit CMMS Deployment Mode:** `deploy.sh` requires `CMMS_MODE` (`disabled`, `sandbox`, or `live`). When `CMMS_MODE=live`, `CMMS_BASE_URL` and `CMMS_API_KEY` are required and never printed. Provider-mode changes do not silently reroute previously queued outbox items.
- **Known Limitations:** `gemini-2.5-flash` (`TEXT_MODEL`) returns `404 NOT_FOUND` on project `buildwithgemini-516708` (so ADK `InMemoryRunner` eval is `NOT RUN`; validate access with `python -m backend.app.tools.registry --check-adk`). Noise suppression uses a NumPy FFT spectral gate (`spectral-gate`), not native RNNoise/DeepFilterNet. Supervisor notifications (`flag_safety_issue`) are stored in SQLite.

```bash
cd shiftvoice
chmod +x deploy.sh
GOOGLE_CLOUD_PROJECT=YOUR_GCP_PROJECT_ID CMMS_MODE=sandbox ./deploy.sh
```

`deploy.sh` builds from `Dockerfile` and deploys to Cloud Run with `--no-allow-unauthenticated` by default (set `ALLOW_UNAUTHENTICATED=true` with `DEMO_ACCESS_TOKEN` for public demos), `--session-affinity`, `--max-instances 1`, and `--timeout 3600` for persistent WebSocket audio streaming.

---

## Testing & Evaluation

```bash
cd shiftvoice

# Run offline CI suite (excludes authenticated Vertex AI integration tests)
GOOGLE_GENAI_USE_VERTEXAI=false .venv/bin/python -m pytest -v -m "not vertex_integration"

# Run full pytest suite (requires Vertex AI credentials)
.venv/bin/python -m pytest -v

# Run 50-case deterministic component evaluation (eval/report.md)
PYTHONPATH=. .venv/bin/python -m eval.run_eval --component-only

# Run vernacular RAG & field benchmarks (offline mode)
GOOGLE_GENAI_USE_VERTEXAI=false PYTHONPATH=. .venv/bin/python -m eval.vernacular_benchmark --offline
GOOGLE_GENAI_USE_VERTEXAI=false PYTHONPATH=. .venv/bin/python -m eval.field_benchmark --offline

# Validate ADK TEXT_MODEL availability on Vertex AI
PYTHONPATH=. .venv/bin/python -m backend.app.tools.registry --check-adk
```

---

## Demo Walkthrough

1. **Outgoing Handover (Hinglish + Noise Filter ON):**
   Toggle **Noise Filter: ON (spectral-gate)**, select `CAPTURE`, and say:
   *"Line 3 ka conveyor motor garam ho raha tha, maine bolt tight kiya, 8 baje vibration dobara check karna."*
   ShiftVoice asks which motor (`MTR-L3-014` vs `MTR-L3-015`), collects missing fields, proposes `log_handover`, reads back, and waits for verbal or UI confirmation.
2. **Barge-In Interruption:**
   Speak mid-sentence while the agent is replying; audio playback flushes immediately and the interruption counter increments.
3. **Incoming Briefing (Tanglish):**
   Switch listener language to **Tanglish** and click **Start Briefing** (or say *"briefing"*). ShiftVoice speaks up to 5 items safety-first with citations, including the bypassed `SEN-LBL-OPT` hidden-risk item (`handovers.jsonl#HND-201`).
4. **Cross-Language Cited Q&A:**
   Ask about a past motor overheating fault; ShiftVoice cites both `MTR-01.md#S1.2` and `tickets.jsonl#TKT-101`.
5. **Knowledge Write-Back:**
   Report a resolved fault, confirm `save_knowledge_entry`, and re-query to see the new entry retrieved immediately.

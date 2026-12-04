# ShiftVaani

Real-time voice-to-voice shift-handover and maintenance knowledge agent built on **Gemini Live (Vertex AI)**, **FastAPI**, **Google ADK**, and **SQLite**. Supports English, Hinglish, and Tanglish for Packaging Line 3 maintenance technicians.

## Architecture

```mermaid
flowchart LR
    Browser["Browser (AudioWorklet 16kHz PCM In / 24kHz PCM Out)"] <-->|WebSocket /ws/voice| FastAPI["FastAPI Server (main.py)"]
    FastAPI --> Noise["Noise Suppressor (off / rnnoise / deepfilter)"]
    Noise --> Live["Gemini Live Session (live_session.py)"]
    FastAPI --> Flow["Phase State Machine (IDLE -> CAPTURE -> BRIEF -> QUERY -> CONFIRM)"]
    Live <-->|Function Calls| Registry["Tool Registry & ADK Tools"]
    Registry --> ReadTools["Read Tools: lookup_equipment, search_knowledge, get_briefing, check_spare_stock"]
    Registry --> Guard["ActionGuard (propose_action -> 60s TTL + SHA-256 -> confirm_action)"]
    Guard --> WriteTools["Write Tools: log_handover, create_work_order, flag_safety_issue, save_knowledge_entry"]
    ReadTools --> SQLite["SQLite + Vector Index (data/shiftvaani.db, embeddings.npz)"]
    WriteTools --> SQLite
```

## Quick Setup (6 Steps)

1. **Create virtual environment and install dependencies:**
   ```bash
   cd shiftvaani
   uv venv .venv && source .venv/bin/activate
   uv pip install -r requirements.txt
   ```
2. **Configure environment variables:**
   ```bash
   cp .env.example .env
   # Set GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_LOCATION, and LIVE_MODEL
   ```
3. **Authenticate with Google Cloud (for Vertex AI Gemini Live & Embeddings):**
   ```bash
   gcloud auth application-default login
   ```
4. **Seed the SQLite database & build the knowledge index:**
   ```bash
   PYTHONPATH=. python -m backend.app.store.seed
   PYTHONPATH=. python -m backend.app.rag.ingest
   ```
5. **Run the server locally:**
   ```bash
   uvicorn backend.app.main:app --host 0.0.0.0 --port 8080 --reload
   ```
   Open `http://localhost:8080` in Chrome, click **Connect**, then **Start Mic**.
6. **Deploy to Cloud Run:**
   ```bash
   chmod +x deploy.sh
   GOOGLE_CLOUD_PROJECT=your-gcp-project-id ./deploy.sh
   ```

## Tests & Evaluation

```bash
# Run unit & integration tests
pytest -v

# Run 42-case evaluation harness & generate eval/report.md
PYTHONPATH=. python eval/run_eval.py

# Mix plant noise at 0, 5, 10 dB SNR
PYTHONPATH=. python eval/mix_noise.py --clean path/to/clean.wav
```

## Demo Script

1. **Outgoing Handover (Hinglish + Noise Filter ON):**
   Toggle **Noise Filter: RNNOISE**, select `CAPTURE`, and say:
   *"Line 3 ka conveyor motor garam ho raha tha, maine bolt tight kiya, 8 baje vibration dobara check karna."*
   Agent detects ambiguity (`MTR-L3-014` vs `MTR-L3-015`), asks which motor, collects owner, proposes `log_handover` + `create_work_order`, reads back, and waits for confirmation.
2. **Barge-in / Interruption:**
   Speak while the agent is replying; audio playback flushes immediately and interruption counter increments.
3. **Incoming Briefing (Tanglish):**
   Switch listener language to `Tanglish`, click **Start Briefing** (or say *"briefing"*). Agent summarizes up to 5 open items safety-first with sources, including the bypassed `SEN-LBL-OPT` hidden-risk item (`handovers.jsonl#HND-201`).
4. **Cross-Language Cited Q&A:**
   Ask about a past motor overheating fault; agent cites both `MTR-01.md#S1.2` and `tickets.jsonl#TKT-101`.
5. **Knowledge Write-Back:**
   Report a resolved fault; confirm `save_knowledge_entry`, then re-query to verify immediate retrieval.

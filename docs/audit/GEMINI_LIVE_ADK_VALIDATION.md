# Gemini Live, Google ADK & Voice Reliability Validation

**Branch:** `feature/production-hardening`  
**Project / Region:** `buildwithgemini-516708` / `us-central1`  
**Live Model:** `gemini-live-2.5-flash-native-audio` (`TEXT_MODEL`: `gemini-2.5-flash`)

---

## 1. Authenticated Gemini Live Integration Tests (`tests/test_live_integration.py`)
All **6** genuine Vertex AI Gemini Live tests passed (**`6 passed in 55.81s`**) with zero mocks:
1. `test_live_connection_setup_and_model_availability`: **PASSED** — Verified `client.aio.live.connect` against `gemini-live-2.5-flash-native-audio`.
2. `test_live_pcm16_in_and_pcm24_out`: **PASSED** — Verified 16 kHz 16-bit mono PCM audio input and 24 kHz PCM audio output (`audio/pcm`).
3. `test_live_tool_calling_and_action_guard`: **PASSED** — Verified `lookup_equipment`, `check_spare_stock`, and `propose_action` via `send_tool_response` without bypassing `ActionGuard` (updated `propose_action` schema description in `registry.py` so Live supplies exact `log_handover` fields).
4. `test_live_multilingual_turns_en_hi_ta`: **PASSED** — Verified English, Hinglish, and Tanglish turns with transcriptions.
5. `test_live_phase_update_and_reconnect`: **PASSED** — Verified `send_client_content(..., turn_complete=False)` phase updates and clean reconnect.
6. `test_live_interruption_and_disconnect`: **PASSED** — Verified interruption/disconnect handling.

## 2. Google ADK Status (`gemini-2.5-flash`)
- `google.adk.agents.Agent` + `InMemoryRunner` is wired in `registry.py` (`build_adk_agent`, `run_adk_turn`) and tested via unit tests (`tests/test_agent_eval.py`: `5 passed`).
- **Blocker on `buildwithgemini-516708`:** Probing `gemini-2.5-flash`, `gemini-2.5-pro`, `gemini-2.0-flash-001`, `gemini-2.0-flash`, and `gemini-2.5-flash-lite` across `us-central1`, `us-east4`, `europe-west1`, and `global` returned `404 NOT_FOUND` (`Publisher model ... was not found or your project does not have access to it`). Real-time voice uses `google-genai` Live API (`gemini-live-2.5-flash-native-audio`) directly.

# Google ADK & Vertex AI Model Access Report

- **Base Commit SHA:** `d2befe87b26dabd0868189157f8b5a49a5e7ae8d`
- **Branch:** `feature/agent-reliability-cmms-recovery`

## 1. Investigation & Diagnostic Tooling
- **Added Diagnostic:** `validate_adk_model_access()` and CLI `python -m backend.app.tools.registry --check-adk` in `shiftvoice/backend/app/tools/registry.py`.
- **Behavior:** Probes the configured `TEXT_MODEL` (`gemini-2.5-flash`) on Vertex AI (`project=buildwithgemini-516708`, `location=us-central1`) without silently switching to another model, failing with an actionable error covering Vertex AI API enablement, IAM `roles/aiplatform.user`, and publisher model access.
- **Separation:** `LIVE_MODEL` (`gemini-live-2.5-flash-native-audio`) and `TEXT_MODEL` (`gemini-2.5-flash`) remain independently configured. Offline CI (`-m "not vertex_integration"`) remains independent of Vertex AI access.

## 2. Live Diagnostic Result
Command: `PYTHONPATH=. .venv/bin/python -m backend.app.tools.registry --check-adk` (exit code `1`):
```
ERROR: ADK TEXT_MODEL 'gemini-2.5-flash' is unavailable in project='buildwithgemini-516708' location='us-central1' (vertexai=True): ClientError: 404 NOT_FOUND. {'error': {'code': 404, 'message': 'Publisher model `projects/buildwithgemini-516708/locations/us-central1/publishers/google/models/gemini-2.5-flash` was not found or your project does not have access to it. ...', 'status': 'NOT_FOUND'}}.
```

## 3. ADK `InMemoryRunner` Evaluation Status
- **Status:** **NOT RUN** (`n = 0`, planned 13 cases) in `shiftvoice/eval/agent_report.md` due to `404 NOT_FOUND` on `gemini-2.5-flash` in `buildwithgemini-516708` / `us-central1`.
- **Note:** Only `build_adk_agent` / `build_adk_tools` construction and local `propose_action` guard integration are tested offline (`tests/test_agent_eval.py`); live ADK execution is NOT claimed as passing.

"""Contract and regression tests for ShiftVoice frontend-backend payloads."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.guard import ActionGuard
from backend.app.main import app
from backend.app.store.seed import seed_database
from backend.app.tools.registry import execute_write_tool

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
INDEX_HTML = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
STYLES_CSS = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")


def test_confirm_action_nested_handover_draft_payload():
    """Verify confirm_action returns nested result.handover_draft as traced from guard.py."""
    seed_database(force=True)
    guard = ActionGuard()
    record = {
        "equipment_id": "MTR-L3-014",
        "issue": "Jaw temperature drifting +8C",
        "action_taken": "Cleaned thermocouple probe",
        "open_risk": "Seal integrity check needed at 07:00",
        "follow_up_due": "2026-12-05 07:00",
        "owner": "Ramesh",
        "severity": "high",
    }
    proposed = guard.propose_action(
        session_id="sess-test-1",
        tool_name="log_handover",
        args={"record": record},
    )
    assert proposed["accepted"] is True

    confirmed = guard.confirm_action(
        session_id="sess-test-1",
        pending_id=proposed["pending_id"],
        user_confirmed=True,
        executor=execute_write_tool,
    )
    assert confirmed["executed"] is True
    assert confirmed["tool"] == "log_handover"
    assert "handover_draft" not in confirmed
    assert confirmed["result"]["status"] == "saved"
    assert confirmed["result"]["handover_draft"]["equipment_id"] == "MTR-L3-014"


def test_api_confirm_returns_nested_handover_draft():
    """Verify POST /api/confirm returns the confirm_action dict with nested result.handover_draft."""
    seed_database(force=True)
    from backend.app.guard import get_action_guard

    guard = get_action_guard()
    record = {
        "equipment_id": "SEN-L3-019",
        "issue": "Label sensor misfeed",
        "action_taken": "Wiped optical lens",
        "open_risk": "Monitor next 200 packs",
        "follow_up_due": "2026-12-05 08:00",
        "owner": "Suresh",
        "severity": "medium",
    }
    proposed = guard.propose_action(
        session_id="sess-api-1",
        tool_name="log_handover",
        args={"record": record},
    )
    assert proposed["accepted"] is True

    client = TestClient(app)
    resp = client.post(
        "/api/confirm",
        json={
            "pending_id": proposed["pending_id"],
            "user_confirmed": True,
            "session_id": "sess-api-1",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["executed"] is True
    assert data["tool"] == "log_handover"
    assert data["result"]["handover_draft"]["equipment_id"] == "SEN-L3-019"


def test_app_js_handles_nested_and_toplevel_handover_draft():
    """Verify app.js extracts both nested result?.handover_draft and top-level handover_draft."""
    assert "res.result?.handover_draft || res.handover_draft" in APP_JS
    for field_id in ("h-equipment", "h-issue", "h-action", "h-risk", "h-due", "h-owner"):
        assert field_id in APP_JS
        assert f'id="{field_id}"' in INDEX_HTML
    assert "msg.args.tool === \"log_handover\"" in APP_JS
    assert "extractHandoverDraft(data)" in APP_JS


def test_app_js_briefing_and_phase_contract():
    """Verify Start Briefing sets BRIEF phase with session_id and listener_lang and sorts severity."""
    assert 'await setPhase("BRIEF")' in APP_JS
    assert "session_id: currentSessionId" in APP_JS
    assert "listener_lang: langSelect.value" in APP_JS
    assert "langSelect.onchange" in APP_JS
    assert "SEVERITY_ORDER" in APP_JS
    assert 'sev === "critical" || sev === "high"' in APP_JS


def test_app_js_noise_filter_truthful_health_sync():
    """Verify noise filter UI syncs from /health and does not mislabel spectral-gate as RNNoise."""
    assert 'fetch("/health")' in APP_JS
    assert "data.noise_filter" in APP_JS
    assert "data.noise_backend" in APP_JS
    assert "spectral-gate" in APP_JS
    assert "Noise Filter: ON (" in APP_JS


def test_app_js_websocket_resilience_and_ptt():
    """Verify WS backoff, duplicate guard, mic preservation on PTT switch, and pointer/flush fixes."""
    assert "WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN" in APP_JS
    assert "userInitiatedDisconnect" in APP_JS
    assert "preserveMicOnClose" in APP_JS
    assert "Math.pow(2, reconnectAttempts)" in APP_JS
    assert "onpointercancel" in APP_JS
    assert "onpointerleave" in APP_JS
    assert "flushAudioPlayback()" in APP_JS
    assert "touch-action: none" in STYLES_CSS


def test_login_page_and_floor_state_endpoint():
    from fastapi.testclient import TestClient
    from backend.app.main import app
    from backend.app.store.seed import seed_database

    seed_database()
    client = TestClient(app)
    r_login = client.get("/login.html")
    assert r_login.status_code == 200
    assert "ShiftVoice Sign In" in r_login.text

    r_floor = client.get("/api/floor-state")
    assert r_floor.status_code == 200
    data = r_floor.json()
    assert len(data["equipment"]) > 0
    assert len(data["stock"]) > 0

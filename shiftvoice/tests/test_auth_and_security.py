"""Comprehensive regression tests for fail-closed auth, WS tickets, session ownership, and security controls."""

from __future__ import annotations

from pathlib import Path
import time

from fastapi.testclient import TestClient
import pytest
from starlette.websockets import WebSocketDisconnect

from backend.app import main
from backend.app.auth import (
    issue_ws_ticket,
    reset_rate_limiters,
    validate_auth_config,
    validate_cors_origins,
    verify_ws_ticket,
)
from backend.app.config import get_settings
from backend.app.flow import FlowStateMachine, Phase
from backend.app.guard import get_action_guard
from backend.app.store.seed import seed_database

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _clean_security_state():
    seed_database(force=True)
    reset_rate_limiters()
    main._active_sessions.clear()
    main._session_owners.clear()
    guard = get_action_guard()
    guard._pending.clear()
    guard._session_action_counts.clear()
    yield
    reset_rate_limiters()
    main._active_sessions.clear()
    main._session_owners.clear()
    guard._pending.clear()
    guard._session_action_counts.clear()


def test_fail_closed_in_production_without_token(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "demo_access_token", "")
    monkeypatch.setattr(settings, "allow_dev_auth_bypass", False)

    with pytest.raises(RuntimeError, match="DEMO_ACCESS_TOKEN"):
        validate_auth_config(settings)

    # Lifespan must refuse to start
    with pytest.raises(RuntimeError, match="DEMO_ACCESS_TOKEN"):
        with TestClient(main.app):
            pass

    # Without lifespan, protected endpoints fail closed with 503
    client = TestClient(main.app, raise_server_exceptions=False)
    assert client.get("/api/metrics").status_code == 503
    assert client.post("/api/ws-ticket").status_code == 503


def test_allow_dev_auth_bypass_rejected_in_production(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "demo_access_token", "prod-secret")
    monkeypatch.setattr(settings, "allow_dev_auth_bypass", True)

    with pytest.raises(RuntimeError, match="ALLOW_DEV_AUTH_BYPASS"):
        validate_auth_config(settings)

    monkeypatch.setattr(settings, "environment", "development")
    validate_auth_config(settings)


def test_ws_ticket_single_use_and_replay_blocked(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "demo_access_token", "secret-token")
    monkeypatch.setattr(settings, "ws_ticket_secret", "ticket-hmac-secret")

    client = TestClient(main.app)
    assert client.post("/api/ws-ticket").status_code == 401

    resp = client.post("/api/ws-ticket", headers={"Authorization": "Bearer secret-token"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["expires_in"] == settings.ws_ticket_ttl_seconds
    ticket = body["ticket"]

    # First verification succeeds
    principal = verify_ws_ticket(ticket, settings)
    assert principal is not None and principal.startswith("token:")

    # Replay of same ticket is blocked
    assert verify_ws_ticket(ticket, settings) is None

    # Tampered ticket is rejected
    tampered = ticket[:-4] + "0000"
    assert verify_ws_ticket(tampered, settings) is None


def test_ws_ticket_expiration_rejected(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "demo_access_token", "secret-token")
    monkeypatch.setattr(settings, "ws_ticket_ttl_seconds", 5)

    ticket, ttl = issue_ws_ticket("token:abc", settings)
    assert ttl == 5

    real_time = time.time
    monkeypatch.setattr(time, "time", lambda: real_time() + 10)
    assert verify_ws_ticket(ticket, settings) is None


def test_ws_voice_rejects_query_token_and_accepts_ticket(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "demo_access_token", "secret-token")

    captured_session_ids: list[str] = []

    class StubLiveMgr:
        def __init__(self, **kwargs):
            self.session_id = kwargs["session_id"]
            captured_session_ids.append(self.session_id)

        async def run(self):
            return

    monkeypatch.setattr(main, "LiveSessionManager", StubLiveMgr)

    client = TestClient(main.app)

    # Even the real long-lived token in ?token= must be rejected with 1008
    with pytest.raises(WebSocketDisconnect) as exc_tok:
        with client.websocket_connect("/ws/voice?token=secret-token"):
            pass
    assert exc_tok.value.code == 1008

    # Valid single-use ticket is accepted and creates an unguessable session_id
    r = client.post("/api/ws-ticket", headers={"Authorization": "Bearer secret-token"})
    ticket = r.json()["ticket"]
    with client.websocket_connect(f"/ws/voice?ticket={ticket}"):
        pass
    assert len(captured_session_ids) == 1
    assert captured_session_ids[0].startswith("sess-")
    assert len(captured_session_ids[0]) >= 20

    # Replaying the same ticket over /ws/voice must fail with 1008
    with pytest.raises(WebSocketDisconnect) as exc_replay:
        with client.websocket_connect(f"/ws/voice?ticket={ticket}"):
            pass
    assert exc_replay.value.code == 1008


def test_session_ownership_enforced_across_endpoints(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "demo_access_token", "secret-token")

    class DummyMgr:
        async def update_system_instruction(self, _):
            return

        async def send_json(self, _):
            return

        async def inject_text_turn(self, _):
            return

    main._active_sessions["sess-other"] = (DummyMgr(), FlowStateMachine(Phase.IDLE))  # type: ignore[assignment]
    main._session_owners["sess-other"] = "token:different-owner"

    guard = get_action_guard()
    prop = guard.propose_action(
        "sess-other",
        "flag_safety_issue",
        {"equipment_id": "SEN-L3-019", "description": "Cross-principal test"},
    )
    assert prop["accepted"] is True

    client = TestClient(main.app)
    headers = {"Authorization": "Bearer secret-token"}

    assert client.post("/api/phase", json={"phase": "BRIEF", "session_id": "sess-other"}, headers=headers).status_code == 403
    assert client.get("/api/metrics", params={"session_id": "sess-other"}, headers=headers).status_code == 403
    assert (
        client.post(
            "/api/confirm",
            json={"pending_id": prop["pending_id"], "user_confirmed": True, "session_id": "sess-other"},
            headers=headers,
        ).status_code
        == 403
    )
    # Even without session_id in body, pending_id's session owner is checked -> 403
    assert (
        client.post(
            "/api/confirm",
            json={"pending_id": prop["pending_id"], "user_confirmed": True},
            headers=headers,
        ).status_code
        == 403
    )

    # /api/glossary/learn requires auth
    assert client.post("/api/glossary/learn", json={"term": "patta", "target_id": "CNV-L3-001"}).status_code == 401
    assert (
        client.post(
            "/api/glossary/learn",
            json={"term": "patta", "target_id": "CNV-L3-001"},
            headers=headers,
        ).status_code
        == 200
    )


def test_request_size_limit_and_rate_limiting_and_cors(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "max_request_bytes", 128)
    monkeypatch.setattr(settings, "api_rate_limit_per_min", 3)
    monkeypatch.setattr(settings, "ws_rate_limit_per_min", 2)

    client = TestClient(main.app)

    # Payload > max_request_bytes -> 413
    big_payload = {"term": "x" * 256, "target_id": "CNV-L3-001"}
    assert client.post("/api/glossary/learn", json=big_payload).status_code == 413

    # API rate limiting -> 4th call returns 429
    for _ in range(3):
        assert client.get("/api/metrics").status_code == 200
    assert client.get("/api/metrics").status_code == 429

    # WS rate limiting -> 3rd attempt rejected with 1008
    monkeypatch.setattr(settings, "demo_access_token", "secret-token")
    for _ in range(2):
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("/ws/voice?ticket=bad"):
                pass
        assert exc.value.code == 1008
    with pytest.raises(WebSocketDisconnect) as exc3:
        with client.websocket_connect("/ws/voice"):
            pass
    assert exc3.value.code == 1008

    # Strict CORS validation
    with pytest.raises(RuntimeError, match="Wildcard"):
        validate_cors_origins(["*"], allow_credentials=True)


def test_frontend_uses_ws_ticket_not_token_query_param():
    app_js = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
    assert "/api/ws-ticket" in app_js
    assert "ticket=${encodeURIComponent(" in app_js
    assert "&token=" not in app_js

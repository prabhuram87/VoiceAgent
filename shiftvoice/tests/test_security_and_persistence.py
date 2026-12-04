"""Tests for API/WS auth, CORS policy, SQLite pending_actions persistence, and noise backend truthfulness."""

from fastapi.testclient import TestClient
import numpy as np
from starlette.websockets import WebSocketDisconnect

from backend.app.audio.noise import NoiseSuppressor, get_noise_backend_name
from backend.app.config import get_settings
from backend.app.guard import ActionGuard
from backend.app.main import app
from backend.app.store.seed import seed_database


def test_api_and_ws_auth_enforced_when_token_configured(monkeypatch):
    seed_database()
    settings = get_settings()
    monkeypatch.setattr(settings, "demo_access_token", "secret-demo-token")

    client = TestClient(app)

    # /health stays public and advertises auth_required=True
    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["auth_required"] is True

    # /api/* rejects unauthenticated or wrong token
    assert client.get("/api/metrics").status_code == 401
    assert client.get("/api/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/api/phase", json={"phase": "BRIEF"}).status_code == 401

    # /api/* accepts valid Bearer or X-API-Key
    assert client.get("/api/metrics", headers={"Authorization": "Bearer secret-demo-token"}).status_code == 200
    assert client.get("/api/metrics", headers={"X-API-Key": "secret-demo-token"}).status_code == 200

    # /ws/voice rejects missing/wrong token with 1008
    try:
        with client.websocket_connect("/ws/voice?token=wrong"):
            assert False, "Expected WebSocket rejection"
    except WebSocketDisconnect as exc:
        assert exc.code == 1008


def test_cors_does_not_allow_wildcard_with_credentials():
    client = TestClient(app)
    r = client.options(
        "/health",
        headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "GET"},
    )
    assert r.headers.get("access-control-allow-origin") != "*"
    assert r.headers.get("access-control-allow-credentials") != "true"


def test_pending_actions_persist_in_sqlite_across_guard_instances():
    seed_database()
    guard1 = ActionGuard()
    prop = guard1.propose_action(
        "sess-persist",
        "flag_safety_issue",
        {"equipment_id": "SEN-L3-019", "description": "Persist test"},
    )
    assert prop["accepted"] is True

    # Simulate process restart with a brand new ActionGuard instance
    guard2 = ActionGuard()
    assert guard2.get_pending_session_id(prop["pending_id"]) == "sess-persist"
    res = guard2.confirm_action(
        "sess-persist",
        prop["pending_id"],
        True,
        executor=lambda t, a: {"notice_id": "SAF-PERSIST"},
    )
    assert res["executed"] is True
    assert res["result"]["notice_id"] == "SAF-PERSIST"


def test_concurrent_confirmation_across_two_guard_instances_executes_once():
    from concurrent.futures import ThreadPoolExecutor

    seed_database()
    guard1 = ActionGuard()
    guard2 = ActionGuard()
    prop = guard1.propose_action(
        "sess-race",
        "flag_safety_issue",
        {"equipment_id": "SEN-L3-019", "description": "Concurrent multi-instance test"},
    )
    assert prop["accepted"] is True

    calls = []

    def exec_fn(t, a):
        calls.append((t, a))
        return {"notice_id": "SAF-ONCE"}

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(guard1.confirm_action, "sess-race", prop["pending_id"], True, exec_fn)
        f2 = pool.submit(guard2.confirm_action, "sess-race", prop["pending_id"], True, exec_fn)
        r1 = f1.result()
        r2 = f2.result()

    executed_count = int(bool(r1.get("executed"))) + int(bool(r2.get("executed")))
    assert executed_count == 1
    assert len(calls) == 1


def test_noise_suppressor_reports_spectral_gate_and_filters_audio():
    assert get_noise_backend_name("off") == "off"
    assert get_noise_backend_name("rnnoise") == "spectral-gate"
    assert get_noise_backend_name("deepfilter") == "spectral-gate"

    sup = NoiseSuppressor(mode="rnnoise")
    assert sup.active_backend_name == "spectral-gate"
    pcm = (np.sin(np.linspace(0, 20, 1600)) * 10000).astype(np.int16).tobytes()
    out, lat_ms = sup.process(pcm)
    assert len(out) == len(pcm)
    assert out != pcm
    assert lat_ms >= 0.0

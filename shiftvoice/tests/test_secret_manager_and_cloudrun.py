"""Tests for Google Secret Manager deploy script validation and Cloud Run health probes."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.main import app

DEPLOY_SH = Path(__file__).resolve().parents[1] / "deploy.sh"


def _run_deploy_dry_run(extra_env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "GOOGLE_CLOUD_PROJECT": "test-project-123",
        "CMMS_MODE": "sandbox",
        **extra_env,
    }
    return subprocess.run(
        ["bash", str(DEPLOY_SH), "--dry-run"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_deploy_sh_uses_secret_manager_and_never_env_vars():
    res = _run_deploy_dry_run({"CMMS_MODE": "sandbox"})
    assert res.returncode == 0, res.stderr
    assert "--set-secrets=" in res.stdout
    assert "DEMO_ACCESS_TOKEN=SHIFTVOICE_DEMO_ACCESS_TOKEN:latest" in res.stdout
    assert "WS_TICKET_SECRET=SHIFTVOICE_WS_TICKET_SECRET:latest" in res.stdout
    assert "SHIFTVOICE_CMMS_API_KEY" not in res.stdout

    # Secrets must NOT be in --set-env-vars
    env_line = [ln for ln in res.stdout.splitlines() if "--set-env-vars=" in ln][0]
    assert "DEMO_ACCESS_TOKEN=" not in env_line
    assert "WS_TICKET_SECRET=" not in env_line
    assert "CMMS_API_KEY=" not in env_line


def test_deploy_sh_live_mode_requires_cmms_base_url_and_attaches_secret():
    bad = _run_deploy_dry_run({"CMMS_MODE": "live", "CMMS_BASE_URL": ""})
    assert bad.returncode != 0
    assert "CMMS_BASE_URL" in bad.stderr

    ok = _run_deploy_dry_run({
        "CMMS_MODE": "live",
        "CMMS_BASE_URL": "https://cmms.example.com",
        "CMMS_API_KEY_VERSION": "2",
    })
    assert ok.returncode == 0, ok.stderr
    assert "CMMS_API_KEY=SHIFTVOICE_CMMS_API_KEY:2" in ok.stdout


def test_deploy_sh_rejects_invalid_secret_refs_and_wildcard_cors():
    bad_name = _run_deploy_dry_run({"DEMO_ACCESS_TOKEN_SECRET": "bad/secret;name"})
    assert bad_name.returncode != 0

    bad_ver = _run_deploy_dry_run({"WS_TICKET_SECRET_VERSION": "0"})
    assert bad_ver.returncode != 0

    bad_cors = _run_deploy_dry_run({"CORS_ALLOWED_ORIGINS": "*"})
    assert bad_cors.returncode != 0


def test_health_live_and_ready_endpoints_do_not_expose_secrets(monkeypatch):
    with TestClient(app) as client:
        live = client.get("/health/live")
        assert live.status_code == 200
        assert live.json()["status"] == "alive"

        ready = client.get("/health/ready")
        assert ready.status_code == 200
        body = ready.json()
        assert body["status"] == "ready"
        assert all(body["checks"].values())
        serialized = ready.text
        assert "demo_access_token" not in serialized.lower()
        assert "ws_ticket_secret" not in serialized.lower()
        assert "cmms_api_key" not in serialized.lower()


def test_deploy_sh_multi_instance_requires_postgres_and_cloud_sql():
    bad_sqlite = _run_deploy_dry_run({"STORAGE_BACKEND": "sqlite", "MAX_INSTANCES": "2"})
    assert bad_sqlite.returncode != 0
    assert "STORAGE_BACKEND=postgres" in bad_sqlite.stderr

    bad_pg = _run_deploy_dry_run({"STORAGE_BACKEND": "postgres", "MAX_INSTANCES": "3"})
    assert bad_pg.returncode != 0
    assert "CLOUD_SQL_INSTANCE" in bad_pg.stderr

    ok_pg = _run_deploy_dry_run({
        "STORAGE_BACKEND": "postgres",
        "MAX_INSTANCES": "4",
        "CLOUD_SQL_INSTANCE": "test-project-123:us-central1:shiftvoice-pg",
        "DATABASE_URL_VERSION": "3",
    })
    assert ok_pg.returncode == 0, ok_pg.stderr
    assert "DATABASE_URL=SHIFTVOICE_DATABASE_URL:3" in ok_pg.stdout

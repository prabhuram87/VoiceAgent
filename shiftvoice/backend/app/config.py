import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]
VALID_CMMS_MODES = ("disabled", "sandbox", "live")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    google_genai_use_vertexai: bool = True
    google_cloud_project: str = ""
    google_cloud_location: str = "us-central1"
    gemini_api_key: str = ""

    live_model: str = "gemini-live-2.5-flash-native-audio"
    text_model: str = "gemini-2.5-flash"
    embedding_model: str = "gemini-embedding-001"
    require_vertex_embeddings: bool = False

    input_sample_rate: int = 16000
    output_sample_rate: int = 24000
    noise_filter: str = "off"

    min_score: float = 0.74
    max_actions_per_session: int = 10
    confirmation_ttl_seconds: int = 120
    action_lease_seconds: int = 30
    environment: str = "development"
    allow_dev_auth_bypass: bool = False
    demo_access_token: str = ""
    ws_ticket_secret: str = ""
    ws_ticket_ttl_seconds: int = 30
    max_request_bytes: int = 65536
    api_rate_limit_per_min: int = 120
    ws_rate_limit_per_min: int = 20
    cors_allowed_origins: str = "http://localhost:8080,http://localhost:8081,https://shiftvoice-929502934701.us-central1.run.app"
    db_path: str = "data/shiftvoice.db"
    storage_backend: str = "sqlite"
    database_url: str = ""
    session_ttl_seconds: int = 3600
    embeddings_path: str = "data/embeddings.npz"

    cmms_mode: str = ""
    cmms_base_url: str = ""
    cmms_api_key: str = ""
    cmms_timeout_seconds: float = 5.0
    cmms_max_retries: int = 3
    cmms_lease_seconds: float = 30.0

    price_text_in_per_1m: float = 0.15
    price_text_out_per_1m: float = 0.60
    price_audio_in_per_1m: float = 1.00
    price_audio_out_per_1m: float = 4.00

    port: int = 8080
    log_level: str = "INFO"

    def model_post_init(self, __context: Any) -> None:
        if not self.cmms_mode.strip() and self.environment.strip().lower() != "production":
            self.cmms_mode = "sandbox"

    def resolve_path(self, rel_or_abs: str) -> Path:
        p = Path(rel_or_abs)
        return p if p.is_absolute() else ROOT_DIR / p


def validate_cmms_config(settings: Optional[Settings] = None) -> None:
    """Validate explicit CMMS deployment mode and live-mode credentials (fail-closed in production)."""
    s = settings or get_settings()
    env = s.environment.strip().lower()
    mode = s.cmms_mode.strip().lower()

    if env == "production" and not mode:
        raise RuntimeError(
            "Fail-closed: CMMS_MODE must be explicitly configured (disabled, sandbox, or live) when ENVIRONMENT=production."
        )
    if not mode:
        return
    if mode not in VALID_CMMS_MODES:
        raise RuntimeError(
            f"Invalid CMMS_MODE '{s.cmms_mode}'. Must be one of {list(VALID_CMMS_MODES)}."
        )
    if mode == "live":
        base_url = s.cmms_base_url.strip()
        if not (base_url.startswith("http://") or base_url.startswith("https://")) or len(base_url) <= 8:
            raise RuntimeError(
                "Invalid CMMS configuration: CMMS_BASE_URL must be a valid http(s) URL when CMMS_MODE=live."
            )
        if not s.cmms_api_key.strip():
            raise RuntimeError(
                "Invalid CMMS configuration: CMMS_API_KEY must be set when CMMS_MODE=live."
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()

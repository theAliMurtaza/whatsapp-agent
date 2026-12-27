from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _normalize_pg_url(url: str) -> str:
    """Normalize standard provider URLs (postgres:// or postgresql://) to SQLAlchemy psycopg3 driver."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_name: str = "CommercePilot AI"
    api_host: str = "0.0.0.0"
    api_port: int = 8001
    public_base_url: str = "http://localhost:3000"
    api_base_url: str = "http://localhost:8001"
    cors_origins: str = ""

    # Security
    secret_key: str = "dev-only-change-me-32-chars-minimum-secret-key"
    confirmation_token_secret: str = "dev-only-confirmation-hmac-secret-change-me"
    session_cookie_name: str = "cp_session"
    session_ttl_hours: int = 24
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "none", "strict"] = "lax"
    enable_demo_mode: bool = True
    demo_seed_password: str = ""

    # Database
    database_url: str = (
        "postgresql+psycopg://commercepilot_app:commercepilot_app_dev@localhost:5433/commercepilot"
    )
    database_admin_url: str = (
        "postgresql+psycopg://commercepilot_admin:commercepilot_admin_dev@localhost:5433/commercepilot"
    )

    # Auth / OIDC
    auth_provider: Literal["local", "oidc"] = "local"
    oidc_issuer_url: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_redirect_uri: str = "http://localhost:8001/api/v1/auth/oidc/callback"

    # LLM Provider
    llm_provider: Literal["offline_deterministic", "gemini"] = "offline_deterministic"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    llm_timeout_seconds: float = 15.0

    # WhatsApp Cloud API (External sends DISABLED by default)
    whatsapp_external_sends_enabled: bool = False
    whatsapp_graph_api_version: str = "v25.0"
    whatsapp_verify_token: str = "dev-whatsapp-verify-token"
    whatsapp_app_secret: str = "dev-whatsapp-app-secret"
    whatsapp_access_token: str = ""

    # Storage
    storage_dir: str = Field(default="./storage")
    max_upload_mb: int = 10

    # Worker & Automation
    embedded_worker_enabled: bool = False
    worker_poll_interval_seconds: float = 0.5
    worker_lease_seconds: int = 30
    worker_max_attempts: int = 3
    n8n_low_stock_webhook_url: str = ""

    @field_validator("database_url", "database_admin_url", mode="before")
    @classmethod
    def normalize_database_urls(cls, v: str) -> str:
        return _normalize_pg_url(v) if isinstance(v, str) else v

    @property
    def cors_origin_list(self) -> list[str]:
        origins = {
            self.public_base_url.rstrip("/"),
            "http://localhost:3000",
            "http://127.0.0.1:3000",
        }
        if self.cors_origins:
            for item in self.cors_origins.split(","):
                clean = item.strip().rstrip("/")
                if clean:
                    origins.add(clean)
        return sorted(origins)

    @property
    def storage_path(self) -> Path:
        return Path(self.storage_dir).resolve()

    def validate_startup(self) -> None:
        """Reject unsafe or invalid configuration in production at startup."""
        if self.app_env == "production":
            errors: list[str] = []
            if (
                len(self.secret_key) < 32
                or "dev-only" in self.secret_key
                or "change-me" in self.secret_key
            ):
                errors.append("SECRET_KEY must be a strong 32+ character secret in production.")
            if (
                len(self.confirmation_token_secret) < 32
                or "dev-only" in self.confirmation_token_secret
            ):
                errors.append("CONFIRMATION_TOKEN_SECRET must be a strong secret in production.")
            if self.enable_demo_mode:
                errors.append("ENABLE_DEMO_MODE must be false in production.")
            if not self.cookie_secure:
                errors.append("COOKIE_SECURE must be true in production.")
            if self.auth_provider == "oidc":
                if not (self.oidc_issuer_url and self.oidc_client_id and self.oidc_client_secret):
                    errors.append(
                        "OIDC_ISSUER_URL, OIDC_CLIENT_ID, and OIDC_CLIENT_SECRET are required when AUTH_PROVIDER=oidc."
                    )
            if self.llm_provider == "gemini" and not self.gemini_api_key:
                errors.append("GEMINI_API_KEY is required when LLM_PROVIDER=gemini.")
            if errors:
                raise RuntimeError("Invalid production settings: " + " ".join(errors))


@lru_cache
def get_settings() -> Settings:
    return Settings()

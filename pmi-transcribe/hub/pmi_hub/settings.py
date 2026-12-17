"""Hub settings, read from environment variables and `.env` (never commit `.env`)."""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(PROJECT_ROOT / ".env"),), env_file_encoding="utf-8", extra="ignore"
    )

    # Paths
    data_dir: Path = Field(default=PROJECT_ROOT / "data", alias="HUB_DATA_DIR")
    config_dir: Path = Field(default=PROJECT_ROOT / "config", alias="HUB_CONFIG_DIR")

    # Web
    base_url: str = Field(default="http://localhost:8000", alias="HUB_BASE_URL")
    host: str = Field(default="0.0.0.0", alias="HUB_HOST")  # noqa: S104 - LAN hub by design
    port: int = Field(default=8000, alias="HUB_PORT")
    secret_key: str = Field(default="", alias="HUB_SECRET_KEY")
    tls_cert: Path | None = Field(default=None, alias="HUB_TLS_CERT")
    tls_key: Path | None = Field(default=None, alias="HUB_TLS_KEY")
    run_workers: bool = Field(default=True, alias="HUB_RUN_WORKERS")

    # People (comma-separated email allowlists). Login via Google Sign-In.
    admin_emails: str = Field(default="", alias="HUB_ADMIN_EMAILS")
    editor_emails: str = Field(default="", alias="HUB_EDITOR_EMAILS")
    google_signin_client_id: str = Field(default="", alias="GOOGLE_SIGNIN_CLIENT_ID")
    # Break-glass local admin login (until Google Sign-In is configured). Empty = disabled.
    admin_password: str = Field(default="", alias="HUB_ADMIN_PASSWORD")
    # DEMO only: anyone who opens the hub is signed in as a demo admin. Refused unless every engine is a fake one
    # and nothing is written to Google (see check_open_demo); `make demo` turns it on.
    open_demo: bool = Field(default=False, alias="HUB_OPEN_DEMO")

    # Storage
    storage_backend: Literal["local", "google_drive", "dry_run"] = Field(
        default="local", alias="STORAGE_BACKEND"
    )
    google_auth_mode: Literal["service_account", "oauth"] = Field(
        default="service_account", alias="GOOGLE_AUTH_MODE"
    )
    google_service_account_file: Path | None = Field(default=None, alias="GOOGLE_SERVICE_ACCOUNT_FILE")
    google_oauth_client_file: Path | None = Field(default=None, alias="GOOGLE_OAUTH_CLIENT_FILE")
    google_oauth_token_file: Path | None = Field(default=None, alias="GOOGLE_OAUTH_TOKEN_FILE")
    google_shared_drive_id: str = Field(default="", alias="GOOGLE_SHARED_DRIVE_ID")
    google_root_folder_id: str = Field(default="", alias="GOOGLE_ROOT_FOLDER_ID")
    google_index_sheet_id: str = Field(default="", alias="GOOGLE_INDEX_SHEET_ID")
    inbox_poll_seconds: int = Field(default=45, alias="INBOX_POLL_SECONDS")

    # ASR
    asr_engine: Literal["auto", "mlx", "faster", "fake"] = Field(default="auto", alias="ASR_ENGINE")
    asr_model: str = Field(default="large-v3-turbo", alias="ASR_MODEL")
    asr_language: str = Field(default="en", alias="ASR_LANGUAGE")
    asr_compute_type: str = Field(default="auto", alias="ASR_COMPUTE_TYPE")

    # Diarization
    diarization: Literal["off", "auto", "on"] = Field(default="auto", alias="DIARIZATION")
    diarization_model: str = Field(
        default="pyannote/speaker-diarization-community-1", alias="DIARIZATION_MODEL"
    )
    hf_token: str = Field(default="", alias="HF_TOKEN")

    # LLM
    llm_backend: Literal["ollama", "fake", "none"] = Field(default="ollama", alias="LLM_BACKEND")
    ollama_url: str = Field(default="http://127.0.0.1:11434", alias="OLLAMA_URL")
    ollama_model: str = Field(default="qwen3:14b", alias="OLLAMA_MODEL")
    ollama_num_ctx: int = Field(default=32768, alias="OLLAMA_NUM_CTX")
    llm_timeout_s: int = Field(default=900, alias="LLM_TIMEOUT_S")
    llm_attempts: int = Field(default=2, alias="LLM_ATTEMPTS")
    llm_single_pass_max_minutes: int = Field(default=75, alias="LLM_SINGLE_PASS_MAX_MINUTES")
    llm_block_minutes: int = Field(default=15, alias="LLM_BLOCK_MINUTES")

    # Paid fallback: OFF by default. Never sends audio; see docs/DECISIONS.md.
    paid_fallback_enabled: bool = Field(default=False, alias="PAID_FALLBACK_ENABLED")

    # Retention
    audio_retention_days: int = Field(default=60, alias="AUDIO_RETENTION_DAYS")
    max_chunk_bytes: int = Field(default=25 * 1024 * 1024, alias="MAX_CHUNK_BYTES")
    job_max_attempts: int = Field(default=3, alias="JOB_MAX_ATTEMPTS")

    @field_validator("data_dir", "config_dir", "tls_cert", "tls_key", "google_service_account_file",
                     "google_oauth_client_file", "google_oauth_token_file", mode="after")
    @classmethod
    def _relative_to_project(cls, v: Path | None) -> Path | None:
        """Relative paths in .env (e.g. secrets/service-account.json) are relative to the project root."""
        if v is None or str(v) in ("", "."):  # empty value in .env
            return None
        return v if v.is_absolute() else PROJECT_ROOT / v

    @property
    def db_path(self) -> Path:
        return self.data_dir / "hub.sqlite3"

    @property
    def admins(self) -> set[str]:
        return {e.strip().lower() for e in self.admin_emails.split(",") if e.strip()}

    @property
    def editors(self) -> set[str]:
        return {e.strip().lower() for e in self.editor_emails.split(",") if e.strip()}

    def check_open_demo(self) -> None:
        """Open demo access must never expose real recordings: only allowed with fake engines and local storage."""
        if not self.open_demo:
            return
        real = [name for name, bad in (("ASR_ENGINE", self.asr_engine != "fake"),
                                        ("LLM_BACKEND", self.llm_backend not in ("fake", "none")),
                                        ("STORAGE_BACKEND", self.storage_backend == "google_drive"),
                                        ("PAID_FALLBACK_ENABLED", self.paid_fallback_enabled)) if bad]
        if real:
            raise RuntimeError("HUB_OPEN_DEMO=true lets anyone in without signing in, so it only runs with DEMO "
                               f"settings. Turn it off, or use the fake/local settings for: {', '.join(real)}.")

    def ensure_dirs(self) -> None:
        for sub in ("", "recordings", "sessions", "drive", "inbox_cache"):
            (self.data_dir / sub).mkdir(parents=True, exist_ok=True)

    def resolved_secret_key(self) -> str:
        """Use HUB_SECRET_KEY, or a random key persisted in the data dir (never in git)."""
        if self.secret_key:
            return self.secret_key
        self.ensure_dirs()
        path = self.data_dir / ".secret_key"
        if not path.exists():
            path.write_text(secrets.token_urlsafe(48))
            path.chmod(0o600)
        return path.read_text().strip()


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()

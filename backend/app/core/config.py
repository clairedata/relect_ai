"""Application settings loaded from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration for AskiaField QC backend."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AskiaField QC API"
    app_mode: Literal["sandbox", "sqlserver"] = "sandbox"
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # SQL Server Askia connections (used in sqlserver mode)
    askia_cca_dsn: str = ""
    askia_surveys_dsn: str = ""
    # Safety lock: block all writes to SQL Server Askia ([Surveys]) while True
    askia_read_only: bool = True
    # Test studies that may still be written while ASKIA_READ_ONLY=true (comma-separated survey ids)
    askia_writable_survey_ids: str = ""

    @property
    def writable_survey_ids(self) -> frozenset[int]:
        return frozenset(
            int(part)
            for part in self.askia_writable_survey_ids.replace(";", ",").split(",")
            if part.strip().isdigit()
        )

    # Staging DB connection (Askia_QC_Staging SQL Server or PostgreSQL; local SQLite only in sandbox/tests)
    staging_dsn: str = "sqlite:///./sandbox_staging.db"
    staging_auto_create: bool = False
    sandbox_askia_dsn: str = "sqlite:///./sandbox_askia.db"

    # Authentication
    auth_session_hours: int = Field(default=12, ge=1, le=24 * 30)
    auth_cookie_secure: bool = False  # set true behind HTTPS
    # First administrator, created at startup only while no account exists
    qc_admin_username: str = ""
    qc_admin_password: str = ""

    # LLM configuration
    llm_provider: Literal["mock", "openai", "gemini", "openai_compatible"] = "mock"
    llm_api_key: str = ""
    llm_model: str = "gemini-3.5-flash"
    llm_base_url: str = ""
    llm_batch_size: int = Field(default=40, ge=1, le=50)
    llm_max_concurrency: int = Field(default=10, ge=1, le=20)
    llm_timeout_seconds: float = Field(default=120.0, ge=5.0, le=300.0)
    llm_max_retries: int = Field(default=3, ge=0, le=10)
    # Google AI Studio (Gemini): own key/model so switching provider is one line
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash"

    @property
    def gemini_key(self) -> str:
        """Gemini key; LLM_API_KEY is reused only for a legacy all-Gemini setup, never an OpenAI key."""
        if self.gemini_api_key:
            return self.gemini_api_key
        if self.llm_model.startswith("gemini") and not self.llm_api_key.startswith("sk-"):
            return self.llm_api_key
        return ""

    @property
    def active_llm_model(self) -> str:
        """Model actually used by the configured provider."""
        model = self.llm_model
        if self.llm_provider == "openai" and (not model or model.startswith("gemini")):
            return "gpt-4o-mini"
        if self.llm_provider == "gemini":
            if model.startswith("gemini") and not self.gemini_api_key:
                return model  # legacy setup: LLM_MODEL=gemini-...
            return self.gemini_model or "gemini-3.5-flash"
        return model

    # Collaborative review locks
    lock_ttl_minutes: int = Field(default=15, ge=1, le=120)
    claim_batch_size: int = Field(default=50, ge=1, le=200)

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()

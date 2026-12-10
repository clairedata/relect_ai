"""FastAPI dependency providers for user identity, DB sessions, Askia gateway, and LLM."""

from fastapi import Header

from app.ai.providers import LLMProvider, build_llm_provider
from app.core.config import get_settings
from app.db.askia_gateway import (
    AskiaGateway,
    SandboxAskiaGateway,
    SqlServerAskiaGateway,
)
from app.db.session import get_db_engines, get_staging_session

__all__ = [
    "get_askia_gateway",
    "get_current_user",
    "get_llm_provider",
    "get_staging_session",
]


def get_current_user(
    x_qc_user: str | None = Header(default=None, alias="X-QC-User"),
    x_forwarded_user: str | None = Header(default=None, alias="X-Forwarded-User"),
    remote_user: str | None = Header(default=None, alias="Remote-User"),
) -> str:
    """Lightweight LAN identification via explicit header or reverse-proxy AD header."""
    raw_user = x_qc_user or x_forwarded_user or remote_user or "operateur_lan"
    cleaned = raw_user.strip()[:128]
    return cleaned or "operateur_lan"


def get_askia_gateway() -> AskiaGateway:
    settings = get_settings()
    engines = get_db_engines()
    if settings.app_mode == "sqlserver":
        assert engines.cca_engine is not None and engines.surveys_engine is not None
        return SqlServerAskiaGateway(
            cca_engine=engines.cca_engine,
            surveys_engine=engines.surveys_engine,
            read_only=settings.askia_read_only,
            writable_survey_ids=settings.writable_survey_ids,
            surveys_write_engine=engines.surveys_write_engine,
        )
    assert engines.sandbox_askia_engine is not None
    return SandboxAskiaGateway(sandbox_engine=engines.sandbox_askia_engine)


def get_llm_provider() -> LLMProvider:
    return build_llm_provider(get_settings())

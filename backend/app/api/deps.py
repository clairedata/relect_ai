"""FastAPI dependency providers for user identity, DB sessions, Askia gateway, and LLM."""

from fastapi import Cookie, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.ai.providers import LLMProvider, build_llm_provider
from app.core.config import get_settings
from app.db.askia_gateway import (
    AskiaGateway,
    SandboxAskiaGateway,
    SqlServerAskiaGateway,
)
from app.db.session import get_db_engines, get_staging_session
from app.services.auth import CurrentUser, resolve_session

SESSION_COOKIE = "qc_session"

__all__ = [
    "SESSION_COOKIE",
    "CurrentUser",
    "get_askia_gateway",
    "get_current_account",
    "get_current_user",
    "get_llm_provider",
    "get_staging_session",
]


def get_current_account(
    qc_session: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    session: Session = Depends(get_staging_session),
) -> CurrentUser:
    """Logged-in account from the HttpOnly session cookie, or 401."""
    account = resolve_session(session, qc_session)
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expirée ou absente : veuillez vous connecter.",
        )
    return account


def get_current_user(account: CurrentUser = Depends(get_current_account)) -> str:
    """Username of the logged-in account (used for audit fields and locks)."""
    return account.username


def require_admin(account: CurrentUser = Depends(get_current_account)) -> CurrentUser:
    if not account.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Action réservée aux administrateurs."
        )
    return account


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


def enforce_path_batch_access(
    request: Request,
    account: CurrentUser = Depends(get_current_account),
    session: Session = Depends(get_staging_session),
) -> None:
    """Router-wide guard: any {batch_id} or {item_id} in the URL must belong to an accessible batch."""
    from app.services.access import ensure_item_access, get_accessible_batch

    params = request.path_params
    if "batch_id" in params:
        get_accessible_batch(session, int(params["batch_id"]), account)
    if "item_id" in params:
        ensure_item_access(session, int(params["item_id"]), account)

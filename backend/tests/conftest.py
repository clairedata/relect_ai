"""Shared pytest fixtures with isolated temporary databases."""

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi import Header
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.ai.providers import MockLLMProvider
from app.api.deps import (
    get_askia_gateway,
    get_current_account,
    get_llm_provider,
    get_staging_session,
)
from app.core.config import Settings
from app.db.askia_gateway import SandboxAskiaGateway
from app.db.models import StagingBase
from app.db.session import create_configured_engine
from app.main import create_app
from app.services.auth import CurrentUser


@pytest.fixture()
def test_engines(
    tmp_path: Path,
) -> Generator[tuple[Engine, Engine, sessionmaker[Session]], None, None]:
    staging_db = tmp_path / "test_staging.db"
    askia_db = tmp_path / "test_askia.db"
    staging_engine = create_configured_engine(f"sqlite:///{staging_db}")
    askia_engine = create_configured_engine(f"sqlite:///{askia_db}")
    StagingBase.metadata.create_all(bind=staging_engine)
    SessionLocal = sessionmaker(
        bind=staging_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    try:
        yield staging_engine, askia_engine, SessionLocal
    finally:
        staging_engine.dispose()
        askia_engine.dispose()


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_mode="sandbox",
        staging_dsn=f"sqlite:///{tmp_path / 'test_staging.db'}",
        sandbox_askia_dsn=f"sqlite:///{tmp_path / 'test_askia.db'}",
        llm_provider="mock",
        llm_batch_size=25,
        llm_max_concurrency=2,
        llm_max_retries=2,
    )


@pytest.fixture()
def client(
    test_engines: tuple[Engine, Engine, sessionmaker[Session]],
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient, None, None]:
    staging_engine, askia_engine, SessionLocal = test_engines
    gateway = SandboxAskiaGateway(askia_engine)

    class _FakeEngines:
        def __init__(self) -> None:
            self.staging_engine = staging_engine
            self.StagingSessionLocal = SessionLocal
            self.sandbox_askia_engine = askia_engine
            self.cca_engine = None
            self.surveys_engine = None

    fake_engines = _FakeEngines()
    monkeypatch.setattr("app.main.get_db_engines", lambda: fake_engines)
    monkeypatch.setattr("app.api.routes_batches.get_db_engines", lambda: fake_engines)

    app = create_app()

    def _override_session():
        s = SessionLocal()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_staging_session] = _override_session
    app.dependency_overrides[get_askia_gateway] = lambda: gateway
    app.dependency_overrides[get_llm_provider] = lambda: MockLLMProvider()

    # Workflow tests act as an identity given by headers (admin by default); the real cookie
    # login is covered by the `auth_client` fixture and tests/test_auth.py.
    def _header_account(
        x_qc_user: str = Header(default="claire.m", alias="X-QC-User"),
        x_qc_role: str = Header(default="admin", alias="X-QC-Role"),
    ) -> CurrentUser:
        return CurrentUser(username=x_qc_user, role=x_qc_role)

    app.dependency_overrides[get_current_account] = _header_account

    with TestClient(app) as tc:
        yield tc


@pytest.fixture()
def auth_client(
    test_engines: tuple[Engine, Engine, sessionmaker[Session]],
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient, None, None]:
    """Client with the real cookie-based authentication (no identity override)."""
    from app.services.auth import reset_login_failures

    staging_engine, askia_engine, SessionLocal = test_engines
    gateway = SandboxAskiaGateway(askia_engine)

    class _FakeEngines:
        def __init__(self) -> None:
            self.staging_engine = staging_engine
            self.StagingSessionLocal = SessionLocal
            self.sandbox_askia_engine = askia_engine

    fake_engines = _FakeEngines()
    monkeypatch.setattr("app.main.get_db_engines", lambda: fake_engines)
    monkeypatch.setattr("app.api.routes_batches.get_db_engines", lambda: fake_engines)
    reset_login_failures()

    app = create_app()

    def _override_session():
        s = SessionLocal()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_staging_session] = _override_session
    app.dependency_overrides[get_askia_gateway] = lambda: gateway
    app.dependency_overrides[get_llm_provider] = lambda: MockLLMProvider()

    with TestClient(app) as tc:
        yield tc

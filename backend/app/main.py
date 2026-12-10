"""FastAPI application entrypoint for AskiaField QC."""

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.ai.pipeline import recover_interrupted_batches
from app.api.deps import enforce_path_batch_access, get_current_account
from app.api.routes_auth import router as auth_router
from app.api.routes_batches import router as batches_router
from app.api.routes_history import router as history_router
from app.api.routes_review import router as review_router
from app.api.routes_surveys import router as surveys_router
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_db_engines
from app.services.auth import bootstrap_first_admin


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    logger = get_logger("app.main")
    engines = get_db_engines()
    with engines.StagingSessionLocal() as session:
        bootstrap_first_admin(session, settings)
    recovered = recover_interrupted_batches(engines.StagingSessionLocal)
    if recovered:
        logger.warning("interrupted_batches_released_at_startup", batch_ids=recovered)
    logger.info(
        "askia_qc_backend_started",
        app_mode=settings.app_mode,
        llm_provider=settings.llm_provider,
        staging_dialect=engines.staging_engine.dialect.name,
    )
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health", tags=["system"])
    def health_check() -> dict[str, object]:
        current = get_settings()
        active_model = current.llm_model
        if current.llm_provider == "openai" and (
            not active_model or active_model.startswith("gemini")
        ):
            active_model = "gpt-4o-mini"
        return {
            "status": "ok",
            "app_mode": current.app_mode,
            "askia_read_only": current.askia_read_only,
            "askia_writable_survey_ids": (
                sorted(current.writable_survey_ids)
                if current.app_mode == "sqlserver" and current.askia_read_only
                else []
            ),
            "llm_provider": current.llm_provider,
            "llm_model": active_model,
        }

    # Every business route requires a logged-in account; /api/health and /api/auth/login stay public
    protected = [Depends(get_current_account)]
    app.include_router(auth_router)
    app.include_router(surveys_router, dependencies=protected)
    # A batch reserved for another reviewer is invisible (404) on every route that names it
    batch_guarded = [*protected, Depends(enforce_path_batch_access)]
    app.include_router(batches_router, dependencies=batch_guarded)
    app.include_router(review_router, dependencies=batch_guarded)
    app.include_router(history_router, dependencies=protected)

    return app


app = create_app()

"""Routes for QC batch creation, AI pipeline execution, and batch status."""

from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.pipeline import run_batch_ai_pipeline_blocking
from app.ai.providers import LLMProvider
from app.api.deps import (
    CurrentUser,
    get_askia_gateway,
    get_current_account,
    get_current_user,
    get_llm_provider,
    get_staging_session,
)
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.askia_gateway import AskiaGateway
from app.db.models import QCBatch, QCItem, QCUser
from app.db.qex_parser import is_seed_question_name
from app.db.session import get_db_engines
from app.schemas.qc import AnalyzeBatchIn, BatchCreateIn, BatchOut
from app.services.access import assign_batch, visible_batches_query
from app.services.extraction import batch_to_out, create_extraction_batch

logger = get_logger(__name__)
router = APIRouter(prefix="/api/batches", tags=["batches"])

# AI pipelines run in worker threads, each with its own event loop: the API event loop is never
# blocked by their DB work, and at most 2 batches are analysed at the same time.
_AI_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ai-pipeline")


def _pipeline_kwargs(
    batch_id: int,
    provider: LLMProvider,
    use_hash_cache: bool = True,
    custom_prompt: str | None = None,
) -> dict:
    return {
        "batch_id": batch_id,
        "session_factory": get_db_engines().StagingSessionLocal,
        "provider": provider,
        "settings": get_settings(),
        "use_hash_cache": use_hash_cache,
        "custom_prompt": custom_prompt,
    }


def schedule_ai_pipeline(
    batch_id: int,
    provider: LLMProvider,
    use_hash_cache: bool = True,
    custom_prompt: str | None = None,
) -> None:
    kwargs = _pipeline_kwargs(batch_id, provider, use_hash_cache, custom_prompt)

    def _runner() -> None:
        try:
            run_batch_ai_pipeline_blocking(**kwargs)
        except Exception as exc:
            logger.exception("background_ai_pipeline_failed", batch_id=batch_id, error=str(exc))

    _AI_EXECUTOR.submit(_runner)


@router.get("", response_model=list[BatchOut])
def list_batches(
    session: Session = Depends(get_staging_session),
    account: CurrentUser = Depends(get_current_account),
) -> list[BatchOut]:
    """Reviewers see free batches and their own; administrators see every batch."""
    batches = visible_batches_query(session, account).order_by(QCBatch.batch_id.desc()).all()
    return [batch_to_out(session, b) for b in batches]


class BatchAssignIn(BaseModel):
    # None = release the batch; a username = take it (self) or assign it (admin)
    assigned_to: str | None = Field(default=None, max_length=128)


@router.post("/{batch_id}/assign", response_model=BatchOut)
def assign_batch_route(
    batch_id: int,
    payload: BatchAssignIn,
    session: Session = Depends(get_staging_session),
    account: CurrentUser = Depends(get_current_account),
) -> BatchOut:
    assignee = payload.assigned_to.strip().lower() if payload.assigned_to else None
    if assignee is not None and (
        session.query(QCUser)
        .filter(QCUser.username == assignee, QCUser.is_active.is_(True))
        .first()
        is None
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Utilisateur inconnu."
        )
    batch = assign_batch(session, batch_id, account, assignee)
    logger.info("batch_assigned", batch_id=batch_id, assigned_to=assignee, by=account.username)
    return batch_to_out(session, batch)


@router.post("", response_model=BatchOut, status_code=status.HTTP_201_CREATED)
def create_batch(
    payload: BatchCreateIn,
    session: Session = Depends(get_staging_session),
    gateway: AskiaGateway = Depends(get_askia_gateway),
    provider: LLMProvider = Depends(get_llm_provider),
    username: str = Depends(get_current_user),
) -> BatchOut:
    try:
        batch = create_extraction_batch(session, gateway, payload, username)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if payload.run_ai_sync:
        # Plain `def` route: FastAPI runs it in a threadpool, so this blocks only this request
        run_batch_ai_pipeline_blocking(
            **_pipeline_kwargs(batch.batch_id, provider, custom_prompt=payload.custom_prompt)
        )
        session.expire_all()
        batch = session.get(QCBatch, batch.batch_id)
        assert batch is not None
    else:
        schedule_ai_pipeline(batch.batch_id, provider, custom_prompt=payload.custom_prompt)

    return batch_to_out(session, batch)


@router.get("/{batch_id}", response_model=BatchOut)
def get_batch(
    batch_id: int,
    session: Session = Depends(get_staging_session),
) -> BatchOut:
    batch = session.get(QCBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lot introuvable")
    return batch_to_out(session, batch)


@router.post("/{batch_id}/analyze", response_model=BatchOut)
def reanalyze_batch(
    batch_id: int,
    sync: bool = True,
    force: bool = True,
    payload: AnalyzeBatchIn | None = Body(default=None),
    session: Session = Depends(get_staging_session),
    provider: LLMProvider = Depends(get_llm_provider),
) -> BatchOut:
    batch = session.get(QCBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lot introuvable")

    custom_prompt = payload.custom_prompt if payload else None

    if batch.status == "ANALYZING_AI":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Une analyse IA est déjà en cours sur ce lot.",
        )

    if force:
        batch.status = "ANALYZING_AI"
        # Human decisions (APPROVED/REJECTED), pushed data and conflicts are never reset
        items = (
            session.query(QCItem)
            .filter(QCItem.batch_id == batch_id, QCItem.review_status == "UNREVIEWED")
            .all()
        )
        for it in items:
            if is_seed_question_name(it.question_shortcut, it.question_label or ""):
                it.ai_status = "SKIPPED"
                it.ai_proposed_text = None
                it.ai_reason = "Identifiant SEED (non contrôlé)"
                continue
            it.ai_status = "PENDING"
            it.ai_proposed_text = None
            it.ai_reason = None
            it.ai_confidence = None
            it.human_final_text = None
            it.review_status = "UNREVIEWED"
        session.commit()
    else:
        # Incremental re-run: retry only the items whose AI call failed
        (
            session.query(QCItem)
            .filter(
                QCItem.batch_id == batch_id,
                QCItem.ai_status == "AI_ERROR",
                QCItem.review_status == "UNREVIEWED",
            )
            .update(
                {"ai_status": "PENDING", "ai_reason": None, "ai_confidence": None},
                synchronize_session=False,
            )
        )
        if not sync:
            batch.status = "ANALYZING_AI"
        session.commit()

    if sync:
        run_batch_ai_pipeline_blocking(
            **_pipeline_kwargs(
                batch.batch_id, provider, use_hash_cache=not force, custom_prompt=custom_prompt
            )
        )
        session.expire_all()
        batch = session.get(QCBatch, batch_id)
        assert batch is not None
    else:
        schedule_ai_pipeline(
            batch.batch_id,
            provider,
            use_hash_cache=not force,
            custom_prompt=custom_prompt,
        )

    return batch_to_out(session, batch)

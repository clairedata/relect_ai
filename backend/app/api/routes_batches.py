"""Routes for QC batch creation, AI pipeline execution, and batch status."""

import asyncio

from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.ai.pipeline import run_batch_ai_pipeline
from app.ai.providers import LLMProvider
from app.api.deps import (
    get_askia_gateway,
    get_current_user,
    get_llm_provider,
    get_staging_session,
)
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.askia_gateway import AskiaGateway
from app.db.models import QCBatch, QCItem
from app.db.qex_parser import is_seed_question_name
from app.db.session import get_db_engines
from app.schemas.qc import AnalyzeBatchIn, BatchCreateIn, BatchOut
from app.services.extraction import batch_to_out, create_extraction_batch

logger = get_logger(__name__)
router = APIRouter(prefix="/api/batches", tags=["batches"])

# Keep strong references to background AI tasks so they are not garbage-collected mid-flight
_BACKGROUND_TASKS: set[asyncio.Task] = set()


def schedule_ai_pipeline(
    batch_id: int,
    provider: LLMProvider,
    use_hash_cache: bool = True,
    custom_prompt: str | None = None,
) -> None:
    engines = get_db_engines()
    settings = get_settings()

    async def _runner() -> None:
        try:
            await run_batch_ai_pipeline(
                batch_id=batch_id,
                session_factory=engines.StagingSessionLocal,
                provider=provider,
                settings=settings,
                use_hash_cache=use_hash_cache,
                custom_prompt=custom_prompt,
            )
        except Exception as exc:
            logger.exception("background_ai_pipeline_failed", batch_id=batch_id, error=str(exc))

    task = asyncio.create_task(_runner())
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


@router.get("", response_model=list[BatchOut])
def list_batches(session: Session = Depends(get_staging_session)) -> list[BatchOut]:
    batches = session.query(QCBatch).order_by(QCBatch.batch_id.desc()).all()
    return [batch_to_out(session, b) for b in batches]


@router.post("", response_model=BatchOut, status_code=status.HTTP_201_CREATED)
async def create_batch(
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
        engines = get_db_engines()
        await run_batch_ai_pipeline(
            batch_id=batch.batch_id,
            session_factory=engines.StagingSessionLocal,
            provider=provider,
            settings=get_settings(),
            custom_prompt=payload.custom_prompt,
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
async def reanalyze_batch(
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

    if force:
        batch.status = "ANALYZING_AI"
        items = (
            session.query(QCItem)
            .filter(QCItem.batch_id == batch_id, QCItem.review_status != "PUSHED")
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
        engines = get_db_engines()
        await run_batch_ai_pipeline(
            batch_id=batch.batch_id,
            session_factory=engines.StagingSessionLocal,
            provider=provider,
            settings=get_settings(),
            use_hash_cache=not force,
            custom_prompt=custom_prompt,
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

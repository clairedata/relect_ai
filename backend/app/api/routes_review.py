"""Routes for claiming items, reviewing proposals, and pushing to Askia SQL."""

import asyncio
import json
import re
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.ai.pipeline import _run_with_retry
from app.ai.privacy import is_fiche_label
from app.ai.providers import LLMProvider, LLMProviderError
from app.api.deps import (
    get_askia_gateway,
    get_current_user,
    get_llm_provider,
    get_staging_session,
)
from app.api.routes_batches import schedule_ai_pipeline
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import enforce_truncation_guard
from app.db.askia_gateway import AskiaGateway, is_gateway_read_only_for
from app.db.models import QCBatch, QCInterviewReview, QCItem, utc_now
from app.db.qex_parser import is_seed_question_name
from app.schemas.qc import (
    AICommandIn,
    AICommandOut,
    BatchMatrixOut,
    BulkDecideIn,
    BulkDecideOut,
    ClaimItemsIn,
    ClaimItemsOut,
    ItemDecisionIn,
    MatrixColumnOut,
    MatrixInterviewRowOut,
    PrecodedOptionOut,
    PrecodedQuestionOut,
    PushRequestIn,
    PushResultOut,
    QCItemOut,
    RecodeIn,
    RefreshConflictsIn,
    RefreshConflictsOut,
)
from app.services.conflicts import refresh_conflict_items
from app.services.instructions import get_global_instructions_text
from app.services.precoded import (
    RecodeConflictError,
    RecodeNotAllowedError,
    load_precoded_config,
    recode_item,
)
from app.services.push import push_approved_to_askia
from app.services.review import (
    DecisionNotAllowedError,
    TextTooLongError,
    bulk_decide_items,
    claim_review_items,
    decide_item,
    release_locks,
)

logger = get_logger(__name__)
router = APIRouter(prefix="/api", tags=["review"])
_BATCH_SEED_CACHE: dict[int, dict[int, str]] = {}


def _item_to_out(item: QCItem) -> QCItemOut:
    return QCItemOut(
        item_id=item.item_id,
        batch_id=item.batch_id,
        survey_id=item.survey_id,
        target_table=item.target_table,
        interview_id=item.interview_id,
        loop_iteration=item.loop_iteration,
        question_shortcut=item.question_shortcut,
        question_label=item.question_label,
        max_length=item.max_length,
        raw_text=item.raw_text,
        ai_status=item.ai_status,
        ai_proposed_text=item.ai_proposed_text,
        ai_reason=item.ai_reason,
        ai_confidence=item.ai_confidence,
        human_final_text=item.human_final_text,
        review_status=item.review_status,
        locked_by=item.locked_by,
        locked_until=item.locked_until,
        reviewed_by=item.reviewed_by,
        reviewed_at=item.reviewed_at,
        precoded_codes=item.precoded_codes,
        precoded_code_ids=(json.loads(item.precoded_code_ids) if item.precoded_code_ids else None),
        precoded_original_codes=item.precoded_original_codes,
    )


@router.get("/batches/{batch_id}/items", response_model=list[QCItemOut])
def list_batch_items(
    batch_id: int,
    ai_status: str | None = Query(default=None),
    review_status: str | None = Query(default=None),
    only_mine: bool = Query(default=False),
    session: Session = Depends(get_staging_session),
    username: str = Depends(get_current_user),
) -> list[QCItemOut]:
    batch = session.get(QCBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lot introuvable")

    query = session.query(QCItem).filter(QCItem.batch_id == batch_id)
    if ai_status:
        query = query.filter(QCItem.ai_status == ai_status)
    if review_status:
        query = query.filter(QCItem.review_status == review_status)
    if only_mine:
        query = query.filter(QCItem.locked_by == username)

    items = query.order_by(QCItem.item_id.asc()).all()
    return [_item_to_out(it) for it in items if not _is_seed_item(it)]


_COUNT_SUFFIX_RE = re.compile(r"\s*\(\d+\s*rép\.\)$")


def _extract_display_shortcut(item: QCItem) -> str:
    raw_lbl = (item.question_label or "").strip()
    if raw_lbl and not item.question_shortcut.startswith("QID_"):
        return item.question_shortcut
    if raw_lbl:
        clean = raw_lbl
        for prefix in ("[SEED] ", "[Autres_précisez] ", "[Masquée] ", "[Fiche] ", "[Précodée] "):
            if clean.startswith(prefix):
                clean = clean[len(prefix) :]
        clean = clean.split(" — ")[0].strip()
        clean = _COUNT_SUFFIX_RE.sub("", clean).strip()
        if clean:
            return clean
    return item.question_shortcut


def _is_seed_item(item: QCItem) -> bool:
    shortcut = _extract_display_shortcut(item)
    return (
        is_seed_question_name(shortcut, item.question_label or "")
        or item.ai_reason == "Identifiant SEED (non contrôlé)"
    )


@router.get("/batches/{batch_id}/matrix", response_model=BatchMatrixOut)
def get_batch_matrix(
    batch_id: int,
    session: Session = Depends(get_staging_session),
    gateway: AskiaGateway = Depends(get_askia_gateway),
) -> BatchMatrixOut:
    """Return interview-by-question matrix with per-interview global coherence summary."""
    batch = session.get(QCBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lot introuvable")

    items = (
        session.query(QCItem)
        .filter(QCItem.batch_id == batch_id)
        .order_by(QCItem.interview_id.asc(), QCItem.item_id.asc())
        .all()
    )
    reviews = {
        r.interview_id: r
        for r in session.query(QCInterviewReview)
        .filter(QCInterviewReview.batch_id == batch_id)
        .all()
    }

    col_map: dict[str, MatrixColumnOut] = {}
    rows_cells: dict[int, dict[str, list[QCItemOut]]] = defaultdict(lambda: defaultdict(list))
    seed_by_interview: dict[int, str] = {}

    for it in items:
        if _is_seed_item(it):
            val = (it.raw_text or "").strip()
            if val and it.interview_id not in seed_by_interview:
                seed_by_interview[it.interview_id] = val
            continue

        col_key = f"{it.target_table}::{it.question_shortcut}"
        if col_key not in col_map:
            shortcut = _extract_display_shortcut(it)
            col_map[col_key] = MatrixColumnOut(
                column_key=col_key,
                shortcut=shortcut,
                question_label=it.question_label or shortcut,
                is_seed=False,
            )
        rows_cells[it.interview_id][col_key].append(_item_to_out(it))

    # Never re-query Askia SQL Server on every lot switch: only do a one-time fallback
    # lookup for legacy batches extracted before SEED auto-capture.
    if not seed_by_interview and rows_cells:
        cached_seeds = _BATCH_SEED_CACHE.get(batch_id)
        if cached_seeds is None:
            cached_seeds = gateway.get_interview_seeds(batch.survey_id, list(rows_cells.keys()))
            _BATCH_SEED_CACHE[batch_id] = cached_seeds
        seed_by_interview.update(cached_seeds)

    ordered_cols = list(col_map.values())

    rows: list[MatrixInterviewRowOut] = []
    for iid in sorted(rows_cells.keys()):
        cell_dict = dict(rows_cells[iid])
        rev = reviews.get(iid)
        global_status = rev.global_status if rev else "OK"
        global_summary = rev.summary if rev else "En attente d'analyse globale"
        global_confidence = rev.confidence if rev else None

        has_cell_issue = any(
            cell.ai_status in ("ORTHO_FIX", "SEMANTIC_ANOMALY")
            and cell.review_status in ("UNREVIEWED", "CONFLICT")
            for cell_list in cell_dict.values()
            for cell in cell_list
        )
        rows.append(
            MatrixInterviewRowOut(
                interview_id=iid,
                seed_value=seed_by_interview.get(iid),
                cells=cell_dict,
                global_status=global_status,
                global_summary=global_summary,
                global_confidence=global_confidence,
                has_unreviewed_issues=has_cell_issue or global_status != "OK",
            )
        )

    return BatchMatrixOut(batch_id=batch_id, columns=ordered_cols, rows=rows)


@router.post("/batches/{batch_id}/claim", response_model=ClaimItemsOut)
def claim_batch_items(
    batch_id: int,
    payload: ClaimItemsIn,
    session: Session = Depends(get_staging_session),
    username: str = Depends(get_current_user),
) -> ClaimItemsOut:
    batch = session.get(QCBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lot introuvable")

    settings = get_settings()
    items, locked_until = claim_review_items(
        session=session,
        batch_id=batch_id,
        username=username,
        claim_in=payload,
        lock_ttl_minutes=settings.lock_ttl_minutes,
    )
    return ClaimItemsOut(
        claimed_count=len(items),
        locked_until=locked_until,
        items=[_item_to_out(it) for it in items],
    )


@router.post("/batches/{batch_id}/release")
def release_batch_locks(
    batch_id: int,
    session: Session = Depends(get_staging_session),
    username: str = Depends(get_current_user),
) -> dict[str, int]:
    released = release_locks(session, batch_id, username)
    return {"released_count": released}


@router.post("/items/{item_id}/decide", response_model=QCItemOut)
def submit_item_decision(
    item_id: int,
    payload: ItemDecisionIn,
    session: Session = Depends(get_staging_session),
    username: str = Depends(get_current_user),
) -> QCItemOut:
    try:
        item = decide_item(session, item_id, username, payload)
    except TextTooLongError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except DecisionNotAllowedError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_423_LOCKED, detail=str(exc)) from exc
    return _item_to_out(item)


@router.get("/batches/{batch_id}/precoded-questions", response_model=list[PrecodedQuestionOut])
def list_precoded_questions(
    batch_id: int,
    session: Session = Depends(get_staging_session),
    gateway: AskiaGateway = Depends(get_askia_gateway),
) -> list[PrecodedQuestionOut]:
    batch = session.get(QCBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lot introuvable")
    simulated = is_gateway_read_only_for(gateway, batch.survey_id)
    return [
        PrecodedQuestionOut(
            question_shortcut=column,
            max_responses=cfg.max_responses,
            editable=bool(cfg.closed_column)
            and bool(cfg.options)
            and all(o.id for o in cfg.options),
            options=[PrecodedOptionOut(id=o.id, caption=o.caption) for o in cfg.options],
            kind=cfg.kind,
            simulated=simulated,
        )
        for column, cfg in load_precoded_config(batch).items()
    ]


@router.post("/items/{item_id}/recode", response_model=QCItemOut)
def recode_precoded_item(
    item_id: int,
    payload: RecodeIn,
    session: Session = Depends(get_staging_session),
    gateway: AskiaGateway = Depends(get_askia_gateway),
    username: str = Depends(get_current_user),
) -> QCItemOut:
    try:
        item = recode_item(session, gateway, item_id, payload.code_ids, username)
    except RecodeNotAllowedError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except RecodeConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{exc} : le codage actuel a été rechargé, vérifiez-le puis recommencez.",
        ) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_423_LOCKED, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _item_to_out(item)


@router.post("/batches/{batch_id}/bulk-decide", response_model=BulkDecideOut)
def submit_bulk_decision(
    batch_id: int,
    payload: BulkDecideIn,
    session: Session = Depends(get_staging_session),
    username: str = Depends(get_current_user),
) -> BulkDecideOut:
    batch = session.get(QCBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lot introuvable")
    try:
        items = bulk_decide_items(session, batch_id, username, payload)
    except TextTooLongError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_423_LOCKED, detail=str(exc)) from exc
    return BulkDecideOut(updated_count=len(items), items=[_item_to_out(it) for it in items])


@router.post("/batches/{batch_id}/ai-command", response_model=AICommandOut)
def run_global_ai_command(
    batch_id: int,
    payload: AICommandIn,
    session: Session = Depends(get_staging_session),
    provider: LLMProvider = Depends(get_llm_provider),
    username: str = Depends(get_current_user),
) -> AICommandOut:
    batch = session.get(QCBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lot introuvable")

    # Only items still awaiting review: never touch human decisions (APPROVED/REJECTED),
    # data already written to Askia (PUSHED) or conflicts awaiting resolution.
    now = utc_now()
    query = session.query(QCItem).filter(
        QCItem.batch_id == batch_id,
        QCItem.ai_status.notin_(("SKIPPED", "PENDING")),
        QCItem.review_status == "UNREVIEWED",
        or_(
            QCItem.locked_by.is_(None),
            QCItem.locked_by == username,
            QCItem.locked_until.is_(None),
            QCItem.locked_until < now,
        ),
    )
    if payload.target_scope == "QUESTION" and payload.target_column_key:
        parts = payload.target_column_key.split("::", 1)
        if len(parts) == 2:
            query = query.filter(
                QCItem.target_table == parts[0],
                QCItem.question_shortcut == parts[1],
            )
    elif payload.target_scope == "INTERVIEW" and payload.target_interview_id is not None:
        query = query.filter(QCItem.interview_id == payload.target_interview_id)

    candidates = [
        it
        for it in query.order_by(QCItem.item_id.asc()).all()
        if not _is_seed_item(it) and not is_fiche_label(it.question_label)
    ]
    if not candidates:
        return AICommandOut(
            updated_count=0,
            items=[],
            message=(
                "Aucun verbatim non relu et non verrouillé par un autre relecteur "
                "ne correspond à cette cible."
            ),
        )

    item_map = {it.item_id: it for it in candidates}
    updated_items: list[QCItem] = []

    # Deduplicate identical (question, raw_text, current_text) items to speed up global AI commands
    dedup_groups: dict[tuple[str, str, str], list[QCItem]] = defaultdict(list)
    rep_prompt_items: list[dict] = []
    for it in candidates:
        q_short = _extract_display_shortcut(it)
        cur_txt = it.ai_proposed_text or it.raw_text
        key = (q_short, it.raw_text, cur_txt)
        if key not in dedup_groups:
            rep_prompt_items.append(
                {
                    "item_id": it.item_id,
                    "question": q_short,
                    "raw_text": it.raw_text,
                    "text": cur_txt,
                }
            )
        dedup_groups[key].append(it)

    settings = get_settings()
    # Permanent rules from the sidebar also frame the operator's one-off instruction
    global_rules = get_global_instructions_text(session)
    instruction = (
        f"{payload.instruction}\n\nRègles permanentes à respecter :\n{global_rules}"
        if global_rules
        else payload.instruction
    )

    async def _run_all_chunks():
        # Own event loop (asyncio.run below): this sync route runs in a worker thread, so the
        # API event loop stays free while the LLM answers.
        semaphore = asyncio.Semaphore(settings.llm_max_concurrency)
        chunk_size = 20

        tasks = [
            _run_with_retry(
                coro_factory=lambda ch=rep_prompt_items[i : i + chunk_size]: (
                    provider.apply_global_instruction(instruction, ch)
                ),
                semaphore=semaphore,
                log_label="global_ai_command",
                batch_size=len(rep_prompt_items[i : i + chunk_size]),
                max_retries=settings.llm_max_retries,
            )
            for i in range(0, len(rep_prompt_items), chunk_size)
        ]

        return await asyncio.gather(*tasks)

    try:
        chunk_responses = asyncio.run(_run_all_chunks())
    except LLMProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Erreur lors de l'appel IA : {exc}",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Réponse IA invalide : {exc}",
        ) from exc

    for ai_res in chunk_responses:
        for res in ai_res.results:
            rep_target = item_map.get(res.item_id)
            if not rep_target or res.proposed_text is None:
                continue
            q_short = _extract_display_shortcut(rep_target)
            cur_txt = rep_target.ai_proposed_text or rep_target.raw_text
            siblings = dedup_groups.get((q_short, rep_target.raw_text, cur_txt), [rep_target])
            for target in siblings:
                safe_text, _ = enforce_truncation_guard(res.proposed_text, target.max_length)
                target.ai_status = res.status
                target.ai_proposed_text = safe_text
                target.human_final_text = None
                target.ai_reason = res.reason[:500]
                target.ai_confidence = res.confidence
                target.review_status = "UNREVIEWED"
                updated_items.append(target)

    session.commit()
    logger.info(
        "global_ai_command_applied",
        batch_id=batch_id,
        username=username,
        target_scope=payload.target_scope,
        instruction=payload.instruction[:200],
        updated_count=len(updated_items),
    )
    return AICommandOut(
        updated_count=len(updated_items),
        items=[_item_to_out(it) for it in updated_items],
        message=(
            f"Instruction IA appliquée à {len(updated_items)} verbatim(s)."
            if updated_items
            else "L'IA n'a trouvé aucun verbatim à modifier pour cette instruction."
        ),
    )


@router.post("/batches/{batch_id}/push", response_model=PushResultOut)
def push_batch_validations(
    batch_id: int,
    payload: PushRequestIn | None = None,
    session: Session = Depends(get_staging_session),
    gateway: AskiaGateway = Depends(get_askia_gateway),
    username: str = Depends(get_current_user),
) -> PushResultOut:
    batch = session.get(QCBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lot introuvable")

    result = push_approved_to_askia(
        session=session,
        gateway=gateway,
        batch_id=batch_id,
        username=username,
        item_ids=payload.item_ids if payload else None,
    )
    return result


@router.post("/batches/{batch_id}/refresh-conflicts", response_model=RefreshConflictsOut)
def refresh_batch_conflicts(
    batch_id: int,
    payload: RefreshConflictsIn | None = None,
    session: Session = Depends(get_staging_session),
    gateway: AskiaGateway = Depends(get_askia_gateway),
    provider: LLMProvider = Depends(get_llm_provider),
    username: str = Depends(get_current_user),
) -> RefreshConflictsOut:
    """Reload CONFLICT items from Askia, then re-run the AI analysis on them in background."""
    batch = session.get(QCBatch, batch_id)
    if batch is not None and batch.status == "ANALYZING_AI":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Une analyse IA est en cours sur ce lot : réessayez quand elle sera terminée.",
        )
    try:
        result = refresh_conflict_items(
            session, gateway, batch_id, username, payload.item_ids if payload else None
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if result.refreshed_count:
        batch = session.get(QCBatch, batch_id)
        assert batch is not None
        batch.status = "ANALYZING_AI"
        session.commit()
        schedule_ai_pipeline(batch_id, provider)
    return result

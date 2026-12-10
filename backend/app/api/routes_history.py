"""Routes for immutable version history and 3-level Rollback."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.api.deps import (
    CurrentUser,
    get_askia_gateway,
    get_current_account,
    get_current_user,
    get_staging_session,
)
from app.db.askia_gateway import AskiaGateway
from app.db.models import QCBatch, QCItem, QCVersionHistory
from app.schemas.qc import (
    RollbackCellIn,
    RollbackInterviewIn,
    RollbackPushGroupIn,
    RollbackResultOut,
    VersionHistoryOut,
)
from app.services.access import ensure_item_access, ensure_items_access
from app.services.rollback import rollback_cell, rollback_interview, rollback_push_group

router = APIRouter(prefix="/api", tags=["history"])


@router.get("/history", response_model=list[VersionHistoryOut])
def list_version_history(
    survey_id: int | None = Query(default=None),
    interview_id: int | None = Query(default=None),
    push_group_id: str | None = Query(default=None),
    item_id: int | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    session: Session = Depends(get_staging_session),
    account: CurrentUser = Depends(get_current_account),
) -> list[VersionHistoryOut]:
    query = session.query(QCVersionHistory)
    if not account.is_admin:
        # Hide the history of batches reserved for other reviewers
        query = (
            query.join(QCItem, QCItem.item_id == QCVersionHistory.item_id)
            .join(QCBatch, QCBatch.batch_id == QCItem.batch_id)
            .filter(or_(QCBatch.assigned_to.is_(None), QCBatch.assigned_to == account.username))
        )
    if survey_id is not None:
        query = query.filter(QCVersionHistory.survey_id == survey_id)
    if interview_id is not None:
        query = query.filter(QCVersionHistory.interview_id == interview_id)
    if push_group_id:
        query = query.filter(QCVersionHistory.push_group_id == push_group_id)
    if item_id is not None:
        query = query.filter(QCVersionHistory.item_id == item_id)

    rows = (
        query.order_by(QCVersionHistory.applied_at.desc(), QCVersionHistory.version_id.desc())
        .limit(limit)
        .all()
    )
    return [
        VersionHistoryOut(
            version_id=r.version_id,
            push_group_id=r.push_group_id,
            item_id=r.item_id,
            survey_id=r.survey_id,
            target_table=r.target_table,
            interview_id=r.interview_id,
            loop_iteration=r.loop_iteration,
            question_shortcut=r.question_shortcut,
            version_number=r.version_number,
            previous_text=r.previous_text,
            applied_text=r.applied_text,
            action_type=r.action_type,
            applied_by=r.applied_by,
            applied_at=r.applied_at,
        )
        for r in rows
    ]


@router.post("/rollback/cell", response_model=RollbackResultOut)
def api_rollback_cell(
    payload: RollbackCellIn,
    session: Session = Depends(get_staging_session),
    gateway: AskiaGateway = Depends(get_askia_gateway),
    username: str = Depends(get_current_user),
    account: CurrentUser = Depends(get_current_account),
) -> RollbackResultOut:
    ensure_item_access(session, payload.item_id, account)
    try:
        return rollback_cell(session, gateway, payload.item_id, payload.target_version, username)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/rollback/interview", response_model=RollbackResultOut)
def api_rollback_interview(
    payload: RollbackInterviewIn,
    session: Session = Depends(get_staging_session),
    gateway: AskiaGateway = Depends(get_askia_gateway),
    username: str = Depends(get_current_user),
    account: CurrentUser = Depends(get_current_account),
) -> RollbackResultOut:
    ensure_items_access(
        session,
        {
            i
            for (i,) in session.query(QCVersionHistory.item_id).filter(
                QCVersionHistory.survey_id == payload.survey_id,
                QCVersionHistory.interview_id == payload.interview_id,
            )
        },
        account,
    )
    try:
        return rollback_interview(
            session,
            gateway,
            payload.survey_id,
            payload.interview_id,
            payload.target_mode,
            username,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/rollback/push-group", response_model=RollbackResultOut)
def api_rollback_push_group(
    payload: RollbackPushGroupIn,
    session: Session = Depends(get_staging_session),
    gateway: AskiaGateway = Depends(get_askia_gateway),
    username: str = Depends(get_current_user),
    account: CurrentUser = Depends(get_current_account),
) -> RollbackResultOut:
    ensure_items_access(
        session,
        {
            i
            for (i,) in session.query(QCVersionHistory.item_id).filter(
                QCVersionHistory.push_group_id == payload.push_group_id
            )
        },
        account,
    )
    try:
        return rollback_push_group(session, gateway, payload.push_group_id, username)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

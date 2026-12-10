"""Batch ownership: a batch taken by a reviewer is hidden from and closed to other reviewers."""

from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Query, Session

from app.db.models import QCBatch, QCItem
from app.services.auth import CurrentUser


def can_access_batch(batch: QCBatch, account: CurrentUser) -> bool:
    return account.is_admin or batch.assigned_to is None or batch.assigned_to == account.username


def visible_batches_query(session: Session, account: CurrentUser) -> Query:
    query = session.query(QCBatch)
    if not account.is_admin:
        query = query.filter(
            or_(QCBatch.assigned_to.is_(None), QCBatch.assigned_to == account.username)
        )
    return query


def get_accessible_batch(session: Session, batch_id: int, account: CurrentUser) -> QCBatch:
    """Batch by id, or 404 when it does not exist or is reserved for someone else."""
    batch = session.get(QCBatch, batch_id)
    # 404 rather than 403: another reviewer's batch is not supposed to exist for this user
    if batch is None or not can_access_batch(batch, account):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lot introuvable")
    return batch


def ensure_item_access(session: Session, item_id: int, account: CurrentUser) -> QCItem:
    item = session.get(QCItem, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Élément introuvable")
    get_accessible_batch(session, item.batch_id, account)
    return item


def ensure_items_access(session: Session, item_ids: set[int], account: CurrentUser) -> None:
    """Rollbacks touching several cells: every involved batch must be accessible."""
    if account.is_admin or not item_ids:
        return
    batch_ids = {
        b for (b,) in session.query(QCItem.batch_id).filter(QCItem.item_id.in_(item_ids)).distinct()
    }
    for batch_id in batch_ids:
        get_accessible_batch(session, batch_id, account)


def assign_batch(
    session: Session, batch_id: int, account: CurrentUser, assignee: str | None
) -> QCBatch:
    """Take, release or (admin only) reassign a batch."""
    batch = get_accessible_batch(session, batch_id, account)
    if not account.is_admin:
        if assignee not in (None, account.username):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Seul un administrateur peut attribuer un lot à quelqu'un d'autre.",
            )
        if assignee == account.username and batch.assigned_to not in (None, account.username):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Lot déjà pris.")
    batch.assigned_to = assignee
    if assignee is not None:
        # Item locks held by other reviewers no longer make sense once the batch changes hands
        session.query(QCItem).filter(
            QCItem.batch_id == batch_id,
            QCItem.locked_by.is_not(None),
            QCItem.locked_by != assignee,
        ).update({"locked_by": None, "locked_until": None}, synchronize_session=False)
    session.commit()
    return batch

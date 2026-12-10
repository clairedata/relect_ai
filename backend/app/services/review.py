"""Collaborative review service with optimistic user locks and fast decisions."""

from datetime import timedelta

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.security import enforce_truncation_guard
from app.db.models import QCBatch, QCItem, utc_now
from app.schemas.qc import BulkDecideIn, ClaimItemsIn, ItemDecisionIn

logger = get_logger(__name__)


def claim_review_items(
    session: Session,
    batch_id: int,
    username: str,
    claim_in: ClaimItemsIn,
    lock_ttl_minutes: int = 15,
) -> tuple[list[QCItem], object]:
    """Claim up to N unreviewed items for a reviewer using a 15-minute optimistic lock."""
    now = utc_now()
    lock_until = now + timedelta(minutes=lock_ttl_minutes)

    status_filter = (
        ("SEMANTIC_ANOMALY", "ORTHO_FIX")
        if claim_in.ai_status == "ALL_ACTIONABLE"
        else (claim_in.ai_status,)
    )

    candidates = (
        session.query(QCItem)
        .filter(
            QCItem.batch_id == batch_id,
            QCItem.review_status == "UNREVIEWED",
            QCItem.ai_status.in_(status_filter),
            or_(
                QCItem.locked_by.is_(None),
                QCItem.locked_by == username,
                QCItem.locked_until < now,
            ),
        )
        .order_by(
            # Prioritize semantic anomalies first, then ortho fixes
            QCItem.ai_status.desc(),
            QCItem.item_id.asc(),
        )
        .limit(claim_in.limit)
        .all()
    )

    for item in candidates:
        item.locked_by = username
        item.locked_until = lock_until

    session.commit()
    logger.info(
        "review_items_claimed",
        batch_id=batch_id,
        username=username,
        claimed_count=len(candidates),
        ai_status=claim_in.ai_status,
    )
    return candidates, (lock_until if candidates else None)


def release_locks(session: Session, batch_id: int, username: str) -> int:
    """Release active locks held by a reviewer on a batch."""
    now = utc_now()
    updated = (
        session.query(QCItem)
        .filter(
            and_(
                QCItem.batch_id == batch_id,
                QCItem.locked_by == username,
                QCItem.locked_until >= now,
            )
        )
        .update({"locked_by": None, "locked_until": None}, synchronize_session=False)
    )
    session.commit()
    return int(updated)


def decide_item(
    session: Session,
    item_id: int,
    username: str,
    payload: ItemDecisionIn,
) -> QCItem:
    """Approve (with optional human edit) or Reject a single verbatim item."""
    now = utc_now()
    item = session.get(QCItem, item_id)
    if item is None:
        raise ValueError(f"Item {item_id} introuvable")

    if (
        item.locked_by is not None
        and item.locked_by != username
        and item.locked_until is not None
        and item.locked_until > now
    ):
        raise PermissionError(
            f"Cet item est actuellement verrouillé par {item.locked_by} jusqu'à {item.locked_until.isoformat()}Z"
        )

    if payload.decision == "APPROVED":
        chosen_text = (
            payload.final_text
            if payload.final_text is not None
            else (item.ai_proposed_text if item.ai_proposed_text is not None else item.raw_text)
        )
        safe_text, _ = enforce_truncation_guard(chosen_text, item.max_length)
        item.human_final_text = safe_text
        item.review_status = "APPROVED"
    else:
        item.human_final_text = item.raw_text
        item.review_status = "REJECTED"

    item.reviewed_by = username
    item.reviewed_at = now
    item.locked_by = username
    item.locked_until = now + timedelta(minutes=15)

    session.commit()
    session.refresh(item)
    return item


def bulk_decide_items(
    session: Session,
    batch_id: int,
    username: str,
    payload: BulkDecideIn,
) -> list[QCItem]:
    """Apply an identical decision (validate AI, custom text, or ignore) across multiple items."""
    now = utc_now()
    items = (
        session.query(QCItem)
        .filter(
            QCItem.batch_id == batch_id,
            QCItem.item_id.in_(payload.item_ids),
        )
        .order_by(QCItem.item_id.asc())
        .all()
    )
    if not items:
        raise ValueError("Aucun item correspondant trouvé dans ce lot")

    for item in items:
        if (
            item.locked_by is not None
            and item.locked_by != username
            and item.locked_until is not None
            and item.locked_until > now
        ):
            raise PermissionError(
                f"L'item #{item.item_id} est verrouillé par {item.locked_by}."
            )

    updated: list[QCItem] = []
    for item in items:
        if payload.mode == "reject":
            item.human_final_text = item.raw_text
            item.review_status = "REJECTED"
        elif payload.mode == "custom_text":
            chosen = payload.custom_text if payload.custom_text is not None else item.raw_text
            safe_text, _ = enforce_truncation_guard(chosen, item.max_length)
            item.human_final_text = safe_text
            item.review_status = "APPROVED"
        else:
            chosen = (
                item.ai_proposed_text if item.ai_proposed_text is not None else item.raw_text
            )
            safe_text, _ = enforce_truncation_guard(chosen, item.max_length)
            item.human_final_text = safe_text
            item.review_status = "APPROVED"

        item.reviewed_by = username
        item.reviewed_at = now
        item.locked_by = username
        item.locked_until = now + timedelta(minutes=15)
        updated.append(item)

    session.commit()
    logger.info(
        "bulk_decide_completed",
        batch_id=batch_id,
        username=username,
        mode=payload.mode,
        updated_count=len(updated),
    )
    return updated


def maybe_mark_batch_completed(session: Session, batch_id: int) -> None:
    """Mark batch COMPLETED if no actionable UNREVIEWED/APPROVED/CONFLICT items remain."""
    remaining = (
        session.query(QCItem)
        .filter(
            QCItem.batch_id == batch_id,
            QCItem.ai_status.in_(("ORTHO_FIX", "SEMANTIC_ANOMALY")),
            QCItem.review_status.in_(("UNREVIEWED", "APPROVED", "CONFLICT")),
        )
        .count()
    )
    batch = session.get(QCBatch, batch_id)
    if batch and batch.status == "READY_FOR_REVIEW" and remaining == 0:
        batch.status = "COMPLETED"
        session.commit()

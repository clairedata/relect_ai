"""Collaborative review service with optimistic user locks and fast decisions."""

from datetime import timedelta

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.security import enforce_truncation_guard
from app.db.models import QCBatch, QCItem, utc_now
from app.schemas.qc import BulkDecideIn, ClaimItemsIn, ItemDecisionIn

logger = get_logger(__name__)

# AI statuses that require a human decision
ACTIONABLE_AI_STATUSES: tuple[str, ...] = ("SEMANTIC_ANOMALY", "ORTHO_FIX", "AI_ERROR")
# Review statuses that can no longer be decided from the review screen
_LOCKED_REVIEW_STATUSES: frozenset[str] = frozenset({"PUSHED", "CONFLICT"})


class DecisionNotAllowedError(Exception):
    """Item is in a state where a new review decision would corrupt data (PUSHED / CONFLICT)."""


class TextTooLongError(ValueError):
    """Chosen text exceeds the Askia column capacity: refuse instead of truncating silently."""


def _ensure_fits(text: str, max_length: int, item_id: int) -> str:
    safe_text, truncated = enforce_truncation_guard(text, max_length)
    if truncated:
        raise TextTooLongError(
            f"Le texte de l'item #{item_id} fait {len(text)} caractères alors que la colonne Askia "
            f"en accepte {max_length} au maximum. Raccourcissez-le avant de valider."
        )
    return safe_text


def _ensure_decidable(item: QCItem, payload: ItemDecisionIn) -> None:
    if item.review_status == "PUSHED":
        # A sent answer can be corrected again (new text, re-sent); "reject" would be ambiguous
        # once Askia holds the correction, so going back goes through the versioned history.
        if payload.decision != "APPROVED" or payload.final_text is None:
            raise DecisionNotAllowedError(
                f"L'item #{item.item_id} a déjà été envoyé : modifiez son texte pour le renvoyer, "
                "ou utilisez « Restaurer l'original »."
            )
        current = item.human_final_text if item.human_final_text is not None else item.raw_text
        if payload.final_text.strip() == current.strip():
            raise DecisionNotAllowedError(
                "Le texte est identique à celui déjà envoyé : aucune modification à renvoyer."
            )
        return
    if item.review_status == "CONFLICT":
        raise DecisionNotAllowedError(
            f"L'item #{item.item_id} est en conflit : rafraîchissez d'abord sa valeur depuis Askia."
        )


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
        ACTIONABLE_AI_STATUSES
        if claim_in.ai_status == "ALL_ACTIONABLE"
        else (claim_in.ai_status,)
    )
    claimable = and_(
        QCItem.batch_id == batch_id,
        QCItem.review_status == "UNREVIEWED",
        QCItem.ai_status.in_(status_filter),
        or_(
            QCItem.locked_by.is_(None),
            QCItem.locked_by == username,
            QCItem.locked_until.is_(None),
            QCItem.locked_until < now,
        ),
    )

    candidate_ids = [
        row[0]
        for row in session.query(QCItem.item_id)
        .filter(claimable)
        .order_by(
            # Prioritize semantic anomalies first, then ortho fixes
            QCItem.ai_status.desc(),
            QCItem.item_id.asc(),
        )
        .limit(claim_in.limit)
        .all()
    ]

    # Atomic claim: the conditional UPDATE re-checks the lock condition row by row, so two
    # reviewers claiming at the same time can never both obtain the same item.
    if candidate_ids:
        session.query(QCItem).filter(QCItem.item_id.in_(candidate_ids), claimable).update(
            {"locked_by": username, "locked_until": lock_until}, synchronize_session=False
        )
    session.commit()

    candidates = (
        session.query(QCItem)
        .filter(
            QCItem.item_id.in_(candidate_ids),
            QCItem.locked_by == username,
        )
        .order_by(QCItem.ai_status.desc(), QCItem.item_id.asc())
        .all()
        if candidate_ids
        else []
    )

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

    _ensure_decidable(item, payload)

    if payload.decision == "APPROVED":
        chosen_text = (
            payload.final_text
            if payload.final_text is not None
            else (item.ai_proposed_text if item.ai_proposed_text is not None else item.raw_text)
        )
        item.human_final_text = _ensure_fits(chosen_text, item.max_length, item.item_id)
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

    # Already-written or conflicting items are left untouched (they need rollback / refresh)
    skipped = [it.item_id for it in items if it.review_status in _LOCKED_REVIEW_STATUSES]
    items = [it for it in items if it.review_status not in _LOCKED_REVIEW_STATUSES]

    # Validate every text first so a single too-long text never leaves a half-applied decision
    planned: dict[int, str] = {}
    for item in items:
        if payload.mode == "custom_text":
            chosen = payload.custom_text if payload.custom_text is not None else item.raw_text
        elif payload.mode == "use_ai_proposal":
            chosen = item.ai_proposed_text if item.ai_proposed_text is not None else item.raw_text
        else:
            continue
        planned[item.item_id] = _ensure_fits(chosen, item.max_length, item.item_id)

    updated: list[QCItem] = []
    for item in items:
        if payload.mode == "reject":
            item.human_final_text = item.raw_text
            item.review_status = "REJECTED"
        else:
            item.human_final_text = planned[item.item_id]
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
        skipped_locked_status=skipped,
    )
    return updated


def maybe_mark_batch_completed(session: Session, batch_id: int) -> None:
    """Mark batch COMPLETED if no actionable UNREVIEWED/APPROVED/CONFLICT items remain."""
    remaining = (
        session.query(QCItem)
        .filter(
            QCItem.batch_id == batch_id,
            QCItem.ai_status.in_(ACTIONABLE_AI_STATUSES),
            QCItem.review_status.in_(("UNREVIEWED", "APPROVED", "CONFLICT")),
        )
        .count()
    )
    batch = session.get(QCBatch, batch_id)
    if batch and batch.status == "READY_FOR_REVIEW" and remaining == 0:
        batch.status = "COMPLETED"
        session.commit()

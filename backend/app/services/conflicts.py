"""Resolve CONFLICT items by re-reading their current value from Askia (read-only)."""

from collections import defaultdict

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.askia_gateway import AskiaGateway, OpenQuestionSelection
from app.db.models import QCBatch, QCItem
from app.schemas.qc import RefreshConflictsOut

logger = get_logger(__name__)


def refresh_conflict_items(
    session: Session,
    gateway: AskiaGateway,
    batch_id: int,
    username: str,
    item_ids: list[int] | None = None,
) -> RefreshConflictsOut:
    """Reload the live Askia value of each CONFLICT item and send it back to AI analysis.

    The item keeps its identity but gets the current text and hash, so the next push compares
    against what is really in Askia now. Items whose interview is no longer Completed=1 (or was
    deleted) stay in CONFLICT.
    """
    batch = session.get(QCBatch, batch_id)
    if batch is None:
        raise ValueError("Lot introuvable")

    query = session.query(QCItem).filter(
        QCItem.batch_id == batch_id, QCItem.review_status == "CONFLICT"
    )
    if item_ids:
        query = query.filter(QCItem.item_id.in_(item_ids))
    conflicts = query.all()
    if not conflicts:
        return RefreshConflictsOut(
            refreshed_count=0,
            unavailable_item_ids=[],
            message="Aucun conflit à rafraîchir dans ce lot.",
        )

    meta = {
        (q.table_name, q.column_name): q
        for q in gateway.list_open_questions(batch.survey_id, include_hidden=True)
    }
    by_column: dict[tuple[str, str], list[QCItem]] = defaultdict(list)
    for it in conflicts:
        by_column[(it.target_table, it.question_shortcut)].append(it)

    refreshed = 0
    unavailable: list[int] = []
    for (table, column), items in by_column.items():
        q = meta.get((table, column))
        if q is None:
            unavailable.extend(it.item_id for it in items)
            continue
        rows = gateway.extract_open_responses(
            batch.survey_id,
            [
                OpenQuestionSelection(
                    table_name=q.table_name,
                    column_name=q.column_name,
                    question_label=q.question_label,
                    max_length=q.max_length,
                    is_loop=q.is_loop,
                    loop_column=q.loop_column,
                )
            ],
        )
        wanted = {(it.interview_id, it.loop_iteration) for it in items}
        current = {
            (r.interview_id, r.loop_iteration): r
            for r in rows
            if (r.interview_id, r.loop_iteration) in wanted
        }
        for it in items:
            row = current.get((it.interview_id, it.loop_iteration))
            if row is None:
                unavailable.append(it.item_id)
                continue
            it.raw_text = row.raw_text
            it.raw_hash = row.raw_hash
            it.max_length = row.max_length
            it.ai_status = "PENDING"
            it.ai_proposed_text = None
            it.ai_reason = None
            it.ai_confidence = None
            it.human_final_text = None
            it.review_status = "UNREVIEWED"
            it.reviewed_by = None
            it.reviewed_at = None
            it.locked_by = None
            it.locked_until = None
            refreshed += 1

    session.commit()
    logger.info(
        "conflicts_refreshed",
        batch_id=batch_id,
        username=username,
        refreshed_count=refreshed,
        unavailable_item_ids=unavailable,
    )
    msg = f"{refreshed} conflit(s) rechargé(s) depuis Askia et renvoyé(s) à l'analyse IA."
    if unavailable:
        msg += (
            f" {len(unavailable)} item(s) introuvable(s) ou interview non terminée : "
            "ils restent en conflit."
        )
    return RefreshConflictsOut(
        refreshed_count=refreshed, unavailable_item_ids=unavailable, message=msg
    )

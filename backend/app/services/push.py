"""Transactional Push service from Askia_QC_Staging into Askia [Surveys]."""

import uuid

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.security import compute_askia_text_hash, enforce_truncation_guard
from app.db.askia_gateway import AskiaCellUpdate, AskiaGateway, is_gateway_read_only_for
from app.db.models import QCItem, QCVersionHistory, utc_now
from app.schemas.qc import PushResultOut
from app.services.review import maybe_mark_batch_completed

logger = get_logger(__name__)

ASKIA_SYNC_REMINDER = (
    "Rappel AskiaSupervisor : lancez un « Export SQL vers QES » ou une « Full Inversion » "
    "pour synchroniser les fichiers .qes / AskiaAnalyse."
)


def _next_version_number(session: Session, item: QCItem) -> int:
    max_v = (
        session.query(func.max(QCVersionHistory.version_number))
        .filter(
            QCVersionHistory.target_table == item.target_table,
            QCVersionHistory.interview_id == item.interview_id,
            QCVersionHistory.loop_iteration == item.loop_iteration,
            QCVersionHistory.question_shortcut == item.question_shortcut,
        )
        .scalar()
    )
    return int(max_v or 0) + 1


def push_approved_to_askia(
    session: Session,
    gateway: AskiaGateway,
    batch_id: int,
    username: str,
    item_ids: list[int] | None = None,
) -> PushResultOut:
    """Push all APPROVED items for a batch into Askia [Surveys] in one atomic transaction."""
    query = session.query(QCItem).filter(
        QCItem.batch_id == batch_id,
        QCItem.review_status == "APPROVED",
    )
    if item_ids:
        query = query.filter(QCItem.item_id.in_(item_ids))

    approved_items = query.order_by(QCItem.item_id.asc()).all()
    if not approved_items:
        return PushResultOut(
            success=True,
            pushed_count=0,
            message="Aucune validation en attente d'envoi vers Askia SQL.",
        )

    updates: list[AskiaCellUpdate] = []
    changed_items: list[QCItem] = []
    noop_items: list[QCItem] = []

    for item in approved_items:
        target_text = (
            item.human_final_text if item.human_final_text is not None else item.raw_text
        )
        if target_text == item.raw_text:
            noop_items.append(item)
            continue
        changed_items.append(item)
        updates.append(
            AskiaCellUpdate(
                item_id=item.item_id,
                target_table=item.target_table,
                interview_id=item.interview_id,
                loop_iteration=item.loop_iteration,
                question_shortcut=item.question_shortcut,
                expected_hash=item.raw_hash,
                new_text=target_text,
                max_length=item.max_length,
                survey_id=item.survey_id,
            )
        )

    push_group_id = str(uuid.uuid4())
    now = utc_now()

    is_read_only_sim = any(
        is_gateway_read_only_for(gateway, sid) for sid in {it.survey_id for it in approved_items}
    )
    outcome_truncated: list[int] = []
    outcome = None

    if updates:
        if is_read_only_sim:
            # Strict read-only guard: never touch remote Askia SQL; simulate locally in staging only
            for item, upd in zip(changed_items, updates, strict=True):
                final_text, was_truncated = enforce_truncation_guard(
                    upd.new_text, upd.max_length
                )
                if was_truncated:
                    outcome_truncated.append(item.item_id)
                version_num = _next_version_number(session, item)
                # Re-sent answer: the previous version is the last simulated text, not the original
                last = (
                    session.query(QCVersionHistory)
                    .filter(QCVersionHistory.item_id == item.item_id)
                    .order_by(QCVersionHistory.version_number.desc())
                    .first()
                )
                session.add(
                    QCVersionHistory(
                        push_group_id=push_group_id,
                        item_id=item.item_id,
                        survey_id=item.survey_id,
                        target_table=item.target_table,
                        interview_id=item.interview_id,
                        loop_iteration=item.loop_iteration,
                        question_shortcut=item.question_shortcut,
                        version_number=version_num,
                        previous_text=last.applied_text if last else item.raw_text,
                        applied_text=final_text,
                        action_type="LOCAL_SIMULATION",
                        applied_by=username,
                        applied_at=now,
                    )
                )
                # Keep item.raw_text intact as the untouched server verbatim
                item.human_final_text = final_text
                item.review_status = "PUSHED"
                item.locked_by = None
                item.locked_until = None
        else:
            outcome = gateway.apply_updates_transactionally(updates)
            if not outcome.success:
                if outcome.conflict_item_ids:
                    (
                        session.query(QCItem)
                        .filter(QCItem.item_id.in_(outcome.conflict_item_ids))
                        .update({"review_status": "CONFLICT"}, synchronize_session=False)
                    )
                    session.commit()
                return PushResultOut(
                    success=False,
                    conflict_item_ids=outcome.conflict_item_ids,
                    truncated_item_ids=outcome.truncated_item_ids,
                    message=outcome.error_message
                    or "Conflit détecté lors de l'écriture dans Askia SQL.",
                )

            for item in changed_items:
                applied_text = outcome.applied_texts[item.item_id]
                version_num = _next_version_number(session, item)
                history_row = QCVersionHistory(
                    push_group_id=push_group_id,
                    item_id=item.item_id,
                    survey_id=item.survey_id,
                    target_table=item.target_table,
                    interview_id=item.interview_id,
                    loop_iteration=item.loop_iteration,
                    question_shortcut=item.question_shortcut,
                    version_number=version_num,
                    previous_text=item.raw_text,
                    applied_text=applied_text,
                    action_type="PUSH_CORRECTION",
                    applied_by=username,
                    applied_at=now,
                )
                session.add(history_row)
                item.raw_text = applied_text
                item.raw_hash = compute_askia_text_hash(applied_text)
                item.human_final_text = applied_text
                item.review_status = "PUSHED"
                item.locked_by = None
                item.locked_until = None

    for item in noop_items:
        item.review_status = "PUSHED"
        item.locked_by = None
        item.locked_until = None

    session.commit()
    maybe_mark_batch_completed(session, batch_id)

    truncated_ids = outcome.truncated_item_ids if outcome else outcome_truncated
    logger.info(
        "qc_push_succeeded",
        batch_id=batch_id,
        push_group_id=push_group_id,
        pushed_count=len(changed_items),
        noop_count=len(noop_items),
        simulated_local=is_read_only_sim,
        applied_by=username,
    )

    if is_read_only_sim:
        msg = (
            f"[SIMULATION LOCALE — SERVEUR ASKIA INTACT] {len(changed_items)} correction(s) "
            f"enregistrée(s) à part dans la base tampon locale (Askia_QC_Staging)."
            + (f" ({len(noop_items)} sans modification)." if noop_items else "")
        )
        reminder = None
    else:
        msg = (
            f"{len(changed_items)} correction(s) appliquée(s) dans Askia SQL"
            + (f" ({len(noop_items)} sans modification)." if noop_items else ".")
        )
        reminder = ASKIA_SYNC_REMINDER if changed_items else None

    return PushResultOut(
        success=True,
        push_group_id=push_group_id if changed_items else None,
        pushed_count=len(changed_items),
        skipped_noop_count=len(noop_items),
        truncated_item_ids=truncated_ids,
        message=msg,
        askia_sync_reminder=reminder,
    )

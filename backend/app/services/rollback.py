"""Multi-level immutable Rollback service (Level 1: Cell, Level 2: Interview, Level 3: Push Group)."""

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.security import compute_askia_text_hash, enforce_truncation_guard
from app.db.askia_gateway import AskiaCellUpdate, AskiaGateway, is_gateway_read_only_for
from app.db.models import QCItem, QCVersionHistory, utc_now
from app.schemas.qc import RollbackResultOut
from app.services.push import ASKIA_SYNC_REMINDER

logger = get_logger(__name__)


@dataclass(slots=True)
class _CellRollbackPlan:
    item: QCItem
    latest_history: QCVersionHistory
    target_text: str


def _latest_history_for_item(session: Session, item_id: int) -> QCVersionHistory | None:
    return (
        session.query(QCVersionHistory)
        .filter(QCVersionHistory.item_id == item_id)
        .order_by(QCVersionHistory.version_number.desc(), QCVersionHistory.version_id.desc())
        .first()
    )


def _first_history_for_item(session: Session, item_id: int) -> QCVersionHistory | None:
    return (
        session.query(QCVersionHistory)
        .filter(QCVersionHistory.item_id == item_id)
        .order_by(QCVersionHistory.version_number.asc(), QCVersionHistory.version_id.asc())
        .first()
    )


def _execute_rollback_plans(
    session: Session,
    gateway: AskiaGateway,
    plans: list[_CellRollbackPlan],
    username: str,
) -> RollbackResultOut:
    # Filter out no-ops where current text already equals target_text
    actionable = [p for p in plans if p.latest_history.applied_text != p.target_text]
    if not actionable:
        return RollbackResultOut(
            success=True,
            restored_count=0,
            message="Les cellules ciblées sont déjà à la version demandée.",
        )

    is_read_only_sim = any(
        is_gateway_read_only_for(gateway, sid) for sid in {p.item.survey_id for p in actionable}
    )
    rollback_group_id = str(uuid.uuid4())
    now = utc_now()

    if is_read_only_sim:
        for plan in actionable:
            restored_text, _ = enforce_truncation_guard(
                plan.target_text, plan.item.max_length
            )
            session.add(
                QCVersionHistory(
                    push_group_id=rollback_group_id,
                    item_id=plan.item.item_id,
                    survey_id=plan.item.survey_id,
                    target_table=plan.item.target_table,
                    interview_id=plan.item.interview_id,
                    loop_iteration=plan.item.loop_iteration,
                    question_shortcut=plan.item.question_shortcut,
                    version_number=plan.latest_history.version_number + 1,
                    previous_text=plan.latest_history.applied_text,
                    applied_text=restored_text,
                    action_type="ROLLBACK",
                    applied_by=username,
                    applied_at=now,
                )
            )
            plan.item.human_final_text = restored_text
            plan.item.review_status = "UNREVIEWED"

        session.commit()
        logger.info(
            "qc_rollback_succeeded",
            rollback_group_id=rollback_group_id,
            restored_count=len(actionable),
            simulated_local=True,
            applied_by=username,
        )
        return RollbackResultOut(
            success=True,
            rollback_group_id=rollback_group_id,
            restored_count=len(actionable),
            message=(
                f"[SIMULATION LOCALE — SERVEUR ASKIA INTACT] Rollback local effectué "
                f"sur {len(actionable)} cellule(s) dans Askia_QC_Staging."
            ),
            askia_sync_reminder=None,
        )

    updates = [
        AskiaCellUpdate(
            item_id=plan.item.item_id,
            target_table=plan.item.target_table,
            interview_id=plan.item.interview_id,
            loop_iteration=plan.item.loop_iteration,
            question_shortcut=plan.item.question_shortcut,
            expected_hash=compute_askia_text_hash(plan.latest_history.applied_text),
            new_text=plan.target_text,
            max_length=plan.item.max_length,
            survey_id=plan.item.survey_id,
        )
        for plan in actionable
    ]

    outcome = gateway.apply_updates_transactionally(updates)
    if not outcome.success:
        return RollbackResultOut(
            success=False,
            conflict_item_ids=outcome.conflict_item_ids,
            message=outcome.error_message
            or "Conflit optimiste lors du rollback : la donnée Askia a été modifiée ailleurs.",
        )

    for plan in actionable:
        restored_text = outcome.applied_texts[plan.item.item_id]
        session.add(
            QCVersionHistory(
                push_group_id=rollback_group_id,
                item_id=plan.item.item_id,
                survey_id=plan.item.survey_id,
                target_table=plan.item.target_table,
                interview_id=plan.item.interview_id,
                loop_iteration=plan.item.loop_iteration,
                question_shortcut=plan.item.question_shortcut,
                version_number=plan.latest_history.version_number + 1,
                previous_text=plan.latest_history.applied_text,
                applied_text=restored_text,
                action_type="ROLLBACK",
                applied_by=username,
                applied_at=now,
            )
        )
        plan.item.raw_text = restored_text
        plan.item.raw_hash = compute_askia_text_hash(restored_text)
        plan.item.human_final_text = restored_text
        plan.item.review_status = "UNREVIEWED"

    session.commit()
    logger.info(
        "qc_rollback_succeeded",
        rollback_group_id=rollback_group_id,
        restored_count=len(actionable),
        applied_by=username,
    )
    return RollbackResultOut(
        success=True,
        rollback_group_id=rollback_group_id,
        restored_count=len(actionable),
        message=f"Rollback effectué sur {len(actionable)} cellule(s) avec traçabilité immuable.",
        askia_sync_reminder=ASKIA_SYNC_REMINDER,
    )


def rollback_cell(
    session: Session,
    gateway: AskiaGateway,
    item_id: int,
    target_version: int | None,
    username: str,
) -> RollbackResultOut:
    """Level 1 Rollback: restore one cell to version N-1 or version 0 (or explicit version K)."""
    item = session.get(QCItem, item_id)
    if item is None:
        raise ValueError(f"Item {item_id} introuvable")

    latest = _latest_history_for_item(session, item_id)
    if latest is None:
        raise ValueError(f"Aucun historique SQL trouvé pour l'item {item_id}")

    desired_version = (latest.version_number - 1) if target_version is None else target_version
    if desired_version < 0 or desired_version >= latest.version_number:
        raise ValueError(
            f"Version cible invalide ({desired_version}) pour l'item {item_id} (actuelle : v{latest.version_number})"
        )

    if desired_version == 0:
        first = _first_history_for_item(session, item_id)
        assert first is not None
        target_text = first.previous_text
    else:
        entry = (
            session.query(QCVersionHistory)
            .filter(
                QCVersionHistory.item_id == item_id,
                QCVersionHistory.version_number == desired_version,
            )
            .first()
        )
        if entry is None:
            raise ValueError(f"Version v{desired_version} introuvable pour l'item {item_id}")
        target_text = entry.applied_text

    return _execute_rollback_plans(
        session, gateway, [_CellRollbackPlan(item=item, latest_history=latest, target_text=target_text)], username
    )


def rollback_interview(
    session: Session,
    gateway: AskiaGateway,
    survey_id: int,
    interview_id: int,
    target_mode: str,
    username: str,
) -> RollbackResultOut:
    """Level 2 Rollback: restore all modified open-ended cells of an InterviewID."""
    item_ids = (
        session.query(QCVersionHistory.item_id)
        .filter(
            QCVersionHistory.survey_id == survey_id,
            QCVersionHistory.interview_id == interview_id,
        )
        .distinct()
        .all()
    )
    unique_ids = [row[0] for row in item_ids]
    if not unique_ids:
        raise ValueError(
            f"Aucun historique trouvé pour l'interview {interview_id} (étude {survey_id})"
        )

    plans: list[_CellRollbackPlan] = []
    for iid in unique_ids:
        item = session.get(QCItem, iid)
        latest = _latest_history_for_item(session, iid)
        if item is None or latest is None:
            continue
        if target_mode == "original":
            first = _first_history_for_item(session, iid)
            assert first is not None
            target_text = first.previous_text
        else:
            target_text = latest.previous_text
        plans.append(_CellRollbackPlan(item=item, latest_history=latest, target_text=target_text))

    return _execute_rollback_plans(session, gateway, plans, username)


def rollback_push_group(
    session: Session,
    gateway: AskiaGateway,
    push_group_id: str,
    username: str,
) -> RollbackResultOut:
    """Level 3 Rollback: revert all cells written in a single push_group_id."""
    entries = (
        session.query(QCVersionHistory)
        .filter(
            QCVersionHistory.push_group_id == push_group_id,
            QCVersionHistory.action_type.in_(("PUSH_CORRECTION", "LOCAL_SIMULATION")),
        )
        .order_by(QCVersionHistory.version_id.asc())
        .all()
    )
    if not entries:
        raise ValueError(f"Lot d'envoi {push_group_id} introuvable ou non réversible")

    plans: list[_CellRollbackPlan] = []
    for entry in entries:
        item = session.get(QCItem, entry.item_id)
        latest = _latest_history_for_item(session, entry.item_id)
        if item is None or latest is None:
            continue
        plans.append(
            _CellRollbackPlan(item=item, latest_history=latest, target_text=entry.previous_text)
        )

    return _execute_rollback_plans(session, gateway, plans, username)

"""Survey open-ended extraction and batch creation service."""

import json

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from app.ai.privacy import FICHE_LABEL_PREFIX, is_fiche_label
from app.core.logging import get_logger
from app.db.askia_gateway import AskiaGateway, OpenQuestionSelection
from app.db.models import QCBatch, QCInterviewReview, QCItem
from app.db.qex_parser import is_seed_question_name
from app.schemas.qc import BatchCreateIn, BatchOut, BatchStatsOut
from app.services.precoded import PrecodedConfig, PrecodedOption, dump_precoded_config

logger = get_logger(__name__)


def _non_seed_filter():
    return and_(
        ~QCItem.question_label.ilike("%[seed]%"),
        ~QCItem.question_shortcut.ilike("%seed%"),
        or_(QCItem.ai_reason.is_(None), QCItem.ai_reason != "Identifiant SEED (non contrôlé)"),
    )


def compute_batch_stats(session: Session, batch_id: int) -> BatchStatsOut:
    """Aggregate AI and review status counts for a given batch (excluding SEED metadata)."""
    ai_counts = dict(
        session.query(QCItem.ai_status, func.count(QCItem.item_id))
        .filter(QCItem.batch_id == batch_id, _non_seed_filter())
        .group_by(QCItem.ai_status)
        .all()
    )
    review_counts = dict(
        session.query(QCItem.review_status, func.count(QCItem.item_id))
        .filter(QCItem.batch_id == batch_id, _non_seed_filter())
        .group_by(QCItem.review_status)
        .all()
    )
    incoherent_count = (
        session.query(func.count(QCInterviewReview.review_id))
        .filter(
            QCInterviewReview.batch_id == batch_id,
            QCInterviewReview.global_status.in_(("WARNING", "INCOHERENT")),
        )
        .scalar()
        or 0
    )
    total = sum(ai_counts.values())
    return BatchStatsOut(
        total=total,
        pending=ai_counts.get("PENDING", 0),
        clean=ai_counts.get("CLEAN", 0),
        ortho_fix=ai_counts.get("ORTHO_FIX", 0),
        semantic_anomaly=ai_counts.get("SEMANTIC_ANOMALY", 0),
        ai_error=ai_counts.get("AI_ERROR", 0),
        skipped=ai_counts.get("SKIPPED", 0),
        unreviewed=review_counts.get("UNREVIEWED", 0),
        approved=review_counts.get("APPROVED", 0),
        rejected=review_counts.get("REJECTED", 0),
        pushed=review_counts.get("PUSHED", 0),
        conflict=review_counts.get("CONFLICT", 0),
        incoherent_interviews=int(incoherent_count),
    )


def batch_to_out(session: Session, batch: QCBatch) -> BatchOut:
    return BatchOut(
        batch_id=batch.batch_id,
        survey_id=batch.survey_id,
        survey_name=batch.survey_name,
        created_by=batch.created_by,
        assigned_to=batch.assigned_to,
        created_at=batch.created_at,
        status=batch.status,
        stats=compute_batch_stats(session, batch.batch_id),
    )


def create_extraction_batch(
    session: Session,
    gateway: AskiaGateway,
    payload: BatchCreateIn,
    username: str,
) -> QCBatch:
    """Create a QCBatch and extract completed (Completed=1) open-ended responses."""
    surveys = {s.survey_id: s for s in gateway.list_surveys()}
    survey = surveys.get(payload.survey_id)
    if survey is None:
        raise ValueError(f"Étude Askia {payload.survey_id} introuvable dans [CCA]")

    # Enrich selection metadata from Askia schema to ensure accurate max_length & loop info
    available_meta = {
        (q.table_name, q.column_name): q
        for q in gateway.list_open_questions(payload.survey_id, include_hidden=True)
    }
    selections: list[OpenQuestionSelection] = []
    selected_pairs: set[tuple[str, str]] = set()
    precoded_options: dict[str, PrecodedConfig] = {}
    for sel in payload.questions:
        meta = available_meta.get((sel.table_name, sel.column_name))
        if meta is None:
            raise ValueError(
                f"Colonne ouverte invalide ou non autorisée : {sel.table_name}.{sel.column_name}"
            )
        selected_pairs.add((meta.table_name, meta.column_name))
        label = sel.question_label or meta.question_label
        # Keep the contact-sheet marker server-side so these columns are never sent to the LLM
        if meta.is_list_field and not is_fiche_label(label):
            label = f"{FICHE_LABEL_PREFIX} {label}"
        selections.append(
            OpenQuestionSelection(
                table_name=meta.table_name,
                column_name=meta.column_name,
                question_label=label,
                max_length=meta.max_length,
                is_loop=meta.is_loop,
                loop_column=meta.loop_column,
                precoded_closed_column=meta.precoded_closed_column,
            )
        )
        if meta.coding_kind and meta.precoded_closed_column:
            precoded_options[meta.column_name] = PrecodedConfig(
                closed_column=meta.precoded_closed_column,
                kind=meta.coding_kind,
                max_responses=meta.precoded_max_responses,
                options=[
                    PrecodedOption(id=rid, caption=caption)
                    for rid, caption in zip(
                        meta.precoded_option_ids, meta.precoded_options, strict=False
                    )
                ],
            )

    # Automatically attach SEED identifier columns as non-controlled interview metadata
    for (tbl, col), meta in available_meta.items():
        if (tbl, col) not in selected_pairs and (
            meta.is_seed
            or is_seed_question_name(meta.shortcut or meta.column_name, meta.question_label)
        ):
            selections.append(
                OpenQuestionSelection(
                    table_name=meta.table_name,
                    column_name=meta.column_name,
                    question_label=meta.question_label,
                    max_length=meta.max_length,
                    is_loop=meta.is_loop,
                    loop_column=meta.loop_column,
                )
            )

    batch = QCBatch(
        survey_id=survey.survey_id,
        survey_name=survey.name,
        created_by=username,
        assigned_to=username,
        status="EXTRACTING",
        precoded_options=dump_precoded_config(precoded_options),
    )
    session.add(batch)
    session.flush()

    extracted = gateway.extract_open_responses(payload.survey_id, selections)
    qc_items = []
    for row in extracted:
        is_seed = is_seed_question_name(row.question_shortcut, row.question_label)
        qc_items.append(
            QCItem(
                batch_id=batch.batch_id,
                survey_id=row.survey_id,
                target_table=row.target_table,
                interview_id=row.interview_id,
                loop_iteration=row.loop_iteration,
                question_shortcut=row.question_shortcut,
                question_label=row.question_label,
                max_length=row.max_length,
                raw_text=row.raw_text,
                raw_hash=row.raw_hash,
                precoded_codes=row.precoded_codes,
                precoded_code_ids=(
                    json.dumps(row.precoded_code_ids) if row.precoded_code_ids is not None else None
                ),
                ai_status="SKIPPED" if is_seed else "PENDING",
                ai_reason="Identifiant SEED (non contrôlé)" if is_seed else None,
                review_status="UNREVIEWED",
            )
        )
    session.add_all(qc_items)
    session.commit()
    session.refresh(batch)

    logger.info(
        "qc_batch_extracted",
        batch_id=batch.batch_id,
        survey_id=survey.survey_id,
        item_count=len(qc_items),
        created_by=username,
    )
    return batch

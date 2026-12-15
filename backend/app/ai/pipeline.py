"""Asynchronous AI batching pipeline (cell-level + global interview coherence)."""

import asyncio
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable

from sqlalchemy.orm import Session, sessionmaker

from app.ai.prefilter import apply_deterministic_prefilter
from app.ai.privacy import is_fiche_label
from app.ai.prompts import (
    InterviewAnswerEntry,
    InterviewCoherencePromptItem,
    VerbatimPromptItem,
)
from app.ai.providers import (
    AIItemAnalysis,
    InterviewCoherenceAnalysis,
    LLMProvider,
    LLMProviderError,
)
from app.core.config import Settings
from app.core.logging import get_logger
from app.core.security import enforce_truncation_guard
from app.db.models import QCBatch, QCInterviewReview, QCItem, utc_now
from app.db.qex_parser import is_seed_question_name
from app.services.instructions import combine_instructions, get_global_instructions_text
from app.services.precoded import autre_columns, coding_for_ai

logger = get_logger(__name__)


MAX_RETRY_AFTER_SECONDS = 90


async def _run_with_retry[T](
    coro_factory: Callable[[], Awaitable[T]],
    semaphore: asyncio.Semaphore,
    log_label: str,
    batch_size: int,
    max_retries: int,
) -> T:
    """Execute one async LLM call bounded by semaphore with exponential backoff."""
    attempt = 0
    while True:
        try:
            async with semaphore:
                t0 = time.perf_counter()
                result = await coro_factory()
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                logger.info(
                    "ai_batch_completed",
                    label=log_label,
                    batch_size=batch_size,
                    latency_ms=elapsed_ms,
                )
                return result
        except LLMProviderError as exc:
            if not exc.retryable or attempt >= max_retries:
                raise
            if exc.retry_after and exc.retry_after > MAX_RETRY_AFTER_SECONDS:
                # e.g. daily free quota exhausted: waiting hours is pointless, fail now
                logger.error(
                    "ai_quota_exhausted",
                    label=log_label,
                    retry_after_seconds=exc.retry_after,
                    error=str(exc),
                )
                raise
            delay = min(2**attempt, 16)
            if exc.retry_after:
                # Quota (HTTP 429): wait what the provider asked, plus a small margin
                delay = max(delay, min(exc.retry_after + 1, MAX_RETRY_AFTER_SECONDS))
            attempt += 1
            logger.warning(
                "ai_batch_retrying",
                label=log_label,
                attempt=attempt,
                delay_seconds=delay,
                error=str(exc),
            )
            await asyncio.sleep(delay)
        except Exception as exc:
            if attempt >= max_retries:
                raise
            delay = min(2**attempt, 16)
            attempt += 1
            logger.warning(
                "ai_batch_unexpected_retry",
                label=log_label,
                attempt=attempt,
                delay_seconds=delay,
                error=str(exc),
            )
            await asyncio.sleep(delay)


async def run_batch_ai_pipeline(
    batch_id: int,
    session_factory: sessionmaker[Session],
    provider: LLMProvider,
    settings: Settings,
    use_hash_cache: bool = True,
    custom_prompt: str | None = None,
) -> dict[str, int]:
    """Run pre-filtering + cell-level LLM analysis + interview-level global coherence check."""
    try:
        return await _run_batch_ai_pipeline_impl(
            batch_id=batch_id,
            session_factory=session_factory,
            provider=provider,
            settings=settings,
            use_hash_cache=use_hash_cache,
            custom_prompt=custom_prompt,
        )
    except Exception:
        with session_factory() as session:
            _close_interrupted_batch(
                session, batch_id, "Analyse IA interrompue par une erreur : relancez les erreurs IA"
            )
            session.commit()
        raise


def run_batch_ai_pipeline_blocking(**kwargs) -> dict[str, int]:
    """Run the pipeline in its own event loop: call it from a worker thread, never from the
    FastAPI event loop, so slow DB phases and LLM calls never freeze other users' requests."""
    return asyncio.run(run_batch_ai_pipeline(**kwargs))


def _close_interrupted_batch(session: Session, batch_id: int, reason: str) -> int:
    """Turn leftover PENDING items into AI_ERROR and make the batch reviewable again."""
    batch = session.get(QCBatch, batch_id)
    if batch is None:
        return 0
    count = (
        session.query(QCItem)
        .filter(QCItem.batch_id == batch_id, QCItem.ai_status == "PENDING")
        .update(
            {"ai_status": "AI_ERROR", "ai_reason": reason, "ai_confidence": None},
            synchronize_session=False,
        )
    )
    if batch.status in ("EXTRACTING", "ANALYZING_AI"):
        batch.status = "READY_FOR_REVIEW"
    return int(count)


def recover_interrupted_batches(session_factory: sessionmaker[Session]) -> list[int]:
    """At startup, release batches left in EXTRACTING/ANALYZING_AI by a server stop or crash.

    Only valid with a single API process (uvicorn without --workers > 1): another process could
    otherwise still be analysing one of these batches.
    """
    with session_factory() as session:
        stuck_ids = [
            b.batch_id
            for b in session.query(QCBatch)
            .filter(QCBatch.status.in_(("EXTRACTING", "ANALYZING_AI")))
            .all()
        ]
        for bid in stuck_ids:
            n = _close_interrupted_batch(
                session,
                bid,
                "Analyse IA interrompue (arrêt du serveur) : relancez les erreurs IA",
            )
            logger.warning("interrupted_batch_recovered", batch_id=bid, items_marked_ai_error=n)
        session.commit()
    return stuck_ids


def _load_precoded_options(batch: QCBatch) -> dict[str, list[str]]:
    from app.services.precoded import load_precoded_config

    return {column: cfg.captions for column, cfg in load_precoded_config(batch).items()}


def _norm_caption(value: str) -> str:
    return " ".join(value.replace("\u2019", "'").split()).casefold().strip(" .;")


def _is_modality_caption(proposed: str | None, options: list[str], coded: str) -> bool:
    if not proposed:
        return False
    target = _norm_caption(proposed)
    captions = {_norm_caption(o) for o in options}
    captions.update(_norm_caption(c) for c in coded.split(";"))
    captions.add(_norm_caption(coded))
    return target in captions


async def _run_batch_ai_pipeline_impl(
    batch_id: int,
    session_factory: sessionmaker[Session],
    provider: LLMProvider,
    settings: Settings,
    use_hash_cache: bool = True,
    custom_prompt: str | None = None,
) -> dict[str, int]:
    with session_factory() as session:
        batch = session.get(QCBatch, batch_id)
        if batch is None:
            raise ValueError(f"Batch {batch_id} not found")

        # Permanent instructions (sidebar) always apply, before the study-specific prompt
        custom_prompt = combine_instructions(get_global_instructions_text(session), custom_prompt)
        batch.status = "ANALYZING_AI"
        items = (
            session.query(QCItem)
            .filter(QCItem.batch_id == batch_id, QCItem.ai_status == "PENDING")
            .order_by(QCItem.target_table, QCItem.question_shortcut, QCItem.item_id)
            .all()
        )
        remaining_items, prefilter_stats = apply_deterministic_prefilter(
            session, items, use_hash_cache=use_hash_cache
        )

        non_seed_remaining: list[QCItem] = []
        for item in remaining_items:
            if is_seed_question_name(item.question_shortcut, item.question_label):
                item.ai_status = "SKIPPED"
                item.ai_proposed_text = None
                item.ai_reason = "Identifiant SEED (non contrôlé)"
                item.ai_confidence = 1.0
            else:
                non_seed_remaining.append(item)

        session.commit()

        precoded_options = _load_precoded_options(batch)
        autre_cols = autre_columns(batch)

        # Deduplicate identical raw_text within the same question so OpenAI only analyzes each unique wording once
        grouped: dict[tuple[str, str, str], list[VerbatimPromptItem]] = defaultdict(list)
        seen_text_rep: dict[tuple[str, str, str, str | None], int] = {}
        rep_id_by_item_id: dict[int, int] = {}
        for item in non_seed_remaining:
            coded = coding_for_ai(item, autre_cols)
            # Same wording with a different coding must be checked separately
            dedup_key = (
                item.target_table,
                item.question_shortcut,
                item.raw_text,
                coded,
            )
            rep_id = seen_text_rep.get(dedup_key)
            if rep_id is None:
                seen_text_rep[dedup_key] = item.item_id
                rep_id_by_item_id[item.item_id] = item.item_id
                key = (item.target_table, item.question_shortcut, item.question_label)
                grouped[key].append(
                    VerbatimPromptItem(
                        item_id=item.item_id,
                        raw_text=item.raw_text,
                        max_length=item.max_length,
                        coded_answer=coded,
                        precoded_options=tuple(precoded_options.get(item.question_shortcut, ()))
                        if coded is not None
                        else (),
                    )
                )
            else:
                rep_id_by_item_id[item.item_id] = rep_id

    semaphore = asyncio.Semaphore(settings.llm_max_concurrency)
    batch_size = settings.llm_batch_size
    cell_tasks = []

    for (_tbl, shortcut, label), prompt_list in grouped.items():
        for i in range(0, len(prompt_list), batch_size):
            chunk = prompt_list[i : i + batch_size]

            def _make_call(sc=shortcut, lbl=label, ch=chunk):
                if custom_prompt and custom_prompt.strip():
                    return provider.analyze_batch(
                        question_shortcut=sc,
                        question_label=lbl,
                        items=ch,
                        custom_prompt=custom_prompt.strip(),
                    )
                return provider.analyze_batch(
                    question_shortcut=sc,
                    question_label=lbl,
                    items=ch,
                )

            cell_tasks.append(
                _run_with_retry(
                    coro_factory=_make_call,
                    semaphore=semaphore,
                    log_label=shortcut,
                    batch_size=len(chunk),
                    max_retries=settings.llm_max_retries,
                )
            )

    merged_results: dict[int, AIItemAnalysis] = {}
    if cell_tasks:
        chunk_outcomes = await asyncio.gather(*cell_tasks, return_exceptions=True)
        for outcome in chunk_outcomes:
            if isinstance(outcome, Exception):
                logger.error("ai_chunk_failed", batch_id=batch_id, error=str(outcome))
            else:
                for res in outcome.results:
                    merged_results[res.item_id] = res

    # Persist cell-level AI proposals and prepare interview-level payloads
    analyzed_count = 0
    interview_prompts: list[InterviewCoherencePromptItem] = []
    survey_id = 0

    with session_factory() as session:
        batch = session.get(QCBatch, batch_id)
        if batch is None:
            raise ValueError(f"Batch {batch_id} disappeared")
        survey_id = batch.survey_id
        options_by_question = _load_precoded_options(batch)
        autre_cols = autre_columns(batch)

        pending_db_items = (
            session.query(QCItem)
            .filter(QCItem.batch_id == batch_id, QCItem.ai_status == "PENDING")
            .all()
        )
        for db_item in pending_db_items:
            rep_id = rep_id_by_item_id.get(db_item.item_id, db_item.item_id)
            analysis = merged_results.get(rep_id)
            if analysis is None:
                # Distinct status: an API failure must not be mistaken for a semantic anomaly
                db_item.ai_status = "AI_ERROR"
                db_item.ai_proposed_text = None
                db_item.ai_reason = "Analyse IA indisponible (erreur API) : relancez l'analyse ou relisez manuellement"
                db_item.ai_confidence = None
                continue

            db_item.ai_status = analysis.status
            db_item.ai_reason = (analysis.reason or "")[:500]
            db_item.ai_confidence = analysis.confidence

            # Precoded answer: the verbatim must never be replaced by a modality caption
            db_coded = coding_for_ai(db_item, autre_cols)
            if db_coded is not None and _is_modality_caption(
                analysis.proposed_text,
                options_by_question.get(db_item.question_shortcut, []),
                db_coded,
            ):
                analysis.proposed_text = db_item.raw_text
                if analysis.status == "ORTHO_FIX":
                    analysis.status = "SEMANTIC_ANOMALY"
                    db_item.ai_status = "SEMANTIC_ANOMALY"

            if analysis.status == "ORTHO_FIX":
                candidate = analysis.proposed_text or db_item.raw_text
                safe_text, was_truncated = enforce_truncation_guard(candidate, db_item.max_length)
                reason_low = (analysis.reason or "").lower()
                if (
                    safe_text.strip() == db_item.raw_text.strip()
                    or "aucune correction" in reason_low
                    or "aucune faute" in reason_low
                ):
                    db_item.ai_status = "CLEAN"
                    db_item.ai_proposed_text = db_item.raw_text
                    db_item.ai_reason = "Aucune faute détectée"
                else:
                    db_item.ai_proposed_text = safe_text
                    if was_truncated:
                        db_item.ai_reason = (
                            f"{db_item.ai_reason} [Tronqué à {db_item.max_length} car.]"
                        )[:500]
            elif analysis.status == "CLEAN":
                db_item.ai_proposed_text = db_item.raw_text
                if not db_item.ai_reason:
                    db_item.ai_reason = "Aucune faute détectée"
            else:
                db_item.ai_proposed_text = analysis.proposed_text

            analyzed_count += 1

        session.commit()

        # Build per-interview payloads from controlled batch items only: SKIPPED items (SEED
        # identifiers, contact-sheet fields, empty answers) are never sent to the LLM.
        all_batch_items = (
            session.query(QCItem)
            .filter(QCItem.batch_id == batch_id, QCItem.ai_status != "SKIPPED")
            .order_by(QCItem.interview_id.asc(), QCItem.item_id.asc())
            .all()
        )
        by_interview: dict[int, list[InterviewAnswerEntry]] = defaultdict(list)
        for it in all_batch_items:
            if is_seed_question_name(it.question_shortcut, it.question_label) or is_fiche_label(
                it.question_label
            ):
                continue
            q_name = (
                it.question_label.split(" — ")[0] if it.question_label else it.question_shortcut
            )
            for prefix in (
                "[SEED] ",
                "[Autres_précisez] ",
                "[Masquée] ",
                "[Fiche] ",
                "[Précodée] ",
            ):
                if q_name.startswith(prefix):
                    q_name = q_name[len(prefix) :]
            q_name = q_name.strip()
            effective_text = it.ai_proposed_text if it.ai_proposed_text is not None else it.raw_text
            by_interview[it.interview_id].append(
                InterviewAnswerEntry(
                    question=q_name,
                    text=effective_text,
                    ai_status=it.ai_status,
                    coded_answer=coding_for_ai(it, autre_cols),
                )
            )
        interview_prompts = [
            InterviewCoherencePromptItem(interview_id=iid, answers=answers)
            for iid, answers in by_interview.items()
        ]

    # Stage 2: Global cross-question interview coherence check (only for interviews with >= 2 active answers)
    coherence_map: dict[int, InterviewCoherenceAnalysis] = {}
    multi_question_prompts = [
        iv
        for iv in interview_prompts
        if sum(1 for a in iv.answers if a.ai_status != "SKIPPED") >= 2
    ]
    if multi_question_prompts and hasattr(provider, "analyze_interview_coherence_batch"):
        iv_chunk_size = 20
        iv_tasks = []
        for i in range(0, len(multi_question_prompts), iv_chunk_size):
            iv_chunk = multi_question_prompts[i : i + iv_chunk_size]

            def _make_iv_call(ch=iv_chunk):
                # Permanent/operator instructions also bind the coherence pass
                if custom_prompt and custom_prompt.strip():
                    return provider.analyze_interview_coherence_batch(
                        ch, custom_prompt=custom_prompt.strip()
                    )
                return provider.analyze_interview_coherence_batch(ch)

            iv_tasks.append(
                _run_with_retry(
                    coro_factory=_make_iv_call,
                    semaphore=semaphore,
                    log_label="interview_coherence",
                    batch_size=len(iv_chunk),
                    max_retries=settings.llm_max_retries,
                )
            )

        iv_outcomes = await asyncio.gather(*iv_tasks, return_exceptions=True)
        for outcome in iv_outcomes:
            if isinstance(outcome, Exception):
                logger.error("ai_coherence_chunk_failed", batch_id=batch_id, error=str(outcome))
            else:
                for res in outcome.results:
                    coherence_map[res.interview_id] = res

    with session_factory() as session:
        batch = session.get(QCBatch, batch_id)
        if batch is None:
            raise ValueError(f"Batch {batch_id} disappeared")

        existing_reviews = {
            r.interview_id: r
            for r in session.query(QCInterviewReview)
            .filter(QCInterviewReview.batch_id == batch_id)
            .all()
        }
        items_by_iv_q: dict[tuple[int, str], QCItem] = {}
        for it in session.query(QCItem).filter(QCItem.batch_id == batch_id).all():
            q_name = (
                it.question_label.split(" — ")[0] if it.question_label else it.question_shortcut
            )
            for prefix in (
                "[SEED] ",
                "[Autres_précisez] ",
                "[Masquée] ",
                "[Fiche] ",
                "[Précodée] ",
            ):
                if q_name.startswith(prefix):
                    q_name = q_name[len(prefix) :]
            items_by_iv_q[(it.interview_id, q_name.strip().lower())] = it
            items_by_iv_q[(it.interview_id, it.question_shortcut.strip().lower())] = it

        now = utc_now()
        for iv in interview_prompts:
            coherence = coherence_map.get(iv.interview_id)
            if coherence:
                status_val = coherence.global_status
                summary_val = coherence.summary[:1000]
                conf_val = coherence.confidence
            else:
                has_anom = any(a.ai_status == "SEMANTIC_ANOMALY" for a in iv.answers)
                status_val = "WARNING" if has_anom else "OK"
                summary_val = (
                    "Anomalie à vérifier sur la réponse." if has_anom else "Réponse cohérente."
                )
                conf_val = 0.95

            if coherence and coherence.cell_fixes:
                for fix in coherence.cell_fixes:
                    target_item = items_by_iv_q.get((iv.interview_id, fix.question.strip().lower()))
                    if (
                        target_item
                        and fix.proposed_text
                        and not is_seed_question_name(
                            target_item.question_shortcut, target_item.question_label
                        )
                    ):
                        safe_fix, _ = enforce_truncation_guard(
                            fix.proposed_text, target_item.max_length
                        )
                        if coding_for_ai(target_item, autre_cols) is not None:
                            # Precoded answer: keep the cell analysis made against its coding,
                            # only add the cross-question remark
                            note = f"[Cohérence globale] {fix.reason or 'à vérifier'}"
                            target_item.ai_status = "SEMANTIC_ANOMALY"
                            if target_item.ai_proposed_text is None:
                                target_item.ai_proposed_text = target_item.raw_text
                            target_item.ai_reason = " ".join(
                                part for part in (target_item.ai_reason, note) if part
                            )[:500]
                        elif safe_fix != target_item.raw_text:
                            target_item.ai_status = "SEMANTIC_ANOMALY"
                            target_item.ai_proposed_text = safe_fix
                            target_item.ai_reason = (
                                f"[Cohérence globale] {fix.reason}"
                                if fix.reason
                                else "[Cohérence globale] Correction sémantique suggérée"
                            )[:500]

            existing = existing_reviews.get(iv.interview_id)
            if existing:
                existing.global_status = status_val
                existing.summary = summary_val
                existing.confidence = conf_val
                existing.checked_at = now
            else:
                session.add(
                    QCInterviewReview(
                        batch_id=batch_id,
                        survey_id=survey_id,
                        interview_id=iv.interview_id,
                        global_status=status_val,
                        summary=summary_val,
                        confidence=conf_val,
                        checked_at=now,
                    )
                )

        batch.status = "READY_FOR_REVIEW"
        session.commit()

    logger.info(
        "ai_pipeline_finished",
        batch_id=batch_id,
        prefilter_stats=prefilter_stats,
        llm_analyzed=analyzed_count,
        interviews_checked=len(interview_prompts),
    )
    return {
        **prefilter_stats,
        "llm_analyzed": analyzed_count,
        "interviews_checked": len(interview_prompts),
    }

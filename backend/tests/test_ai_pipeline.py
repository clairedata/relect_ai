"""Tests for async AI batching, retry handling, and truncation enforcement."""

import pytest

from app.ai.pipeline import run_batch_ai_pipeline
from app.ai.prompts import VerbatimPromptItem
from app.ai.providers import AIBatchResponse, AIItemAnalysis, LLMProviderError
from app.core.security import compute_askia_text_hash
from app.db.models import QCBatch, QCItem


class FlakyLLMProvider:
    """Fails once with retryable 429 before returning valid structured JSON results."""

    def __init__(self) -> None:
        self.calls = 0

    async def analyze_batch(
        self,
        question_shortcut: str,
        question_label: str,
        items: list[VerbatimPromptItem],
    ) -> AIBatchResponse:
        self.calls += 1
        if self.calls == 1:
            raise LLMProviderError("Rate limited (429)", retryable=True)
        return AIBatchResponse(
            results=[
                AIItemAnalysis(
                    item_id=it.item_id,
                    status="ORTHO_FIX",
                    proposed_text=f"Corrigé : {'x' * 30}",
                    reason="Faute corrigée",
                    confidence=0.92,
                )
                for it in items
            ]
        )


@pytest.mark.asyncio
async def test_ai_pipeline_retries_and_truncates(test_engines, test_settings):
    _, _, SessionLocal = test_engines
    with SessionLocal() as session:
        batch = QCBatch(
            survey_id=101,
            survey_name="Study",
            created_by="alice",
            status="EXTRACTING",
        )
        session.add(batch)
        session.flush()

        item = QCItem(
            batch_id=batch.batch_id,
            survey_id=101,
            target_table="Survey_101",
            interview_id=42,
            question_shortcut="Q1o",
            question_label="Avis",
            max_length=15,
            raw_text="Texte brute avec fote",
            raw_hash=compute_askia_text_hash("Texte brute avec fote"),
        )
        session.add(item)
        session.commit()
        batch_id = batch.batch_id
        item_id = item.item_id

    provider = FlakyLLMProvider()
    stats = await run_batch_ai_pipeline(
        batch_id=batch_id,
        session_factory=SessionLocal,
        provider=provider,
        settings=test_settings,
    )

    assert provider.calls == 2
    assert stats["llm_analyzed"] == 1

    with SessionLocal() as session:
        updated_batch = session.get(QCBatch, batch_id)
        updated_item = session.get(QCItem, item_id)
        assert updated_batch is not None and updated_batch.status == "READY_FOR_REVIEW"
        assert updated_item is not None
        assert updated_item.ai_status == "ORTHO_FIX"
        assert updated_item.ai_proposed_text is not None
        assert len(updated_item.ai_proposed_text) == 15


class DeduplicateAndNoopProvider:
    """Records exact items sent to LLM and emits a redundant ORTHO_FIX for testing normalization."""

    def __init__(self) -> None:
        self.sent_item_counts: list[int] = []

    async def analyze_batch(
        self,
        question_shortcut: str,
        question_label: str,
        items: list[VerbatimPromptItem],
    ) -> AIBatchResponse:
        self.sent_item_counts.append(len(items))
        results = []
        for it in items:
            if it.raw_text == "william":
                results.append(
                    AIItemAnalysis(
                        item_id=it.item_id,
                        status="ORTHO_FIX",
                        proposed_text="William",
                        reason="Majuscule initiale",
                        confidence=0.98,
                    )
                )
            else:
                results.append(
                    AIItemAnalysis(
                        item_id=it.item_id,
                        status="ORTHO_FIX",
                        proposed_text=it.raw_text,
                        reason="Aucune correction nécessaire.",
                        confidence=0.99,
                    )
                )
        return AIBatchResponse(results=results)


@pytest.mark.asyncio
async def test_pipeline_deduplicates_and_normalizes_noop_ortho_fix(test_engines, test_settings):
    _, _, SessionLocal = test_engines
    with SessionLocal() as session:
        batch = QCBatch(
            survey_id=101,
            survey_name="Study Dedup",
            created_by="alice",
            status="EXTRACTING",
        )
        session.add(batch)
        session.flush()

        for iid, text in [(1, "william"), (2, "william"), (3, "william"), (4, "RAS ok")]:
            session.add(
                QCItem(
                    batch_id=batch.batch_id,
                    survey_id=101,
                    target_table="Survey_101",
                    interview_id=iid,
                    question_shortcut="Q1o",
                    question_label="Prénom",
                    max_length=100,
                    raw_text=text,
                    raw_hash=compute_askia_text_hash(text),
                )
            )
        session.commit()
        batch_id = batch.batch_id

    provider = DeduplicateAndNoopProvider()
    await run_batch_ai_pipeline(
        batch_id=batch_id,
        session_factory=SessionLocal,
        provider=provider,
        settings=test_settings,
        use_hash_cache=False,
    )

    # 3 identical "william" + 1 "RAS ok" -> only 2 unique texts sent to LLM
    assert provider.sent_item_counts == [2]

    with SessionLocal() as session:
        items = (
            session.query(QCItem)
            .filter(QCItem.batch_id == batch_id)
            .order_by(QCItem.interview_id)
            .all()
        )
        assert [it.ai_status for it in items[:3]] == ["ORTHO_FIX", "ORTHO_FIX", "ORTHO_FIX"]
        assert [it.ai_proposed_text for it in items[:3]] == ["William", "William", "William"]
        # Redundant ORTHO_FIX with "Aucune correction nécessaire." must normalize to CLEAN
        assert items[3].ai_status == "CLEAN"
        assert items[3].ai_proposed_text == "RAS ok"

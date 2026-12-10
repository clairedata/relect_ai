"""Personal data must never reach the external LLM, and corrections must keep the real values."""

import json

import pytest

from app.ai.pipeline import run_batch_ai_pipeline
from app.ai.privacy import PrivacyGuardProvider, mask_text
from app.ai.prompts import VerbatimPromptItem, build_interview_coherence_prompt
from app.ai.providers import (
    AIBatchResponse,
    AIItemAnalysis,
    InterviewCellFix,
    InterviewCoherenceAnalysis,
    InterviewCoherenceBatchResponse,
)
from app.core.security import compute_askia_text_hash
from app.db.models import QCBatch, QCItem


def test_mask_text_replaces_phones_and_emails_reversibly():
    raw = "rappelez moi au 06 12 34 56 78 ou +33 6 98 76 54 32, mail jean.dupont@exemple.fr"
    masked = mask_text(raw)
    assert "06 12" not in masked.text
    assert "+33" not in masked.text
    assert "jean.dupont" not in masked.text
    assert "[TEL_1]" in masked.text and "[TEL_2]" in masked.text and "[EMAIL_1]" in masked.text
    assert masked.restore(masked.text) == raw


def test_mask_text_leaves_ordinary_numbers_alone():
    assert mask_text("J'ai 3 enfants et 75001 comme code postal").mapping == {}


class _SpyProvider:
    """Records exactly what would be sent to the LLM and echoes tokens back."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def analyze_batch(self, question_shortcut, question_label, items, custom_prompt=None):
        self.sent.extend(it.raw_text for it in items)
        return AIBatchResponse(
            results=[
                AIItemAnalysis(
                    item_id=it.item_id,
                    status="ORTHO_FIX",
                    proposed_text=it.raw_text.replace("apelez", "Appelez"),
                    reason="Faute",
                )
                for it in items
            ]
        )

    async def analyze_interview_coherence_batch(self, interviews):
        self.sent.append(build_interview_coherence_prompt(interviews))
        return InterviewCoherenceBatchResponse(
            results=[
                InterviewCoherenceAnalysis(
                    interview_id=iv.interview_id,
                    global_status="OK",
                    cell_fixes=[],
                )
                for iv in interviews
            ]
        )

    async def apply_global_instruction(self, instruction, items):
        self.sent.append(json.dumps(items, ensure_ascii=False))
        return AIBatchResponse(results=[])


@pytest.mark.asyncio
async def test_privacy_guard_masks_outgoing_and_restores_proposals():
    spy = _SpyProvider()
    guard = PrivacyGuardProvider(spy)
    resp = await guard.analyze_batch(
        "Q1o",
        "Commentaire",
        [VerbatimPromptItem(item_id=1, raw_text="apelez le 0612345678", max_length=0)],
    )
    assert spy.sent == ["apelez le [TEL_1]"]
    assert resp.results[0].proposed_text == "Appelez le 0612345678"


@pytest.mark.asyncio
async def test_privacy_guard_restores_coherence_cell_fixes():
    class _Inner(_SpyProvider):
        async def analyze_interview_coherence_batch(self, interviews):
            self.sent.append(build_interview_coherence_prompt(interviews))
            return InterviewCoherenceBatchResponse(
                results=[
                    InterviewCoherenceAnalysis(
                        interview_id=7,
                        global_status="WARNING",
                        cell_fixes=[
                            InterviewCellFix(question="Q2", proposed_text="Mail : [EMAIL_1]")
                        ],
                    )
                ]
            )

    from app.ai.prompts import InterviewAnswerEntry, InterviewCoherencePromptItem

    inner = _Inner()
    resp = await PrivacyGuardProvider(inner).analyze_interview_coherence_batch(
        [
            InterviewCoherencePromptItem(
                interview_id=7,
                answers=[InterviewAnswerEntry("Q2", "mail : a.b@c.fr", "ORTHO_FIX")],
            )
        ]
    )
    assert "a.b@c.fr" not in inner.sent[0]
    assert resp.results[0].cell_fixes[0].proposed_text == "Mail : a.b@c.fr"


def _add_item(session, batch_id, interview_id, shortcut, label, text):
    item = QCItem(
        batch_id=batch_id,
        survey_id=101,
        target_table="Survey_101",
        interview_id=interview_id,
        question_shortcut=shortcut,
        question_label=label,
        max_length=0,
        raw_text=text,
        raw_hash=compute_askia_text_hash(text),
        ai_status="SKIPPED" if "seed" in shortcut.lower() else "PENDING",
    )
    session.add(item)
    return item


@pytest.mark.asyncio
async def test_pipeline_never_sends_seed_or_fiche_fields(test_engines, test_settings):
    _, _, SessionLocal = test_engines
    with SessionLocal() as session:
        batch = QCBatch(survey_id=101, survey_name="S", created_by="alice", status="EXTRACTING")
        session.add(batch)
        session.flush()
        _add_item(session, batch.batch_id, 1, "SEED1", "[SEED] SEED1", "SD-SECRET-1")
        fiche = _add_item(session, batch.batch_id, 1, "NOM", "[Fiche] NOM", "Dupont Jean")
        _add_item(session, batch.batch_id, 1, "Q1o", "Q1o — Avis", "tres bien le service")
        _add_item(session, batch.batch_id, 1, "Q2o", "Q2o — Suggestion", "plus de choix")
        session.commit()
        batch_id, fiche_id = batch.batch_id, fiche.item_id

    spy = _SpyProvider()
    await run_batch_ai_pipeline(
        batch_id=batch_id, session_factory=SessionLocal, provider=spy, settings=test_settings
    )

    everything_sent = "\n".join(spy.sent)
    assert "SD-SECRET-1" not in everything_sent
    assert "Dupont" not in everything_sent
    assert "tres bien le service" in everything_sent  # regular answers are still analysed
    with SessionLocal() as session:
        assert session.get(QCItem, fiche_id).ai_status == "SKIPPED"

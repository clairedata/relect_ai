"""Tests for UTF-16LE hashing, SQL identifier safety, truncation guard, and pre-filtering."""

import pytest

from app.ai.prefilter import apply_deterministic_prefilter
from app.core.security import (
    compute_askia_text_hash,
    enforce_truncation_guard,
    validate_sql_identifier,
)
from app.db.models import QCBatch, QCItem


def test_utf16le_hash_is_deterministic_and_accent_sensitive():
    h1 = compute_askia_text_hash("Équipe très réactive")
    h2 = compute_askia_text_hash("Équipe très réactive")
    h3 = compute_askia_text_hash("Equipe tres reactive")
    assert len(h1) == 32
    assert h1 == h2
    assert h1 != h3
    assert compute_askia_text_hash(None) == compute_askia_text_hash("")


def test_truncation_guard():
    text, truncated = enforce_truncation_guard("abcdefghij", 5)
    assert text == "abcde"
    assert truncated is True

    unlimited, truncated2 = enforce_truncation_guard("abcdefghij", 0)
    assert unlimited == "abcdefghij"
    assert truncated2 is False


def test_sql_identifier_whitelist():
    assert validate_sql_identifier("Survey_101_1") == "Survey_101_1"
    with pytest.raises(ValueError):
        validate_sql_identifier("Survey_101; DROP TABLE Users;--")


def test_prefilter_skips_empty_codes_and_reuses_hash_cache(test_engines):
    _, _, SessionLocal = test_engines
    with SessionLocal() as session:
        prev_batch = QCBatch(
            survey_id=101,
            survey_name="Test",
            created_by="alice",
            status="READY_FOR_REVIEW",
        )
        session.add(prev_batch)
        session.flush()

        cached_text = "Livraison rapide mais carton abime"
        prev_item = QCItem(
            batch_id=prev_batch.batch_id,
            survey_id=101,
            target_table="Survey_101",
            interview_id=1,
            question_shortcut="Q1o",
            question_label="Satisfaction",
            max_length=500,
            raw_text=cached_text,
            raw_hash=compute_askia_text_hash(cached_text),
            ai_status="ORTHO_FIX",
            ai_proposed_text="Livraison rapide mais carton abîmé",
            ai_reason="Accent corrigé",
            ai_confidence=0.95,
            human_final_text="Livraison rapide mais carton abîmé",
            review_status="APPROVED",
        )
        session.add(prev_item)

        new_batch = QCBatch(
            survey_id=101,
            survey_name="Test 2",
            created_by="bob",
            status="EXTRACTING",
        )
        session.add(new_batch)
        session.flush()

        items = [
            QCItem(
                batch_id=new_batch.batch_id,
                survey_id=101,
                target_table="Survey_101",
                interview_id=10,
                question_shortcut="Q1o",
                max_length=500,
                raw_text="   ",
                raw_hash=compute_askia_text_hash("   "),
            ),
            QCItem(
                batch_id=new_batch.batch_id,
                survey_id=101,
                target_table="Survey_101",
                interview_id=11,
                question_shortcut="Q1o",
                max_length=500,
                raw_text="NSP.",
                raw_hash=compute_askia_text_hash("NSP."),
            ),
            QCItem(
                batch_id=new_batch.batch_id,
                survey_id=101,
                target_table="Survey_101",
                interview_id=12,
                question_shortcut="Q1o",
                max_length=500,
                raw_text=cached_text,
                raw_hash=compute_askia_text_hash(cached_text),
            ),
            QCItem(
                batch_id=new_batch.batch_id,
                survey_id=101,
                target_table="Survey_101",
                interview_id=13,
                question_shortcut="Q1o",
                max_length=500,
                raw_text="Nouvelle reponse a analyser",
                raw_hash=compute_askia_text_hash("Nouvelle reponse a analyser"),
            ),
        ]
        session.add_all(items)
        session.flush()

        remaining, stats = apply_deterministic_prefilter(session, items)
        session.commit()

        assert stats["skipped_empty"] == 1
        assert stats["standard_code_clean"] == 1
        assert stats["hash_cache_reused"] == 1
        assert stats["queued_for_ai"] == 1
        assert len(remaining) == 1
        assert remaining[0].interview_id == 13
        assert items[0].ai_status == "SKIPPED"
        assert items[1].ai_status == "CLEAN"
        assert items[2].ai_status == "ORTHO_FIX"
        assert items[2].ai_proposed_text == "Livraison rapide mais carton abîmé"

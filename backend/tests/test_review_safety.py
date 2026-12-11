"""Safety rules of the review workflow: no re-decision on pushed/conflict items, no silent
truncation, protected global AI command, disjoint claims, AI_ERROR status, conflict refresh."""

from datetime import timedelta

import pytest
from sqlalchemy import text

from app.ai.pipeline import run_batch_ai_pipeline
from app.ai.providers import LLMProviderError, MockLLMProvider
from app.core.security import compute_askia_text_hash
from app.db.askia_gateway import SandboxAskiaGateway
from app.db.models import QCBatch, QCItem, utc_now
from app.schemas.qc import BatchCreateIn, ClaimItemsIn, ItemDecisionIn, QuestionSelectionIn
from app.services.conflicts import refresh_conflict_items
from app.services.extraction import create_extraction_batch
from app.services.push import push_approved_to_askia
from app.services.review import (
    DecisionNotAllowedError,
    TextTooLongError,
    claim_review_items,
    decide_item,
)


def _make_batch(SessionLocal, n_items=6, max_length=0, ai_status="ORTHO_FIX"):
    with SessionLocal() as session:
        batch = QCBatch(
            survey_id=101, survey_name="S", created_by="alice", status="READY_FOR_REVIEW"
        )
        session.add(batch)
        session.flush()
        ids = []
        for i in range(n_items):
            raw = f"reponse {i} avec fote"
            it = QCItem(
                batch_id=batch.batch_id,
                survey_id=101,
                target_table="Survey_101",
                interview_id=2000 + i,
                question_shortcut="Q1o",
                question_label="Q1o — Avis",
                max_length=max_length,
                raw_text=raw,
                raw_hash=compute_askia_text_hash(raw),
                ai_status=ai_status,
                ai_proposed_text=f"Réponse {i} avec faute",
            )
            session.add(it)
            session.flush()
            ids.append(it.item_id)
        session.commit()
        return batch.batch_id, ids


def test_decision_refused_on_pushed_and_conflict_items(test_engines):
    _, _, SessionLocal = test_engines
    _, ids = _make_batch(SessionLocal, n_items=2)
    with SessionLocal() as session:
        session.get(QCItem, ids[0]).review_status = "PUSHED"
        session.get(QCItem, ids[1]).review_status = "CONFLICT"
        session.commit()
        for iid in ids:
            with pytest.raises(DecisionNotAllowedError):
                decide_item(session, iid, "alice", ItemDecisionIn(decision="APPROVED"))


def test_too_long_text_is_refused_not_truncated(test_engines):
    _, _, SessionLocal = test_engines
    _, ids = _make_batch(SessionLocal, n_items=1, max_length=10)
    with SessionLocal() as session:
        with pytest.raises(TextTooLongError):
            decide_item(
                session,
                ids[0],
                "alice",
                ItemDecisionIn(
                    decision="APPROVED", final_text="Beaucoup trop long pour la colonne"
                ),
            )
        session.expire_all()
        item = session.get(QCItem, ids[0])
        assert item.review_status == "UNREVIEWED"
        assert item.human_final_text is None


def test_api_maps_new_errors_to_http_codes(client, test_engines):
    _, _, SessionLocal = test_engines
    _, ids = _make_batch(SessionLocal, n_items=2, max_length=10)
    with SessionLocal() as session:
        session.get(QCItem, ids[0]).review_status = "PUSHED"
        session.commit()
    r = client.post(f"/api/items/{ids[0]}/decide", json={"decision": "APPROVED"})
    assert r.status_code == 409
    r = client.post(
        f"/api/items/{ids[1]}/decide",
        json={"decision": "APPROVED", "final_text": "Texte bien trop long"},
    )
    assert r.status_code == 422
    assert "10" in r.json()["detail"]


def test_claims_are_disjoint_and_respect_other_locks(test_engines):
    _, _, SessionLocal = test_engines
    batch_id, ids = _make_batch(SessionLocal, n_items=6)
    with SessionLocal() as session:
        bob_item = session.get(QCItem, ids[0])
        bob_item.locked_by = "bob"
        bob_item.locked_until = utc_now() + timedelta(minutes=10)
        session.commit()

        alice_items, _ = claim_review_items(session, batch_id, "alice", ClaimItemsIn(limit=3))
        carol_items, _ = claim_review_items(session, batch_id, "carol", ClaimItemsIn(limit=10))

    alice_ids = {it.item_id for it in alice_items}
    carol_ids = {it.item_id for it in carol_items}
    assert len(alice_ids) == 3
    assert alice_ids.isdisjoint(carol_ids)
    assert ids[0] not in alice_ids | carol_ids
    assert alice_ids | carol_ids == set(ids[1:])


def test_global_ai_command_only_touches_unreviewed_unlocked_items(client, test_engines):
    _, _, SessionLocal = test_engines
    batch_id, ids = _make_batch(SessionLocal, n_items=4)
    with SessionLocal() as session:
        approved = session.get(QCItem, ids[0])
        approved.review_status = "APPROVED"
        approved.human_final_text = "Validé par un humain"
        session.get(QCItem, ids[1]).review_status = "PUSHED"
        locked = session.get(QCItem, ids[2])
        locked.locked_by = "bob"
        locked.locked_until = utc_now() + timedelta(minutes=10)
        session.commit()

    r = client.post(
        f"/api/batches/{batch_id}/ai-command",
        headers={"X-QC-User": "alice"},
        json={"instruction": "Mets tout en majuscules", "target_scope": "ALL"},
    )
    assert r.status_code == 200
    touched = {it["item_id"] for it in r.json()["items"]}
    assert touched <= {ids[3]}

    with SessionLocal() as session:
        assert session.get(QCItem, ids[0]).review_status == "APPROVED"
        assert session.get(QCItem, ids[0]).human_final_text == "Validé par un humain"
        assert session.get(QCItem, ids[1]).review_status == "PUSHED"


class _BrokenProvider(MockLLMProvider):
    async def analyze_batch(self, *args, **kwargs):
        raise LLMProviderError("401 invalid api key", retryable=False)


@pytest.mark.asyncio
async def test_ai_failure_gives_ai_error_not_semantic_anomaly(test_engines, test_settings):
    _, _, SessionLocal = test_engines
    batch_id, ids = _make_batch(SessionLocal, n_items=2, ai_status="PENDING")
    await run_batch_ai_pipeline(
        batch_id=batch_id,
        session_factory=SessionLocal,
        provider=_BrokenProvider(),
        settings=test_settings,
    )
    with SessionLocal() as session:
        statuses = {session.get(QCItem, i).ai_status for i in ids}
        assert statuses == {"AI_ERROR"}
        # AI_ERROR items are claimable for human review
        claimed, _ = claim_review_items(session, batch_id, "alice", ClaimItemsIn())
        assert {it.item_id for it in claimed} == set(ids)


def test_reanalyze_without_force_retries_ai_errors(client, test_engines):
    _, _, SessionLocal = test_engines
    batch_id, ids = _make_batch(SessionLocal, n_items=2, ai_status="AI_ERROR")
    r = client.post(f"/api/batches/{batch_id}/analyze?force=false&sync=true", json={})
    assert r.status_code == 200
    assert r.json()["stats"]["ai_error"] == 0
    with SessionLocal() as session:
        assert all(session.get(QCItem, i).ai_status != "AI_ERROR" for i in ids)


def test_refresh_conflicts_reloads_current_askia_value(test_engines):
    _, askia_engine, SessionLocal = test_engines
    gateway = SandboxAskiaGateway(askia_engine)
    with SessionLocal() as session:
        batch = create_extraction_batch(
            session,
            gateway,
            BatchCreateIn(
                survey_id=101,
                questions=[QuestionSelectionIn(table_name="Survey_101", column_name="Q1o")],
            ),
            username="alice",
        )
        item = next(
            it
            for it in session.query(QCItem).filter(QCItem.batch_id == batch.batch_id)
            if it.interview_id == 1005
        )
        decide_item(
            session, item.item_id, "alice", ItemDecisionIn(decision="APPROVED", final_text="X")
        )
        with askia_engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE Survey_101 SET Q1o = 'Modifié dans Supervisor' WHERE InterviewID = 1005"
                )
            )
        assert push_approved_to_askia(session, gateway, batch.batch_id, "alice").success is False

        res = refresh_conflict_items(session, gateway, batch.batch_id, "alice")
        assert res.refreshed_count == 1
        session.expire_all()
        refreshed = session.get(QCItem, item.item_id)
        assert refreshed.review_status == "UNREVIEWED"
        assert refreshed.ai_status == "PENDING"
        assert refreshed.raw_text == "Modifié dans Supervisor"
        assert refreshed.raw_hash == compute_askia_text_hash("Modifié dans Supervisor")

        # The refreshed item can now be decided and pushed without conflict
        decide_item(
            session,
            item.item_id,
            "alice",
            ItemDecisionIn(decision="APPROVED", final_text="Modifié dans Supervisor."),
        )
        assert push_approved_to_askia(session, gateway, batch.batch_id, "alice").success is True

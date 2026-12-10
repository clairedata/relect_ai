"""Server responsiveness during AI work, and recovery of batches interrupted by a stop/crash."""

import threading
import time

import pytest

from app.ai.pipeline import recover_interrupted_batches, run_batch_ai_pipeline
from app.ai.providers import MockLLMProvider
from app.api.deps import get_llm_provider
from app.core.security import compute_askia_text_hash
from app.db.models import QCBatch, QCItem


def _make_batch(SessionLocal, status="READY_FOR_REVIEW", item_statuses=("PENDING",)):
    with SessionLocal() as session:
        batch = QCBatch(survey_id=101, survey_name="S", created_by="alice", status=status)
        session.add(batch)
        session.flush()
        ids = []
        for i, ai_status in enumerate(item_statuses):
            raw = f"reponse {i}"
            it = QCItem(
                batch_id=batch.batch_id,
                survey_id=101,
                target_table="Survey_101",
                interview_id=3000 + i,
                question_shortcut="Q1o",
                question_label="Q1o — Avis",
                max_length=0,
                raw_text=raw,
                raw_hash=compute_askia_text_hash(raw),
                ai_status=ai_status,
            )
            session.add(it)
            session.flush()
            ids.append(it.item_id)
        session.commit()
        return batch.batch_id, ids


def test_startup_recovery_releases_stuck_batches(test_engines):
    _, _, SessionLocal = test_engines
    stuck_id, stuck_items = _make_batch(SessionLocal, "ANALYZING_AI", ("PENDING", "CLEAN"))
    extracting_id, _ = _make_batch(SessionLocal, "EXTRACTING", ("PENDING",))
    _, ready_items = _make_batch(SessionLocal, "READY_FOR_REVIEW", ("PENDING",))

    recovered = recover_interrupted_batches(SessionLocal)

    assert set(recovered) == {stuck_id, extracting_id}
    with SessionLocal() as session:
        assert session.get(QCBatch, stuck_id).status == "READY_FOR_REVIEW"
        assert session.get(QCBatch, extracting_id).status == "READY_FOR_REVIEW"
        assert session.get(QCItem, stuck_items[0]).ai_status == "AI_ERROR"
        assert session.get(QCItem, stuck_items[1]).ai_status == "CLEAN"
        # A batch that was not stuck is left alone
        assert session.get(QCItem, ready_items[0]).ai_status == "PENDING"


@pytest.mark.asyncio
async def test_pipeline_crash_leaves_no_pending_items(test_engines, test_settings, monkeypatch):
    _, _, SessionLocal = test_engines
    batch_id, ids = _make_batch(SessionLocal, "EXTRACTING", ("PENDING", "PENDING"))

    def _boom(*_a, **_k):
        raise RuntimeError("DB down")

    monkeypatch.setattr("app.ai.pipeline.apply_deterministic_prefilter", _boom)
    with pytest.raises(RuntimeError):
        await run_batch_ai_pipeline(
            batch_id=batch_id,
            session_factory=SessionLocal,
            provider=MockLLMProvider(),
            settings=test_settings,
        )
    with SessionLocal() as session:
        assert session.get(QCBatch, batch_id).status == "READY_FOR_REVIEW"
        assert {session.get(QCItem, i).ai_status for i in ids} == {"AI_ERROR"}


def test_force_reanalyze_keeps_human_decisions(client, test_engines):
    _, _, SessionLocal = test_engines
    batch_id, ids = _make_batch(SessionLocal, "READY_FOR_REVIEW", ("ORTHO_FIX", "ORTHO_FIX"))
    with SessionLocal() as session:
        approved = session.get(QCItem, ids[0])
        approved.review_status = "APPROVED"
        approved.human_final_text = "Choix humain"
        session.commit()

    r = client.post(f"/api/batches/{batch_id}/analyze?force=true&sync=true", json={})
    assert r.status_code == 200
    with SessionLocal() as session:
        kept = session.get(QCItem, ids[0])
        assert kept.review_status == "APPROVED"
        assert kept.human_final_text == "Choix humain"


def test_reanalyze_refused_while_analysis_running(client, test_engines):
    _, _, SessionLocal = test_engines
    batch_id, _ = _make_batch(SessionLocal, "ANALYZING_AI", ("PENDING",))
    r = client.post(f"/api/batches/{batch_id}/analyze?force=false&sync=false", json={})
    assert r.status_code == 409


class _SlowProvider(MockLLMProvider):
    async def analyze_batch(self, *args, **kwargs):
        time.sleep(1.5)  # simulates blocking work (DB, CPU) inside the pipeline
        return await super().analyze_batch(*args, **kwargs)


def test_api_stays_responsive_during_sync_ai_analysis(client, test_engines):
    _, _, SessionLocal = test_engines
    batch_id, _ = _make_batch(SessionLocal, "READY_FOR_REVIEW", ("PENDING",))
    client.app.dependency_overrides[get_llm_provider] = lambda: _SlowProvider()

    worker = threading.Thread(
        target=lambda: client.post(
            f"/api/batches/{batch_id}/analyze?force=false&sync=true", json={}
        )
    )
    worker.start()
    time.sleep(0.3)  # let the slow analysis start
    t0 = time.perf_counter()
    health = client.get("/api/health")
    elapsed = time.perf_counter() - t0
    worker.join()

    assert health.status_code == 200
    assert elapsed < 0.8, f"/api/health blocked for {elapsed:.2f}s during AI analysis"

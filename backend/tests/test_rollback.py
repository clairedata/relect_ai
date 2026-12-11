"""Tests for 3-level immutable Rollback (Cell, Interview, Push Group)."""

from sqlalchemy import text

from app.db.askia_gateway import SandboxAskiaGateway
from app.db.models import QCItem, QCVersionHistory
from app.schemas.qc import BatchCreateIn, ItemDecisionIn, QuestionSelectionIn
from app.services.extraction import create_extraction_batch
from app.services.push import push_approved_to_askia
from app.services.review import decide_item
from app.services.rollback import rollback_cell, rollback_interview, rollback_push_group


def _seed_pushed_batch(SessionLocal, askia_engine):
    gateway = SandboxAskiaGateway(askia_engine)
    with SessionLocal() as session:
        batch = create_extraction_batch(
            session,
            gateway,
            BatchCreateIn(
                survey_id=101,
                questions=[
                    QuestionSelectionIn(table_name="Survey_101", column_name="Q1o"),
                    QuestionSelectionIn(table_name="Survey_101", column_name="Q2o"),
                    QuestionSelectionIn(table_name="Survey_101_1", column_name="Q_Loop_Comment"),
                ],
            ),
            username="claire.m",
        )
        items = session.query(QCItem).filter(QCItem.batch_id == batch.batch_id).all()
        it_1001_q1 = next(
            it for it in items if it.interview_id == 1001 and it.question_shortcut == "Q1o"
        )
        it_1001_q2 = next(
            it for it in items if it.interview_id == 1001 and it.question_shortcut == "Q2o"
        )
        it_1001_loop2 = next(
            it
            for it in items
            if it.interview_id == 1001
            and it.question_shortcut == "Q_Loop_Comment"
            and it.loop_iteration == 2
        )

        orig_q1 = it_1001_q1.raw_text
        orig_q2 = it_1001_q2.raw_text
        orig_loop2 = it_1001_loop2.raw_text

        decide_item(
            session,
            it_1001_q1.item_id,
            "claire.m",
            ItemDecisionIn(decision="APPROVED", final_text="Q1 corrigé v1"),
        )
        decide_item(
            session,
            it_1001_q2.item_id,
            "claire.m",
            ItemDecisionIn(decision="APPROVED", final_text="Q2 corrigé v1"),
        )
        decide_item(
            session,
            it_1001_loop2.item_id,
            "claire.m",
            ItemDecisionIn(decision="APPROVED", final_text="Loop2 corrigé v1"),
        )
        push_res = push_approved_to_askia(session, gateway, batch.batch_id, "claire.m")
        assert push_res.success is True
        assert push_res.push_group_id is not None
        return (
            gateway,
            batch.batch_id,
            push_res.push_group_id,
            it_1001_q1.item_id,
            orig_q1,
            orig_q2,
            orig_loop2,
        )


def test_rollback_cell_and_push_group_and_interview(test_engines):
    _, askia_engine, SessionLocal = test_engines
    (
        gateway,
        _batch_id,
        _push_group_id,
        item_q1_id,
        orig_q1,
        orig_q2,
        orig_loop2,
    ) = _seed_pushed_batch(SessionLocal, askia_engine)

    # Level 1: Rollback single cell item_q1_id to v0
    with SessionLocal() as session:
        rb1 = rollback_cell(session, gateway, item_q1_id, target_version=0, username="paul.r")
        assert rb1.success is True
        assert rb1.restored_count == 1

    with askia_engine.connect() as conn:
        assert (
            conn.execute(text("SELECT Q1o FROM Survey_101 WHERE InterviewID = 1001")).scalar_one()
            == orig_q1
        )
        assert (
            conn.execute(text("SELECT Q2o FROM Survey_101 WHERE InterviewID = 1001")).scalar_one()
            == "Q2 corrigé v1"
        )

    # Level 2: Rollback remaining modified cells of Interview 1001 to original
    with SessionLocal() as session:
        rb2 = rollback_interview(
            session,
            gateway,
            survey_id=101,
            interview_id=1001,
            target_mode="original",
            username="paul.r",
        )
        assert rb2.success is True
        assert rb2.restored_count == 2  # Q2o and Q_Loop_Comment iter 2 (Q1o already at orig)

    with askia_engine.connect() as conn:
        assert (
            conn.execute(text("SELECT Q2o FROM Survey_101 WHERE InterviewID = 1001")).scalar_one()
            == orig_q2
        )
        assert (
            conn.execute(
                text(
                    "SELECT Q_Loop_Comment FROM Survey_101_1 WHERE InterviewID = 1001 AND Iteration = 2"
                )
            ).scalar_one()
            == orig_loop2
        )

    # Immutable history never deletes rows: 3 PUSH_CORRECTION + 1 ROLLBACK + 2 ROLLBACK = 6 rows
    with SessionLocal() as session:
        all_hist = session.query(QCVersionHistory).all()
        assert len(all_hist) == 6
        assert sum(1 for h in all_hist if h.action_type == "ROLLBACK") == 3

    # Also test Level 3: fresh push group rollback in one shot
    with SessionLocal() as session:
        decide_item(
            session,
            item_q1_id,
            "claire.m",
            ItemDecisionIn(decision="APPROVED", final_text="Q1 corrigé v3"),
        )
        push_res2 = push_approved_to_askia(session, gateway, _batch_id, "claire.m")
        assert push_res2.success is True and push_res2.push_group_id is not None

        rb3 = rollback_push_group(session, gateway, push_res2.push_group_id, username="admin")
        assert rb3.success is True
        assert rb3.restored_count == 1

    with askia_engine.connect() as conn:
        assert (
            conn.execute(text("SELECT Q1o FROM Survey_101 WHERE InterviewID = 1001")).scalar_one()
            == orig_q1
        )

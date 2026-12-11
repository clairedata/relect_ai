"""Tests for strict Completed=1 isolation, loop tables, and optimistic hash conflict detection."""

import pytest
from sqlalchemy import text

from app.core.security import compute_askia_text_hash
from app.db.askia_gateway import AskiaCellUpdate, SandboxAskiaGateway, SqlServerAskiaGateway
from app.db.models import QCItem, QCVersionHistory
from app.db.session import create_configured_engine
from app.schemas.qc import BatchCreateIn, ItemDecisionIn, QuestionSelectionIn
from app.services.extraction import create_extraction_batch
from app.services.push import push_approved_to_askia
from app.services.review import decide_item


def test_completed_only_and_loop_extraction(test_engines):
    _, askia_engine, SessionLocal = test_engines
    gateway = SandboxAskiaGateway(askia_engine)

    questions = gateway.list_open_questions(101)
    col_names = {(q.table_name, q.column_name) for q in questions}
    # Quota_Region must never be exposed
    assert ("Survey_101", "Quota_Region") not in col_names
    assert ("Survey_101", "Q1o") in col_names
    assert ("Survey_101_1", "Q_Loop_Comment") in col_names

    with SessionLocal() as session:
        batch = create_extraction_batch(
            session,
            gateway,
            BatchCreateIn(
                survey_id=101,
                questions=[
                    QuestionSelectionIn(table_name="Survey_101", column_name="Q1o"),
                    QuestionSelectionIn(table_name="Survey_101_1", column_name="Q_Loop_Comment"),
                ],
            ),
            username="claire.m",
        )
        items = session.query(QCItem).filter(QCItem.batch_id == batch.batch_id).all()
        interview_ids = {it.interview_id for it in items}
        # Interview 1007 has Completed=0 and must NEVER be extracted
        assert 1007 not in interview_ids
        assert 1001 in interview_ids
        loop_items = [it for it in items if it.target_table == "Survey_101_1"]
        assert len(loop_items) == 3
        assert {it.loop_iteration for it in loop_items if it.interview_id == 1001} == {1, 2}


def test_push_blocks_and_rolls_back_on_optimistic_hash_conflict(test_engines):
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
            username="claire.m",
        )
        items = session.query(QCItem).filter(QCItem.batch_id == batch.batch_id).all()
        it_1001 = next(it for it in items if it.interview_id == 1001)
        it_1005 = next(it for it in items if it.interview_id == 1005)

        decide_item(
            session,
            it_1001.item_id,
            "claire.m",
            ItemDecisionIn(decision="APPROVED", final_text="Correction propre 1001"),
        )
        decide_item(
            session,
            it_1005.item_id,
            "claire.m",
            ItemDecisionIn(decision="APPROVED", final_text="Correction propre 1005"),
        )

        # Simulate concurrent modification in AskiaSupervisor on Interview 1005
        with askia_engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE Survey_101 SET Q1o = 'Modifié dans Supervisor' WHERE InterviewID = 1005"
                )
            )

        res = push_approved_to_askia(session, gateway, batch.batch_id, "claire.m")
        assert res.success is False
        assert res.conflict_item_ids == [it_1005.item_id]

        # Atomic rollback: 1001 must NOT have been modified in Askia either!
        with askia_engine.connect() as conn:
            val_1001 = conn.execute(
                text("SELECT Q1o FROM Survey_101 WHERE InterviewID = 1001")
            ).scalar_one()
        assert "service clien" in val_1001

        # Staging marks 1005 as CONFLICT and writes zero history entries
        session.expire_all()
        refreshed_1005 = session.get(QCItem, it_1005.item_id)
        assert refreshed_1005 is not None and refreshed_1005.review_status == "CONFLICT"
        assert session.query(QCVersionHistory).count() == 0


def test_sqlserver_gateway_blocks_writes_when_read_only(test_engines):
    _, askia_engine, _ = test_engines
    gw = SqlServerAskiaGateway(cca_engine=askia_engine, surveys_engine=askia_engine, read_only=True)
    outcome = gw.apply_updates_transactionally(
        [
            AskiaCellUpdate(
                item_id=1,
                target_table="Survey_101",
                interview_id=1001,
                loop_iteration=None,
                question_shortcut="Q1o",
                expected_hash=compute_askia_text_hash("abc"),
                new_text="def",
                max_length=500,
            )
        ]
    )
    assert outcome.success is False
    assert "ASKIA_READ_ONLY=true" in (outcome.error_message or "")


def test_readonly_engine_blocks_non_select_statements(tmp_path):
    db_file = tmp_path / "ro_test.db"
    rw_engine = create_configured_engine(f"sqlite:///{db_file}", readonly=False)
    with rw_engine.begin() as conn:
        conn.execute(text("CREATE TABLE Demo (id INTEGER PRIMARY KEY, val TEXT)"))
        conn.execute(text("INSERT INTO Demo (id, val) VALUES (1, 'hello')"))
    rw_engine.dispose()

    ro_engine = create_configured_engine(f"sqlite:///{db_file}", readonly=True)
    try:
        with ro_engine.connect() as conn:
            assert conn.execute(text("SELECT val FROM Demo WHERE id = 1")).scalar_one() == "hello"
            with pytest.raises(PermissionError, match="SELECT uniquement"):
                conn.execute(text("UPDATE Demo SET val = 'hacked' WHERE id = 1"))
    finally:
        ro_engine.dispose()


def test_push_and_rollback_simulate_locally_when_read_only(test_engines, tmp_path):
    """When gateway.read_only is True, push & rollback operate purely in local staging without touching Askia DB."""
    from app.db.models import QCBatch
    from app.services.rollback import rollback_push_group

    _, _, SessionLocal = test_engines
    db_file = tmp_path / "ro_askia_survey.db"
    rw_engine = create_configured_engine(f"sqlite:///{db_file}", readonly=False)
    with rw_engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE Survey_101 (InterviewID INTEGER PRIMARY KEY, Completed INTEGER, Q1o TEXT)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO Survey_101 (InterviewID, Completed, Q1o) VALUES (1, 1, 'texte serveur original')"
            )
        )
    rw_engine.dispose()

    ro_engine = create_configured_engine(f"sqlite:///{db_file}", readonly=True)
    try:
        gw = SqlServerAskiaGateway(cca_engine=ro_engine, surveys_engine=ro_engine, read_only=True)
        with SessionLocal() as session:
            batch = QCBatch(
                survey_id=101,
                survey_name="Test RO",
                created_by="claire.m",
                status="READY_FOR_REVIEW",
            )
            session.add(batch)
            session.flush()
            item = QCItem(
                batch_id=batch.batch_id,
                survey_id=101,
                target_table="Survey_101",
                interview_id=1,
                question_shortcut="Q1o",
                question_label="Q1o",
                max_length=500,
                raw_text="texte serveur original",
                raw_hash=compute_askia_text_hash("texte serveur original"),
                ai_status="ORTHO_FIX",
                ai_proposed_text="Texte serveur original.",
                review_status="APPROVED",
                human_final_text="Texte serveur original.",
            )
            session.add(item)
            session.commit()

            push_res = push_approved_to_askia(session, gw, batch.batch_id, "claire.m")
            assert push_res.success is True
            assert push_res.pushed_count == 1
            assert "SIMULATION LOCALE" in push_res.message
            assert push_res.push_group_id is not None

            # Server row must remain 100% untouched
            with ro_engine.connect() as conn:
                val = conn.execute(
                    text("SELECT Q1o FROM Survey_101 WHERE InterviewID = 1")
                ).scalar_one()
                assert val == "texte serveur original"

            # Local staging keeps raw_text intact and records LOCAL_SIMULATION in history
            session.refresh(item)
            assert item.raw_text == "texte serveur original"
            assert item.review_status == "PUSHED"
            hist = (
                session.query(QCVersionHistory)
                .filter(QCVersionHistory.item_id == item.item_id)
                .all()
            )
            assert len(hist) == 1
            assert hist[0].action_type == "LOCAL_SIMULATION"

            rb_res = rollback_push_group(session, gw, push_res.push_group_id, "claire.m")
            assert rb_res.success is True
            assert rb_res.restored_count == 1
            assert "SIMULATION LOCALE" in rb_res.message
    finally:
        ro_engine.dispose()

"""Write scope: with ASKIA_READ_ONLY=true, only allow-listed test studies may be written to Askia."""

from sqlalchemy import create_engine

from app.core.config import Settings
from app.core.security import compute_askia_text_hash
from app.db.askia_gateway import (
    AskiaCellUpdate,
    SqlServerAskiaGateway,
    is_gateway_read_only_for,
    table_belongs_to_survey,
)


def _update(survey_id: int | None, table: str, item_id: int = 1) -> AskiaCellUpdate:
    return AskiaCellUpdate(
        item_id=item_id,
        target_table=table,
        interview_id=1,
        loop_iteration=None,
        question_shortcut="QID_494",
        expected_hash=compute_askia_text_hash("abc"),
        new_text="def",
        max_length=500,
        survey_id=survey_id,
    )


def _gateway(writable: frozenset[int], with_write_engine: bool = True):
    ro = create_engine("sqlite://")
    rw = create_engine("sqlite://") if with_write_engine else None
    gw = SqlServerAskiaGateway(
        cca_engine=ro,
        surveys_engine=ro,
        read_only=True,
        writable_survey_ids=writable,
        surveys_write_engine=rw,
    )
    return gw, rw


def test_settings_parse_writable_survey_ids():
    s = Settings(askia_writable_survey_ids="148, 12;x, ")
    assert s.writable_survey_ids == frozenset({148, 12})
    assert Settings(askia_writable_survey_ids="").writable_survey_ids == frozenset()


def test_table_must_belong_to_the_survey():
    assert table_belongs_to_survey("Askia0148Data", 148)
    assert table_belongs_to_survey("Survey_148", 148)
    assert table_belongs_to_survey("Survey_148_Boucle", 148)
    assert not table_belongs_to_survey("Askia0149Data", 148)
    assert not table_belongs_to_survey("Survey_1480", 148)
    assert not table_belongs_to_survey("Askia0148Interview", 148)


def test_only_allow_listed_survey_gets_the_write_engine():
    gw, rw = _gateway(frozenset({148}))
    assert gw.is_read_only_for(148) is False
    assert gw.is_read_only_for(149) is True
    assert gw.is_read_only_for(None) is True
    assert gw._write_engine_for([_update(148, "Askia0148Data")]) is rw
    # Other study, unknown study, table of another study, or a mixed batch: blocked
    assert gw._write_engine_for([_update(149, "Askia0149Data")]) is None
    assert gw._write_engine_for([_update(None, "Askia0148Data")]) is None
    assert gw._write_engine_for([_update(148, "Askia0149Data")]) is None
    assert (
        gw._write_engine_for([_update(148, "Askia0148Data", 1), _update(149, "Askia0149Data", 2)])
        is None
    )


def test_non_allow_listed_survey_write_is_refused_without_touching_askia():
    gw, _ = _gateway(frozenset({148}))
    outcome = gw.apply_updates_transactionally([_update(149, "Askia0149Data")])
    assert outcome.success is False
    assert outcome.applied_texts == {}
    assert "ASKIA_READ_ONLY=true" in (outcome.error_message or "")


def test_allow_list_is_ignored_without_dedicated_write_engine():
    gw, _ = _gateway(frozenset({148}), with_write_engine=False)
    assert gw.is_read_only_for(148) is True
    assert is_gateway_read_only_for(gw, 148) is True


def test_push_service_decides_per_survey():
    gw, _ = _gateway(frozenset({148}))
    assert is_gateway_read_only_for(gw, 148) is False
    assert is_gateway_read_only_for(gw, 149) is True

    class LegacyGateway:
        read_only = True

    assert is_gateway_read_only_for(LegacyGateway(), 148) is True

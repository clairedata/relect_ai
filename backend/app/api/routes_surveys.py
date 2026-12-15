"""Routes for browsing Askia surveys and discovering open-ended questions."""

from fastapi import APIRouter, Depends

from app.api.deps import get_askia_gateway
from app.db.askia_gateway import AskiaGateway
from app.schemas.qc import OpenQuestionOut, SurveyOut

router = APIRouter(prefix="/api/surveys", tags=["surveys"])


@router.get("", response_model=list[SurveyOut])
def list_surveys(gateway: AskiaGateway = Depends(get_askia_gateway)) -> list[SurveyOut]:
    return [
        SurveyOut(survey_id=s.survey_id, name=s.name, path=s.path) for s in gateway.list_surveys()
    ]


@router.get("/{survey_id}/questions", response_model=list[OpenQuestionOut])
def list_open_questions(
    survey_id: int,
    include_hidden: bool = True,
    gateway: AskiaGateway = Depends(get_askia_gateway),
) -> list[OpenQuestionOut]:
    return [
        OpenQuestionOut(
            survey_id=q.survey_id,
            table_name=q.table_name,
            column_name=q.column_name,
            question_label=q.question_label,
            data_type=q.data_type,
            max_length=q.max_length,
            is_loop=q.is_loop,
            loop_column=q.loop_column,
            shortcut=q.shortcut or q.column_name,
            is_hidden=q.is_hidden,
            is_seed=q.is_seed,
            is_autre_precisez=q.is_autre_precisez,
            is_list_field=q.is_list_field,
            response_count=q.response_count,
            is_precoded=q.is_precoded,
            precoded_with=q.precoded_with,
            precoded_options=q.precoded_options,
            coding_kind=q.coding_kind,
        )
        for q in gateway.list_open_questions(survey_id, include_hidden=include_hidden)
    ]

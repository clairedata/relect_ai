"""Pydantic v2 API schemas for surveys, batches, review items, push, and rollback."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class SurveyOut(BaseModel):
    survey_id: int
    name: str
    path: str


class OpenQuestionOut(BaseModel):
    survey_id: int
    table_name: str
    column_name: str
    question_label: str
    data_type: str
    max_length: int
    is_loop: bool
    loop_column: str | None = None
    shortcut: str = ""
    is_hidden: bool = False
    is_seed: bool = False
    is_autre_precisez: bool = False
    is_list_field: bool = False
    response_count: int = 0
    is_precoded: bool = False
    precoded_with: str = ""
    precoded_options: list[str] = Field(default_factory=list)
    # "precoded", "autre" (Autre, précisez with its closed question) or "" (plain open question)
    coding_kind: str = ""


class QuestionSelectionIn(BaseModel):
    table_name: str
    column_name: str
    question_label: str = ""
    max_length: int = 0
    is_loop: bool = False
    loop_column: str | None = None


class BatchCreateIn(BaseModel):
    survey_id: int
    questions: list[QuestionSelectionIn] = Field(min_length=1)
    run_ai_sync: bool = False
    custom_prompt: str | None = Field(default=None, max_length=2000)


class AnalyzeBatchIn(BaseModel):
    custom_prompt: str | None = Field(default=None, max_length=2000)


class BatchStatsOut(BaseModel):
    total: int = 0
    pending: int = 0
    clean: int = 0
    ortho_fix: int = 0
    semantic_anomaly: int = 0
    ai_error: int = 0
    skipped: int = 0
    unreviewed: int = 0
    approved: int = 0
    rejected: int = 0
    pushed: int = 0
    conflict: int = 0
    incoherent_interviews: int = 0


class BatchOut(BaseModel):
    batch_id: int
    survey_id: int
    survey_name: str
    created_by: str
    assigned_to: str | None = None
    created_at: datetime
    status: str
    stats: BatchStatsOut = Field(default_factory=BatchStatsOut)


class QCItemOut(BaseModel):
    item_id: int
    batch_id: int
    survey_id: int
    target_table: str
    interview_id: int
    loop_iteration: int | None
    question_shortcut: str
    question_label: str
    max_length: int
    raw_text: str
    ai_status: str
    ai_proposed_text: str | None
    ai_reason: str | None
    ai_confidence: float | None
    human_final_text: str | None
    review_status: str
    locked_by: str | None
    locked_until: datetime | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    precoded_codes: str | None = None
    precoded_code_ids: list[int] | None = None
    precoded_original_codes: str | None = None


class RecodeIn(BaseModel):
    code_ids: list[int] = Field(min_length=1, max_length=1000)


class PrecodedOptionOut(BaseModel):
    id: int
    caption: str


class PrecodedQuestionOut(BaseModel):
    question_shortcut: str
    max_responses: int
    editable: bool
    options: list[PrecodedOptionOut]
    kind: str = "precoded"
    # Read-only study: a change is recorded in the staging database only, never in Askia
    simulated: bool = False


class ClaimItemsIn(BaseModel):
    limit: int = Field(default=50, ge=1, le=200)
    ai_status: Literal["SEMANTIC_ANOMALY", "ORTHO_FIX", "ALL_ACTIONABLE"] = "ALL_ACTIONABLE"


class ClaimItemsOut(BaseModel):
    claimed_count: int
    locked_until: datetime | None
    items: list[QCItemOut]


class ItemDecisionIn(BaseModel):
    decision: Literal["APPROVED", "REJECTED"]
    final_text: str | None = None


class BulkDecideIn(BaseModel):
    item_ids: list[int] = Field(min_length=1)
    mode: Literal["use_ai_proposal", "custom_text", "reject"]
    custom_text: str | None = None


class BulkDecideOut(BaseModel):
    updated_count: int
    items: list[QCItemOut]


class AICommandIn(BaseModel):
    instruction: str = Field(min_length=3, max_length=1000)
    target_scope: Literal["ALL", "QUESTION", "INTERVIEW"] = "ALL"
    target_column_key: str | None = None
    target_interview_id: int | None = None


class AICommandOut(BaseModel):
    updated_count: int
    items: list[QCItemOut]
    message: str


class PushRequestIn(BaseModel):
    item_ids: list[int] | None = None


class RefreshConflictsIn(BaseModel):
    item_ids: list[int] | None = None


class RefreshConflictsOut(BaseModel):
    refreshed_count: int
    unavailable_item_ids: list[int] = Field(default_factory=list)
    message: str


class PushResultOut(BaseModel):
    success: bool
    push_group_id: str | None = None
    pushed_count: int = 0
    skipped_noop_count: int = 0
    truncated_item_ids: list[int] = Field(default_factory=list)
    conflict_item_ids: list[int] = Field(default_factory=list)
    message: str
    askia_sync_reminder: str | None = None


class VersionHistoryOut(BaseModel):
    version_id: int
    push_group_id: str
    item_id: int
    survey_id: int
    target_table: str
    interview_id: int
    loop_iteration: int | None
    question_shortcut: str
    version_number: int
    previous_text: str
    applied_text: str
    action_type: str
    applied_by: str
    applied_at: datetime


class RollbackCellIn(BaseModel):
    item_id: int
    target_version: int | None = Field(
        default=None,
        ge=0,
        description="Version cible (0 = texte brut d'origine, ou vide = version N-1)",
    )


class RollbackInterviewIn(BaseModel):
    survey_id: int
    interview_id: int
    target_mode: Literal["previous", "original"] = "previous"


class RollbackPushGroupIn(BaseModel):
    push_group_id: str


class RollbackResultOut(BaseModel):
    success: bool
    rollback_group_id: str | None = None
    restored_count: int = 0
    conflict_item_ids: list[int] = Field(default_factory=list)
    message: str
    askia_sync_reminder: str | None = None


class MatrixColumnOut(BaseModel):
    column_key: str
    shortcut: str
    question_label: str
    is_seed: bool = False


class MatrixInterviewRowOut(BaseModel):
    interview_id: int
    seed_value: str | None = None
    cells: dict[str, list[QCItemOut]]
    global_status: str = "OK"
    global_summary: str = ""
    global_confidence: float | None = None
    has_unreviewed_issues: bool = False


class BatchMatrixOut(BaseModel):
    batch_id: int
    columns: list[MatrixColumnOut]
    rows: list[MatrixInterviewRowOut]

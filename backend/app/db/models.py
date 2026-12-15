"""SQLAlchemy ORM models for Askia_QC_Staging."""

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Unicode,
    UnicodeText,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    """Return naive UTC datetime compatible with SQL Server DATETIME2 and SQLite."""
    return datetime.now(UTC).replace(tzinfo=None)


# Use BIGINT on SQL Server / PostgreSQL, and INTEGER on SQLite for AUTOINCREMENT support
BigIntPK = BigInteger().with_variant(Integer, "sqlite")


class StagingBase(DeclarativeBase):
    """Base declarative class for Askia_QC_Staging tables."""


class QCUser(StagingBase):
    __tablename__ = "qc_users"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(Unicode(128), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(Unicode(255), nullable=False, default="")
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="reviewer")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class QCAuthSession(StagingBase):
    """Server-side login sessions: only a SHA-256 of the cookie token is stored."""

    __tablename__ = "qc_auth_sessions"

    session_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("qc_users.user_id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class QCAppSetting(StagingBase):
    """Shared key/value settings editable from the UI (e.g. permanent AI instructions)."""

    __tablename__ = "qc_app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(UnicodeText, nullable=False, default="")
    updated_by: Mapped[str | None] = mapped_column(Unicode(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)


class QCBatch(StagingBase):
    __tablename__ = "qc_batches"

    batch_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    survey_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    survey_name: Mapped[str] = mapped_column(Unicode(255), nullable=False)
    created_by: Mapped[str] = mapped_column(Unicode(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="EXTRACTING")
    # Reviewer who has taken the batch; NULL = free (visible to every reviewer)
    assigned_to: Mapped[str | None] = mapped_column(Unicode(128), nullable=True, index=True)
    # JSON {question column: [modality captions]} for precoded questions of this batch
    precoded_options: Mapped[str | None] = mapped_column(UnicodeText, nullable=True)

    items: Mapped[list["QCItem"]] = relationship(
        "QCItem", back_populates="batch", cascade="all, delete-orphan"
    )
    interview_reviews: Mapped[list["QCInterviewReview"]] = relationship(
        "QCInterviewReview", back_populates="batch", cascade="all, delete-orphan"
    )


class QCItem(StagingBase):
    __tablename__ = "qc_items"
    __table_args__ = (
        Index("ix_qc_items_batch_review", "batch_id", "review_status", "ai_status"),
        Index("ix_qc_items_lock", "locked_by", "locked_until"),
        Index("ix_qc_items_hash", "raw_hash"),
        Index("ix_qc_items_cell", "survey_id", "target_table", "interview_id", "question_shortcut"),
    )

    item_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("qc_batches.batch_id"), nullable=False
    )
    survey_id: Mapped[int] = mapped_column(Integer, nullable=False)
    target_table: Mapped[str] = mapped_column(Unicode(256), nullable=False)
    interview_id: Mapped[int] = mapped_column(Integer, nullable=False)
    loop_iteration: Mapped[int | None] = mapped_column(Integer, nullable=True)
    question_shortcut: Mapped[str] = mapped_column(Unicode(128), nullable=False)
    question_label: Mapped[str] = mapped_column(Unicode(1000), nullable=False, default="")
    max_length: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    raw_text: Mapped[str] = mapped_column(UnicodeText, nullable=False)
    raw_hash: Mapped[bytes] = mapped_column(LargeBinary(32), nullable=False)
    # Precoded question: modalities the interviewer coded in the paired closed question
    precoded_codes: Mapped[str | None] = mapped_column(UnicodeText, nullable=True)
    # JSON list of the response ids currently coded in Askia, and the coding before any change
    precoded_code_ids: Mapped[str | None] = mapped_column(UnicodeText, nullable=True)
    precoded_original_codes: Mapped[str | None] = mapped_column(UnicodeText, nullable=True)

    ai_status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    ai_proposed_text: Mapped[str | None] = mapped_column(UnicodeText, nullable=True)
    ai_reason: Mapped[str | None] = mapped_column(Unicode(500), nullable=True)
    ai_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    human_final_text: Mapped[str | None] = mapped_column(UnicodeText, nullable=True)
    review_status: Mapped[str] = mapped_column(String(32), nullable=False, default="UNREVIEWED")

    locked_by: Mapped[str | None] = mapped_column(Unicode(128), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(Unicode(128), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    batch: Mapped[QCBatch] = relationship("QCBatch", back_populates="items")
    history_entries: Mapped[list["QCVersionHistory"]] = relationship(
        "QCVersionHistory", back_populates="item"
    )


class QCRecodeHistory(StagingBase):
    """Audit trail of coding rectifications on precoded questions (ClosedData in Askia)."""

    __tablename__ = "qc_recode_history"
    __table_args__ = (Index("ix_qc_recode_cell", "survey_id", "interview_id", "closed_column"),)

    recode_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    item_id: Mapped[int] = mapped_column(BigIntPK, ForeignKey("qc_items.item_id"), nullable=False)
    survey_id: Mapped[int] = mapped_column(Integer, nullable=False)
    target_table: Mapped[str] = mapped_column(Unicode(256), nullable=False)
    interview_id: Mapped[int] = mapped_column(Integer, nullable=False)
    closed_column: Mapped[str] = mapped_column(Unicode(128), nullable=False)
    previous_ids: Mapped[str] = mapped_column(UnicodeText, nullable=False)
    new_ids: Mapped[str] = mapped_column(UnicodeText, nullable=False)
    previous_captions: Mapped[str] = mapped_column(UnicodeText, nullable=False)
    new_captions: Mapped[str] = mapped_column(UnicodeText, nullable=False)
    # Read-only study: the change was recorded here only, Askia was not touched
    is_simulation: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=False)
    applied_by: Mapped[str] = mapped_column(Unicode(128), nullable=False)
    applied_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)


class QCVersionHistory(StagingBase):
    __tablename__ = "qc_version_history"
    __table_args__ = (
        Index("ix_qc_history_push_group", "push_group_id"),
        Index("ix_qc_history_interview", "survey_id", "interview_id", "applied_at"),
        Index(
            "ix_qc_history_cell",
            "target_table",
            "interview_id",
            "loop_iteration",
            "question_shortcut",
            "version_number",
        ),
    )

    version_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    push_group_id: Mapped[str] = mapped_column(String(36), nullable=False)
    item_id: Mapped[int] = mapped_column(BigIntPK, ForeignKey("qc_items.item_id"), nullable=False)
    survey_id: Mapped[int] = mapped_column(Integer, nullable=False)
    target_table: Mapped[str] = mapped_column(Unicode(256), nullable=False)
    interview_id: Mapped[int] = mapped_column(Integer, nullable=False)
    loop_iteration: Mapped[int | None] = mapped_column(Integer, nullable=True)
    question_shortcut: Mapped[str] = mapped_column(Unicode(128), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_text: Mapped[str] = mapped_column(UnicodeText, nullable=False)
    applied_text: Mapped[str] = mapped_column(UnicodeText, nullable=False)
    action_type: Mapped[str] = mapped_column(String(32), nullable=False)
    applied_by: Mapped[str] = mapped_column(Unicode(128), nullable=False)
    applied_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    item: Mapped[QCItem] = relationship("QCItem", back_populates="history_entries")


class QCInterviewReview(StagingBase):
    """Cross-question global semantic coherence evaluation for each completed interview."""

    __tablename__ = "qc_interview_reviews"
    __table_args__ = (
        Index("ix_qc_interview_reviews_batch", "batch_id", "interview_id", unique=True),
    )

    review_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("qc_batches.batch_id"), nullable=False
    )
    survey_id: Mapped[int] = mapped_column(Integer, nullable=False)
    interview_id: Mapped[int] = mapped_column(Integer, nullable=False)
    global_status: Mapped[str] = mapped_column(String(32), nullable=False, default="OK")
    summary: Mapped[str] = mapped_column(Unicode(1000), nullable=False, default="")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    batch: Mapped[QCBatch] = relationship("QCBatch", back_populates="interview_reviews")

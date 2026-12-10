"""Permanent AI instructions, shared by every reviewer and applied to every analysis."""

from sqlalchemy.orm import Session

from app.db.models import QCAppSetting, utc_now

GLOBAL_INSTRUCTIONS_KEY = "global_ai_instructions"
MAX_GLOBAL_INSTRUCTIONS = 4000


def get_global_instructions(session: Session) -> QCAppSetting | None:
    return session.get(QCAppSetting, GLOBAL_INSTRUCTIONS_KEY)


def get_global_instructions_text(session: Session) -> str:
    row = get_global_instructions(session)
    return row.value.strip() if row else ""


def set_global_instructions(session: Session, text: str, username: str) -> QCAppSetting:
    cleaned = text.strip()
    if len(cleaned) > MAX_GLOBAL_INSTRUCTIONS:
        raise ValueError(f"Instructions trop longues ({len(cleaned)} > {MAX_GLOBAL_INSTRUCTIONS}).")
    row = get_global_instructions(session)
    if row is None:
        row = QCAppSetting(key=GLOBAL_INSTRUCTIONS_KEY)
        session.add(row)
    row.value = cleaned
    row.updated_by = username
    row.updated_at = utc_now()
    session.commit()
    return row


def combine_instructions(global_text: str, study_prompt: str | None) -> str | None:
    """Permanent rules first, then the study-specific instructions (which may refine them)."""
    parts: list[str] = []
    if global_text.strip():
        parts.append(f"Règles permanentes (toujours à respecter) :\n{global_text.strip()}")
    if study_prompt and study_prompt.strip():
        parts.append(f"Consignes propres à cette étude :\n{study_prompt.strip()}")
    return "\n\n".join(parts) or None

"""Precoded questions: the coding list of each batch and the rectification of a coded answer."""

import json
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.askia_gateway import AskiaGateway, AskiaRecodeRequest, is_gateway_read_only_for
from app.db.models import QCBatch, QCItem, QCRecodeHistory, utc_now

logger = get_logger(__name__)


@dataclass(slots=True)
class PrecodedOption:
    id: int
    caption: str


@dataclass(slots=True)
class PrecodedConfig:
    closed_column: str | None
    max_responses: int = 1
    options: list[PrecodedOption] = field(default_factory=list)

    @property
    def captions(self) -> list[str]:
        return [o.caption for o in self.options]


class RecodeNotAllowedError(Exception):
    """The coding cannot be changed (read-only study, wrong state, invalid choice)."""


class RecodeConflictError(Exception):
    """Askia no longer holds the coding the reviewer saw."""


def dump_precoded_config(configs: dict[str, PrecodedConfig]) -> str | None:
    if not configs:
        return None
    return json.dumps(
        {
            column: {
                "closed_column": cfg.closed_column,
                "max_responses": cfg.max_responses,
                "options": [{"id": o.id, "caption": o.caption} for o in cfg.options],
            }
            for column, cfg in configs.items()
        },
        ensure_ascii=False,
    )


def load_precoded_config(batch: QCBatch | None) -> dict[str, PrecodedConfig]:
    """Read the batch coding lists (also accepts the first format: a plain list of captions)."""
    if batch is None or not batch.precoded_options:
        return {}
    try:
        data = json.loads(batch.precoded_options)
    except ValueError:
        return {}
    configs: dict[str, PrecodedConfig] = {}
    for column, value in data.items():
        if isinstance(value, list):
            configs[str(column)] = PrecodedConfig(
                closed_column=None,
                options=[PrecodedOption(id=0, caption=str(c)) for c in value],
            )
        elif isinstance(value, dict):
            configs[str(column)] = PrecodedConfig(
                closed_column=value.get("closed_column"),
                max_responses=max(1, int(value.get("max_responses") or 1)),
                options=[
                    PrecodedOption(id=int(o["id"]), caption=str(o["caption"]))
                    for o in value.get("options", [])
                    if isinstance(o, dict) and "id" in o
                ],
            )
    return configs


def _codes(item: QCItem) -> list[int]:
    try:
        return [int(c) for c in json.loads(item.precoded_code_ids or "[]")]
    except (ValueError, TypeError):
        return []


def _captions(ids: list[int], cfg: PrecodedConfig) -> str:
    by_id = {o.id: o.caption for o in cfg.options}
    return " ; ".join(by_id.get(i, f"modalité n°{i}") for i in ids) or "(aucune modalité codée)"


def recode_item(
    session: Session,
    gateway: AskiaGateway,
    item_id: int,
    new_ids: list[int],
    username: str,
) -> QCItem:
    """Replace the coded responses of a precoded answer directly in Askia."""
    now = utc_now()
    item = session.get(QCItem, item_id)
    if item is None:
        raise ValueError(f"Item {item_id} introuvable")
    if item.precoded_codes is None:
        raise RecodeNotAllowedError("Cette réponse n'appartient pas à une question précodée.")
    if (
        item.locked_by is not None
        and item.locked_by != username
        and item.locked_until is not None
        and item.locked_until > now
    ):
        raise PermissionError(f"Cette réponse est en cours de relecture par {item.locked_by}.")

    cfg = load_precoded_config(item.batch).get(item.question_shortcut)
    if cfg is None or not cfg.closed_column or not cfg.options or item.precoded_code_ids is None:
        raise RecodeNotAllowedError(
            "Ce lot a été extrait avant la rectification du codage : relancez une extraction."
        )
    if is_gateway_read_only_for(gateway, item.survey_id):
        raise RecodeNotAllowedError(
            f"L'étude #{item.survey_id} est en lecture seule : le codage ne peut pas être modifié."
        )

    chosen = list(dict.fromkeys(int(i) for i in new_ids))
    allowed = {o.id for o in cfg.options}
    if not chosen:
        raise RecodeNotAllowedError("Choisissez au moins une modalité.")
    if any(i not in allowed for i in chosen):
        raise RecodeNotAllowedError("Modalité inconnue pour cette question.")
    if len(chosen) > cfg.max_responses:
        raise RecodeNotAllowedError(
            f"Cette question accepte au maximum {cfg.max_responses} modalité(s)."
        )
    # Keep the questionnaire order, as Askia does
    order = {o.id: n for n, o in enumerate(cfg.options)}
    chosen.sort(key=lambda i: order[i])

    previous = _codes(item)
    if chosen == previous:
        raise RecodeNotAllowedError("Le codage choisi est identique au codage actuel.")

    outcome = gateway.replace_closed_codes(
        AskiaRecodeRequest(
            survey_id=item.survey_id,
            target_table=item.target_table,
            interview_id=item.interview_id,
            closed_column=cfg.closed_column,
            expected_ids=previous,
            new_ids=chosen,
        )
    )
    if not outcome.success:
        if outcome.current_ids or "modifié" in (outcome.error_message or ""):
            # Show the reviewer what Askia holds now, then let them decide again
            item.precoded_code_ids = json.dumps(outcome.current_ids)
            item.precoded_codes = _captions(outcome.current_ids, cfg)
            session.commit()
        raise RecodeConflictError(outcome.error_message or "Codage non modifié dans Askia.")

    previous_captions = item.precoded_codes
    session.add(
        QCRecodeHistory(
            item_id=item.item_id,
            survey_id=item.survey_id,
            target_table=item.target_table,
            interview_id=item.interview_id,
            closed_column=cfg.closed_column,
            previous_ids=json.dumps(previous),
            new_ids=json.dumps(chosen),
            previous_captions=previous_captions,
            new_captions=_captions(chosen, cfg),
            applied_by=username,
            applied_at=now,
        )
    )
    if item.precoded_original_codes is None:
        item.precoded_original_codes = previous_captions
    item.precoded_code_ids = json.dumps(chosen)
    item.precoded_codes = _captions(chosen, cfg)
    session.commit()
    session.refresh(item)
    logger.info(
        "precoded_answer_recoded",
        item_id=item.item_id,
        survey_id=item.survey_id,
        interview_id=item.interview_id,
        applied_by=username,
    )
    return item

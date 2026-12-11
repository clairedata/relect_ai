"""Reversible masking of personal data (phones, emails) before any text leaves for an external LLM.

Each text gets its own token mapping (e.g. ``[TEL_1]`` -> ``06 12 34 56 78``). The LLM only ever
sees the tokens; the original values are restored in the proposals it returns, so a correction
can never overwrite a real phone number or email in Askia with a placeholder.
"""

import re
from dataclasses import dataclass, field

from app.ai.prompts import (
    InterviewAnswerEntry,
    InterviewCoherencePromptItem,
    VerbatimPromptItem,
)

FICHE_LABEL_PREFIX = "[Fiche]"

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
# French phone numbers: 0X XX XX XX XX / +33 X XX XX XX XX / 0033..., with optional separators
_PHONE_RE = re.compile(r"(?<!\d)(?:(?:\+|00)33[\s.\-]?|0)[1-9](?:[\s.\-]?\d{2}){4}(?!\d)")


@dataclass(slots=True)
class MaskedText:
    text: str
    mapping: dict[str, str] = field(default_factory=dict)

    def restore(self, value: str | None) -> str | None:
        return unmask_text(value, self.mapping)


def mask_text(text: str, mapping: dict[str, str] | None = None) -> MaskedText:
    """Replace emails and phone numbers with stable tokens; reuse ``mapping`` across fields."""
    mapping = {} if mapping is None else mapping
    reverse = {v: k for k, v in mapping.items()}

    def _sub(kind: str):
        def _replace(match: re.Match[str]) -> str:
            value = match.group(0)
            token = reverse.get(value)
            if token is None:
                count = sum(1 for k in mapping if k.startswith(f"[{kind}_")) + 1
                token = f"[{kind}_{count}]"
                mapping[token] = value
                reverse[value] = token
            return token

        return _replace

    masked = _EMAIL_RE.sub(_sub("EMAIL"), text or "")
    masked = _PHONE_RE.sub(_sub("TEL"), masked)
    return MaskedText(text=masked, mapping=mapping)


def unmask_text(value: str | None, mapping: dict[str, str]) -> str | None:
    if value is None or not mapping:
        return value
    for token, original in mapping.items():
        value = value.replace(token, original)
    return value


def is_fiche_label(question_label: str | None) -> bool:
    """Contact-sheet (ListsFields) columns hold personal data and are never sent to the LLM."""
    return (question_label or "").lstrip().startswith(FICHE_LABEL_PREFIX)


class PrivacyGuardProvider:
    """LLMProvider wrapper masking personal data on the way out and restoring it on the way back."""

    def __init__(self, inner) -> None:
        self.inner = inner

    async def analyze_batch(
        self,
        question_shortcut: str,
        question_label: str,
        items: list[VerbatimPromptItem],
        custom_prompt: str | None = None,
    ):
        masks: dict[int, MaskedText] = {}
        masked_items: list[VerbatimPromptItem] = []
        for it in items:
            m = mask_text(it.raw_text)
            masks[it.item_id] = m
            masked_items.append(
                VerbatimPromptItem(
                    item_id=it.item_id,
                    raw_text=m.text,
                    max_length=it.max_length,
                    coded_answer=it.coded_answer,
                    precoded_options=it.precoded_options,
                )
            )
        kwargs = {"custom_prompt": custom_prompt} if custom_prompt else {}
        response = await self.inner.analyze_batch(
            question_shortcut=question_shortcut,
            question_label=question_label,
            items=masked_items,
            **kwargs,
        )
        for res in response.results:
            m = masks.get(res.item_id)
            if m is not None:
                res.proposed_text = m.restore(res.proposed_text)
        return response

    async def analyze_interview_coherence_batch(
        self, interviews: list[InterviewCoherencePromptItem], custom_prompt: str | None = None
    ):
        mappings: dict[int, dict[str, str]] = {}
        masked_interviews: list[InterviewCoherencePromptItem] = []
        for iv in interviews:
            mapping: dict[str, str] = {}
            answers = [
                InterviewAnswerEntry(
                    question=a.question,
                    text=mask_text(a.text, mapping).text,
                    ai_status=a.ai_status,
                    coded_answer=a.coded_answer,
                )
                for a in iv.answers
            ]
            mappings[iv.interview_id] = mapping
            masked_interviews.append(
                InterviewCoherencePromptItem(interview_id=iv.interview_id, answers=answers)
            )
        kwargs = {"custom_prompt": custom_prompt} if custom_prompt else {}
        response = await self.inner.analyze_interview_coherence_batch(masked_interviews, **kwargs)
        for res in response.results:
            mapping = mappings.get(res.interview_id, {})
            for fix in res.cell_fixes:
                fix.proposed_text = unmask_text(fix.proposed_text, mapping) or ""
        return response

    async def apply_global_instruction(self, instruction: str, items: list[dict]):
        mappings: dict[int, dict[str, str]] = {}
        masked_items: list[dict] = []
        for it in items:
            mapping: dict[str, str] = {}
            copy = dict(it)
            for key in ("raw_text", "text"):
                if isinstance(copy.get(key), str):
                    copy[key] = mask_text(copy[key], mapping).text
            mappings[int(it["item_id"])] = mapping
            masked_items.append(copy)
        response = await self.inner.apply_global_instruction(instruction, masked_items)
        for res in response.results:
            res.proposed_text = unmask_text(res.proposed_text, mappings.get(res.item_id, {}))
        return response

"""Permanent/operator instructions must also bind the cross-question coherence pass."""

import asyncio

from app.ai.privacy import PrivacyGuardProvider
from app.ai.prompts import (
    InterviewAnswerEntry,
    InterviewCoherencePromptItem,
    build_interview_coherence_prompt,
)
from app.ai.providers import InterviewCoherenceBatchResponse

RULE = "Toujours terminer chaque réponse ouverte par // CT"


def _interviews():
    return [
        InterviewCoherencePromptItem(
            interview_id=1,
            answers=[
                InterviewAnswerEntry(question="Q1", text="PROFESSEUR // CT", ai_status="CLEAN"),
                InterviewAnswerEntry(question="Q2", text="tel 0612345678", ai_status="CLEAN"),
            ],
        )
    ]


def test_coherence_prompt_carries_instructions():
    prompt = build_interview_coherence_prompt(_interviews(), custom_prompt=RULE)
    assert RULE in prompt
    assert "Ne propose jamais de correction qui défait" in prompt
    assert RULE not in build_interview_coherence_prompt(_interviews())


def test_privacy_guard_forwards_instructions_to_coherence():
    seen: dict = {}

    class Inner:
        async def analyze_interview_coherence_batch(self, interviews, custom_prompt=None):
            seen["custom_prompt"] = custom_prompt
            seen["texts"] = [a.text for a in interviews[0].answers]
            return InterviewCoherenceBatchResponse(results=[])

    asyncio.run(
        PrivacyGuardProvider(Inner()).analyze_interview_coherence_batch(
            _interviews(), custom_prompt=RULE
        )
    )
    assert seen["custom_prompt"] == RULE
    assert "0612345678" not in seen["texts"][1]  # still masked

"""The options-scoping call loop: one retry, the usage of every attempt kept."""

from __future__ import annotations

from policy_atlas.core.openai_client import AnswerCutOff
from policy_atlas.core.usage import TokenUsage, UsageResult
from policy_atlas.options_scoping.model_calls import call_with_retry


def test_the_usage_of_a_cut_off_attempt_is_kept() -> None:
    spent = TokenUsage(prompt=100, completion=4000, total=4100)
    answered = TokenUsage(prompt=100, completion=50, total=150)
    attempts: list[Exception | UsageResult[str]] = [
        AnswerCutOff("test", spent),
        ("an answer", answered),
    ]

    def call() -> UsageResult[str]:
        attempt = attempts.pop(0)
        if isinstance(attempt, Exception):
            raise attempt
        return attempt

    outcome = call_with_retry("test", call, lambda answer: answer, event="test")

    assert outcome.value == "an answer"
    assert outcome.usages == [spent, answered]

"""Ranking, the grounding judge and theme grouping send their output cap, and an
answer that ends at it fails as a cut answer, logged at the cap once and not sent again."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from structlog.testing import capture_logs

from policy_atlas.core.openai_client import AnswerCutOff
from policy_atlas.evidence_search.corpus.ranking import (
    RERANK_MAX_OUTPUT_TOKENS,
    OpenAIRankingBackend,
)
from policy_atlas.evidence_search.corpus.theme_grouping import (
    THEME_GROUPING_MAX_OUTPUT_TOKENS,
    GroupingDoc,
    OpenAIThemeGroupingBackend,
)
from policy_atlas.evidence_search.synthesis.grounding_judge import (
    JUDGE_MAX_OUTPUT_TOKENS,
    OpenAIGroundingJudgeBackend,
)
from tests.helpers import FakeResponsesClient, cut_off_response

_KEY = "test-key-not-real"
_DOCS: list[GroupingDoc] = [{"id": "d1", "title": "Housing First", "abstract": None}]


def _rank(client: FakeResponsesClient) -> Any:
    backend = OpenAIRankingBackend(api_key=_KEY)
    backend._client = client  # type: ignore[assignment]
    return backend.rank(_DOCS, intent="What reduces rough sleeping?")


def _judge(client: FakeResponsesClient) -> Any:
    backend = OpenAIGroundingJudgeBackend(api_key=_KEY)
    backend._client = client  # type: ignore[assignment]
    return backend.judge_block({"claims": [], "chunks": [], "section_prose": "P."})


def _discover(client: FakeResponsesClient) -> Any:
    backend = OpenAIThemeGroupingBackend(api_key=_KEY)
    backend._client = client  # type: ignore[assignment]
    return backend.discover(_DOCS, intent="I", min_themes=2, max_themes=5)


def _assign(client: FakeResponsesClient) -> Any:
    backend = OpenAIThemeGroupingBackend(api_key=_KEY)
    backend._client = client  # type: ignore[assignment]
    return backend.assign(_DOCS, themes=[{"name": "Housing", "description": "Housing."}])


@pytest.mark.parametrize(
    ("call", "cap"),
    [
        (_rank, RERANK_MAX_OUTPUT_TOKENS),
        (_judge, JUDGE_MAX_OUTPUT_TOKENS),
        (_discover, THEME_GROUPING_MAX_OUTPUT_TOKENS),
        (_assign, THEME_GROUPING_MAX_OUTPUT_TOKENS),
    ],
    ids=["ranking", "grounding_judge", "theme_discover", "theme_assign"],
)
def test_an_answer_at_the_cap_fails_as_a_cut_answer_logged_once_and_not_sent_again(
    call: Callable[[FakeResponsesClient], Any], cap: int
) -> None:
    client = FakeResponsesClient(cut_off_response('{"partial'))

    with capture_logs() as logs, pytest.raises(AnswerCutOff):
        call(client)

    assert [request["max_output_tokens"] for request in client.calls] == [cap]
    assert [entry["event"] for entry in logs].count("model_call.at_cap") == 1

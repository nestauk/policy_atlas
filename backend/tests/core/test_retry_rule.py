"""The one retry rule for model calls: how often a call is sent, and how long it waits.

The "at most three times" tests cover the call-level layers (the retry layer,
``call_with_retry``, the per-item retries). The runner's second try of a whole
step after a timeout is a separate rule and is not counted here.
"""

from __future__ import annotations

import threading
import uuid
from typing import Any

import httpx
import openai
import pytest
from sqlalchemy.engine import Engine

from policy_atlas.core import tracing
from policy_atlas.core.schema import event_log
from policy_atlas.evidence_search.assess import classify as classify_module
from policy_atlas.evidence_search.corpus.theme_grouping import StubThemeGroupingBackend
from policy_atlas.options_scoping.model_calls import call_with_retry
from policy_atlas.runtime.runner import RunnerBackends, run_plan
from tests.runtime.test_runner import RecordingIO, _base_plan, _cleanup, _seed_task

_REQUEST = httpx.Request("POST", "https://provider.test/v1/responses")


def _timeout() -> openai.APITimeoutError:
    return openai.APITimeoutError(request=_REQUEST)


def _throttle() -> openai.RateLimitError:
    response = httpx.Response(429, request=_REQUEST)
    return openai.RateLimitError("rate limited", response=response, body=None)


class _Provider:
    """Counts the requests sent and raises the given error for each."""

    def __init__(self, error: Any) -> None:
        self._error = error
        self.requests = 0
        self._lock = threading.Lock()

    def __call__(self) -> Any:
        with self._lock:
            self.requests += 1
        raise self._error()


def _traced(
    provider: _Provider, *, step: str = "first_read", waits: list[float] | None = None
) -> Any:
    return tracing.traced_attempts(
        None,
        name="test:call",
        step=step,
        call=provider,
        sleep=(waits if waits is not None else []).append,
    )


def test_a_timed_out_call_is_sent_at_most_three_times_by_the_call_level_layers() -> None:
    provider = _Provider(_timeout)

    outcome = call_with_retry(
        "test", lambda: _traced(provider), lambda answer: answer, event="test"
    )

    assert outcome.value is None
    assert provider.requests == 3


def test_a_timed_out_classification_is_sent_at_most_three_times_per_document_in_one_step() -> None:
    class _TimingOut:
        mode = "stub"

        def __init__(self) -> None:
            self.provider = _Provider(_timeout)

        def classify(self, payload: Any) -> Any:
            return _traced(self.provider, step="classify_document")

    backend = _TimingOut()
    docs = [
        classify_module._ClassifyDoc(
            tss_id=uuid.uuid4(), source_snapshot_id=uuid.uuid4(), metadata={}, payload=None  # type: ignore[arg-type]
        )
    ]

    _results, errors, retries, _usage = classify_module._run_classification_calls(
        docs, classification_backend=backend
    )

    assert isinstance(errors[0], openai.APITimeoutError)
    assert retries == 0
    assert backend.provider.requests == 3


def test_a_throttled_call_waits_growing_random_times_for_90_seconds_then_fails() -> None:
    def throttled_call() -> list[float]:
        waits: list[float] = []
        with pytest.raises(tracing.Throttled):
            _traced(_Provider(_throttle), waits=waits)
        return waits

    runs: list[list[float]] = []
    threads = [threading.Thread(target=lambda: runs.append(throttled_call())) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    for waits in runs:
        assert sum(waits) == pytest.approx(tracing.THROTTLE_BUDGET_S)
        # Each wait is drawn under a ceiling that doubles (2, 4, 8, ... 30 s);
        # the last is cut to what is left of the budget.
        for n, wait in enumerate(waits[:-1]):
            assert 0 <= wait <= min(tracing.THROTTLE_WAIT_S * 2**n, tracing.THROTTLE_WAIT_CAP_S)
    # Two calls throttled together do not come back together.
    assert runs[0] != runs[1]


def test_a_throttle_obeys_retry_after_up_to_30_seconds() -> None:
    response = httpx.Response(429, headers={"retry-after": "45"}, request=_REQUEST)
    waits: list[float] = []
    with pytest.raises(tracing.Throttled):
        _traced(
            _Provider(lambda: openai.RateLimitError("slow down", response=response, body=None)),
            waits=waits,
        )
    assert waits == [30.0, 30.0, 30.0]


def test_a_step_whose_requests_time_out_sooner_still_gets_90_seconds_of_throttle_waits() -> None:
    waits: list[float] = []
    with pytest.raises(tracing.Throttled):
        # classify_document's timeout_s is 60 s: the limit of one request, not of the step.
        _traced(_Provider(_throttle), step="classify_document", waits=waits)
    assert sum(waits) == pytest.approx(tracing.THROTTLE_BUDGET_S)


def test_a_person_waiting_gets_the_short_budget() -> None:
    waits: list[float] = []
    with tracing.person_waiting(), pytest.raises(tracing.Throttled):
        _traced(_Provider(_throttle), waits=waits)
    assert sum(waits) == pytest.approx(tracing.WAITING_BUDGET_S)


@pytest.mark.parametrize(
    "body",
    [
        {"code": "rate_limit_exceeded", "message": "Rate limit reached"},
        {"type": "error", "code": "throttling_exception", "message": "Too many tokens"},
    ],
    ids=["error-event", "failed-response"],
)
def test_a_throttle_inside_a_stream_is_retried_as_a_throttle(body: dict[str, str]) -> None:
    errors = [openai.APIError("OpenAI answer failed", _REQUEST, body=body)]
    calls = {"n": 0}

    def call() -> str:
        calls["n"] += 1
        if errors:
            raise errors.pop(0)
        return "ok"

    waits: list[float] = []
    result = tracing.traced_attempts(
        None, name="test:stream", step="first_read", call=call, sleep=waits.append
    )

    assert result == "ok"
    assert calls["n"] == 2
    assert 0 <= waits[0] <= tracing.THROTTLE_WAIT_S


class _ThrottledThemes(StubThemeGroupingBackend):
    """Theme discovery that the provider keeps refusing for its rate limit."""

    discovered = 0

    def discover(self, *args: Any, **kwargs: Any) -> Any:
        type(self).discovered += 1
        raise tracing.Throttled(name="characterise:discover", waited_s=90.0)


def test_the_runner_does_not_run_a_step_again_for_a_throttle(engine: Engine) -> None:
    task_id: uuid.UUID | None = None
    _ThrottledThemes.discovered = 0
    try:
        task_id, scope_id = _seed_task(engine)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=_base_plan(
                search_effort="standard",
                analysis_depth="standard",
                components=["screen_full", "characterise", "select"],
                grouping_facets=None,
            ),
            plan_id=uuid.uuid4(),
            plan_version=1,
            backends=RunnerBackends(search_backends=[], theme_grouping=_ThrottledThemes()),
            io=RecordingIO(),
        )

        characterise = [step for step in outcome.steps if step.component == "characterise"]
        assert [step.status for step in characterise] == ["failed"]
        assert characterise[0].retried is False
        assert _ThrottledThemes.discovered == 1
        with engine.connect() as conn:
            failed = conn.execute(
                event_log.select()
                .where(event_log.c.task_id == task_id)
                .where(event_log.c.run_id == characterise[0].run_id)
                .where(event_log.c.event_type == "component.failed")
            ).one()
        assert failed.payload["reason"] == "throttled"
    finally:
        _cleanup(engine, task_id)

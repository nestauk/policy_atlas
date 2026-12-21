"""Three abstract screens at once draw from one shared limit of their model tier."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from policy_atlas.core import limits, liveness, tracing
from policy_atlas.core.usage import UsageResult
from policy_atlas.evidence_search.assess.screen import _run_stage1_calls, _Stage1Doc
from policy_atlas.evidence_search.assess.screen_prompt import ScreenEnvelopePayload, ScreenRepWire
from policy_atlas.evidence_search.assess.screening_backend import StubScreeningBackend

_WAIT_S = 120.0
_PLACES = 4


class _HeldScreening:
    """The stub screen, each call sent through the retry layer and held until ``go``."""

    def __init__(self) -> None:
        self.go = threading.Event()
        self.in_flight = 0
        self.most = 0
        self._lock = threading.Condition()

    def screen_envelope(
        self, payload: ScreenEnvelopePayload, *, rep_index: int = 0
    ) -> UsageResult[ScreenRepWire]:
        def call() -> UsageResult[ScreenRepWire]:
            with self._lock:
                self.in_flight += 1
                self.most = max(self.most, self.in_flight)
                self._lock.notify_all()
            try:
                assert self.go.wait(_WAIT_S)
            finally:
                with self._lock:
                    self.in_flight -= 1
            return StubScreeningBackend().screen_envelope(payload, rep_index=rep_index)

        return tracing.traced_attempts(None, name="screen", step="screen_abstract", call=call)


def _doc(title: str) -> _Stage1Doc:
    metadata: dict[str, Any] = {"abstract": "Text."}
    return _Stage1Doc(
        tss_id=uuid.uuid4(),
        source_snapshot_id=uuid.uuid4(),
        metadata=metadata,
        basis="title_abstract",
        payload=ScreenEnvelopePayload(
            tss_id=title,
            title=title,
            abstract="Text.",
            abstract_source=None,
            intent="Test",
            metadata=metadata,
        ),
    )


@pytest.fixture
def fast_limit(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setitem(limits.WIDEST_CALL_SITE, "fast", 1)
    # This process alone: an earlier test can leave a count of live processes that
    # would cut the process's share below the limit.
    before = limits.live_workers()
    limits.refresh(1)
    limits.install(limits.Limits(fast_calls=_PLACES))
    yield
    limits.install(limits.Limits())
    limits.refresh(before)


@pytest.mark.usefixtures("fast_limit")
def test_three_abstract_screens_at_once_stay_within_the_tiers_share() -> None:
    backend = _HeldScreening()
    docs_per_run = 6
    threads = []
    for run in range(3):

        def screen(run: int = run) -> None:
            with liveness.task_liveness(uuid.uuid4()):
                _run_stage1_calls(
                    [_doc(f"{run}-{i}") for i in range(docs_per_run)],
                    screening_backend=backend,  # type: ignore[arg-type]
                )

        threads.append(threading.Thread(target=screen, daemon=True))
    for thread in threads:
        thread.start()
    limiter = limits.model_limiter("fast")
    assert limiter is not None
    calls = 3 * docs_per_run  # the first read of each abstract
    # The limiter does not notify when a call joins its queue, so look again often.
    deadline = time.monotonic() + _WAIT_S
    with limiter._cv:
        while sum(len(q) for q in limiter._waiting.values()) != calls - _PLACES:
            assert time.monotonic() < deadline, "the calls over the share never queued"
            limiter._cv.wait(0.05)
    with backend._lock:
        assert backend._lock.wait_for(lambda: backend.in_flight == _PLACES, _WAIT_S)
    backend.go.set()
    for thread in threads:
        thread.join(_WAIT_S)
    assert backend.most == _PLACES

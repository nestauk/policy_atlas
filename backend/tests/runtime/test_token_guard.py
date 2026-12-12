"""The day's token guard: above the set share of the cap no new run is claimed,
the waiting run says why, and runs already going are not touched. A stale
figure opens the guard."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import delete, text, update
from sqlalchemy.engine import Engine

from policy_atlas.api import run_queue
from policy_atlas.core import limits
from policy_atlas.core.schema import capability_run, token_day
from tests.runtime.test_worker import _queue, _row, _worker, quiet_queue

__all__ = ["quiet_queue"]

_CAP = 1_000_000


@pytest.fixture
def capped(engine: Engine) -> Iterator[None]:
    limits.install(limits.Limits(token_day_cap=_CAP, token_day_share=0.85))
    yield
    limits.install(limits.Limits())
    with engine.begin() as conn:
        conn.execute(delete(token_day))


def _today(engine: Engine, tokens: int, *, age_s: float = 60.0) -> None:
    with engine.begin() as conn:
        conn.execute(delete(token_day))
        conn.execute(
            text(
                "INSERT INTO token_day (day, weighted_tokens, read_at) VALUES "
                "((now() AT TIME ZONE 'UTC')::date, :tokens, "
                "now() - make_interval(secs => :age))"
            ),
            {"tokens": tokens, "age": age_s},
        )


def _reason(engine: Engine) -> str | None:
    with engine.connect() as conn:
        return run_queue.waiting_reason(conn, status="queued", stop_reason=None)


@pytest.mark.usefixtures("capped")
def test_above_the_share_a_start_stays_queued_with_the_reason_and_a_running_run_is_untouched(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    made = _worker(engine)
    try:
        running = _queue(engine, quiet_queue)
        claim = made.claim()
        assert claim is not None and claim.capability_run_id == running
        _today(engine, int(_CAP * 0.9))
        waiting = _queue(engine, quiet_queue)

        assert made.claim() is None
        assert _row(engine, waiting)["status"] == "queued"
        assert _reason(engine) == "token_limit"
        assert _row(engine, running)["status"] == "running"
    finally:
        made.stop()


@pytest.mark.usefixtures("capped")
@pytest.mark.parametrize(
    "payload", [{"v": 1, "resume": True}, {"v": 1, "continuation": {}}], ids=["deploy", "check_in"]
)
def test_above_the_share_a_run_that_goes_on_is_claimed_and_a_new_start_is_not(
    engine: Engine, quiet_queue: list[uuid.UUID], payload: dict[str, object]
) -> None:
    made = _worker(engine)
    try:
        going_on = _queue(engine, quiet_queue)
        assert made.claim() is not None
        # Handed back by a deploy, or queued again by a check-in answer.
        with engine.begin() as conn:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == going_on)
                .values(status="queued", queue_payload=payload)
            )
        _today(engine, int(_CAP * 0.9))
        new_start = _queue(engine, quiet_queue)

        claim = made.claim()
        assert claim is not None and claim.capability_run_id == going_on
        assert made.claim() is None
        assert _row(engine, new_start)["status"] == "queued"
    finally:
        made.stop()


@pytest.mark.usefixtures("capped")
def test_a_figure_older_than_twenty_minutes_opens_the_guard(
    engine: Engine, quiet_queue: list[uuid.UUID]
) -> None:
    made = _worker(engine)
    try:
        _today(engine, int(_CAP * 0.9), age_s=21 * 60)
        waiting = _queue(engine, quiet_queue)
        assert _reason(engine) != "token_limit"
        claim = made.claim()
        assert claim is not None and claim.capability_run_id == waiting
    finally:
        made.stop()


@pytest.mark.usefixtures("capped")
@pytest.mark.parametrize("tokens", [None, int(_CAP * 0.85)])
def test_no_row_for_today_or_use_at_the_share_lets_a_run_start(
    engine: Engine, quiet_queue: list[uuid.UUID], tokens: int | None
) -> None:
    made = _worker(engine)
    try:
        if tokens is not None:
            _today(engine, tokens)
        waiting = _queue(engine, quiet_queue)
        claim = made.claim()
        assert claim is not None and claim.capability_run_id == waiting
    finally:
        made.stop()

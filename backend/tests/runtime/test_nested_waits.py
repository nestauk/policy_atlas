"""A wait for a model place nested in another wait never deadlocks.

Each nesting the code has is filled at a limit of one, with two tasks, and
every caller must finish:

- a call waits for a model place while its thread holds a process slot
  (classify or first-read slots);
- a child walk on a shared walk pool waits for a place while its parent walk
  waits for it (the parent holds no place while it waits);
- a model request made inside a call that already holds a place.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Iterator
from functools import partial
from typing import Any

import pytest

from policy_atlas.core import limits, liveness, tracing
from policy_atlas.core.model_routes import route
from policy_atlas.core.openai_client import _create
from policy_atlas.runtime import walk_pool

_WAIT_S = 30.0


@pytest.fixture
def at_one(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Every shared limit at one place."""
    monkeypatch.setitem(limits.WIDEST_CALL_SITE, "fast", 1)
    limits.install(
        limits.Limits(read_slots=1, classify_slots=1, option_search_width=1, fast_calls=1)
    )
    yield
    limits.install(limits.Limits())


def _call() -> str:
    return tracing.traced_attempts(None, name="t", step="screen_abstract", call=lambda: "ok")


def _all_finish(work: list[Callable[[], Any]]) -> None:
    done: list[bool] = []

    def run(fn: Callable[[], Any]) -> None:
        fn()
        done.append(True)

    threads = [threading.Thread(target=run, args=(fn,), daemon=True) for fn in work]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(_WAIT_S)
    assert len(done) == len(work)


@pytest.mark.usefixtures("at_one")
@pytest.mark.parametrize("kind", ["classify", "read"])
def test_calls_waiting_for_a_place_inside_a_process_slot_all_finish(kind: Any) -> None:
    def in_slot(task: uuid.UUID) -> None:
        with liveness.task_liveness(task), limits.slots(kind):
            _call()

    tasks = [uuid.uuid4(), uuid.uuid4()]
    _all_finish([partial(in_slot, task) for task in tasks for _ in range(3)])


@pytest.mark.usefixtures("at_one")
def test_child_walks_on_the_shared_pool_finish_while_their_parent_waits() -> None:
    pool = walk_pool.option_search_pool()

    def parent(task: uuid.UUID) -> None:
        with liveness.task_liveness(task):
            _call()
            children = [
                tracing.submit_with_context(pool, lambda: (_call(), _call())) for _ in range(3)
            ]
            for child in children:
                child.result(_WAIT_S)
            _call()

    tasks = [uuid.uuid4(), uuid.uuid4()]
    _all_finish([partial(parent, task) for task in tasks])


@pytest.mark.usefixtures("at_one")
def test_a_request_made_inside_a_call_that_holds_a_place_does_not_wait_for_another() -> None:
    class _Client:
        class responses:  # noqa: N801 - the SDK's attribute name
            create = staticmethod(lambda **_: "answer")

    model = route().tiers["fast"]

    def call() -> Any:
        return _create(_Client, model=model, input="x"), _call()

    _all_finish(
        [lambda: tracing.traced_attempts(None, name="t", step="screen_abstract", call=call)]
    )


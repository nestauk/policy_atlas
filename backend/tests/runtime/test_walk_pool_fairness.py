"""The three walk pools share their places fairly between tasks.

Each child walk is a stub that holds its place until the test releases it, so
the test decides when a place frees and reads the order walks started in; no
test measures wall time.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Iterator

import pytest

from policy_atlas.core import limits, liveness, tracing
from policy_atlas.runtime import walk_pool

_WAIT_S = 10.0

_POOLS: dict[str, tuple[str, Callable[[], walk_pool.WalkPool]]] = {
    "option-search": ("option_search_width", walk_pool.option_search_pool),
    "toc-item": ("toc_item_width", walk_pool.toc_item_pool),
    "assess": ("assess_width", walk_pool.assess_pool),
}


class _Walks:
    """Child walks of named tasks on one pool; each runs until released, starts are logged."""

    def __init__(self, pool: walk_pool.WalkPool) -> None:
        self.pool = pool
        self.log: list[str] = []
        self._running: list[tuple[str, threading.Event]] = []
        self._cv = threading.Condition()
        self._ids: dict[str, uuid.UUID] = {}
        self._submitted = 0

    def submit(self, name: str) -> None:
        go = threading.Event()

        def walk() -> None:
            with self._cv:
                self.log.append(name)
                self._running.append((name, go))
                self._cv.notify_all()
            assert go.wait(_WAIT_S)

        self._submitted += 1
        with liveness.task_liveness(self._ids.setdefault(name, uuid.uuid4())):
            tracing.submit_with_context(self.pool, walk)

    def wait_started(self, count: int) -> None:
        with self._cv:
            assert self._cv.wait_for(lambda: len(self.log) >= count, _WAIT_S), self.log

    def wait_queued(self, count: int) -> None:
        places = self.pool._places
        with places._cv:
            assert places._cv.wait_for(
                lambda: sum(len(q) for q in places._waiting.values()) >= count, _WAIT_S
            )

    def held(self, name: str) -> int:
        with self._cv:
            return sum(1 for running, _ in self._running if running == name)

    def release(self, name: str) -> None:
        with self._cv:
            index = next(i for i, (running, _) in enumerate(self._running) if running == name)
            _, go = self._running.pop(index)
        go.set()

    def finish(self) -> None:
        """Release every walk, including those that start only as places free."""
        while True:
            with self._cv:
                assert self._cv.wait_for(
                    lambda: self._running or len(self.log) == self._submitted, _WAIT_S
                )
                running, self._running = self._running, []
            if not running:
                return
            for _, go in running:
                go.set()


@pytest.fixture(params=sorted(_POOLS))
def walks(request: pytest.FixtureRequest) -> Iterator[Callable[[int], _Walks]]:
    """Walks on one of the three pools, at a width the test chooses."""
    setting, pool = _POOLS[request.param]
    made: list[_Walks] = []

    def at_width(width: int) -> _Walks:
        limits.install(limits.Limits(**{setting: width}))
        made.append(_Walks(pool()))
        return made[-1]

    yield at_width
    for each in made:
        each.finish()
    limits.install(limits.Limits())


def test_a_second_task_gets_its_share_of_places_while_the_first_still_has_walks_waiting(
    walks: Callable[[int], _Walks],
) -> None:
    width = 4
    pool = walks(width)
    for _ in range(width * 3):
        pool.submit("first")
    pool.wait_started(width)
    pool.wait_queued(width * 2)
    for _ in range(width * 2):
        pool.submit("second")
    pool.wait_queued(width * 4)
    # The first task's walks end one by one.
    for ended in range(1, width + 1):
        pool.release("first")
        pool.wait_started(width + ended)
    assert pool.held("second") >= width // 2, pool.log


def test_with_more_tasks_than_places_none_waits_behind_two_turns_of_another(
    walks: Callable[[int], _Walks],
) -> None:
    width = 4
    names = [f"t{i}" for i in range(6)]
    pool = walks(width)
    for _ in range(width):
        pool.submit(names[0])
    pool.wait_started(width)
    for name in names:
        for _ in range(3):
            pool.submit(name)
    pool.wait_queued(18)
    order: list[str] = []
    while len(order) < 18:
        holder = next(name for name in pool.log if pool.held(name))
        pool.release(holder)
        pool.wait_started(width + len(order) + 1)
        order.append(pool.log[-1])
    for name in names:
        seen: dict[str, int] = {}
        for started in order:
            if started == name:
                break
            seen[started] = seen.get(started, 0) + 1
        assert max(seen.values(), default=0) < 2, (name, order)

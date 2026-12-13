"""The shared model-call limit: each process's share, the fair order between tasks,
and every model request holding a place of its tier.

Callers are threads that block on events, so each test controls when a place
frees and reads the order places were granted in; no test measures wall time.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import tomllib
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from policy_atlas.core import limits, liveness, tracing
from policy_atlas.core.model_routes import ROUTE_ENV, ROUTE_FILE, route
from policy_atlas.core.openai_client import _create

_WAIT_S = 10.0


class _Grants:
    """Callers of one limiter: each holds its place until released; grants are logged in order."""

    def __init__(self, limiter: limits.FairLimiter) -> None:
        self.limiter = limiter
        self.log: list[str | None] = []
        self._holding: dict[str | None, list[threading.Event]] = {}
        self._cv = threading.Condition()
        self.threads: list[threading.Thread] = []
        self._closing = False

    def call(self, task: str | None) -> None:
        """Start one caller of ``task``; it waits in line for a place."""
        release = threading.Event()

        def run() -> None:
            with self.limiter.slot(task):
                with self._cv:
                    self.log.append(task)
                    self._holding.setdefault(task, []).append(release)
                    if self._closing:
                        release.set()
                    self._cv.notify_all()
                assert release.wait(_WAIT_S)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.threads.append(thread)

    def wait_grants(self, count: int) -> None:
        with self._cv:
            assert self._cv.wait_for(lambda: len(self.log) >= count, _WAIT_S), self.log

    def release(self, task: str | None) -> None:
        """Free one place held by ``task``."""
        with self._cv:
            self._holding[task].pop(0).set()

    def held(self, task: str | None) -> int:
        with self._cv:
            return sum(not event.is_set() for event in self._holding.get(task, []))

    def release_all(self) -> None:
        with self._cv:
            self._closing = True
            for events in self._holding.values():
                for event in events:
                    event.set()


def _queued(grants: _Grants, waiting: int) -> None:
    """Wait until ``waiting`` callers stand in line (they are all started)."""
    limiter = grants.limiter
    with limiter._cv:
        assert limiter._cv.wait_for(
            lambda: sum(len(q) for q in limiter._waiting.values()) >= waiting, _WAIT_S
        )


@pytest.mark.parametrize("limit", [5, 4, 12])
@pytest.mark.parametrize("workers", [1, 2, 3, 5])
def test_each_process_takes_its_whole_share_of_the_limit(limit: int, workers: int) -> None:
    assert limits.share(limit, workers, widest=1) == max(1, limit // workers)


def test_a_share_is_never_below_the_widest_call_site_of_its_tier() -> None:
    assert limits.share(12, 5, widest=4) == 4


def test_a_refresh_after_a_worker_joins_resizes_the_share(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(limits.WIDEST_CALL_SITE, "fast", 1)
    limits.install(limits.Limits(fast_calls=12))
    try:
        limits.refresh(1)
        limiter = limits.model_limiter("fast")
        assert limiter is not None and limiter.places == 12
        limits.refresh(3)
        assert limiter.places == 4
    finally:
        limits.refresh(1)
        limits.install(limits.Limits())


def test_after_a_shrink_no_place_is_granted_until_calls_in_flight_fall_below_it() -> None:
    grants = _Grants(limits.FairLimiter(4))
    for _ in range(4):
        grants.call("a")
    grants.wait_grants(4)
    grants.call("a")
    _queued(grants, 1)
    grants.limiter.resize(2)
    grants.release("a")
    grants.release("a")
    limiter = grants.limiter
    with limiter._cv:
        assert limiter._cv.wait_for(lambda: limiter._in_flight == 2, _WAIT_S)
    assert len(grants.log) == 4
    grants.release("a")
    grants.wait_grants(5)
    grants.release_all()


@pytest.mark.parametrize(("tasks", "places"), [(2, 5), (3, 5)])
def test_with_no_more_tasks_than_places_each_task_reaches_its_share(
    tasks: int, places: int
) -> None:
    names = [f"t{i}" for i in range(tasks)]
    grants = _Grants(limits.FairLimiter(places))
    # The first task takes every place, then every task queues more calls.
    for _ in range(places):
        grants.call(names[0])
    grants.wait_grants(places)
    for name in names:
        for _ in range(places):
            grants.call(name)
    _queued(grants, places * tasks)
    floor = places // tasks
    # The first task gives back its places one by one.
    for given in range(1, places + 1):
        grants.release(names[0])
        grants.wait_grants(places + given)
    assert all(grants.held(name) >= floor for name in names), {n: grants.held(n) for n in names}
    grants.release_all()


def test_calls_of_no_task_first_in_the_turn_order_get_the_next_place() -> None:
    grants = _Grants(limits.FairLimiter(3))
    grants.call(None)
    grants.wait_grants(1)
    grants.call("a")
    grants.call("a")
    grants.wait_grants(3)
    grants.call(None)
    grants.call("a")
    _queued(grants, 2)
    grants.release(None)
    grants.wait_grants(4)
    assert grants.log[-1] is None
    grants.release_all()


def test_with_more_tasks_than_places_none_waits_behind_two_turns_of_another() -> None:
    names = [f"t{i}" for i in range(6)]
    grants = _Grants(limits.FairLimiter(4))
    for _ in range(4):
        grants.call(names[0])
    grants.wait_grants(4)
    for name in names:
        for _ in range(3):
            grants.call(name)
    _queued(grants, 18)
    order: list[str | None] = []
    while len(order) < 18:
        holder = next(name for name in grants.log if grants.held(name))
        grants.release(holder)
        grants.wait_grants(4 + len(order) + 1)
        order.append(grants.log[-1])
    for name in names:
        seen: dict[str | None, int] = {}
        for granted in order:
            if granted == name:
                break
            seen[granted] = seen.get(granted, 0) + 1
        assert max(seen.values(), default=0) < 2, (name, order)
    grants.release_all()


@pytest.fixture
def fast_limit(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[int], None]]:
    """Set a limit on the ``fast`` tier (with no floor from its widest call site)."""
    monkeypatch.setitem(limits.WIDEST_CALL_SITE, "fast", 1)

    def set_limit(places: int) -> None:
        limits.install(limits.Limits(fast_calls=places))

    yield set_limit
    limits.install(limits.Limits())


class _Gauge:
    """Counts calls in flight and keeps the highest count; each call waits for ``go``."""

    def __init__(self) -> None:
        self.go = threading.Event()
        self.now = 0
        self.most = 0
        self._lock = threading.Lock()
        self.entered = threading.Semaphore(0)

    def __call__(self, *_: Any, **__: Any) -> str:
        with self._lock:
            self.now += 1
            self.most = max(self.most, self.now)
        self.entered.release()
        assert self.go.wait(_WAIT_S)
        with self._lock:
            self.now -= 1
        return "ok"


def _run_all(targets: list[Callable[[], Any]]) -> None:
    threads = [threading.Thread(target=target, daemon=True) for target in targets]
    for thread in threads:
        thread.start()
    return_threads.extend(threads)


return_threads: list[threading.Thread] = []


def _line(waiting: int) -> None:
    """Wait until ``waiting`` calls stand in line for a ``fast`` place."""
    limiter = limits.model_limiter("fast")
    assert limiter is not None
    with limiter._cv:
        assert limiter._cv.wait_for(
            lambda: sum(len(q) for q in limiter._waiting.values()) >= waiting, _WAIT_S
        )


def _join() -> None:
    while return_threads:
        return_threads.pop().join(_WAIT_S)


def test_traced_calls_of_a_tier_stay_within_its_places(fast_limit: Callable[[int], None]) -> None:
    fast_limit(2)
    gauge = _Gauge()
    _run_all(
        [
            lambda: tracing.traced_attempts(None, name="t", step="screen_abstract", call=gauge)
            for _ in range(5)
        ]
    )
    for _ in range(2):
        assert gauge.entered.acquire(timeout=_WAIT_S)
    _line(3)
    gauge.go.set()
    _join()
    assert gauge.most == 2


def test_a_request_sent_outside_a_traced_call_takes_a_place_of_its_models_tier(
    fast_limit: Callable[[int], None],
) -> None:
    fast_limit(1)
    gauge = _Gauge()

    class _Client:
        class responses:  # noqa: N801 - the SDK's attribute name
            create = staticmethod(gauge)

    model = route().tiers["fast"]
    _run_all([lambda: _create(_Client, model=model, input="x") for _ in range(3)])
    assert gauge.entered.acquire(timeout=_WAIT_S)
    _line(2)
    gauge.go.set()
    _join()
    assert gauge.most == 1


def test_a_streamed_call_holds_its_place_until_the_stream_is_read(
    fast_limit: Callable[[int], None],
) -> None:
    fast_limit(1)
    gauge = _Gauge()
    read = tracing.with_model_place("screen_abstract", gauge)
    _run_all([read, read])
    assert gauge.entered.acquire(timeout=_WAIT_S)
    _line(1)
    gauge.go.set()
    _join()
    assert gauge.most == 1


def test_calls_are_counted_against_the_task_that_made_them(
    fast_limit: Callable[[int], None],
) -> None:
    fast_limit(1)
    seen: list[object] = []
    limiter = limits.model_limiter("fast")
    assert limiter is not None
    task_id = uuid.uuid4()

    def call() -> None:
        with limiter._cv:
            seen.extend(limiter._held)

    with liveness.task_liveness(task_id):
        tracing.traced_attempts(None, name="t", step="screen_abstract", call=call)
    assert seen == [task_id]


def test_every_route_step_counts_against_a_known_tier() -> None:
    steps = route().steps
    assert steps
    assert {route().tier_for(step) for step in steps} <= set(limits.TIERS)


#: Each tier's widest figure, the embedding pool's width and each fan-out's
#: width and tier, as a process on the route in ``POLICY_ATLAS_MODEL_ROUTE`` reads them.
_WIDTHS_ON_A_ROUTE = """
import json
from policy_atlas.core import limits
from policy_atlas.core.embeddings import AdaptivePool
from policy_atlas.core.model_routes import route
from policy_atlas.evidence_search.assess.classify import MAX_CONCURRENT_CLASSIFY
from policy_atlas.evidence_search.assess.screen import MAX_CONCURRENT_STAGE1, MAX_CONCURRENT_STAGE2
from policy_atlas.options_scoping.assess.limits import SCOPING_EXTRACT_MAX_CONCURRENT
from policy_atlas.options_scoping.baseline.ledger import LEDGER_WIDTH
from policy_atlas.options_scoping.constrain.constrain import CONSTRAIN_MAX_CONCURRENT
from policy_atlas.options_scoping.option_profile import option_profile
from policy_atlas.options_scoping.reads.limits import FIRST_READ_WIDTH
from policy_atlas.options_scoping.reads.write import JUDGE_WIDTH
from policy_atlas.theory_of_change.check.discover import DISCOVER_WORKERS
from policy_atlas.theory_of_change.check.figures import FIGURES_WORKERS
from policy_atlas.theory_of_change.check.judge import JUDGE_WORKERS
from policy_atlas.theory_of_change.check.selecting import PICK_WORKERS

fan_outs = {
    "classify_document": MAX_CONCURRENT_CLASSIFY,
    "screen_abstract": MAX_CONCURRENT_STAGE1,
    "screen_full": MAX_CONCURRENT_STAGE2,
    "extract_interventions": SCOPING_EXTRACT_MAX_CONCURRENT,
    "option_profile_place_sentences": option_profile.PLACE_SENTENCES_MAX_CONCURRENT,
    "measures_ledger_part": LEDGER_WIDTH,
    "longlist_constrain": CONSTRAIN_MAX_CONCURRENT,
    "judge_grounding": JUDGE_WIDTH,
    "synthesise_judge_summary": JUDGE_WIDTH,
    "first_read": FIRST_READ_WIDTH,
    "toc_discover": DISCOVER_WORKERS,
    "toc_figures": FIGURES_WORKERS,
    "toc_judge": JUDGE_WORKERS,
    "toc_pick": PICK_WORKERS,
}
print(json.dumps({
    "widest": limits.WIDEST_CALL_SITE,
    "embed_pool": AdaptivePool().cap,
    "fan_outs": [[step, route().tier_for(step), width] for step, width in fan_outs.items()],
}))
"""


@pytest.mark.parametrize("route_name", sorted(tomllib.loads(ROUTE_FILE.read_text())["routes"]))
@pytest.mark.slow
def test_each_tiers_widest_figure_equals_the_widest_pool_or_fan_out_it_runs(
    route_name: str,
) -> None:
    """Run in a fresh process: the figures are read once, from the route chosen at start.

    A figure too low narrows one run below its own fan-out; a figure too high
    refuses a valid small limit at start and lets the shares pass the limit.
    A tier with no fan-out sends one call at a time, so its figure is 1.
    """
    read = subprocess.run(
        [sys.executable, "-c", _WIDTHS_ON_A_ROUTE],
        env={**os.environ, ROUTE_ENV: route_name},
        capture_output=True,
        text=True,
        check=True,
    )
    seen = json.loads(read.stdout.splitlines()[-1])
    widest = seen["widest"]
    assert widest["embed"] == seen["embed_pool"]
    for tier in ("fast", "standard", "frontier"):
        widths = [width for _, step_tier, width in seen["fan_outs"] if step_tier == tier]
        assert widest[tier] == max(widths, default=1), tier


def test_with_no_limit_set_a_call_takes_no_place() -> None:
    limits.install(limits.Limits())
    assert limits.model_limiter("fast") is None
    assert tracing.traced_attempts(None, name="t", step="screen_abstract", call=lambda: 1) == 1


def test_process_slots_count_each_call_against_its_task() -> None:
    limits.install(limits.Limits(classify_slots=2))
    try:
        shared = limits.slots("classify")
        task_id = uuid.uuid4()
        with liveness.task_liveness(task_id), shared:
            with shared._cv:
                assert dict(shared._held) == {task_id: 1}
            assert shared.in_flight == 1
        assert shared.in_flight == 0
    finally:
        limits.install(limits.Limits())


def test_a_call_reports_its_wait_for_a_place_and_the_places_held_by_tier(
    fast_limit: Callable[[int], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    from policy_atlas.core import metrics

    seen: list[tuple[str, str | None]] = []
    def record(name: str, _value: float, **kw: Any) -> None:
        seen.append((name, kw.get("tier")))

    monkeypatch.setattr(metrics, "timing", record)
    monkeypatch.setattr(metrics, "gauge", record)
    fast_limit(2)
    _call_once()
    assert [entry for entry in seen if entry[0].startswith("model_limit.")] == [
        ("model_limit.wait_seconds", "fast"),
        ("model_limit.held", "fast"),
    ]


def _call_once() -> None:
    tracing.traced_attempts(None, name="t", step="screen_abstract", call=lambda: None)

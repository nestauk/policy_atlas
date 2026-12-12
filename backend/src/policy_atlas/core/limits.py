"""The process-wide limits, in one object read from the settings when the process starts.

In plain terms: how many model calls of a kind may run at once across every
walk in the process (the "slots"), how wide the shared walk pools are, and how
long a parent walk waits for its child walks. Each value is a setting
(``api/settings.py`` reads it from an environment variable); with no setting
the value is the one the code had before it became a setting.

``build_runtime`` installs the object once at start (:func:`install`); code
that needs a limit reads :func:`current` when it needs it, so a value is never
captured at import time. A process that installs nothing (the cloud fetch
function, a test that builds no app) runs on the defaults.
"""

from __future__ import annotations

import contextvars
import os
import threading
import time
from collections import Counter, deque
from collections.abc import Hashable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Literal

from policy_atlas.core import metrics
from policy_atlas.core.model_routes import route

#: The model tiers a call is limited by: the route file's text tiers, and embeddings.
Tier = Literal["fast", "standard", "frontier", "embed"]
TIERS: tuple[Tier, ...] = ("fast", "standard", "frontier", "embed")

#: The widest single fan-out of each tier (the most calls one step sends at
#: once). A process's share of a tier's limit is never below it, so one run
#: alone runs as wide as its own code asks. The embedding figure is the route's
#: embedding pool width; a test checks that each text figure equals the widest
#: fan-out of its tier. Every frontier step sends one call at a time.
# shortcut: text figures kept by hand from the fan-out widths; upgrade to a registry if they drift.
WIDEST_CALL_SITE: dict[Tier, int] = {
    "fast": 48,
    "standard": 16,
    "frontier": 1,
    "embed": route().embeddings.pool_cap,
}


def _default_ingest_slots() -> int:
    # Parse workers are processes doing work for the processor, so the width
    # follows the cores: 4 on a 2-processor server, up to 8 on a laptop.
    return max(4, min(8, os.cpu_count() or 4))


@dataclass(frozen=True, slots=True)
class Limits:
    """Every limit the process shares between walks.

    Attributes:
        read_slots: Options scoping first-read calls in flight across the process.
        classify_slots: Evidence search classification calls in flight across
            the process.
        ingest_slots: Document parse jobs (one process each) running at once.
        ingest_threads: Threads that fetch, parse and store documents when
            ingestion runs inside the server (``in_process`` mode).
        option_search_width: Option searches (a longlist's child walks) run at once.
        toc_item_width: Theory of change item searches run at once.
        assess_width: Options' assessment walks run at once.
        option_search_join_timeout_s: Seconds a longlist walk waits for its
            option searches, counted from when it starts waiting.
        toc_join_floor_s: The shortest wait, in seconds, of a Theory of change
            check for its item searches.
        toc_join_round_s: Seconds added to that wait for each round of item
            searches (one round is ``toc_item_width`` searches).
        assess_walk_limit_s: Seconds one option's assessment walk may run,
            counted from when it starts.
        assess_wait_ceiling_s: The most seconds an assessment run waits for all
            its option walks, counted from when it starts waiting.
        fast_calls: Model calls of the ``fast`` tier in flight across the whole
            deployment, or ``None`` for no limit. Each live process takes a
            share (:func:`share`).
        standard_calls: The same for the ``standard`` tier.
        frontier_calls: The same for the ``frontier`` tier.
        embed_calls: The same for embedding requests.
        token_day_cap: The account's daily cap of weighted model tokens, or
            ``None`` for no guard.
        token_day_share: The share of that cap above which no new run starts.
    """

    read_slots: int = 12
    classify_slots: int = 48
    ingest_slots: int = field(default_factory=_default_ingest_slots)
    ingest_threads: int = 10
    option_search_width: int = 10
    toc_item_width: int = 8
    assess_width: int = 5
    option_search_join_timeout_s: float = 1800.0
    toc_join_floor_s: float = 1800.0
    toc_join_round_s: float = 300.0
    assess_walk_limit_s: float = 5400.0
    assess_wait_ceiling_s: float = 8 * 5400.0
    fast_calls: int | None = None
    standard_calls: int | None = None
    frontier_calls: int | None = None
    embed_calls: int | None = None
    token_day_cap: int | None = None
    token_day_share: float = 0.85

    def calls_limit(self, tier: Tier) -> int | None:
        """Return the deployment's limit of calls in flight for one tier, or ``None``."""
        return {
            "fast": self.fast_calls,
            "standard": self.standard_calls,
            "frontier": self.frontier_calls,
            "embed": self.embed_calls,
        }[tier]


_NO_TASK = object()


class FairLimiter:
    """A number of places shared fairly between tasks (one task's calls are one queue).

    In plain terms: like a counter of free places, but when a place frees and
    several tasks wait, it goes to the waiting task that holds the fewest
    places now; a tie goes to the task whose turn comes first (a task moves to
    the back of the turn order each time it gets a place). So k tasks waiting
    on N places each hold about N ÷ k of them, and with more tasks than places
    they take turns. Within one task, callers are served first come, first
    served.

    Args:
        places: How many places there are.
    """

    def __init__(self, places: int) -> None:
        self._places = places
        self._cv = threading.Condition()
        self._waiting: dict[Hashable, deque[object]] = {}
        self._held: Counter[Hashable] = Counter()
        self._in_flight = 0
        self._turns: deque[Hashable] = deque()

    @property
    def places(self) -> int:
        """How many places there are now."""
        return self._places

    @property
    def in_flight(self) -> int:
        """How many places are held now."""
        with self._cv:
            return self._in_flight

    def resize(self, places: int) -> None:
        """Change the number of places; holders keep theirs, none is granted above the new size."""
        with self._cv:
            self._places = places
            self._cv.notify_all()

    def _next_task(self) -> Hashable:
        # ``None`` is a real task key (calls of no task), so "no candidate yet" is its own object.
        best: Hashable = _NO_TASK
        for task in self._turns:
            if self._waiting.get(task) and (
                best is _NO_TASK or self._held[task] < self._held[best]
            ):
                best = task
        return best

    @contextmanager
    def slot(self, task: Hashable) -> Iterator[None]:
        """Hold one place for the block, waiting in ``task``'s queue for it.

        Args:
            task: Whose call this is (a task id; ``None`` for calls of no task).

        Yields:
            Nothing; the place is given back when the block exits.
        """
        ticket = object()
        with self._cv:
            self._waiting.setdefault(task, deque()).append(ticket)
            if task not in self._turns:
                self._turns.append(task)
            while not (
                self._in_flight < self._places
                and self._next_task() == task
                and self._waiting[task][0] is ticket
            ):
                self._cv.wait()
            self._waiting[task].popleft()
            self._held[task] += 1
            self._in_flight += 1
            self._turns.remove(task)
            self._turns.append(task)
            # shortcut: wakes every waiter on each change; a condition per task if waiters are many.
            self._cv.notify_all()
        try:
            yield
        finally:
            with self._cv:
                self._held[task] -= 1
                self._in_flight -= 1
                if not self._held[task] and not self._waiting[task]:
                    del self._held[task], self._waiting[task]
                    self._turns.remove(task)
                self._cv.notify_all()


def share(limit: int, live_workers: int, widest: int) -> int:
    """Return one process's places of a deployment limit.

    The larger of ⌊limit ÷ live workers⌋ and the tier's widest single call
    site, so one run alone is never narrowed below what its own code asks.

    Args:
        limit: The deployment's limit for the tier.
        live_workers: Processes with a live heartbeat (at least 1 is used).
        widest: The tier's widest single call site.

    Returns:
        The number of places this process may hold.
    """
    return max(limit // max(1, live_workers), widest)


_current = Limits()
_live_workers = 1
_model_limiters: dict[Tier, FairLimiter] = {}
_model_lock = threading.Lock()
#: Set while this thread's call holds a model place: a call made inside it
#: (a backend that calls another) takes no second place, so it cannot wait
#: behind itself.
_holding: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "model_place_holding", default=False
)


def live_workers() -> int:
    """Return the live processes counted at the last :func:`refresh` (1 before any)."""
    return _live_workers


def refresh(workers: int) -> None:
    """Take a new count of live processes and resize this process's shares.

    Args:
        workers: Processes with a live heartbeat, this one included.
    """
    global _live_workers
    _live_workers = max(1, workers)
    with _model_lock:
        for tier, limiter in _model_limiters.items():
            limit = _current.calls_limit(tier)
            if limit is not None:
                limiter.resize(share(limit, _live_workers, WIDEST_CALL_SITE[tier]))


def model_limiter(tier: Tier) -> FairLimiter | None:
    """Return this process's limiter of one tier, or ``None`` when the tier has no limit.

    Args:
        tier: The model tier.

    Returns:
        The limiter, sized by :func:`share` from the current limits and live count.
    """
    limit = _current.calls_limit(tier)
    if limit is None:
        return None
    with _model_lock:
        limiter = _model_limiters.get(tier)
        if limiter is None:
            limiter = _model_limiters[tier] = FairLimiter(
                share(limit, _live_workers, WIDEST_CALL_SITE[tier])
            )
        return limiter


def any_model_limit() -> bool:
    """Whether any tier has a limit (when none has, a call skips the tier lookup)."""
    return any(_current.calls_limit(tier) is not None for tier in TIERS)


@contextmanager
def model_place(tier: Tier | None, task: Hashable) -> Iterator[None]:
    """Hold one place of a tier's limit for one model call.

    Does nothing for a tier with no limit, for ``None``, or inside a call
    that already holds a place.

    Args:
        tier: The call's tier.
        task: Whose call it is, for the fair order.

    Yields:
        Nothing; the place is held until the block exits.
    """
    limiter = model_limiter(tier) if tier is not None and not _holding.get() else None
    if limiter is None or tier is None:
        yield
        return
    asked_at = time.monotonic()
    with limiter.slot(task):
        metrics.timing("model_limit.wait_seconds", time.monotonic() - asked_at, tier=tier)
        metrics.gauge("model_limit.held", limiter.in_flight, tier=tier)
        token = _holding.set(True)
        try:
            yield
        finally:
            _holding.reset(token)

SlotKind = Literal["read", "classify", "ingest"]


class TaskSlots(FairLimiter):
    """A :class:`FairLimiter` used as ``with slots:``, counted against the current task.

    The task is the one bound for the thread's work (``liveness.task_liveness``).
    Each entry publishes its wait (``pool.wait_seconds``) and the places held
    (``pool.held``) under the slots' kind.
    """

    def __init__(self, places: int, *, kind: SlotKind | None = None) -> None:
        super().__init__(places)
        self._kind = kind
        self._entered = threading.local()

    def __enter__(self) -> None:
        # Imported here: liveness is a large module most limit readers never need.
        from policy_atlas.core import liveness

        held = self.slot(liveness.current_task_id())
        asked_at = time.monotonic()
        held.__enter__()
        metrics.timing("pool.wait_seconds", time.monotonic() - asked_at, step=self._kind)
        metrics.gauge("pool.held", self.in_flight, step=self._kind)
        stack = getattr(self._entered, "stack", None)
        if stack is None:
            stack = self._entered.stack = []
        stack.append(held)

    def __exit__(self, *exc: object) -> None:
        self._entered.stack.pop().__exit__(None, None, None)


_slots: dict[tuple[SlotKind, int], TaskSlots] = {}
_slots_lock = threading.Lock()


def current() -> Limits:
    """Return the limits in force in this process.

    Returns:
        The installed limits, or the defaults when none were installed.
    """
    return _current


def install(limits: Limits) -> None:
    """Make ``limits`` the limits in force in this process.

    Called once at start by ``build_runtime``. A pool or slot that is already
    in use keeps working; the next caller gets one of the new size.

    Args:
        limits: The limits read from the settings.
    """
    global _current
    _current = limits
    with _model_lock:
        _model_limiters.clear()


def slots(kind: SlotKind) -> TaskSlots:
    """Return the shared slots of one kind, sized from :func:`current`.

    A caller holds one slot around each call (``with slots("classify"):``),
    so every walk in the process shares one budget of each kind, served fairly
    between tasks (:class:`FairLimiter`).

    Args:
        kind: ``read`` (first reads), ``classify`` (classification calls) or
            ``ingest`` (parse jobs).

    Returns:
        The slots for that kind and size. The same size always gives the same
        slots.
    """
    size = {
        "read": _current.read_slots,
        "classify": _current.classify_slots,
        "ingest": _current.ingest_slots,
    }[kind]
    with _slots_lock:
        shared = _slots.get((kind, size))
        if shared is None:
            shared = _slots[(kind, size)] = TaskSlots(size, kind=kind)
        return shared

"""The process-wide walk pools.

Three pools, each sized by a setting (``policy_atlas.core.limits``), beside
the model-call slots (``limits.slots``), all process-wide (ADR 0039 decision 4):

- **The option-search pool** runs a longlist walk's option searches — its
  child walks — at the ``option_search_width`` limit. It is **separate from**
  the walk executor on purpose: the parent walk occupies one of that
  executor's workers while it waits for its children, so children submitted
  to the same executor could wait forever behind their own parent.
- **The theory-of-change item pool** (``toc_item_width``) and **the
  assessment pool** (``assess_width``) work the same way for their walks.
- Each pool shares its places fairly between tasks (:class:`WalkPool`).
- **The per-component slots** bound classify's provider fan-out and ingest's
  parse workers across runs, not only per run; otherwise four children and a
  parent would each take their own classify threads and their own parse
  processes. For a single walk the budget equals the per-run width, so a lone
  walk behaves exactly as before.

The database pool is not changed here (production config); the live check
measures peak connection use with four children running.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import Executor, Future
from typing import Any, Literal

from policy_atlas.core import limits, liveness, metrics

_PoolKind = Literal["option-search", "toc-item", "assess"]


class WalkPool(Executor):
    """A pool of child walks whose places are shared fairly between tasks.

    In plain terms: at most ``width`` walks run at once, and when a place frees
    it goes to the task (the one bound when the walk was submitted) that runs
    the fewest walks now, so one task with many children cannot keep another
    task's children waiting until it is done (:class:`limits.FairLimiter`).
    Each submitted walk gets its own thread, which waits for its place and ends
    with the walk; a waiting walk holds no place, no database connection and no
    model call. Publishes how long each walk waited for its place
    (``pool.wait_seconds``) and how many run (``pool.held``), under the pool's kind.

    Args:
        kind: Which pool this is, for the metrics and thread names.
        width: How many walks run at once.
    """

    def __init__(self, kind: _PoolKind, width: int) -> None:
        self._kind = kind
        self._places = limits.FairLimiter(width)

    @property
    def width(self) -> int:
        """How many walks run at once."""
        return self._places.places

    def submit[T](self, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> Future[T]:
        """Start ``fn`` on its own thread; it runs when its task's turn comes.

        Returns:
            The walk's future; its exception (a lost fence included) is kept on it.
        """
        submitted_at = time.monotonic()
        task = liveness.current_task_id()
        future: Future[T] = Future()
        future.set_running_or_notify_cancel()

        def fair() -> None:
            try:
                with self._places.slot(task):
                    metrics.timing(
                        "pool.wait_seconds", time.monotonic() - submitted_at, step=self._kind
                    )
                    metrics.gauge("pool.held", self._places.in_flight, step=self._kind)
                    future.set_result(fn(*args, **kwargs))
            except BaseException as exc:  # the future carries it, as a thread pool does
                future.set_exception(exc)

        # A thread for each walk, not a ThreadPoolExecutor: that pool can count an idle
        # thread twice and leave a submitted walk with no thread, outside the fair queue.
        # shortcut: one thread per waiting walk; bound them if waiting walks reach thousands.
        threading.Thread(target=fair, name=f"policy-atlas-{self._kind}").start()
        return future


_pools: dict[tuple[_PoolKind, int], WalkPool] = {}
_pools_lock = threading.Lock()


def _pool(kind: _PoolKind, width: int) -> WalkPool:
    """Return the process's pool of one kind and width, creating it on first use.

    Created lazily so importing the runtime starts no threads; a pool then
    lives for the process, like the walk executor. The same width always gives
    the same pool.
    """
    with _pools_lock:
        pool = _pools.get((kind, width))
        if pool is None:
            pool = _pools[(kind, width)] = WalkPool(kind, width)
        return pool


def option_search_pool() -> WalkPool:
    """Return the process-wide option-search pool.

    Returns:
        The pool, its width = the ``option_search_width`` limit.
    """
    return _pool("option-search", limits.current().option_search_width)


def toc_item_pool() -> WalkPool:
    """Return the process-wide pool for theory-of-change item searches.

    Separate from the option-search pool, so a check walk's searches never
    queue behind a longlist's (or the reverse).

    Returns:
        The pool, its width = the ``toc_item_width`` limit.
    """
    return _pool("toc-item", limits.current().toc_item_width)


def assess_pool() -> WalkPool:
    """Return the process-wide pool for options' assessment walks.

    Its own pool, apart from the walk executor and the option-search pool: the
    parent walk waits for these walks, so they must never queue behind it, and
    an option's walk never queues behind a longlist's option searches.

    Returns:
        The pool, its width = the ``assess_width`` limit.
    """
    return _pool("assess", limits.current().assess_width)

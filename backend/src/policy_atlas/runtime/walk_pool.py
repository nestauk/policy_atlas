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
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from policy_atlas.core import limits

_PoolKind = Literal["option-search", "toc-item", "assess"]
_pools: dict[tuple[_PoolKind, int], ThreadPoolExecutor] = {}
_pools_lock = threading.Lock()


def _pool(kind: _PoolKind, width: int) -> ThreadPoolExecutor:
    """Return the process's pool of one kind and width, creating it on first use.

    Created lazily so importing the runtime starts no threads; a pool then
    lives for the process, like the walk executor. The same width always gives
    the same pool.
    """
    with _pools_lock:
        pool = _pools.get((kind, width))
        if pool is None:
            pool = _pools[(kind, width)] = ThreadPoolExecutor(
                max_workers=width, thread_name_prefix=f"policy-atlas-{kind}"
            )
        return pool


def option_search_pool() -> ThreadPoolExecutor:
    """Return the process-wide option-search pool.

    Returns:
        The pool, ``max_workers`` = the ``option_search_width`` limit.
    """
    return _pool("option-search", limits.current().option_search_width)


def toc_item_pool() -> ThreadPoolExecutor:
    """Return the process-wide pool for theory-of-change item searches.

    Separate from the option-search pool, so a check walk's searches never
    queue behind a longlist's (or the reverse).

    Returns:
        The pool, ``max_workers`` = the ``toc_item_width`` limit.
    """
    return _pool("toc-item", limits.current().toc_item_width)


def assess_pool() -> ThreadPoolExecutor:
    """Return the process-wide pool for options' assessment walks.

    Its own pool, apart from the walk executor and the option-search pool: the
    parent walk waits for these walks, so they must never queue behind it, and
    an option's walk never queues behind a longlist's option searches.

    Returns:
        The pool, ``max_workers`` = the ``assess_width`` limit.
    """
    return _pool("assess", limits.current().assess_width)

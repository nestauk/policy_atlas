"""The option-search pool and the two per-component slots.

Two bounds, both process-wide (ADR 0039 decision 4):

- **The option-search pool** runs a longlist walk's option searches — its
  child walks — at width :data:`~policy_atlas.runtime.scoping_plan.OPTION_SEARCH_WIDTH`.
  It is **separate from** ``app.state.run_executor`` on purpose: the parent
  walk occupies one of that executor's workers while it waits for its
  children, so children submitted to the same executor could wait forever
  behind their own parent.
- **The per-component slots** bound classify's provider fan-out and ingest's
  parse workers across runs, not only per run; otherwise four children and a
  parent would each take their own twelve classify threads and their own
  parse processes.
  :data:`CLASSIFY_SLOTS` is taken around each classification provider call
  and :data:`INGEST_SLOTS` around each parse job, so every walk in the process
  shares one budget of each. For a single walk the budget equals the per-run
  width, so a lone walk behaves exactly as before.

The database pool is not changed here (production config); the live check
measures peak connection use with four children running.
"""

from __future__ import annotations

import functools
import threading
from concurrent.futures import ThreadPoolExecutor

from policy_atlas.evidence_search.assess.classify import MAX_CONCURRENT_CLASSIFY

# INGEST_SLOTS lives beside the parse worker it bounds (the cloud
# function's handler must not import the runtime); re-exported here.
from policy_atlas.evidence_search.sourcing.ingest_full_text import INGEST_SLOTS as INGEST_SLOTS
from policy_atlas.options_scoping.assess.limits import ASSESS_WIDTH
from policy_atlas.runtime.scoping_plan import OPTION_SEARCH_WIDTH

#: Classification provider calls in flight across every walk in the process.
CLASSIFY_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_CLASSIFY)



@functools.cache
def option_search_pool() -> ThreadPoolExecutor:
    """Return the process-wide option-search pool, creating it on first use.

    Created lazily so importing the runtime starts no threads; the pool then
    lives for the process, like the walk executor.

    Returns:
        The pool, ``max_workers=OPTION_SEARCH_WIDTH``.
    """
    # ponytail: two racing first calls could each build a pool; the spare one starts no thread.
    return ThreadPoolExecutor(
        max_workers=OPTION_SEARCH_WIDTH, thread_name_prefix="policy-atlas-option-search"
    )


#: Item searches in flight at once across a theory-of-change check walk (🟡).
TOC_ITEM_WIDTH = 8


@functools.cache
def toc_item_pool() -> ThreadPoolExecutor:
    """Return the process-wide pool for theory-of-change item searches.

    Separate from the option-search pool, so a check walk's searches never
    queue behind a longlist's (or the reverse).

    Returns:
        The pool, ``max_workers=TOC_ITEM_WIDTH``.
    """
    return ThreadPoolExecutor(
        max_workers=TOC_ITEM_WIDTH, thread_name_prefix="policy-atlas-toc-item"
    )


@functools.cache
def assess_pool() -> ThreadPoolExecutor:
    """Return the process-wide pool for options' assessment walks.

    Its own pool, apart from the walk executor and the option-search pool: the
    parent walk waits for these walks, so they must never queue behind it, and
    an option's walk never queues behind a longlist's option searches.

    Returns:
        The pool, ``max_workers=ASSESS_WIDTH``.
    """
    return ThreadPoolExecutor(max_workers=ASSESS_WIDTH, thread_name_prefix="policy-atlas-assess")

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

import os
import threading
from dataclasses import dataclass, field
from typing import Literal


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


_current = Limits()

SlotKind = Literal["read", "classify", "ingest"]
_slots: dict[tuple[SlotKind, int], threading.BoundedSemaphore] = {}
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


def slots(kind: SlotKind) -> threading.BoundedSemaphore:
    """Return the shared slots of one kind, sized from :func:`current`.

    A caller holds one slot around each call (``with slots("classify"):``),
    so every walk in the process shares one budget of each kind.

    Args:
        kind: ``read`` (first reads), ``classify`` (classification calls) or
            ``ingest`` (parse jobs).

    Returns:
        The semaphore (a counter of free slots) for that kind and size. The
        same size always gives the same semaphore.
    """
    size = {
        "read": _current.read_slots,
        "classify": _current.classify_slots,
        "ingest": _current.ingest_slots,
    }[kind]
    with _slots_lock:
        semaphore = _slots.get((kind, size))
        if semaphore is None:
            semaphore = _slots[(kind, size)] = threading.BoundedSemaphore(size)
        return semaphore

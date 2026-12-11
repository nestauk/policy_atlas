"""Fixtures shared by the options-scoping tests."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from policy_atlas.runtime import option_search


@pytest.fixture(scope="module", autouse=True)
def _quick_join_poll() -> Iterator[None]:
    """Let a walk's join look at its children every 0.1 s, not every 0.5 s.

    Every assessment and option search ends in a join that sleeps between its
    looks; at the product's half second each walk waits up to that long after
    its last child ends. The looks themselves are unchanged. Module-scoped so
    a module's shared walk, built before any test's own fixtures, runs with it.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(option_search, "OPTION_SEARCH_JOIN_POLL", 0.1)
        yield

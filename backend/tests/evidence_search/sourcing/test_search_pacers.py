"""Search bundles in one process share one pacer for each provider, at the
provider's rate divided by the live processes."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from policy_atlas.core import limits
from policy_atlas.evidence_search.sourcing import search_live


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _empty(url: str, params: dict[str, str]) -> dict[str, Any]:
    del params
    return {"results": [], "next_page_url": False} if "overton" in url else {"results": []}


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Clock]:
    clock = _Clock()
    monkeypatch.setenv("POLICY_ATLAS_SEARCH_CACHE_TTL_S", "0")
    monkeypatch.setenv("OPENALEX_API_KEY", "openalex-test-key")
    monkeypatch.setenv("OVERTON_API_KEY", "overton-test-key")
    monkeypatch.setattr(search_live, "_monotonic", lambda: clock.now)
    monkeypatch.setattr(search_live, "_sleep", clock.sleep)
    monkeypatch.setattr(search_live, "_random", lambda: 0.0)
    for name, interval in (
        ("_OPENALEX_PACER", search_live.OPENALEX_MIN_INTERVAL_S),
        ("_OVERTON_PACER", search_live.OVERTON_MIN_INTERVAL_S),
    ):
        monkeypatch.setattr(search_live, name, search_live._SharedPacer(interval))
    yield clock
    limits.refresh(1)


def _bundle(fetch: Any = _empty) -> list[Any]:
    return search_live.live_search_backends(openalex_fetch=fetch, overton_fetch=fetch)


@pytest.mark.parametrize("provider", [0, 1], ids=["openalex", "overton"])
def test_two_bundles_wait_on_one_pacer_for_each_provider(clock: _Clock, provider: int) -> None:
    first, second = _bundle()[provider], _bundle()[provider]
    first.search("housing")
    assert clock.sleeps == []
    second.search("housing")
    assert clock.sleeps == [pytest.approx(first._pacer._min_interval_s)]
    assert first._pacer._min_interval_s == type(first)._min_interval_s


def test_with_three_live_processes_each_paces_at_a_third_of_the_rate(clock: _Clock) -> None:
    limits.refresh(3)
    first, second = _bundle()[1], _bundle()[1]
    first.search("housing")
    second.search("housing")
    assert clock.sleeps == [pytest.approx(3 * search_live.OVERTON_MIN_INTERVAL_S)]


def test_a_429_in_one_bundle_pauses_the_next_request_of_another(clock: _Clock) -> None:
    replies: list[Any] = [search_live.SearchTransportError(429, "api.openalex.org")]

    def refused_once(url: str, params: dict[str, str]) -> dict[str, Any]:
        if replies:
            raise replies.pop()
        return _empty(url, params)

    refused = _bundle(refused_once)[0]
    other = _bundle()[0]
    refused.search("first")  # refused at t=100, then retried after the pause
    retried_at = clock.now
    other.search("second")
    assert retried_at == pytest.approx(100.0 + search_live.RATE_LIMIT_PAUSE_S)
    assert clock.now == pytest.approx(retried_at + search_live.OPENALEX_MIN_INTERVAL_S)

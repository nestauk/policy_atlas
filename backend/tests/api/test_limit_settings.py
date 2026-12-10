"""The shared limits as settings: each is read at start and changes its limit."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from policy_atlas.api.settings import load_settings
from policy_atlas.core import events, limits
from policy_atlas.runtime import option_search, walk_pool
from policy_atlas.runtime.process import build_runtime

#: Each setting, a value other than its default, and how its limit is seen in force.
_SETTINGS: list[tuple[str, str, Callable[[], Any]]] = [
    ("READ_SLOTS", "3", lambda: limits.slots("read")._value),
    ("CLASSIFY_SLOTS", "7", lambda: limits.slots("classify")._value),
    ("INGEST_SLOTS", "2", lambda: limits.slots("ingest")._value),
    ("INGEST_THREADS", "4", lambda: limits.current().ingest_threads),
    ("OPTION_SEARCH_WIDTH", "3", lambda: walk_pool.option_search_pool()._max_workers),
    ("TOC_ITEM_WIDTH", "2", lambda: walk_pool.toc_item_pool()._max_workers),
    ("ASSESS_WIDTH", "2", lambda: walk_pool.assess_pool()._max_workers),
    ("OPTION_SEARCH_JOIN_TIMEOUT_S", "60", lambda: limits.current().option_search_join_timeout_s),
    ("TOC_JOIN_FLOOR_S", "4000", lambda: option_search.toc_join_timeout(1)),
    ("TOC_JOIN_ROUND_S", "1000", lambda: option_search.toc_join_timeout(16)),
    ("ASSESS_WALK_LIMIT_S", "90", lambda: limits.current().assess_walk_limit_s),
    ("ASSESS_WAIT_CEILING_S", "900", lambda: limits.current().assess_wait_ceiling_s),
]

#: The constants these limits were before they became settings.
_OLD_CONSTANTS: dict[str, Any] = {
    "READ_SLOTS": 12,
    "CLASSIFY_SLOTS": 48,
    "INGEST_SLOTS": max(4, min(8, os.cpu_count() or 4)),
    "INGEST_THREADS": 10,
    "OPTION_SEARCH_WIDTH": 10,
    "TOC_ITEM_WIDTH": 8,
    "ASSESS_WIDTH": 5,
    "OPTION_SEARCH_JOIN_TIMEOUT_S": 1800.0,
    # max(1800, ceil(1 / 8) × 300)
    "TOC_JOIN_FLOOR_S": 1800.0,
    # max(1800, ceil(16 / 8) × 300)
    "TOC_JOIN_ROUND_S": 1800.0,
    "ASSESS_WALK_LIMIT_S": 5400.0,
    "ASSESS_WAIT_CEILING_S": 43200.0,
}

#: The limit each changed value gives.
_CHANGED: dict[str, Any] = {
    "READ_SLOTS": 3,
    "CLASSIFY_SLOTS": 7,
    "INGEST_SLOTS": 2,
    "INGEST_THREADS": 4,
    "OPTION_SEARCH_WIDTH": 3,
    "TOC_ITEM_WIDTH": 2,
    "ASSESS_WIDTH": 2,
    "OPTION_SEARCH_JOIN_TIMEOUT_S": 60.0,
    "TOC_JOIN_FLOOR_S": 4000.0,
    # ceil(16 / 8) × 1000
    "TOC_JOIN_ROUND_S": 2000.0,
    "ASSESS_WALK_LIMIT_S": 90.0,
    "ASSESS_WAIT_CEILING_S": 900.0,
}


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("OIDC_ISSUER", "http://dev-issuer.local")
    monkeypatch.setenv("OIDC_CLIENT_ID", "limits-test")
    monkeypatch.setenv("APP_ORIGIN", "http://app.example.test")
    monkeypatch.setenv("DATABASE_URL", os.environ["DATABASE_URL"])
    monkeypatch.setenv("OIDC_JWKS_URL", "https://dev-issuer.local/jwks")
    monkeypatch.delenv("OIDC_JWKS_PATH", raising=False)
    for name, _value, _seen in _SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("EVENTS_NOTIFY", raising=False)
    yield
    limits.install(limits.Limits())
    events.configure(notify=False)


def _start() -> None:
    runtime = build_runtime(load_settings())
    runtime.executor.shutdown(wait=True)
    runtime.engine.dispose()


@pytest.mark.parametrize(("name", "value", "seen"), _SETTINGS, ids=[s[0] for s in _SETTINGS])
def test_each_setting_changes_its_limit(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str, seen: Callable[[], Any]
) -> None:
    monkeypatch.setenv(name, value)
    _start()
    assert seen() == _CHANGED[name]


@pytest.mark.parametrize(("name", "value", "seen"), _SETTINGS, ids=[s[0] for s in _SETTINGS])
def test_with_no_setting_each_limit_is_the_old_constant(
    name: str, value: str, seen: Callable[[], Any]
) -> None:
    del value
    _start()
    assert seen() == _OLD_CONSTANTS[name]


_NOT_VALID = [(name, bad) for name, _v, _s in _SETTINGS for bad in ("0.5x", "-3", "0")] + [
    ("EVENTS_NOTIFY", "yes"),
    ("EVENTS_NOTIFY", "2"),
]


@pytest.mark.parametrize(("name", "bad"), _NOT_VALID)
def test_a_value_that_is_not_valid_stops_the_start_naming_the_setting(
    monkeypatch: pytest.MonkeyPatch, name: str, bad: str
) -> None:
    monkeypatch.setenv(name, bad)
    with pytest.raises(RuntimeError, match=name):
        load_settings()


def test_events_notify_is_off_unless_set_on(monkeypatch: pytest.MonkeyPatch) -> None:
    assert load_settings().events_notify is False
    monkeypatch.setenv("EVENTS_NOTIFY", "1")
    assert load_settings().events_notify is True

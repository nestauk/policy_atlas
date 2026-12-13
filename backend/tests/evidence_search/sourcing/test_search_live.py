"""Transport matrix for the live search backends — sanitizers, limiter, timeout,
retry/redaction, shape validation, ``next_page_url`` guard, the OA_SELECT superset,
no-citation-floor, the ``squery``/``min_similarity`` wire contract, verb mechanics
and ``live_search_backends`` key checks.

Every test injects a fetch callable — zero real sockets, no sleeps (``_sleep`` is
monkeypatched to a recorder), no RNG.
"""

import gc
import itertools
import json
import random
import threading
import tracemalloc
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from structlog.testing import capture_logs

from policy_atlas.core import tracing
from policy_atlas.evidence_search.sourcing import search_live
from policy_atlas.evidence_search.sourcing.acquire import (
    _OPENALEX_RETAIN_KEYS,
    _map_openalex_work,
    _map_overton_document,
)
from policy_atlas.evidence_search.sourcing.search_live import (
    HTTP_TIMEOUT_S,
    OA_SELECT,
    OPENALEX_MIN_INTERVAL_S,
    OVERTON_MIN_INTERVAL_S,
    OpenAlexLiveBackend,
    OvertonLiveBackend,
    SearchTransportError,
    live_search_backends,
    sanitize_openalex_query,
    sanitize_title_query,
)


def _sleep_recorder(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record every sleep, and advance a fake clock by the time slept.

    The clock matters because the rate limiter and the retry backoff share
    ``_sleep``. Real time passes while a backoff sleeps, so the next request is
    already past its pacing gap and the limiter adds nothing. Without a clock
    that moves, every test would see a spurious pacing sleep after each backoff.
    """
    calls: list[float] = []
    now = [0.0]

    def fake_sleep(seconds: float) -> None:
        calls.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(search_live, "_sleep", fake_sleep)
    monkeypatch.setattr(search_live, "_monotonic", lambda: now[0])
    return calls


def _oa_stub_record(rid: str = "https://example.org/W1") -> dict[str, Any]:
    return {"id": rid, "display_name": "Stub title"}


def _overton_stub_record(rid: str, country: str | None) -> dict[str, Any]:
    record: dict[str, Any] = {"policy_document_id": rid, "title": f"Title {rid}"}
    if country is not None:
        record["source"] = {"country": country}
    return record


def _status_error(status_code: int, host: str = "api.openalex.org") -> httpx.HTTPStatusError:
    url = f"https://{host}/works?api_key=SECRET123"
    request = httpx.Request("GET", url)
    response = httpx.Response(status_code, request=request)
    return httpx.HTTPStatusError(f"status {status_code}", request=request, response=response)


def _connect_error(host: str = "api.openalex.org") -> httpx.ConnectError:
    request = httpx.Request("GET", f"https://{host}/works?api_key=SECRET123")
    return httpx.ConnectError("connection refused", request=request)


def _timeout_error(host: str = "api.openalex.org") -> httpx.TimeoutException:
    url = f"https://{host}/works?api_key=SECRET123"
    request = httpx.Request("GET", url)
    return httpx.TimeoutException("timed out", request=request)


@pytest.fixture(autouse=True)
def _clear_search_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    search_live._SEARCH_CACHE.clear()
    monkeypatch.delenv("POLICY_ATLAS_SEARCH_CACHE_TTL_S", raising=False)


# --- sanitize_openalex_query / sanitize_title_query ---


def test_sanitize_openalex_query_strips_wildcards() -> None:
    assert sanitize_openalex_query("clim*ate ch?ange re~gulation") == "climate change regulation"


# Replaces the rev-1 commas-only-inside-quotes pin: commas are the OpenAlex
# filter-clause separator, so NONE may survive into the embedded search value
# (015 review: comma-borne filter injection, Codex + security lanes convergent).
def test_sanitize_openalex_query_replaces_all_commas() -> None:
    assert (
        sanitize_openalex_query('"systematic review, meta" analysis, policy')
        == '"systematic review meta" analysis policy'
    )


def test_openalex_comma_query_cannot_inject_filter_clause() -> None:
    captured: list[dict[str, str]] = []

    def fetch(url: str, params: dict[str, str]) -> Any:
        captured.append(dict(params))
        return {"results": []}

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    backend.search("housing policy,is_retracted:true", max_results=5)

    assert len(captured) == 1
    assert (
        captured[0]["filter"]
        == "title_and_abstract.search:housing policy is_retracted:true"
    )


def test_openalex_query_naming_cited_by_count_is_data_not_floor() -> None:
    captured: list[dict[str, str]] = []

    def fetch(url: str, params: dict[str, str]) -> Any:
        captured.append(dict(params))
        return {"results": []}

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    backend.search("trends in cited_by_count metrics", max_results=5)

    assert len(captured) == 1
    assert captured[0]["filter"].startswith("title_and_abstract.search:")


def test_sanitize_openalex_query_collapses_whitespace() -> None:
    assert sanitize_openalex_query("  climate   policy  ") == "climate policy"


def test_sanitize_title_query_strips_additional_punctuation() -> None:
    assert (
        sanitize_title_query("Climate, Policy: (A Review) - 2020")
        == "Climate Policy A Review 2020"
    )


# --- Search-response cache ---


def test_search_cache_hit_skips_transport_and_overton_limiter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps = _sleep_recorder(monkeypatch)
    calls: list[tuple[str, dict[str, str]]] = []

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls.append((url, dict(params)))
        return {"results": [_overton_stub_record("p1", "UK")]}

    backend = OvertonLiveBackend("KEY", fetch=fetch)

    first = backend.search("housing policy", max_results=1)
    second = backend.search("housing policy", max_results=1)

    assert first == second
    assert len(calls) == 1
    assert backend.http_calls == 1
    assert sleeps == []


def test_search_cache_ttl_expiry_refetches(monkeypatch: pytest.MonkeyPatch) -> None:
    now = {"value": 0.0}
    monkeypatch.setattr(search_live, "_monotonic", lambda: now["value"])
    calls = {"n": 0}

    def fetch(url: str, params: dict[str, str]) -> Any:
        del url, params
        calls["n"] += 1
        return {"results": [_oa_stub_record(f"https://example.org/W{calls['n']}")]}

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)

    assert backend.search("policy", max_results=1)[0]["id"] == "https://example.org/W1"
    now["value"] = 3599.0
    assert backend.search("policy", max_results=1)[0]["id"] == "https://example.org/W1"
    now["value"] = 3601.0
    assert backend.search("policy", max_results=1)[0]["id"] == "https://example.org/W2"
    assert calls["n"] == 2


def test_search_cache_different_params_miss() -> None:
    calls: list[dict[str, str]] = []

    def fetch(url: str, params: dict[str, str]) -> Any:
        del url
        calls.append(dict(params))
        return {"results": []}

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    backend.search("policy", wire_params={"filter": "publication_year:2020"}, max_results=1)
    backend.search("policy", wire_params={"filter": "publication_year:2021"}, max_results=1)

    assert len(calls) == 2


def test_search_cache_error_response_not_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    _sleep_recorder(monkeypatch)
    calls = {"n": 0}

    def fetch(url: str, params: dict[str, str]) -> Any:
        del url, params
        calls["n"] += 1
        # Fail every attempt of the first search, so it exhausts its retries.
        if calls["n"] <= tracing.MODEL_CALL_ATTEMPTS:
            raise _status_error(500)
        return {"results": []}

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    with pytest.raises(SearchTransportError):
        backend.search("policy", max_results=1)

    assert backend.search("policy", max_results=1) == []
    assert calls["n"] == tracing.MODEL_CALL_ATTEMPTS + 1


def test_search_cache_malformed_payload_not_cached() -> None:
    responses: list[Any] = [{"results": "oops"}, {"results": []}]

    def fetch(url: str, params: dict[str, str]) -> Any:
        del url, params
        return responses.pop(0)

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    with pytest.raises(SearchTransportError):
        backend.search("policy", max_results=1)

    assert backend.search("policy", max_results=1) == []
    assert responses == []


def test_search_cache_disable_via_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POLICY_ATLAS_SEARCH_CACHE_TTL_S", "0")
    calls = {"n": 0}

    def fetch(url: str, params: dict[str, str]) -> Any:
        del url, params
        calls["n"] += 1
        return {"results": []}

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    backend.search("policy", max_results=1)
    backend.search("policy", max_results=1)

    assert calls["n"] == 2


def test_search_cache_covers_validated_next_page_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps = _sleep_recorder(monkeypatch)
    calls: list[tuple[str, dict[str, str]]] = []
    next_url = "https://app.overton.io/documents.php?page=2&api_key=SECRET"

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls.append((url, dict(params)))
        if url == next_url:
            return {"results": [_overton_stub_record("p2", "UK")]}
        return {
            "results": [_overton_stub_record("p1", "UK")],
            "next_page_url": next_url,
        }

    backend = OvertonLiveBackend("KEY", fetch=fetch)

    first = backend.search("housing policy", max_results=2)
    second = backend.search("housing policy", max_results=2)

    assert [record["policy_document_id"] for record in first] == ["p1", "p2"]
    assert first == second
    assert len(calls) == 2
    assert len(sleeps) == 1


def _real_shaped_page(page_id: int) -> dict[str, Any]:
    """One 50-result OpenAlex page built from the sanitised provider records."""
    path = Path(__file__).parents[2] / "data" / "provider_records" / "openalex_works.json"
    records = json.loads(path.read_text())["records"]
    results = [
        {**records[i % len(records)], "id": f"https://openalex.org/W{page_id}{i}"}
        for i in range(50)
    ]
    return {"meta": {"count": 50}, "results": results}


@pytest.mark.slow
def test_search_cache_stays_within_its_byte_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    bound = 4 * 1024 * 1024
    monkeypatch.setattr(search_live, "_SEARCH_CACHE_MAX_BYTES", bound)
    pages = [_real_shaped_page(n) for n in range(20)]
    gc.collect()
    tracemalloc.start()
    try:
        for n, page in enumerate(pages):
            key = ("https", "api.openalex.org", "/works", (("q", str(n)),))
            search_live._search_cache_set(key, page, ttl_s=3600.0)
        held, _ = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    accounted = sum(len(blob) for _, blob in search_live._SEARCH_CACHE.values())
    assert 0 < accounted <= bound
    # The stored form plus the dict and key overheads, not 20 parsed pages (about 50 MB).
    assert held <= bound * 1.25


def test_search_cache_drops_an_expired_entry_on_a_later_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = {"value": 0.0}
    monkeypatch.setattr(search_live, "_monotonic", lambda: now["value"])

    def fetch(url: str, params: dict[str, str]) -> Any:
        del url, params
        return {"results": [_oa_stub_record()]}

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    backend.search("old query", max_results=1)
    now["value"] = 3601.0
    backend.search("new query", max_results=1)

    assert len(search_live._SEARCH_CACHE) == 1
    [(_, _, _, params)] = search_live._SEARCH_CACHE.keys()
    assert "new query" in dict(params)["filter"]


def test_search_cache_hit_is_unchanged_by_caller_edits() -> None:
    calls = {"n": 0}

    def fetch(url: str, params: dict[str, str]) -> Any:
        del url, params
        calls["n"] += 1
        return {"results": [_oa_stub_record()]}

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    first = backend.search("policy", max_results=1)
    first[0]["display_name"] = "edited after the fetch"
    second = backend.search("policy", max_results=1)
    second[0]["display_name"] = "edited after a hit"
    third = backend.search("policy", max_results=1)

    assert third == [_oa_stub_record()]
    assert calls["n"] == 1


def test_search_cache_concurrent_readers_and_writers_do_not_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(search_live, "_SEARCH_CACHE_MAX_BYTES", 2_000)
    ticks = itertools.count()
    # Each clock read moves time on, so entries expire and get evicted while threads race.
    monkeypatch.setattr(search_live, "_monotonic", lambda: float(next(ticks)))
    threads = 8
    barrier = threading.Barrier(threads)
    errors: list[BaseException] = []

    def worker(n: int) -> None:
        barrier.wait()
        try:
            for i in range(300):
                key = ("https", "api.openalex.org", "/works", (("q", str((n + i) % 7)),))
                payload = {"results": [{"i": i, "pad": "x" * 200}]}
                search_live._search_cache_set(key, payload, ttl_s=50.0)
                hit = search_live._search_cache_get(key, ttl_s=50.0)
                assert hit is None or isinstance(hit["results"], list)
        except BaseException as exc:
            errors.append(exc)

    pool = [threading.Thread(target=worker, args=(n,)) for n in range(threads)]
    for thread in pool:
        thread.start()
    for thread in pool:
        thread.join()

    assert errors == []
    assert sum(len(blob) for _, blob in search_live._SEARCH_CACHE.values()) <= 2_000


def test_search_cache_key_excludes_credentials_and_sorts_params() -> None:
    key = search_live._search_cache_key(
        "https://app.overton.io/documents.php?api_key=SECRET&page=2&b=2",
        {"mailto": "person@example.org", "a": "1"},
    )

    assert key == (
        "https",
        "app.overton.io",
        "/documents.php",
        (("a", "1"), ("b", "2"), ("page", "2")),
    )


# --- Rate limiters ---


def test_openalex_limiter_paces_pages_within_one_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Paging is where OpenAlex 429s came from: one search, many fast requests.

    A 400-record search is two 200-record pages. The second must be paced, or a
    2,000-record fetch fires ten requests as fast as the socket allows.
    """
    sleeps = _sleep_recorder(monkeypatch)
    pages = {"n": 0}

    def fetch(url: str, params: dict[str, str]) -> Any:
        del url, params
        pages["n"] += 1
        return {
            "results": [
                _oa_stub_record(f"https://example.org/W{pages['n']}p{i}") for i in range(200)
            ]
        }

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    backend.search("policy", max_results=400)

    assert pages["n"] == 2
    assert len(sleeps) == 1  # first request free, second paced
    assert 0 < sleeps[0] <= OPENALEX_MIN_INTERVAL_S


def test_loggable_params_drops_credentials() -> None:
    """The api_key travels as a query param, so it must never reach a log."""
    safe = search_live._loggable_params(
        {
            "api_key": "SECRET123",
            "mailto": "someone@example.org",
            "select": "id,display_name",
            "filter": "title_and_abstract.search:loneliness",
        }
    )
    assert safe == {"filter": "title_and_abstract.search:loneliness"}
    assert "SECRET123" not in str(safe)


def test_overton_limiter_sleeps_between_consecutive_search_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps = _sleep_recorder(monkeypatch)
    backend = OvertonLiveBackend("KEY", fetch=lambda url, params: {"results": []})

    backend.search("housing policy", max_results=1)
    assert sleeps == []  # first-ever request never waits

    backend.search("housing policy updated", max_results=1)
    assert len(sleeps) == 1
    assert 0 < sleeps[0] <= OVERTON_MIN_INTERVAL_S


def test_overton_limiter_gates_next_page_url_follow(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps = _sleep_recorder(monkeypatch)
    calls: list[tuple[str, dict[str, str]]] = []

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls.append((url, dict(params)))
        if len(calls) == 1:
            return {
                "results": [{"policy_document_id": "p1", "title": "T1"}],
                "next_page_url": "https://app.overton.io/documents.php?page=2",
            }
        return {"results": [{"policy_document_id": "p2", "title": "T2"}]}

    backend = OvertonLiveBackend("KEY", fetch=fetch)
    records = backend.search("housing policy", max_results=2)

    assert len(records) == 2
    assert len(calls) == 2
    assert len(sleeps) == 1
    assert 0 < sleeps[0] <= OVERTON_MIN_INTERVAL_S


def test_overton_source_country_post_filter_paginates_until_quota(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _sleep_recorder(monkeypatch)
    calls: list[tuple[str, dict[str, str]]] = []

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls.append((url, dict(params)))
        if len(calls) == 1:
            return {
                "results": [
                    _overton_stub_record("p1", "UK"),
                    _overton_stub_record("p2", "IGO"),
                    _overton_stub_record("p3", None),
                ],
                "next_page_url": "https://app.overton.io/documents.php?page=2",
            }
        return {
            "results": [
                _overton_stub_record("p4", "France"),
                _overton_stub_record("p5", "USA"),
                _overton_stub_record("p6", "UK"),
            ]
        }

    backend = OvertonLiveBackend("KEY", fetch=fetch)
    records = backend.search_with_post_filter(
        "housing policy",
        wire_params={"published_after": "2020-01-01"},
        source_country_post_filter=["UK", "France"],
        max_results=3,
    )

    assert [record["policy_document_id"] for record in records] == ["p1", "p4", "p6"]
    assert backend.last_post_filter_excluded == 3
    assert len(calls) == 2
    assert calls[0][1]["published_after"] == "2020-01-01"
    assert "source_country" not in calls[0][1]
    assert "source_country_post_filter" not in calls[0][1]


# --- Timeout ---


@pytest.mark.parametrize("backend_cls", [OpenAlexLiveBackend, OvertonLiveBackend])
def test_default_client_carries_pinned_timeout(
    backend_cls: type[OpenAlexLiveBackend] | type[OvertonLiveBackend],
) -> None:
    backend = backend_cls("KEY")
    assert backend._client is not None
    assert backend._client.timeout == httpx.Timeout(HTTP_TIMEOUT_S)
    backend._client.close()


# --- Retry: the one retry rule (core/tracing.py) ---

_TRANSIENT = [
    lambda: _status_error(500),
    lambda: _status_error(502),
    lambda: _status_error(503),
    lambda: _status_error(504),
    _timeout_error,
    _connect_error,
]
_TRANSIENT_IDS = ["500", "502", "503", "504", "timeout", "connection"]


def _ceilings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every random wait takes its ceiling, so the waits can be read exactly."""
    monkeypatch.setattr(search_live, "_random", lambda: 1.0)


@pytest.mark.parametrize("make_exc", _TRANSIENT, ids=_TRANSIENT_IDS)
def test_a_passing_failure_is_retried_then_succeeds(
    monkeypatch: pytest.MonkeyPatch, make_exc: Callable[[], Exception]
) -> None:
    _ceilings(monkeypatch)
    sleeps = _sleep_recorder(monkeypatch)
    calls = {"n": 0}

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls["n"] += 1
        if calls["n"] <= 2:
            raise make_exc()
        return {"results": [_oa_stub_record()]}

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    records = backend.search("policy", max_results=1)

    assert len(records) == 1
    assert calls["n"] == 3
    assert sleeps == [tracing.TRANSIENT_WAIT_S, tracing.TRANSIENT_WAIT_S * 2]


@pytest.mark.parametrize("make_exc", _TRANSIENT, ids=_TRANSIENT_IDS)
def test_a_passing_failure_is_sent_three_times_then_raises_redacted(
    monkeypatch: pytest.MonkeyPatch, make_exc: Callable[[], Exception]
) -> None:
    _ceilings(monkeypatch)
    sleeps = _sleep_recorder(monkeypatch)
    calls = {"n": 0}

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls["n"] += 1
        raise make_exc()

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    with pytest.raises(SearchTransportError) as excinfo:
        backend.search("policy", max_results=1)
    assert calls["n"] == tracing.MODEL_CALL_ATTEMPTS == 3
    assert sleeps == [tracing.TRANSIENT_WAIT_S, tracing.TRANSIENT_WAIT_S * 2]

    message = str(excinfo.value)
    assert "api.openalex.org" in message
    assert "SECRET123" not in message
    assert "api_key" not in message


@pytest.mark.parametrize("backend_cls", [OpenAlexLiveBackend, OvertonLiveBackend])
def test_a_throttled_search_keeps_trying_for_90_seconds_then_fails(
    monkeypatch: pytest.MonkeyPatch,
    backend_cls: type[OpenAlexLiveBackend] | type[OvertonLiveBackend],
) -> None:
    _ceilings(monkeypatch)
    sleeps = _sleep_recorder(monkeypatch)
    calls = {"n": 0}
    host = "api.openalex.org" if backend_cls is OpenAlexLiveBackend else "app.overton.io"

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls["n"] += 1
        raise _status_error(429, host)

    with pytest.raises(SearchTransportError) as excinfo:
        backend_cls("KEY", fetch=fetch).search("policy", max_results=1)

    assert excinfo.value.status_code == 429
    assert isinstance(excinfo.value.__cause__, tracing.Throttled)
    # Overton also waits its pacing interval after each 429.
    if backend_cls is OvertonLiveBackend:
        sleeps = [wait for wait in sleeps if wait != OVERTON_MIN_INTERVAL_S]
    # Growing waits (each at its ceiling here), 90 s in all, then the failure.
    assert sleeps == [2.0, 4.0, 8.0, 16.0, 30.0, 30.0]
    assert sum(sleeps) == tracing.THROTTLE_BUDGET_S
    assert calls["n"] == len(sleeps) + 1


def test_two_throttled_searches_of_one_provider_wait_different_times_for_90_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full jitter: each wait is drawn below its ceiling, so two searches do not retry in step."""
    monkeypatch.setattr(search_live, "_random", random.Random(7).random)
    sleeps = _sleep_recorder(monkeypatch)

    def fetch(url: str, params: dict[str, str]) -> Any:
        raise _status_error(429)

    waits: list[list[float]] = []
    for _search in range(2):
        start = len(sleeps)
        with pytest.raises(SearchTransportError):
            OpenAlexLiveBackend("KEY", fetch=fetch).search("policy", max_results=1)
        waits.append(sleeps[start:])

    first, second = waits
    assert first != second
    # The recorded sleeps hold the pacing gaps too, so each wait is read against the cap only.
    for each in waits:
        assert all(0 <= wait <= tracing.THROTTLE_WAIT_CAP_S for wait in each)
        assert sum(each) >= tracing.THROTTLE_BUDGET_S


def test_a_throttled_search_obeys_retry_after_up_to_30_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps = _sleep_recorder(monkeypatch)
    calls = {"n": 0}

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls["n"] += 1
        if calls["n"] <= 2:
            error = _status_error(429)
            error.response.headers["Retry-After"] = "7" if calls["n"] == 1 else "120"
            raise error
        return {"results": [_oa_stub_record()]}

    OpenAlexLiveBackend("KEY", fetch=fetch).search("policy", max_results=1)

    assert sleeps == [7.0, 30.0]


def test_400_status_error_no_retry_immediate_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps = _sleep_recorder(monkeypatch)
    calls = {"n": 0}

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls["n"] += 1
        raise _status_error(400)

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    with pytest.raises(SearchTransportError) as excinfo:
        backend.search("policy", max_results=1)

    assert calls["n"] == 1  # no retry for a non-retryable status
    assert sleeps == []
    message = str(excinfo.value)
    assert "api.openalex.org" in message
    assert "400" in message
    assert "SECRET123" not in message


# --- Shape validation ---


@pytest.mark.parametrize(
    "bad_payload",
    [
        ["not", "a", "dict"],
        {},
        {"results": "oops"},
        {"results": [{"id": "W1"}, "bad_item"]},
    ],
)
def test_shape_validation_rejects_malformed_openalex_response(
    monkeypatch: pytest.MonkeyPatch, bad_payload: Any
) -> None:
    _sleep_recorder(monkeypatch)
    backend = OpenAlexLiveBackend("KEY", fetch=lambda url, params: bad_payload)
    with pytest.raises(SearchTransportError):
        backend.search("policy", max_results=1)


def test_overton_next_page_url_false_tolerated_single_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _sleep_recorder(monkeypatch)

    def fetch(url: str, params: dict[str, str]) -> Any:
        return {
            "results": [{"policy_document_id": "p1", "title": "T1"}],
            "next_page_url": False,
        }

    backend = OvertonLiveBackend("KEY", fetch=fetch)
    records = backend.search("housing", max_results=50)
    assert len(records) == 1


def test_overton_empty_page_with_next_page_url_does_not_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A zero-record page advertising next_page_url must not be followed:
    # zero progress per iteration means unbounded egress against a buggy or
    # hostile endpoint (015 security lane).
    _sleep_recorder(monkeypatch)
    calls: list[str] = []

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls.append(url)
        return {
            "results": [],
            "next_page_url": "https://app.overton.io/documents.php?page=2",
        }

    backend = OvertonLiveBackend("KEY", fetch=fetch)
    records = backend.search("housing policy", max_results=10)

    assert records == []
    assert len(calls) == 1


# --- next_page_url guard ---


def test_next_page_url_http_scheme_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _sleep_recorder(monkeypatch)
    calls: list[str] = []

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls.append(url)
        return {
            "results": [{"policy_document_id": "p1", "title": "T1"}],
            "next_page_url": "http://app.overton.io/documents.php?page=2",
        }

    backend = OvertonLiveBackend("KEY", fetch=fetch)
    with pytest.raises(SearchTransportError):
        backend.search("housing", max_results=5)


def test_next_page_url_wrong_host_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _sleep_recorder(monkeypatch)

    def fetch(url: str, params: dict[str, str]) -> Any:
        return {
            "results": [{"policy_document_id": "p1", "title": "T1"}],
            "next_page_url": "https://evil.example.com/documents.php?page=2",
        }

    backend = OvertonLiveBackend("KEY", fetch=fetch)
    with pytest.raises(SearchTransportError):
        backend.search("housing", max_results=5)


def test_next_page_url_valid_followed_verbatim(monkeypatch: pytest.MonkeyPatch) -> None:
    _sleep_recorder(monkeypatch)
    calls: list[tuple[str, dict[str, str]]] = []
    next_url = "https://app.overton.io/documents.php?page=2&extra=1"

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls.append((url, dict(params)))
        if len(calls) == 1:
            return {
                "results": [{"policy_document_id": "p1", "title": "T1"}],
                "next_page_url": next_url,
            }
        return {"results": []}

    backend = OvertonLiveBackend("KEY", fetch=fetch)
    backend.search("housing", max_results=5)

    assert calls[1][0] == next_url
    assert calls[1][1] == {}


def test_next_page_url_query_survives_real_httpx_url_building(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The next-page follow must reach the wire with its query string intact.

    Regression guard for a live-only 302: every other test in this module
    injects a ``fetch`` double that keys off ``url`` and ignores ``params``,
    so none of them exercise httpx's URL building — where handing ``params`` to
    ``.get()`` REPLACES (blanks) a URL's existing query instead of merging into
    it. That stripped the api_key, squery and page off the validated
    ``next_page_url``, and Overton redirected the resulting bare,
    unauthenticated request. This test drives the real transport so the merge
    behaviour is covered.

    The non-empty case is asserted too: guarding only the empty-dict case (the
    original ``params or None`` fix) left the same hazard live for any future
    caller that passes a param alongside a query-bearing URL.
    """
    _sleep_recorder(monkeypatch)
    next_url = "https://app.overton.io/documents.php?page=2&api_key=KEY&squery=housing"
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        if len(seen) == 1:
            return httpx.Response(
                200,
                json={
                    "results": [_overton_stub_record("p1", "UK")],
                    "next_page_url": next_url,
                },
            )
        return httpx.Response(200, json={"results": [_overton_stub_record("p2", "UK")]})

    backend = OvertonLiveBackend("KEY")
    assert backend._client is not None
    backend._client.close()
    # Real httpx client + client-side transport: URL building is genuine, no sockets.
    backend._client = httpx.Client(transport=httpx.MockTransport(handler))

    try:
        records = backend.search("housing", max_results=100)

        assert [record["policy_document_id"] for record in records] == ["p1", "p2"]
        assert len(seen) == 2
        followed = seen[1]
        assert followed.params.get("page") == "2"
        assert followed.params.get("api_key") == "KEY"
        assert followed.params.get("squery") == "housing"

        # A non-empty params dict must MERGE through the real fetch path, not
        # blank the URL's own query: the credential has to survive alongside the
        # added param. Guarding only the empty case left this broken.
        backend._default_fetch(next_url, {"pp": "50"})
        assert len(seen) == 3
        with_param = seen[2]
        assert with_param.params.get("api_key") == "KEY"
        assert with_param.params.get("squery") == "housing"
        assert with_param.params.get("pp") == "50"
    finally:
        backend._client.close()


# --- OA_SELECT superset ---


def test_oa_select_is_superset_of_everything_the_mapper_reads() -> None:
    envelope_sources = {
        "id",
        "display_name",
        "abstract_inverted_index",
        "publication_year",
        "publication_date",
        "doi",
        "language",
        "type",
    }
    required = envelope_sources | set(_OPENALEX_RETAIN_KEYS) | {"authorships", "referenced_works"}
    assert required <= set(OA_SELECT)


# --- No citation floor ---


def test_no_citation_floor_across_all_verbs(monkeypatch: pytest.MonkeyPatch) -> None:
    _sleep_recorder(monkeypatch)
    calls: list[tuple[str, dict[str, str]]] = []

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls.append((url, dict(params)))
        return {"results": [_oa_stub_record()]}

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    backend.search("policy", max_results=1)
    backend.fetch_citations("W1", max_results=1)
    backend.fetch_references(["W1", "W2"], max_results=1)
    backend.lookup_title("policy title")
    backend.lookup_dois(["10.99999/aa"], max_results=1)

    assert calls
    for _url, params in calls:
        assert "cited_by_count" not in params.get("filter", "")


def test_openalex_wire_params_cited_by_count_filter_rejected() -> None:
    backend = OpenAlexLiveBackend("KEY", fetch=lambda url, params: {"results": []})
    with pytest.raises(ValueError, match="cited_by_count"):
        backend.search("policy", wire_params={"filter": "cited_by_count:>5"})


# --- squery + min_similarity wire contract, transport side ---


def test_overton_search_carries_squery_and_min_similarity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _sleep_recorder(monkeypatch)
    calls: list[dict[str, str]] = []

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls.append(dict(params))
        return {"results": []}

    backend = OvertonLiveBackend("KEY", fetch=fetch)
    backend.search("housing policy", max_results=5)

    assert calls
    for params in calls:
        assert params["squery"] == "housing policy"
        assert params["min_similarity"] == "0.3"


def test_openalex_fetches_never_carry_squery_or_min_similarity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _sleep_recorder(monkeypatch)
    calls: list[dict[str, str]] = []

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls.append(dict(params))
        return {"results": [_oa_stub_record()]}

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    backend.search("policy", max_results=1)
    backend.fetch_citations("W1", max_results=1)
    backend.lookup_title("policy")

    assert calls
    for params in calls:
        assert "squery" not in params
        assert "min_similarity" not in params


# --- Mapper-consumable ---


def test_openalex_live_records_feed_mapper_without_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _sleep_recorder(monkeypatch)
    fixture = json.loads(
        (
        Path(__file__).resolve().parents[2] / "data" / "provider_records" / "openalex_works.json"
    ).read_text()
    )
    records = fixture["records"]
    backend = OpenAlexLiveBackend("KEY", fetch=lambda url, params: {"results": records})
    fetched = backend.search("policy", max_results=len(records))
    assert fetched
    for record in fetched:
        _map_openalex_work(record)  # must not raise


def test_overton_live_records_feed_mapper_without_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _sleep_recorder(monkeypatch)
    fixture = json.loads(
        (
        Path(__file__).resolve().parents[2] / "data" / "provider_records" / "overton_documents.json"
    ).read_text()
    )
    records = fixture["records"]
    backend = OvertonLiveBackend("KEY", fetch=lambda url, params: {"results": records})
    fetched = backend.search("housing policy", max_results=len(records))
    assert fetched
    for record in fetched:
        _map_overton_document(record)  # must not raise


# --- Verb mechanics ---


def test_fetch_references_chunks_over_50_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    _sleep_recorder(monkeypatch)
    calls: list[dict[str, str]] = []

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls.append(dict(params))
        return {"results": []}

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    ids = [f"W{i}" for i in range(70)]
    backend.fetch_references(ids, max_results=1000)

    assert len(calls) == 2
    first_ids = calls[0]["filter"].removeprefix("ids.openalex:").split("|")
    second_ids = calls[1]["filter"].removeprefix("ids.openalex:").split("|")
    assert len(first_ids) == 50
    assert len(second_ids) == 20


def test_lookup_dois_chunks_over_50(monkeypatch: pytest.MonkeyPatch) -> None:
    _sleep_recorder(monkeypatch)
    calls: list[dict[str, str]] = []

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls.append(dict(params))
        return {"results": []}

    backend = OpenAlexLiveBackend("KEY", fetch=fetch)
    dois = [f"10.99999/d{i}" for i in range(70)]
    backend.lookup_dois(dois, max_results=1000)

    assert len(calls) == 2
    first_dois = calls[0]["filter"].removeprefix("doi:").split("|")
    second_dois = calls[1]["filter"].removeprefix("doi:").split("|")
    assert len(first_dois) == 50
    assert len(second_dois) == 20


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("W123", "W123"),
        ("https://openalex.org/W123", "W123"),
        ("http://openalex.org/W123", "W123"),
        ("https://api.openalex.org/works/W123", "W123"),
    ],
)
def test_normalize_openalex_work_id_accepts(raw: str, expected: str) -> None:
    assert search_live._normalize_openalex_work_id(raw) == expected


@pytest.mark.parametrize("raw", ["garbage", "W", "123", "https://example.com/W1", ""])
def test_normalize_openalex_work_id_rejects_garbage(raw: str) -> None:
    with pytest.raises(ValueError):
        search_live._normalize_openalex_work_id(raw)


def test_overton_verbs_raise_not_implemented() -> None:
    backend = OvertonLiveBackend("KEY", fetch=lambda url, params: {"results": []})
    with pytest.raises(NotImplementedError):
        backend.fetch_citations("x")
    with pytest.raises(NotImplementedError):
        backend.fetch_references(["x"])
    with pytest.raises(NotImplementedError):
        backend.lookup_title("x")
    with pytest.raises(NotImplementedError):
        backend.lookup_dois(["x"])


# --- live_search_backends key checks ---


def test_live_search_backends_missing_openalex_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("OVERTON_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="OPENALEX_API_KEY"):
        live_search_backends()


def test_live_search_backends_missing_overton_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENALEX_API_KEY", "key1")
    monkeypatch.delenv("OVERTON_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="OVERTON_API_KEY"):
        live_search_backends()


def test_a_429_waits_longer_than_other_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """Too many requests: ceilings of 2 s, then 4 s (other errors 1 s, then 2 s)."""
    _ceilings(monkeypatch)
    sleeps = _sleep_recorder(monkeypatch)
    monkeypatch.setenv("POLICY_ATLAS_SEARCH_CACHE_TTL_S", "0")
    calls = {"n": 0}

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls["n"] += 1
        if calls["n"] <= 2:
            raise _status_error(429)
        return {"results": [_oa_stub_record()]}

    OpenAlexLiveBackend("KEY", fetch=fetch).search("policy", max_results=1)
    assert sleeps == [tracing.THROTTLE_WAIT_S, tracing.THROTTLE_WAIT_S * 2]
    assert tracing.THROTTLE_WAIT_S > tracing.TRANSIENT_WAIT_S


# --- one log line per request ---


def test_each_search_request_logs_host_time_status_and_pacing_wait_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _sleep_recorder(monkeypatch)
    calls = iter([_status_error(503), {"results": [_oa_stub_record()], "meta": {"count": 1}}])

    def fetch(url: str, params: dict[str, str]) -> Any:
        result = next(calls)
        if isinstance(result, Exception):
            raise result
        return result

    backend = OpenAlexLiveBackend("SECRET-KEY-123", email="someone@example.org", fetch=fetch)
    with capture_logs() as logs:
        backend.search("household energy debt", max_results=1)

    lines = [line for line in logs if line["event"] == "search.http_request"]
    assert [line["status_code"] for line in lines] == [503, 200]
    for line in lines:
        assert set(line) == {"event", "log_level", "host", "ms", "status_code", "pacing_wait_ms"}
        assert line["host"] == "api.openalex.org"
        assert line["ms"] >= 0
        assert line["pacing_wait_ms"] >= 0
        text = repr(line)
        for secret in ("household", "SECRET-KEY-123", "someone@example.org", "/works"):
            assert secret not in text

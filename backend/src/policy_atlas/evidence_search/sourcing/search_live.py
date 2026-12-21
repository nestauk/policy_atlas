"""Live OpenAlex and Overton search backends with redacted HTTP transport.

Search-response caching is in-process only, bounded by age (TTL, time to live)
and by total size, and stores each response as compact JSON text. It trusts exactly
the same origin payload the uncached path would consume, and keys include every
non-credential request parameter so differing filters do not collide. API keys
and polite-pool mailto values are excluded from cache structures.
"""

import html
import json
import os
import random
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal, cast
from urllib.parse import parse_qsl, quote, urlparse

import httpx
import structlog

from policy_atlas.core import limits, tracing
from policy_atlas.evidence_search.sourcing.acquire import BackendCaps

log = structlog.get_logger()

__all__ = (
    "HTTP_TIMEOUT_S",
    "OA_SELECT",
    "OPENALEX_HOST",
    "OPENALEX_MIN_INTERVAL_S",
    "OPENALEX_SEMANTIC_MIN_INTERVAL_S",
    "OVERTON_HOST",
    "OVERTON_MIN_INTERVAL_S",
    "OpenAlexLiveBackend",
    "OvertonLiveBackend",
    "SearchTransportError",
    "USER_AGENT",
    "live_search_backends",
    "sanitize_openalex_query",
    "sanitize_title_query",
)

HTTP_TIMEOUT_S = 30.0
OVERTON_MIN_INTERVAL_S = 1.2
# Smallest gap between two consecutive OpenAlex requests. OpenAlex documents a
# ceiling near 10 requests/second and answers a burst over it with 429, then
# 500s once it starts shedding load. 0.2s (5/second) sits at half the documented
# ceiling, which leaves room for their limit being lower in practice than on
# paper. Paging makes this matter: one logical search call fetching 2,000
# records is 10 back-to-back HTTP requests, not one.
#
# ponytail: fixed interval, not an adaptive limiter. Raise this if 429s come
# back; a token bucket that widens on 429 and narrows on success is the upgrade
# if a fixed gap ever proves too blunt.
OPENALEX_MIN_INTERVAL_S = 0.2
OPENALEX_SEMANTIC_MIN_INTERVAL_S = 1.0
# Retries follow the one retry rule (``core/tracing.py``, see
# ``_TransportMixin._request_json``): a timeout, a dropped connection or a
# 500/502/503/504 is tried up to three times with short random waits; a 429
# ("too many requests") waits growing random times for at least 90 s in total,
# obeying a ``Retry-After`` header up to 30 s.
# A 429 means the provider is refusing the current rate, which with concurrent
# callers is the backend's whole pacing, not one thread's. The refused thread
# backs off (above) and every thread's next admission is pushed this far out.
RATE_LIMIT_PAUSE_S = 1.0
USER_AGENT = "policy-atlas/0.1"
OPENALEX_HOST = "https://api.openalex.org"
OVERTON_HOST = "https://app.overton.io"

OA_SELECT: tuple[str, ...] = (
    "id",
    "display_name",
    "abstract_inverted_index",
    "publication_year",
    "publication_date",
    "doi",
    "language",
    "type",
    "primary_location",
    "best_oa_location",
    "locations",
    "open_access",
    "topics",
    "primary_topic",
    "keywords",
    "cited_by_count",
    "fwci",
    "is_retracted",
    "is_paratext",
    "ids",
    "sustainable_development_goals",
    "indexed_in",
    "authorships",
    "referenced_works",
)

_sleep = time.sleep
_monotonic = time.monotonic
#: A number in [0, 1) that sets each retry wait; tests fix it.
_random = random.random

_Fetch = Callable[[str, dict[str, str]], Any]
_SearchCacheKey = tuple[str, str, str, tuple[tuple[str, str], ...]]
_RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})
_CACHE_CREDENTIAL_PARAMS = frozenset({"api_key", "mailto"})
# Never logged: the two credential params, plus OpenAlex's constant `select`
# field list, which is long and identical on every call (see _loggable_params).
_UNLOGGABLE_PARAMS = _CACHE_CREDENTIAL_PARAMS | {"select"}
_DEFAULT_SEARCH_CACHE_TTL_S = 3600.0
_SEARCH_CACHE_MAX_ENTRIES = 512
# The whole cache's limit, counted in bytes of stored JSON text. One 50-result
# OpenAlex page is about 0.7 MB as JSON (2.4 MB once parsed into Python objects),
# so 64 MiB keeps roughly the last 90 full pages, about a run or two of searches:
# enough for a repeat of the same question soon after, while the process stays small.
_SEARCH_CACHE_MAX_BYTES = 64 * 1024 * 1024
# Each value is (time stored, the response as compact UTF-8 JSON).
_SEARCH_CACHE: OrderedDict[_SearchCacheKey, tuple[float, bytes]] = OrderedDict()
_SEARCH_CACHE_LOCK = threading.Lock()
_DEFAULT_MAX_RESULTS = 50
_OPENALEX_MAX_PER_PAGE = 200
_OVERTON_PAGE_SIZE = 50
_OPENALEX_REFERENCE_BATCH_SIZE = 50
_OPENALEX_WORK_ID_RE = re.compile(r"^W\d+$")
_OPENALEX_WILDCARD_RE = re.compile(r"[*?~]")
_TITLE_PUNCT_RE = re.compile(r"[,:\(\)\-]+")
_OPENALEX_ALLOWED_WIRE_KEYS = frozenset({"filter"})
_OVERTON_ALLOWED_WIRE_KEYS = frozenset(
    {
        "published_after",
        "published_before",
        "sdgcategories",
        "source_type",
        "source_country",
        "source",
        "source_region",
        "language",
    }
)
_PROTECTED_OVERTON_PARAMS = frozenset(
    {"squery", "min_similarity", "format", "pp", "api_key", "sort"}
)


class SearchTransportError(RuntimeError):
    """Redacted live-search transport failure.

    Args:
        status_code: HTTP status code, or ``None`` when no status is available.
        host: Hostname involved in the failed request.
    """

    def __init__(self, status_code: int | None, host: str) -> None:
        self.status_code = status_code
        self.host = host
        super().__init__(f"search transport error host={host} status_code={status_code}")


def sanitize_openalex_query(q: str) -> str:
    """Sanitize an OpenAlex search query for filter-syntax safety.

    Args:
        q: Raw keyword or boolean query text.

    Returns:
        Query text with wildcard/fuzzy characters removed, every comma replaced
        with a space, and whitespace collapsed. Commas are the OpenAlex
        ``filter`` clause separator — a comma surviving into the embedded
        ``title_and_abstract.search:`` value would open a new, injectable
        filter clause (Codex + security lanes convergent).
    """
    stripped = _OPENALEX_WILDCARD_RE.sub("", q.replace(",", " "))
    return " ".join(stripped.split())


def sanitize_title_query(title: str) -> str:
    """Sanitize an OpenAlex ``title.search`` query.

    Args:
        title: Raw title text.

    Returns:
        Sanitized title text with punctuation known to 400 ``title.search``
        stripped and whitespace collapsed.
    """
    sanitized = sanitize_openalex_query(title)
    return " ".join(_TITLE_PUNCT_RE.sub(" ", sanitized).split())


class _TransportMixin:
    _client: httpx.Client | None
    _fetch: _Fetch
    http_calls: int

    # Smallest gap between consecutive requests this backend sends. Subclasses
    # override it; 0.0 means no pacing.
    _min_interval_s: float = 0.0

    def _init_transport(self, fetch: _Fetch | None, pacer: "_SharedPacer | None" = None) -> None:
        self.http_calls = 0
        # The process's pacer for this provider, when the backend shares one
        # (``live_search_backends``); otherwise the backend paces itself.
        self._pacer = pacer
        self._last_request_at: float | None = None
        # Paced admission: one thread at a time sleeps
        # and stamps the last request time, so concurrent callers never send
        # two requests closer than the interval; the request itself runs
        # outside the lock so requests overlap in flight.
        self._pace_lock = threading.Lock()
        if fetch is None:
            self._client = httpx.Client(
                timeout=httpx.Timeout(HTTP_TIMEOUT_S),
                headers={"User-Agent": USER_AGENT},
            )
            self._fetch = self._default_fetch
        else:
            self._client = None
            self._fetch = fetch

    def _default_fetch(self, url: str, params: dict[str, str]) -> Any:
        if self._client is None:
            raise SearchTransportError(status_code=None, host=_host_from_url(url))
        # Merge params into the URL's own query, never hand them to httpx as
        # `params=`: httpx REPLACES an existing query string rather than
        # merging, so the validated Overton `next_page_url` — a fully-formed
        # URL carrying its own api_key, squery and page — would be stripped of
        # all three and sent unauthenticated. `copy_merge_params` is
        # equivalent for a bare URL and keeps the credential for a
        # query-bearing one, whether `params` is empty or not.
        response = self._client.get(httpx.URL(url).copy_merge_params(params))
        response.raise_for_status()
        return response.json()

    def _wait_rate_limit(self) -> None:
        """Sleep until ``_min_interval_s`` has passed since the last request.

        Shared by both backends so neither can burst past its provider's rate
        limit. Called before every attempt, retries included — a retry that
        ignored pacing would arrive during exactly the overload that caused the
        failure.
        """
        interval_s = self._min_interval_s
        if interval_s <= 0:
            return
        now = _monotonic()
        if self._last_request_at is not None:
            wait_s = interval_s - (now - self._last_request_at)
            # Below a millisecond is floating-point residue, not pacing.
            if wait_s > 0.001:
                _sleep(wait_s)
                now = _monotonic()
        self._last_request_at = now

    def _pause_admission(self, seconds: float) -> None:
        """Push every later admission at least ``seconds`` away.

        A thread already sleeping under the pacing lock sends when it wakes;
        the pause reaches every admission after it.
        """
        with self._pace_lock:
            latest = self._last_request_at or 0.0
            # Pauses coalesce: eight threads refused at once pause once, not
            # eight times over.
            self._last_request_at = max(latest, _monotonic() + seconds - self._min_interval_s)

    def _request_json(
        self,
        url: str,
        params: dict[str, str],
        *,
        overton_retry_wait: bool = False,
        shared_pacer: "_SharedPacer | None" = None,
    ) -> Any:
        host = _host_from_url(url)
        cache_ttl_s = _search_cache_ttl_s()
        cache_key = _search_cache_key(url, params) if cache_ttl_s > 0 else None
        if cache_key is not None:
            cached = _search_cache_get(cache_key, ttl_s=cache_ttl_s)
            if cached is not None:
                return cached

        retries = tracing.Retries(
            name=f"search {host}",
            classify=_failure_kind,
            rand=_random,
            provider="overton" if host == _host_from_url(OVERTON_HOST) else "openalex",
        )
        attempts = 0
        while True:
            paced_at = time.perf_counter()
            if shared_pacer is not None:
                shared_pacer.wait()
            if self._pacer is not None:
                self._pacer.wait()
            with self._pace_lock:
                if self._pacer is None:
                    self._wait_rate_limit()
                self.http_calls += 1
            sent_at = time.perf_counter()
            try:
                data = self._fetch(url, dict(params))
            except Exception as exc:
                redacted = _redacted_error(exc, host)
                _log_request(host, sent_at, redacted.status_code, sent_at - paced_at)
                try:
                    wait_s = retries.wait_after(exc)
                except tracing.Throttled as throttled:
                    # Built anew, so the provider's own error (its URL carries
                    # the key) is not chained to what the caller sees.
                    wait_s = None
                    cause: BaseException | None = tracing.Throttled(
                        name=throttled.name, waited_s=throttled.waited_s
                    )
                else:
                    cause = None
                if wait_s is None:
                    log.warning(
                        "search.http_failed",
                        host=host,
                        status_code=redacted.status_code,
                        attempts=attempts + 1,
                        params=_loggable_params(params),
                    )
                    raise redacted from cause
                log.warning(
                    "search.http_retry",
                    host=host,
                    status_code=redacted.status_code,
                    attempt=attempts + 1,
                )
                if redacted.status_code == 429:
                    (self._pacer or self)._pause_admission(RATE_LIMIT_PAUSE_S)
                _sleep(wait_s)
                if overton_retry_wait and redacted.status_code == 429:
                    _sleep(OVERTON_MIN_INTERVAL_S)
                attempts += 1
                continue

            # A fetch that returns has passed ``raise_for_status``: the provider answered 200.
            _log_request(host, sent_at, 200, sent_at - paced_at)
            if cache_key is not None and _cacheable_payload(data):
                _search_cache_set(cache_key, data, ttl_s=cache_ttl_s)
            return data


def _log_request(host: str, sent_at: float, status_code: int | None, pacing_wait_s: float) -> None:
    """Write one line for one search request: never the path, query, params or key."""
    log.info(
        "search.http_request",
        host=host,
        ms=round((time.perf_counter() - sent_at) * 1000),
        status_code=status_code,
        pacing_wait_ms=round(pacing_wait_s * 1000),
    )


class _SharedPacer(_TransportMixin):
    """The pacing of ``_TransportMixin`` alone, kept once for the whole process.

    The provider's rate is for the whole deployment, so each live process
    takes its share: the gap between two requests is the provider's gap
    times the live processes (``limits.live_workers``).
    """

    def __init__(self, min_interval_s: float) -> None:
        self._base_interval_s = min_interval_s
        self._last_request_at = None
        self._pace_lock = threading.Lock()

    @property
    def _min_interval_s(self) -> float:  # type: ignore[override]
        return self._base_interval_s * limits.live_workers()

    def wait(self) -> None:
        """Sleep until the interval has passed since the last request of any caller."""
        with self._pace_lock:
            self._wait_rate_limit()


# OpenAlex limits semantic search per key, not per backend object: every backend
# bundle in the process waits on this one pacer.
_OPENALEX_SEMANTIC_PACER = _SharedPacer(OPENALEX_SEMANTIC_MIN_INTERVAL_S)
# The same for every other OpenAlex request and for Overton: one pacer for
# each provider in the process, shared by every bundle the process builds.
_OPENALEX_PACER = _SharedPacer(OPENALEX_MIN_INTERVAL_S)
_OVERTON_PACER = _SharedPacer(OVERTON_MIN_INTERVAL_S)


def shared_pacer(provider: Literal["openalex", "overton"]) -> _SharedPacer:
    """Return the process's pacer of one search provider.

    Args:
        provider: ``openalex`` or ``overton``.

    Returns:
        The pacer every live backend of that provider in this process waits on.
    """
    return _OPENALEX_PACER if provider == "openalex" else _OVERTON_PACER


class OpenAlexLiveBackend(_TransportMixin):
    """Live OpenAlex backend over the Works API.

    Args:
        api_key: OpenAlex API key carried as a query parameter.
        email: Optional polite-pool email carried as ``mailto``.
        fetch: Optional injectable JSON fetcher for tests.
        pacer: The process's shared pacer for OpenAlex (:func:`shared_pacer`),
            or ``None`` for a backend that paces only itself.
    """

    name = "openalex"
    trust_class = "academic_aggregator"
    mode = "live"
    caps = BackendCaps(
        has_snowball=True,
        has_title_lookup=True,
        has_doi_lookup=True,
        has_semantic=True,
        has_id_lookup=True,
        has_forward=True,
    )
    _min_interval_s = OPENALEX_MIN_INTERVAL_S

    def __init__(
        self,
        api_key: str,
        *,
        email: str | None = None,
        fetch: _Fetch | None = None,
        pacer: _SharedPacer | None = None,
    ):
        self._api_key = api_key
        self._email = email
        self._init_transport(fetch, pacer)

    def search(
        self,
        query: str,
        *,
        wire_params: dict[str, str] | None = None,
        max_results: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return raw OpenAlex Work records for a sanitized keyword query.

        Args:
            query: Raw keyword or boolean query text.
            wire_params: Optional provider wire params from ``openalex_wire_params``.
            max_results: Optional result cap across pages.

        Returns:
            Raw OpenAlex Work dictionaries.
        """
        sanitized = sanitize_openalex_query(query)
        if not sanitized:
            return []
        filter_parts = [f"title_and_abstract.search:{sanitized}"]
        filter_parts.extend(_openalex_wire_filter_parts(wire_params))
        return self._fetch_works(filter_parts, max_results=max_results)

    def fetch_citations(
        self, record_id: str, *, max_results: int | None = None
    ) -> list[dict[str, Any]]:
        """Return OpenAlex Work records that cite the given Work ID.

        Args:
            record_id: Bare OpenAlex Work ID or canonical OpenAlex Work URL.
            max_results: Optional result cap across pages.

        Returns:
            Raw OpenAlex Work dictionaries.
        """
        work_id = _normalize_openalex_work_id(record_id)
        return self._fetch_works([f"cites:{work_id}"], max_results=max_results)

    def search_semantic(
        self,
        text: str,
        *,
        wire_params: dict[str, str] | None = None,
        max_results: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return one OpenAlex semantic-search page.

        Args:
            text: Semantic-search text.
            wire_params: Accepted OpenAlex filter wire parameters.
            max_results: Optional result cap for the single page.

        Returns:
            Raw OpenAlex Work dictionaries.
        """
        query = " ".join(text.split())
        if not query:
            return []
        limit = _result_limit(max_results, 50)
        if limit == 0:
            return []
        params = {
            **self._auth_params(),
            "search.semantic": query[:2000],
            "select": ",".join(OA_SELECT),
            "per-page": str(min(limit, 50)),
            "page": "1",
        }
        filter_parts = _openalex_wire_filter_parts(wire_params)
        if filter_parts:
            params["filter"] = ",".join(filter_parts)
        data = self._request_json(
            f"{OPENALEX_HOST}/works",
            params,
            shared_pacer=_OPENALEX_SEMANTIC_PACER,
        )
        return _results_array(data, _host_from_url(OPENALEX_HOST))[:limit]

    def lookup_ids(
        self, ids: list[str], *, wire_params: dict[str, str] | None = None
    ) -> list[dict[str, Any]]:
        """Return OpenAlex Works for IDs, resolved in 50-ID batches."""
        if not ids:
            return []
        filter_parts = _openalex_wire_filter_parts(wire_params)
        records: list[dict[str, Any]] = []
        normalized_ids = [_normalize_openalex_work_id(record_id) for record_id in ids]
        for chunk in _chunks(normalized_ids, _OPENALEX_REFERENCE_BATCH_SIZE):
            params = {
                **self._auth_params(),
                "filter": ",".join([f"ids.openalex:{'|'.join(chunk)}", *filter_parts]),
                "select": ",".join(OA_SELECT),
                "per-page": str(len(chunk)),
                "page": "1",
            }
            data = self._request_json(f"{OPENALEX_HOST}/works", params)
            records.extend(_results_array(data, _host_from_url(OPENALEX_HOST)))
        return records

    def fetch_citing(
        self,
        ids: list[str],
        *,
        wire_params: dict[str, str] | None = None,
        max_results: int | None = None,
        page: int = 1,
    ) -> list[dict[str, Any]]:
        """Return one OpenAlex page of works that cite any supplied work."""
        if page < 1:
            raise ValueError("page must be at least 1")
        if len(ids) > 100:
            raise ValueError("fetch_citing accepts at most 100 ids")
        if not ids:
            return []
        limit = _result_limit(max_results, 200)
        if limit == 0:
            return []
        normalized_ids = [_normalize_openalex_work_id(record_id) for record_id in ids]
        filter_parts = [f"cites:{'|'.join(normalized_ids)}"]
        filter_parts.extend(_openalex_wire_filter_parts(wire_params))
        params = {
            **self._auth_params(),
            "filter": ",".join(filter_parts),
            "select": ",".join(OA_SELECT),
            "per-page": str(min(limit, 200)),
            "page": str(page),
        }
        data = self._request_json(f"{OPENALEX_HOST}/works", params)
        return _results_array(data, _host_from_url(OPENALEX_HOST))[:limit]

    def fetch_by_id(self, record_id: str) -> dict[str, Any] | None:
        """Raise because OpenAlex exposes no fetch-by-id capability here."""
        raise NotImplementedError("OpenAlexLiveBackend caps.has_fetch_by_id=False")

    def fetch_references(
        self, record_ids: list[str], *, max_results: int | None = None
    ) -> list[dict[str, Any]]:
        """Batch-resolve OpenAlex reference Work IDs.

        Args:
            record_ids: Bare OpenAlex Work IDs or canonical OpenAlex Work URLs.
            max_results: Optional result cap across all batches.

        Returns:
            Raw OpenAlex Work dictionaries.
        """
        limit = _result_limit(max_results, _DEFAULT_MAX_RESULTS)
        if limit == 0 or not record_ids:
            return []

        records: list[dict[str, Any]] = []
        normalized_ids = [_normalize_openalex_work_id(record_id) for record_id in record_ids]
        for chunk in _chunks(normalized_ids, _OPENALEX_REFERENCE_BATCH_SIZE):
            remaining = limit - len(records)
            if remaining <= 0:
                break
            filter_part = f"ids.openalex:{'|'.join(chunk)}"
            records.extend(self._fetch_works([filter_part], max_results=remaining))
        return records[:limit]

    def lookup_title(self, title: str) -> list[dict[str, Any]]:
        """Return a small OpenAlex title-search page.

        Args:
            title: Raw title text.

        Returns:
            Raw OpenAlex Work dictionaries.
        """
        sanitized = sanitize_title_query(title)
        if not sanitized:
            return []
        return self._fetch_works([f"title.search:{sanitized}"], max_results=5)

    def lookup_dois(
        self, dois: list[str], *, max_results: int | None = None
    ) -> list[dict[str, Any]]:
        """Batch-resolve OpenAlex Work records by DOI.

        Args:
            dois: DOI identifiers, either bare or URL-prefixed.
            max_results: Optional cap across all DOI chunks.

        Returns:
            Raw OpenAlex Work dictionaries matching requested DOIs.
        """
        normalized = _unique_normalized_dois(dois)
        limit = _result_limit(max_results, len(normalized))
        if limit == 0 or not normalized:
            return []

        records: list[dict[str, Any]] = []
        for chunk in _chunks(normalized, _OPENALEX_REFERENCE_BATCH_SIZE):
            remaining = limit - len(records)
            if remaining <= 0:
                break
            params = {
                **self._auth_params(),
                "filter": f"doi:{'|'.join(chunk)}",
                "select": ",".join(OA_SELECT),
                "per-page": str(min(remaining, len(chunk), _OPENALEX_MAX_PER_PAGE)),
                "page": "1",
            }
            data = self._request_json(f"{OPENALEX_HOST}/works", params)
            page_results = _results_array(data, _host_from_url(OPENALEX_HOST))
            records.extend(page_results[:remaining])
        return records[:limit]

    def _fetch_works(
        self, filter_parts: list[str], *, max_results: int | None = None
    ) -> list[dict[str, Any]]:
        limit = _result_limit(max_results, _DEFAULT_MAX_RESULTS)
        if limit == 0:
            return []
        records: list[dict[str, Any]] = []
        page = 1
        while len(records) < limit:
            remaining = limit - len(records)
            per_page = min(remaining, _OPENALEX_MAX_PER_PAGE)
            params = {
                **self._auth_params(),
                "filter": ",".join(filter_parts),
                "select": ",".join(OA_SELECT),
                "per-page": str(per_page),
                "page": str(page),
            }
            # No-citation-floor guard on wire filter clauses only: the
            # *.search: values are sanitized free-text where the literal
            # phrase "cited_by_count" is data, not a filter.
            if any(
                "cited_by_count" in part
                for part in filter_parts
                if not part.startswith(("title_and_abstract.search:", "title.search:"))
            ):
                raise ValueError("OpenAlex cited_by_count filters are not allowed")

            data = self._request_json(f"{OPENALEX_HOST}/works", params)
            page_results = _results_array(data, _host_from_url(OPENALEX_HOST))
            records.extend(page_results[:remaining])
            if len(page_results) < per_page:
                break
            page += 1
        return records

    def _auth_params(self) -> dict[str, str]:
        params = {"api_key": self._api_key}
        if self._email:
            params["mailto"] = self._email
        return params


class OvertonLiveBackend(_TransportMixin):
    """Live Overton backend over the semantic documents endpoint.

    Args:
        api_key: Overton API key carried as a query parameter.
        fetch: Optional injectable JSON fetcher for tests.
        pacer: The process's shared pacer for Overton (:func:`shared_pacer`),
            or ``None`` for a backend that paces only itself.
    """

    name = "overton"
    trust_class = "grey_literature_aggregator"
    mode = "live"
    caps = BackendCaps(has_snowball=False, has_title_lookup=False, has_fetch_by_id=True)
    _min_interval_s = OVERTON_MIN_INTERVAL_S

    def __init__(
        self, api_key: str, *, fetch: _Fetch | None = None, pacer: _SharedPacer | None = None
    ):
        self._api_key = api_key
        # Per thread: the search loop sends several searches at once and reads
        # each search's counts in the thread that ran it.
        self._last = threading.local()
        self._init_transport(fetch, pacer)

    @property
    def last_pages(self) -> int | None:
        """Pages fetched by this thread's last search."""
        return cast(int | None, getattr(self._last, "pages", None))

    @last_pages.setter
    def last_pages(self, value: int | None) -> None:
        self._last.pages = value

    @property
    def last_post_filter_excluded(self) -> int | None:
        """Records the source-country filter dropped in this thread's last search."""
        return cast(int | None, getattr(self._last, "excluded", None))

    @last_post_filter_excluded.setter
    def last_post_filter_excluded(self, value: int | None) -> None:
        self._last.excluded = value

    def search(
        self,
        query: str,
        *,
        wire_params: dict[str, str] | None = None,
        max_results: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return raw Overton policy-document records for a semantic query.

        Args:
            query: Natural-language semantic search text.
            wire_params: Optional provider wire params from ``overton_wire_params``.
            max_results: Optional result cap across pages.

        Returns:
            Raw Overton policy-document dictionaries.
        """
        return self._search(
            query,
            wire_params=wire_params,
            max_results=max_results,
            source_country_post_filter=None,
        )

    def search_with_post_filter(
        self,
        query: str,
        *,
        wire_params: dict[str, str] | None = None,
        source_country_post_filter: list[str],
        max_results: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return Overton records filtered by source-country metadata.

        Args:
            query: Natural-language semantic search text.
            wire_params: Provider wire params from ``overton_wire_params``;
                never includes the post-filter key.
            source_country_post_filter: Overton display-country names accepted
                by the 2026-07-12 probe.
            max_results: Optional accepted-result cap across pages.

        Returns:
            Matching Overton policy-document dictionaries. Excluded records are
            counted in ``last_post_filter_excluded``.
        """
        return self._search(
            query,
            wire_params=wire_params,
            max_results=max_results,
            source_country_post_filter=set(source_country_post_filter),
        )

    def _search(
        self,
        query: str,
        *,
        wire_params: dict[str, str] | None,
        max_results: int | None,
        source_country_post_filter: set[str] | None,
    ) -> list[dict[str, Any]]:
        limit = _result_limit(max_results, _DEFAULT_MAX_RESULTS)
        self.last_post_filter_excluded = 0 if source_country_post_filter is not None else None
        self.last_pages = 0
        if limit == 0:
            return []

        params = {
            **_overton_wire_params(wire_params),
            "squery": query,
            "min_similarity": "0.3",
            "format": "json",
            "pp": str(_OVERTON_PAGE_SIZE),
            "sort": "relevance",
            "api_key": self._api_key,
        }
        records: list[dict[str, Any]] = []
        next_url: str | None = None
        while len(records) < limit:
            if next_url is None:
                data = self._request_json(
                    f"{OVERTON_HOST}/documents.php",
                    params,
                    overton_retry_wait=True,
                )
            else:
                data = self._request_json(next_url, {}, overton_retry_wait=True)
            response = _json_object(data, _host_from_url(OVERTON_HOST))
            self.last_pages = (self.last_pages or 0) + 1
            page_results = _results_array(response, _host_from_url(OVERTON_HOST))
            if source_country_post_filter is None:
                remaining = limit - len(records)
                records.extend(page_results[:remaining])
            else:
                for record in page_results:
                    if len(records) >= limit:
                        break
                    if _overton_source_country(record) in source_country_post_filter:
                        records.append(record)
                    else:
                        self.last_post_filter_excluded = (self.last_post_filter_excluded or 0) + 1
            if len(records) >= limit:
                break
            # An empty page that still advertises next_page_url must not be
            # followed: zero progress per iteration would loop (and egress)
            # unboundedly on a buggy or hostile endpoint (015 security lane).
            if not page_results:
                break
            next_page_url = _overton_next_page_url(response)
            if next_page_url is None:
                break
            next_url = _validate_overton_next_page_url(next_page_url)
        return records

    def fetch_by_id(self, record_id: str) -> dict[str, Any] | None:
        """Return an Overton document only when its ID exactly matches.

        Args:
            record_id: Non-empty, whitespace-free policy document identifier.

        Returns:
            The matching record, or ``None`` when it is absent or mismatched.
        """
        if not isinstance(record_id, str) or not record_id or any(c.isspace() for c in record_id):
            raise ValueError("record_id must be a non-empty string without whitespace")
        data = self._request_json(
            f"{OVERTON_HOST}/documents.php",
            {
                "policy_document_id": record_id,
                "format": "json",
                "pp": "1",
                "api_key": self._api_key,
            },
            overton_retry_wait=True,
        )
        results = _results_array(data, _host_from_url(OVERTON_HOST))
        if not results or results[0].get("policy_document_id") != record_id:
            return None
        return results[0]

    def search_semantic(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        """Raise because Overton exposes no OpenAlex semantic capability."""
        raise NotImplementedError("OvertonLiveBackend caps.has_semantic=False")

    def lookup_ids(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        """Raise because Overton exposes no OpenAlex ID-lookup capability."""
        raise NotImplementedError("OvertonLiveBackend caps.has_id_lookup=False")

    def fetch_citing(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        """Raise because Overton exposes no OpenAlex forward capability."""
        raise NotImplementedError("OvertonLiveBackend caps.has_forward=False")

    def fetch_citations(
        self, record_id: str, *, max_results: int | None = None
    ) -> list[dict[str, Any]]:
        """Raise because Overton v1 declares no snowball capability.

        Args:
            record_id: Ignored; the call always raises.
            max_results: Ignored; the call always raises.

        Raises:
            NotImplementedError: Always — ``caps.has_snowball`` is False.
        """
        raise NotImplementedError("OvertonLiveBackend caps.has_snowball=False")

    def fetch_references(
        self, record_ids: list[str], *, max_results: int | None = None
    ) -> list[dict[str, Any]]:
        """Raise because Overton v1 declares no snowball capability.

        Args:
            record_ids: Ignored; the call always raises.
            max_results: Ignored; the call always raises.

        Raises:
            NotImplementedError: Always — ``caps.has_snowball`` is False.
        """
        raise NotImplementedError("OvertonLiveBackend caps.has_snowball=False")

    def lookup_title(self, title: str) -> list[dict[str, Any]]:
        """Raise because Overton v1 declares no title-lookup capability.

        Args:
            title: Ignored; the call always raises.

        Raises:
            NotImplementedError: Always — ``caps.has_title_lookup`` is False.
        """
        raise NotImplementedError("OvertonLiveBackend caps.has_title_lookup=False")

    def lookup_dois(
        self, dois: list[str], *, max_results: int | None = None
    ) -> list[dict[str, Any]]:
        """Raise because Overton v1 declares no DOI-lookup capability.

        Args:
            dois: Ignored; the call always raises.
            max_results: Ignored; the call always raises.

        Raises:
            NotImplementedError: Always — ``caps.has_doi_lookup`` is False.
        """
        raise NotImplementedError("OvertonLiveBackend caps.has_doi_lookup=False")


def live_search_backends(
    *, openalex_fetch: _Fetch | None = None, overton_fetch: _Fetch | None = None
) -> list[OpenAlexLiveBackend | OvertonLiveBackend]:
    """Build live search backends from environment keys.

    Args:
        openalex_fetch: Optional injectable OpenAlex JSON fetcher.
        overton_fetch: Optional injectable Overton JSON fetcher.

    Returns:
        OpenAlex and Overton live backend instances, in acquire order.

    Raises:
        RuntimeError: If a required live provider key is missing.
    """
    openalex_key = os.environ.get("OPENALEX_API_KEY")
    if not openalex_key:
        raise RuntimeError("OPENALEX_API_KEY is required for live search")
    overton_key = os.environ.get("OVERTON_API_KEY")
    if not overton_key:
        raise RuntimeError("OVERTON_API_KEY is required for live search")
    email = os.environ.get("OPENALEX_EMAIL")
    return [
        OpenAlexLiveBackend(
            openalex_key, email=email, fetch=openalex_fetch, pacer=shared_pacer("openalex")
        ),
        OvertonLiveBackend(overton_key, fetch=overton_fetch, pacer=shared_pacer("overton")),
    ]


def _openalex_wire_filter_parts(wire_params: dict[str, str] | None) -> list[str]:
    if not wire_params:
        return []
    unknown = set(wire_params) - _OPENALEX_ALLOWED_WIRE_KEYS
    if unknown:
        raise ValueError(f"unknown OpenAlex wire param(s): {sorted(unknown)}")
    filter_value = wire_params.get("filter", "").strip()
    if not filter_value:
        return []
    if "cited_by_count" in filter_value:
        raise ValueError("OpenAlex cited_by_count filters are not allowed")
    return [filter_value]


def _overton_wire_params(wire_params: dict[str, str] | None) -> dict[str, str]:
    if not wire_params:
        return {}
    unknown = set(wire_params) - _OVERTON_ALLOWED_WIRE_KEYS
    protected = set(wire_params) & _PROTECTED_OVERTON_PARAMS
    if unknown or protected:
        blocked = sorted(unknown | protected)
        raise ValueError(f"unknown Overton wire param(s): {blocked}")
    return dict(wire_params)


def _overton_source_country(record: dict[str, Any]) -> str | None:
    source = record.get("source")
    if not isinstance(source, dict):
        return None
    country = source.get("country")
    return country if isinstance(country, str) else None


def _result_limit(max_results: int | None, default: int) -> int:
    if max_results is None:
        return default
    if max_results < 0:
        raise ValueError("max_results must be non-negative")
    return max_results


def _chunks(values: list[str], size: int) -> Iterable[list[str]]:
    for i in range(0, len(values), size):
        yield values[i : i + size]


def _normalize_doi_for_filter(doi: str) -> str | None:
    # Behavioral twin of acquire.normalize_doi (the cross-backend identity
    # key). Kept local so the transport module never imports the DB layer;
    # any prefix-handling change must land in both.
    candidate = doi.strip().lower()
    for prefix in (
        "https://doi.org/",
        "http://doi.org/",
        "https://dx.doi.org/",
        "http://dx.doi.org/",
    ):
        if candidate.startswith(prefix):
            candidate = candidate[len(prefix) :]
            break
    return candidate or None


def _unique_normalized_dois(dois: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for doi in dois:
        normalized = _normalize_doi_for_filter(doi)
        if normalized is None or normalized in seen:
            continue
        seen.add(normalized)
        out.append(normalized)
    return out


def _normalize_openalex_work_id(record_id: str) -> str:
    candidate = record_id.strip()
    for prefix in (
        "https://openalex.org/",
        "http://openalex.org/",
        "https://api.openalex.org/works/",
        "http://api.openalex.org/works/",
    ):
        if candidate.startswith(prefix):
            candidate = candidate[len(prefix) :]
            break
    if not _OPENALEX_WORK_ID_RE.fullmatch(candidate):
        raise ValueError("record_id must be a plain OpenAlex Work ID or URL")
    return candidate


def _host_from_url(url: str) -> str:
    parsed = urlparse(url)
    return parsed.hostname or parsed.netloc or url


def _search_cache_ttl_s() -> float:
    raw = os.environ.get("POLICY_ATLAS_SEARCH_CACHE_TTL_S")
    if raw is None:
        return _DEFAULT_SEARCH_CACHE_TTL_S
    try:
        return float(raw)
    except ValueError:
        log.warning("search.cache_ttl_invalid")
        return _DEFAULT_SEARCH_CACHE_TTL_S


def _search_cache_key(url: str, params: dict[str, str]) -> _SearchCacheKey:
    parsed = urlparse(url)
    pairs = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key not in _CACHE_CREDENTIAL_PARAMS
    ]
    pairs.extend(
        (key, value) for key, value in params.items() if key not in _CACHE_CREDENTIAL_PARAMS
    )
    return (
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        tuple(sorted((str(key), str(value)) for key, value in pairs)),
    )


def _search_cache_get(key: _SearchCacheKey, *, ttl_s: float) -> Any | None:
    # Lock + pop: concurrent walks can race the TTL check-then-delete;
    # an unlocked `del` here raised KeyError when two threads expired the same entry.
    with _SEARCH_CACHE_LOCK:
        cached = _SEARCH_CACHE.get(key)
        if cached is None:
            return None
        cached_at, blob = cached
        if _monotonic() - cached_at >= ttl_s:
            _SEARCH_CACHE.pop(key, None)
            return None
        _SEARCH_CACHE.move_to_end(key)
    # A fresh parse gives every caller its own objects, so edits never reach the cache.
    return json.loads(blob)


def _search_cache_set(key: _SearchCacheKey, payload: Any, *, ttl_s: float) -> None:
    """Store one response, then drop expired entries and the least recently used over the limits.

    Expired entries go on every write, so dead entries never crowd out live
    ones. A process that falls idle keeps what it last held, at most the size
    limit, until its next search.
    """
    try:
        blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    except (TypeError, ValueError):
        return
    if len(blob) > _SEARCH_CACHE_MAX_BYTES:
        return
    now = _monotonic()
    with _SEARCH_CACHE_LOCK:
        _SEARCH_CACHE[key] = (now, blob)
        _SEARCH_CACHE.move_to_end(key)
        # Use moves entries to the end, so expired ones can sit anywhere: check all
        # (at most a few hundred).
        for stale in [k for k, (at, _) in _SEARCH_CACHE.items() if now - at >= ttl_s]:
            del _SEARCH_CACHE[stale]
        total = sum(len(stored) for _, stored in _SEARCH_CACHE.values())
        while total > _SEARCH_CACHE_MAX_BYTES or len(_SEARCH_CACHE) > _SEARCH_CACHE_MAX_ENTRIES:
            _, (_, evicted) = _SEARCH_CACHE.popitem(last=False)
            total -= len(evicted)


def _cacheable_payload(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    results = data.get("results")
    return isinstance(results, list) and all(isinstance(item, dict) for item in results)


def _loggable_params(params: dict[str, str]) -> dict[str, str]:
    """Request params with credentials and bulk noise removed, safe to log.

    Both providers carry their key as a query PARAMETER (``api_key``), so the
    raw params — and the full URL — must never reach a log. What is left is the
    part worth reading: OpenAlex's ``filter`` and Overton's ``squery`` carry the
    generated query text, which is what identifies a failed call.

    ``select`` is dropped for length only: it is the same 24-field constant on
    every OpenAlex call and would bury the query it sits beside.

    An Overton paging request sends no params at all (the whole request is the
    validated ``next_page_url``), so an empty dict here means "a page 2+ fetch",
    not "nothing was sent".
    """
    return {k: v for k, v in params.items() if k not in _UNLOGGABLE_PARAMS}


def _redacted_error(exc: Exception, host: str) -> SearchTransportError:
    if isinstance(exc, SearchTransportError):
        return SearchTransportError(status_code=exc.status_code, host=host)
    status_code = _status_code(exc)
    return SearchTransportError(status_code=status_code, host=host)


def _status_code(exc: Exception) -> int | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return int(exc.response.status_code)
    return None


def _failure_kind(exc: BaseException) -> tracing.FailureKind | None:
    """How the one retry rule treats a failed search request.

    A 429 is a throttle. A timeout, a dropped or refused connection, a request
    that never got an answer, and a 500/502/503/504 are transient. Anything
    else (a 400, a refused key) would fail the same way again.
    """
    if isinstance(exc, httpx.TransportError):
        return "transient"
    if isinstance(exc, SearchTransportError):
        status: int | None = exc.status_code
    elif isinstance(exc, httpx.HTTPStatusError):
        status = int(exc.response.status_code)
    else:
        return None
    if status == 429:
        return "throttle"
    if status is None or status in _RETRYABLE_STATUSES:
        return "transient"
    return None


def _json_object(data: Any, host: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise SearchTransportError(status_code=None, host=host)
    return cast(dict[str, Any], data)


def _results_array(data: Any, host: str) -> list[dict[str, Any]]:
    obj = _json_object(data, host)
    results = obj.get("results")
    if not isinstance(results, list):
        raise SearchTransportError(status_code=None, host=host)
    records: list[dict[str, Any]] = []
    for item in results:
        if not isinstance(item, dict):
            raise SearchTransportError(status_code=None, host=host)
        records.append(cast(dict[str, Any], item))
    return records


def _overton_next_page_url(response: dict[str, Any]) -> str | None:
    value = response.get("next_page_url")
    query = response.get("query")
    if value is None and isinstance(query, dict):
        value = query.get("next_page_url")
    if value is None or value is False or value == "":
        return None
    if not isinstance(value, str):
        raise SearchTransportError(status_code=None, host=_host_from_url(OVERTON_HOST))
    return value


def _validate_overton_next_page_url(next_page_url: str) -> str:
    parsed = urlparse(next_page_url)
    if parsed.scheme != "https" or parsed.hostname != "app.overton.io":
        raise SearchTransportError(status_code=None, host=parsed.hostname or "")
    return next_page_url


# --- Crossref abstracts -------------------------------------------
# Many OpenAlex works carry a DOI but no abstract. Crossref often has the
# publisher's abstract, marked up in JATS (an XML format publishers use). One
# lookup per DOI, in parallel, with a short timeout; any failure means no
# abstract, never an error. The theory-of-change link pick calls this only
# when its model backend is live.

CROSSREF_URL = "https://api.crossref.org/works/{doi}"
CROSSREF_TIMEOUT_S = 5.0
#: Crossref's polite pool allows about 3 requests at once.
CROSSREF_WORKERS = 3

_TAG = re.compile(r"<[^>]+>")


def _plain(jats: str) -> str:
    """JATS markup to plain text: tags dropped, entities decoded, spaces collapsed."""
    text = " ".join(html.unescape(_TAG.sub(" ", jats)).split())
    return text.removeprefix("Abstract ").strip()


def _user_agent() -> str:
    # Crossref's "polite pool": a contact address in the User-Agent.
    email = os.environ.get("OPENALEX_EMAIL")
    return f"PolicyAtlas/1.0 (mailto:{email})" if email else "PolicyAtlas/1.0"


def crossref_abstracts(dois: list[str], *, client: httpx.Client | None = None) -> dict[str, str]:
    """Look up each DOI's abstract on Crossref.

    Args:
        dois: DOIs, bare (``10.1/abc``).
        client: Optional HTTP client (tests pass one with a mock transport).

    A failed lookup is retried by the one retry rule, as a search is (a 429,
    a timeout, a dropped connection, a server error). One summary line is
    logged per call.

    Returns:
        DOI → plain-text abstract, for the DOIs Crossref had one for.
    """
    if not dois:
        return {}
    http = client or httpx.Client(timeout=CROSSREF_TIMEOUT_S, headers={"User-Agent": _user_agent()})

    def one(doi: str) -> tuple[str, str | None, bool]:
        """``(doi, abstract or None, whether the lookup failed)``."""
        url = CROSSREF_URL.format(doi=quote(doi, safe="/"))
        retries = tracing.Retries(
            name="crossref", classify=_failure_kind, rand=_random, provider="crossref"
        )
        try:
            while True:
                try:
                    response = http.get(url)
                    response.raise_for_status()
                    break
                except Exception as exc:  # noqa: BLE001 - sorted by the retry rule
                    wait_s = retries.wait_after(exc)
                    if wait_s is None:
                        raise
                    _sleep(wait_s)
            jats = response.json().get("message", {}).get("abstract")
        except Exception as exc:  # noqa: BLE001 - a missing abstract is not an error
            log.debug("crossref.abstract_failed", doi=doi, error_type=type(exc).__name__)
            return doi, None, True
        return doi, (_plain(jats) or None) if isinstance(jats, str) else None, False

    try:
        with ThreadPoolExecutor(max_workers=CROSSREF_WORKERS) as executor:
            results = list(executor.map(one, dois))
    finally:
        if client is None:
            http.close()
    found = {doi: text for doi, text, _ in results if text}
    failed = sum(1 for _, _, error in results if error)
    log.info(
        "crossref.summary",
        asked=len(dois),
        found=len(found),
        no_abstract=len(dois) - len(found) - failed,
        failed=failed,
    )
    return found

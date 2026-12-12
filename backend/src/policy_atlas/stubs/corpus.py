"""Test documents and the stub searches that find them, for load tests.

In plain words: a load test must not fetch documents from other people's
websites, and its documents must never be mistaken for real ones. So:

- The test documents are made by this module: :data:`DOCUMENT_COUNT` web pages
  of ordinary size, each carrying the line :data:`MARKER` and its own number.
  No real document has that line, so no test document has the same bytes (the
  same ``body_hash``, the key of the shared document store, ADR 0043) as a real
  one: a stub run's stored documents and vectors can never be reused by a real
  task, and a real task's can never be reused by a stub run.
- ``STUB_DOCUMENTS`` says where the documents are read from: unset, they are
  made in memory; a folder path, they are read from that folder; or
  ``s3://bucket/prefix``, they are read from our own bucket (fill either with
  ``scripts/load/make_stub_documents.py``). ``STUB_DOCUMENT_COUNT`` uses only
  the first N documents (a smaller corpus for a quick run). In the cloud the ingest function
  fetches them by their bucket address, so they still come from our bucket.
- The stub searches (``openalex`` and ``overton``) answer each query with
  records that point at those documents, and wait as long as the profile says.
- The stub fetcher serves only those addresses; any other address is "not
  found", and a file without the marker is refused.
"""

from __future__ import annotations

import functools
import hashlib
import random
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import botocore.exceptions

from policy_atlas.evidence_search.sourcing.acquire import BackendCaps
from policy_atlas.evidence_search.sourcing.ingest_full_text import FetchResult
from policy_atlas.stubs.timing import StubClock

DOCUMENTS_ENV = "STUB_DOCUMENTS"
COUNT_ENV = "STUB_DOCUMENT_COUNT"
MARKER = "Policy Atlas load-test stub document"
DOCUMENT_COUNT = 200
#: The host of the made-in-memory and folder documents. ``.invalid`` never resolves.
LOCAL_HOST = "stub-documents.invalid"
#: Records one stub search returns when the caller names no size.
RECORDS_PER_SEARCH = 50

_TOPICS = (
    "housing", "employment", "health", "schools", "transport", "income", "skills", "childcare",
)
_WORDS = (
    "policy", "evidence", "programme", "outcome", "employment", "young", "people", "training",
    "council", "support", "housing", "health", "school", "local", "national", "evaluation",
    "trial", "cohort", "survey", "effect", "impact", "cost", "benefit", "income", "wage",
    "subsidy", "mentoring", "guarantee", "placement", "apprenticeship", "skills", "region",
    "city", "rural", "urban", "government", "department", "funding", "pilot", "participants",
    "control", "increase", "decrease", "reduction", "rate", "measure", "analysis", "data",
    "year", "month", "report", "finding",
)


def document_name(number: int) -> str:
    """The file name of test document ``number``."""
    return f"stub-{number:04d}.html"


def stub_document(number: int) -> bytes:
    """Make test document ``number``: an HTML page of 20,000 to 120,000 characters.

    The same number always gives the same bytes.

    Args:
        number: From 0 to ``DOCUMENT_COUNT - 1``.

    Returns:
        The page, UTF-8.
    """
    rand = random.Random(number)
    target = rand.randint(20_000, 120_000)
    parts = [
        "<!doctype html><html><head>",
        f"<title>Stub study {number}: effects of a local programme</title></head><body>",
        f"<h1>Stub study {number}</h1><p>{MARKER} {number}.</p>",
    ]
    size = sum(map(len, parts))
    while size < target:
        sentence_count = rand.randint(4, 9)
        sentences = []
        for _ in range(sentence_count):
            words = rand.choices(_WORDS, k=rand.randint(8, 22))
            sentences.append(" ".join(words).capitalize() + ".")
        paragraph = "<p>" + " ".join(sentences) + "</p>"
        parts.append(paragraph)
        size += len(paragraph)
    parts.append("</body></html>")
    return "".join(parts).encode("utf-8")


def _number_of(name: str, count: int = DOCUMENT_COUNT) -> int | None:
    stem = name.removeprefix("stub-").removesuffix(".html")
    if not stem.isdigit() or name != document_name(int(stem)):
        return None
    number = int(stem)
    return number if number < count else None


@functools.cache
def _s3_client(region: str) -> Any:
    import boto3

    return boto3.client("s3", region_name=region)


@dataclass(frozen=True)
class DocumentSource:
    """Where the test documents are read from (see the module docstring).

    Args:
        folder: A folder of files made by ``make_stub_documents.py``.
        bucket: Our bucket of those files.
        prefix: The key prefix inside the bucket.
        region: The bucket's AWS region, for its address.
        count: How many of the documents the searches use (the first ``count``).
    """

    folder: Path | None = None
    bucket: str | None = None
    prefix: str = ""
    region: str = "eu-west-2"
    count: int = DOCUMENT_COUNT

    def _base(self) -> str:
        if self.bucket is None:
            return f"https://{LOCAL_HOST}/"
        path = f"{self.prefix}/" if self.prefix else ""
        return f"https://{self.bucket}.s3.{self.region}.amazonaws.com/{path}"

    def url(self, number: int) -> str:
        """The address of test document ``number``."""
        return self._base() + document_name(number)

    def name_of(self, url: str) -> str | None:
        """The document name in ``url``, or ``None`` when the address is not ours."""
        base = self._base()
        if not url.startswith(base):
            return None
        name = url[len(base) :]
        return name if _number_of(name, self.count) is not None else None

    def read(self, name: str) -> bytes | None:
        """The bytes of one test document, or ``None`` when it is missing."""
        number = _number_of(name, self.count)
        if number is None:
            return None
        if self.folder is not None:
            path = self.folder / name
            return path.read_bytes() if path.is_file() else None
        if self.bucket is None:
            return stub_document(number)
        key = f"{self.prefix}/{name}" if self.prefix else name
        try:
            response = _s3_client(self.region).get_object(Bucket=self.bucket, Key=key)
        except botocore.exceptions.ClientError:
            return None
        body: bytes = response["Body"].read()
        return body


def source_from_env(env: Mapping[str, str]) -> DocumentSource:
    """Read ``STUB_DOCUMENTS`` and ``STUB_DOCUMENT_COUNT`` (see the module docstring).

    Args:
        env: The environment; ``AWS_REGION`` names the bucket's region.

    Returns:
        The document source.

    Raises:
        ValueError: An ``s3://`` value names no bucket, a folder does not exist,
            or the count is not a whole number from 1 to :data:`DOCUMENT_COUNT`.
    """
    raw_count = env.get(COUNT_ENV, "").strip() or str(DOCUMENT_COUNT)
    if not raw_count.isdigit() or not 1 <= int(raw_count) <= DOCUMENT_COUNT:
        raise ValueError(f"{COUNT_ENV} must be a whole number from 1 to {DOCUMENT_COUNT}")
    count = int(raw_count)
    raw = env.get(DOCUMENTS_ENV, "").strip()
    if not raw:
        return DocumentSource(count=count)
    if raw.startswith("s3://"):
        bucket, _, prefix = raw.removeprefix("s3://").partition("/")
        if not bucket:
            raise ValueError(f"{DOCUMENTS_ENV} names no bucket: {raw!r}")
        region = env.get("AWS_REGION") or "eu-west-2"
        return DocumentSource(bucket=bucket, prefix=prefix.strip("/"), region=region, count=count)
    folder = Path(raw)
    if not folder.is_dir():
        raise ValueError(f"{DOCUMENTS_ENV} is not a folder: {raw!r}")
    return DocumentSource(folder=folder, count=count)


class StubDocumentFetcher:
    """Serves the test documents, and nothing else.

    Args:
        source: Where the documents are.
        clock: Waits as long as a real fetch (``fetch`` in the profile).
    """

    mode = "fixture"

    def __init__(self, source: DocumentSource, clock: StubClock) -> None:
        self._source = source
        self._clock = clock

    def fetch(self, url: str) -> FetchResult:
        """Return a test document, or ``not_found`` for any other address.

        Args:
            url: The address a search record gave.

        Returns:
            The document, or ``not_found`` when the address is not a test
            document's or the file lacks :data:`MARKER`.
        """
        name = self._source.name_of(url)
        if name is None:
            return FetchResult(status="error", error="not_found")
        self._clock.wait("fetch")
        body = self._source.read(name)
        if body is None or MARKER.encode() not in body:
            return FetchResult(status="error", error="not_found")
        return FetchResult(status="ok", content_type="text/html", body=body)


def _pick(query: str, index: int, count: int) -> int:
    """The document a query's ``index``-th record points at, the same each time."""
    digest = hashlib.sha256(f"{query}\0{index}".encode()).hexdigest()
    return int(digest[:8], 16) % count


class StubSearchBackend:
    """A stand-in for OpenAlex or Overton whose records name the test documents.

    Args:
        name: ``openalex`` or ``overton``.
        source: Where the test documents are (their addresses go in the records).
        clock: Waits as long as a real search (``search.<name>`` in the profile).
    """

    mode = "stub"

    def __init__(self, name: str, source: DocumentSource, clock: StubClock) -> None:
        if name not in ("openalex", "overton"):
            raise ValueError(f"no stub search named {name!r}")
        self.name = name
        self.trust_class = (
            "academic_aggregator" if name == "openalex" else "grey_literature_aggregator"
        )
        self.caps = BackendCaps(
            has_snowball=False, has_title_lookup=False, has_semantic=name == "openalex"
        )
        self._source = source
        self._clock = clock

    def search(
        self,
        query: str,
        *,
        wire_params: dict[str, str] | None = None,
        max_results: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return up to ``max_results`` records (default :data:`RECORDS_PER_SEARCH`)."""
        self._clock.wait(f"search.{self.name}")
        count = min(max_results or RECORDS_PER_SEARCH, RECORDS_PER_SEARCH)
        return [self._record(query, index) for index in range(count)]

    def search_semantic(
        self,
        text: str,
        *,
        wire_params: dict[str, str] | None = None,
        max_results: int | None = None,
    ) -> list[dict[str, Any]]:
        """Answer a semantic search as an ordinary one."""
        return self.search(text, wire_params=wire_params, max_results=max_results)

    def fetch_citing(
        self,
        ids: list[str],
        *,
        wire_params: dict[str, str] | None = None,
        max_results: int | None = None,
        page: int = 1,
    ) -> list[dict[str, Any]]:
        """Works citing the given ones: none (the stub corpus has no citations)."""
        return []

    def fetch_citations(self, record_id: str, *, max_results: int | None = None) -> list[Any]:
        """Not offered (``caps.has_snowball`` is false)."""
        raise NotImplementedError

    def fetch_references(
        self, record_ids: list[str], *, max_results: int | None = None
    ) -> list[Any]:
        """Not offered (``caps.has_snowball`` is false)."""
        raise NotImplementedError

    def lookup_title(self, title: str) -> list[Any]:
        """Not offered (``caps.has_title_lookup`` is false)."""
        raise NotImplementedError

    def lookup_dois(self, dois: list[str], *, max_results: int | None = None) -> list[Any]:
        """Not offered (``caps.has_doi_lookup`` is false)."""
        raise NotImplementedError

    def _record(self, query: str, index: int) -> dict[str, Any]:
        # One record for each document, as a real provider has one record for
        # each work: different queries find overlapping documents, so a run's
        # corpus stops growing at the source's count for each provider.
        number = _pick(f"{self.name}\0{query}", index, self._source.count)
        record_id = f"{number:04d}"
        url = self._source.url(number)
        title = f"{_TOPICS[number % len(_TOPICS)].capitalize()} study {number}: a local programme"
        # "[stub-theme: ...]" is the stub grouping steps' own marker for a theme.
        topic = _TOPICS[number % len(_TOPICS)]
        abstract = (
            f"{MARKER} {number}. [stub-theme: {topic}] A study of a local programme. It "
            "reports outcomes for participants against a comparison group over two years."
        )
        if self.name == "overton":
            return {
                "policy_document_id": f"stub-{record_id}",
                "title": title,
                "snippet": abstract,
                "published_on": f"{2010 + number % 15}-06-01",
                "document_url": url,
                "pdf_url": url,
                "languages": ["en"],
                "source": {"type": "government", "title": "Stub publisher"},
            }
        words = abstract.split()
        index_map: dict[str, list[int]] = {}
        for position, word in enumerate(words):
            index_map.setdefault(word, []).append(position)
        return {
            "id": f"https://openalex.org/Wstub{record_id}",
            "display_name": title,
            "abstract_inverted_index": index_map,
            "publication_year": 2010 + number % 15,
            "publication_date": f"{2010 + number % 15}-01-01",
            "doi": None,
            "language": "en",
            "type": "article",
            "primary_location": {"source": {"display_name": "Stub journal"}},
            "best_oa_location": {"pdf_url": url, "is_oa": True},
            "open_access": {"is_oa": True, "oa_url": url},
            "authorships": [],
        }

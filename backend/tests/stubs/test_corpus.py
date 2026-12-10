"""Test documents come from our own store, and can never share a stored body with a real one."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from policy_atlas.evidence_search.sourcing.acquire import _MAPPERS
from policy_atlas.evidence_search.sourcing.ingest_full_text import candidate_urls
from policy_atlas.stubs.corpus import (
    DOCUMENT_COUNT,
    MARKER,
    DocumentSource,
    StubDocumentFetcher,
    StubSearchBackend,
    document_name,
    source_from_env,
    stub_document,
)
from policy_atlas.stubs.timing import CallProfile, Profile, StubClock

_REAL_DOCUMENTS = Path(__file__).resolve().parents[1] / "data" / "fulltext"


def _clock() -> StubClock:
    return StubClock(Profile({}), sleep=lambda _: None)


def test_the_fetcher_serves_no_address_but_a_test_documents() -> None:
    fetcher = StubDocumentFetcher(DocumentSource(), _clock())

    for url in (
        "https://example.org/report.pdf",
        "https://stub-documents.invalid/../etc/passwd",
        "https://stub-documents.invalid/stub-9999.html",
        "http://stub-documents.invalid/stub-0001.html",
    ):
        assert fetcher.fetch(url).error == "not_found", url

    served = fetcher.fetch(DocumentSource().url(1))
    assert served.status == "ok" and served.body == stub_document(1)


def test_no_test_document_has_the_bytes_of_a_real_document() -> None:
    real = {
        hashlib.sha256(path.read_bytes()).hexdigest() for path in _REAL_DOCUMENTS.iterdir()
    }
    stub = [stub_document(number) for number in range(DOCUMENT_COUNT)]

    assert all(MARKER.encode() in body for body in stub)
    assert real.isdisjoint(hashlib.sha256(body).hexdigest() for body in stub)
    assert len({hashlib.sha256(body).hexdigest() for body in stub}) == DOCUMENT_COUNT


def test_a_file_in_the_document_folder_without_the_marker_is_refused(tmp_path: Path) -> None:
    (tmp_path / document_name(2)).write_bytes(b"<html><body>a real report</body></html>")
    (tmp_path / document_name(3)).write_bytes(stub_document(3))
    source = source_from_env({"STUB_DOCUMENTS": str(tmp_path)})
    fetcher = StubDocumentFetcher(source, _clock())

    assert fetcher.fetch(source.url(2)).error == "not_found"
    assert fetcher.fetch(source.url(3)).status == "ok"


def test_a_bucket_source_gives_addresses_in_our_own_bucket() -> None:
    source = source_from_env(
        {"STUB_DOCUMENTS": "s3://pa-load-docs/stub/", "AWS_REGION": "eu-west-2"}
    )

    assert source.url(7) == "https://pa-load-docs.s3.eu-west-2.amazonaws.com/stub/stub-0007.html"
    assert source.name_of(source.url(7)) == "stub-0007.html"


def test_a_document_source_that_is_not_a_folder_stops_the_start(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="STUB_DOCUMENTS"):
        source_from_env({"STUB_DOCUMENTS": str(tmp_path / "missing")})


@pytest.mark.parametrize("name", ["openalex", "overton"])
def test_a_stub_search_records_full_text_address_is_a_test_document(name: str) -> None:
    source = DocumentSource()
    waited: list[float] = []
    profile = Profile({f"search.{name}": CallProfile(duration_s=((0, 2.7), (1, 2.7)))})
    backend = StubSearchBackend(name, source, StubClock(profile, sleep=waited.append))

    records = backend.search("youth unemployment", max_results=5)

    assert waited == [2.7]
    assert len(records) == 5
    for record in records:
        mapped = _MAPPERS[name](record)
        assert mapped is not None
        metadata = {"backend": name, "provider_fields": mapped["provider_fields"]}
        urls = candidate_urls(metadata)
        assert urls and all(source.name_of(url) is not None for url in urls)

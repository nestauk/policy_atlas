"""Open copies: the full-text fetch tries the open copies OpenAlex lists when the
first address fails, through the same address guard and inside the document's
time budget."""

import socket
import time
import uuid
from contextlib import nullcontext
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core.schema import task_source_snapshot
from policy_atlas.evidence_search.sourcing.acquire import _map_openalex_work
from policy_atlas.evidence_search.sourcing.fetch_live import LiveDocumentFetcher
from policy_atlas.evidence_search.sourcing.ingest_document import ingest_document
from policy_atlas.evidence_search.sourcing.ingest_full_text import (
    IngestFullTextContext,
    ingest_full_text_sources,
)
from policy_atlas.runtime.step_io import StepIO
from tests.evidence_search.sourcing.light_corpus import light_document
from tests.evidence_search.sourcing.test_ingest_full_text import _seed_relevant_acquired
from tests.helpers import oa_record, seed_scope, seed_task_and_run

PUBLIC_IP = "93.184.216.34"
PUBLISHER = "https://publisher.example/article"
COPY = "https://repository.example/copy.pdf"


def _meta(open_copies: list[str]) -> dict[str, Any]:
    return {
        "backend": "openalex",
        "provider_fields": {
            "primary_location": {"landing_page_url": PUBLISHER},
            "open_copy_urls": open_copies,
        },
    }


def _fetcher(requests: list[str], publisher_status: int = 403) -> LiveDocumentFetcher:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.host == "publisher.example":
            return httpx.Response(publisher_status, content=b"No")
        return httpx.Response(
            200, headers={"content-type": "application/pdf"},
            content=light_document("frontiers_getting_ready_2018.pdf"),
        )

    def resolver(host: str, port: int) -> list[Any]:
        ip = "10.0.0.7" if host == "intranet.example" else PUBLIC_IP
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    return LiveDocumentFetcher(
        resolver=resolver, sleep=lambda _s: None, transport=httpx.MockTransport(handler)
    )


def _status(conn: Connection, tss_id: uuid.UUID) -> tuple[str, str | None]:
    row = conn.execute(
        select(
            task_source_snapshot.c.full_text_status, task_source_snapshot.c.full_text_error
        ).where(task_source_snapshot.c.task_source_snapshot_id == tss_id)
    ).one()
    return row.full_text_status, row.full_text_error


def _ingest(
    conn: Connection, meta: dict[str, Any], requests: list[str]
) -> tuple[dict[str, Any], uuid.UUID]:
    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    tss_id = _seed_relevant_acquired(conn, task_id, run_id, scope_id, meta)
    summary = ingest_full_text_sources(
        StepIO.over_connection(conn, task_id=task_id, run_id=run_id),
        task_id=task_id,
        run_id=run_id,
        context=IngestFullTextContext(scope_id=scope_id, intent="test", context={}),
        fetcher=_fetcher(requests),
        parse_timeout=300.0,
    )
    return summary, tss_id


def test_openalex_open_locations_are_kept_as_open_copies() -> None:
    record = oa_record()
    record["locations"] = [
        {"is_oa": False, "pdf_url": "https://closed.example/a.pdf"},
        {"is_oa": True, "landing_page_url": "https://repo.example/landing", "pdf_url": None},
        {"is_oa": True, "pdf_url": COPY, "landing_page_url": "ftp://repo.example/x"},
    ]
    mapped = _map_openalex_work(record)
    assert mapped is not None
    assert mapped["provider_fields"]["open_copy_urls"] == [COPY, "https://repo.example/landing"]


def test_an_open_copy_serves_the_document_when_the_first_address_refuses(
    conn: Connection,
) -> None:
    requests: list[str] = []
    summary, tss_id = _ingest(conn, _meta([COPY]), requests)

    assert requests == [PUBLISHER, COPY]
    assert summary["ingested"] == 1
    assert summary["by_route"] == {"open_copy": 1}
    assert _status(conn, tss_id) == ("ingested", None)


def test_an_open_copy_the_address_guard_refuses_is_never_requested(conn: Connection) -> None:
    requests: list[str] = []
    summary, _ = _ingest(
        conn, _meta(["https://intranet.example/copy.pdf", "ftp://repository.example/c.pdf", COPY]),
        requests,
    )

    assert requests == [PUBLISHER, COPY]
    assert summary["ingested"] == 1


def test_no_further_address_is_tried_when_the_deadline_is_near(conn: Connection) -> None:
    task_id, run_id = seed_task_and_run(conn)
    scope_id = seed_scope(conn, task_id)
    tss_id = _seed_relevant_acquired(conn, task_id, run_id, scope_id, _meta([COPY]))
    conn.execute(
        task_source_snapshot.update()
        .where(task_source_snapshot.c.task_source_snapshot_id == tss_id)
        .values(full_text_status="queued", ingested_by_run_id=run_id)
    )
    requests: list[str] = []

    # 20 s left: the first address is tried, a second 30 s request would overrun.
    outcome = ingest_document(
        lambda: nullcontext(conn), tss_id=tss_id, run_id=run_id,
        fetcher=_fetcher(requests, publisher_status=404), deadline=time.monotonic() + 20.0,
    )

    assert requests == [PUBLISHER]
    assert outcome.resolution == "fetch_failed"
    # Not "not_found": the open copy was never tried, so a rerun tries the row again.
    assert _status(conn, tss_id) == ("fetch_failed", "timeout")

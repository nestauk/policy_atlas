"""A scope that turns embedding off: acquire and full-text ingest write no vector at all."""

import uuid
from typing import Any, cast

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import Connection

from policy_atlas.core.embeddings import NO_EMBEDDING_KEY, StubEmbeddingBackend
from policy_atlas.core.schema import chunk as chunk_table
from policy_atlas.core.schema import chunk_embedding, task_source_snapshot
from policy_atlas.evidence_search.sourcing.acquire import (
    AcquireContext,
    SearchBackend,
    acquire_sources,
)
from policy_atlas.evidence_search.sourcing.ingest_full_text import (
    IngestFullTextContext,
    ingest_full_text_sources,
)
from policy_atlas.runtime.step_io import StepIO
from tests.evidence_search.sourcing.light_corpus import light_corpus_fetcher
from tests.evidence_search.sourcing.test_ingest_full_text import seed_small_corpus
from tests.helpers import executed_calls_for, seed_scope, seed_task_and_run
from tests.provider_fixtures import OpenAlexFixtureBackend, OvertonFixtureBackend

_SWITCH = {"on": {NO_EMBEDDING_KEY: True}, "off": {}}


def _vectors(conn: Connection, task_id: uuid.UUID, *, full_text: bool) -> tuple[int, int]:
    """(chunks, chunk_embedding rows) over the task's envelope or full-text snapshots."""
    column = (
        task_source_snapshot.c.full_text_snapshot_id
        if full_text
        else task_source_snapshot.c.source_snapshot_id
    )
    snapshots = select(column).where(task_source_snapshot.c.task_id == task_id)
    chunk_ids = select(chunk_table.c.chunk_id).where(
        chunk_table.c.source_snapshot_id.in_(snapshots)
    )
    chunks = conn.execute(select(func.count()).select_from(chunk_ids.subquery())).scalar_one()
    rows = conn.execute(
        select(func.count())
        .select_from(chunk_embedding)
        .where(chunk_embedding.c.chunk_id.in_(chunk_ids))
    ).scalar_one()
    return chunks, rows


@pytest.mark.parametrize("switch", ["on", "off"])
def test_acquire_writes_no_vector_when_the_scope_turns_embedding_off(
    conn: Connection, switch: str
) -> None:
    task_id, run_id = seed_task_and_run(conn)
    context: dict[str, Any] = dict(_SWITCH[switch])
    scope_id = seed_scope(conn, task_id, context)
    backends = [OpenAlexFixtureBackend(), OvertonFixtureBackend()]
    acquire_sources(
        conn,
        task_id=task_id,
        run_id=run_id,
        context=AcquireContext(scope_id=scope_id, intent="Housing", context=context),
        backends=cast("list[SearchBackend]", backends),
        executed_calls=executed_calls_for(backends, "Housing"),
        embedder=StubEmbeddingBackend(),
    )

    chunks, rows = _vectors(conn, task_id, full_text=False)
    assert chunks > 0
    assert (rows == 0) if switch == "on" else (rows > 0)


@pytest.mark.parametrize("switch", ["on", "off"])
def test_full_text_ingest_writes_no_vector_when_the_scope_turns_embedding_off(
    conn: Connection, switch: str
) -> None:
    task_id, run_id, scope_id = seed_small_corpus(conn)
    ingest_full_text_sources(
        StepIO.over_connection(conn, task_id=task_id, run_id=run_id),
        task_id=task_id,
        run_id=run_id,
        context=IngestFullTextContext(scope_id=scope_id, intent="test", context=_SWITCH[switch]),
        fetcher=light_corpus_fetcher(),
        embedder=StubEmbeddingBackend(),
        parse_timeout=300.0,
    )

    chunks, rows = _vectors(conn, task_id, full_text=True)
    assert chunks > 0
    assert (rows == 0) if switch == "on" else (rows > 0)

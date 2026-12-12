"""``_write_docs`` writes each document in a short transaction under its memo lock.

Two option-search child walks profiling overlapping documents write their memo
rows concurrently. Each document's transaction takes that document's one
advisory lock, writes, and commits, so the two can never wait on each other's
locks in opposite orders. The writes keep selected-set order (the Evidence
search's pinned write order).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from policy_atlas.core import advisory_locks
from policy_atlas.evidence_search.extract import extract as extract_module
from policy_atlas.runtime.step_io import item_writes


class _Conn:
    def __init__(self, log: list[tuple[str, Any]]) -> None:
        self.log = log

    def execute(self, statement: Any) -> None:
        params = statement.compile().params
        assert "pg_advisory_xact_lock" in str(statement)
        self.log.append(("lock", next(iter(params.values()))))

    @contextmanager
    def begin_nested(self) -> Iterator[None]:
        yield


def _doc(snapshot: uuid.UUID, *, reused: bool = False) -> Any:
    doc = extract_module._Doc(
        tss_id=uuid.uuid4(),
        text_basis="abstract_only",
        envelope_snapshot_id=snapshot,
        full_text_snapshot_id=None,
        metadata={},
        primary_evidence_type=None,
        chunks=[],
    )
    doc.record_snapshot_id = snapshot
    doc.reused = reused
    return doc


def test_each_document_is_written_in_its_own_transaction_under_its_memo_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log: list[tuple[str, Any]] = []

    @contextmanager
    def connect() -> Iterator[_Conn]:
        log.append(("begin", None))
        yield _Conn(log)
        log.append(("commit", None))

    def record(conn: Any, **kwargs: Any) -> None:
        log.append(("write", kwargs["doc"].record_snapshot_id))

    monkeypatch.setattr(extract_module, "_write_doc", record)
    task_id = uuid.uuid4()
    docs = [_doc(uuid.uuid4(), reused=(i == 2)) for i in range(5)]
    extract_module._write_docs(
        item_writes(cast(Any, connect)),
        task_id=task_id,
        run_id=uuid.uuid4(),
        fingerprint="fp",
        docs=docs,
        created_at=datetime.now(UTC),
        profile=cast(Any, None),
    )
    written = [doc for i, doc in enumerate(docs) if i != 2]
    # One transaction a document, holding one lock: two walks cannot deadlock.
    assert log == [
        entry
        for doc in written
        for entry in (
            ("begin", None),
            ("lock", advisory_locks.memo(task_id, doc.record_snapshot_id, "fp")),
            ("write", doc.record_snapshot_id),
            ("commit", None),
        )
    ]

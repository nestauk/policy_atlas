"""Contract tests for the shared, row-free grounded-answer core.

The chat route and a Task Agent turn held at a scoping walk's baseline gate
answer the same way. These tests pin the half that is shared: an answer over a
**paused** walk's pinned scope, with citations resolved to real documents and
nothing durable written — and the half that is not: the chat route still
refuses to open a turn while a walk is paused.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.engine import Engine

from policy_atlas.api import answer_core
from policy_atlas.api.answer_core import AnswerBackends, answer_over_scope
from policy_atlas.api.app import ApiConflict
from policy_atlas.api.chat_scope import (
    resolve_run_components,
    resolve_terminal_run_components,
)
from policy_atlas.core import events
from policy_atlas.core.schema import (
    capability_run,
    chat_turn,
    chunk,
    chunk_embedding,
    conversation,
    runs,
    source_snapshot,
    task,
    task_source_snapshot,
)
from policy_atlas.evidence_search.synthesis import synthesis_tools
from policy_atlas.runtime.chat_backend import StubChatBackend
from policy_atlas.runtime.chat_prompt import (
    CHAT_SCOPING_TOOLS_NOTE,
    ChatAnswerWire,
    ChatCitationWire,
    ChatClaimWire,
)
from tests.api.test_chat_turns import _chat, _walk
from tests.helpers import now
from tests.runtime.test_runner import _cleanup, _seed_task

_SCOPING_COMPONENTS = ("characterise", "select", "extract", "group")


def _paused_scoping_walk(
    engine: Engine, *, task_id: uuid.UUID, scope_id: uuid.UUID
) -> uuid.UUID:
    """Persist an options-scoping walk parked on its baseline gate.

    The walk's component attempts are seeded the way the chat-scope tests seed
    a completed walk's — ``run.started`` events over ``runs`` rows — because the
    resolver reduces both identically; only the walk's status differs.
    """
    capability_run_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            update(task)
            .where(task.c.task_id == task_id)
            .values(capability="options_scoping")
        )
        conn.execute(
            capability_run.insert().values(
                capability_run_id=capability_run_id,
                task_id=task_id,
                evidence_scope_id=scope_id,
                capability="options_scoping",
                plan_id=uuid.uuid4(),
                plan_version=1,
                status="paused",
                started_at=now(),
                ended_at=None,
            )
        )
        for component in _SCOPING_COMPONENTS:
            run_id = uuid.uuid4()
            conn.execute(
                runs.insert().values(
                    run_id=run_id,
                    task_id=task_id,
                    status="succeeded",
                    started_at=now(),
                    ended_at=now(),
                    capability_run_id=capability_run_id,
                )
            )
            events.append(
                conn,
                task_id=task_id,
                run_id=run_id,
                event_type="run.started",
                payload={"component": component, "registry_component": component},
            )
    return capability_run_id


def _seeded_chunk_titles(engine: Engine, task_id: uuid.UUID) -> dict[str, str]:
    """Return the fixture's real chunk ids, each with its document title."""
    with engine.connect() as conn:
        rows = (
            conn.execute(
                select(chunk.c.chunk_id, source_snapshot.c.metadata)
                .select_from(
                    chunk.join(
                        source_snapshot,
                        source_snapshot.c.source_snapshot_id == chunk.c.source_snapshot_id,
                    ).join(
                        task_source_snapshot,
                        task_source_snapshot.c.source_snapshot_id
                        == source_snapshot.c.source_snapshot_id,
                    )
                )
                .where(task_source_snapshot.c.task_id == task_id)
            )
            .mappings()
            .all()
        )
    return {
        str(row["chunk_id"]): str((row["metadata"] or {}).get("title")) for row in rows
    }


def _first_seeded_chunk(engine: Engine, task_id: uuid.UUID) -> tuple[str, str]:
    """Return one of the fixture's real chunk ids and its document title."""
    chunk_id, title = next(iter(_seeded_chunk_titles(engine, task_id).items()))
    return chunk_id, title


def _citing_tools(chunk_id: str) -> object:
    """Build document tools whose word search returns one line of ``chunk_id``."""

    def _build(*_args: object, **_kwargs: object) -> dict[str, object]:
        hit = {
            "document": "D0000000",
            "line": 1,
            "lines": "1| Evidence text.",
            "chunks": [{"chunk_id": chunk_id, "line_from": 1, "line_to": 1}],
        }
        return {"search_text": lambda _arguments: {"hits": [hit], "total": 1}}

    return _build


def test_answers_over_a_paused_walk_without_writing_a_row(engine: Engine) -> None:
    """A paused walk's scope answers with resolved citations and no durable row."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        capability_run_id = _paused_scoping_walk(
            engine, task_id=task_id, scope_id=scope_id
        )
        titles = _seeded_chunk_titles(engine, task_id)

        scope = resolve_run_components(
            engine, task_id, capability_run_id=capability_run_id
        )
        assert scope is not None
        assert scope.capability_run_id == capability_run_id

        deltas: list[str] = []
        prose, payload = answer_over_scope(
            engine,
            task_id=task_id,
            trace_session_id=task_id,
            scope=scope,
            entry_artefact_id=None,
            window=[],
            question="What does the baseline say about the test source?",
            backends=AnswerBackends(chat=StubChatBackend()),
            trace_run_id=uuid.uuid4(),
            on_delta=deltas.append,
        )

        assert prose
        assert "".join(deltas) == prose
        chunk_id = payload.citations[0]["id"]
        assert chunk_id in titles
        # Resolved to a document, not left as a durable id (the chat rule).
        assert payload.citations[0]["source_title"] == titles[chunk_id]
        assert payload.citations[0]["source_id"]
        # The cited chunk's snapshot basis rides through unchanged (task 046).
        assert payload.citations[0]["text_basis"] == "full_text"
        assert payload.evidence_not_held is False
        assert payload.stopped_before_evidence_check is False
        assert payload.as_payload()["enrichment"] == {"status": "pending"}

        with engine.connect() as conn:
            conversations = conn.execute(
                select(func.count())
                .select_from(conversation)
                .where(conversation.c.task_id == task_id)
            ).scalar_one()
            turns = conn.execute(
                select(func.count())
                .select_from(chat_turn)
                .join(conversation, chat_turn.c.conversation_id == conversation.c.id)
                .where(conversation.c.task_id == task_id)
            ).scalar_one()
        assert conversations == 0
        assert turns == 0
    finally:
        _cleanup(engine, task_id)


def test_paused_walk_resolver_is_bound_to_its_task_and_status(engine: Engine) -> None:
    """The pinned resolver refuses another task's walk and a non-answerable one."""
    task_id: uuid.UUID | None = None
    other_task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        other_task_id, _other_scope_id = _seed_task(engine)
        capability_run_id = _paused_scoping_walk(
            engine, task_id=task_id, scope_id=scope_id
        )

        assert (
            resolve_run_components(
                engine, other_task_id, capability_run_id=capability_run_id
            )
            is None
        )
        with engine.begin() as conn:
            conn.execute(
                update(capability_run)
                .where(capability_run.c.capability_run_id == capability_run_id)
                .values(status="aborted")
            )
        assert (
            resolve_run_components(engine, task_id, capability_run_id=capability_run_id)
            is None
        )
    finally:
        _cleanup(engine, other_task_id)
        _cleanup(engine, task_id)


def test_chat_route_still_refuses_a_paused_walk(engine: Engine) -> None:
    """Lifting the answer core does not open the chat route while a walk is paused."""
    from policy_atlas.api import chat_turns

    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id, conversation_id = _chat(engine)
        _paused_scoping_walk(engine, task_id=task_id, scope_id=scope_id)
        with pytest.raises(ApiConflict) as raised:
            chat_turns.run_chat_turn(
                engine,
                task_id=task_id,
                conversation_id=conversation_id,
                user_id="chat-owner",
                message="What does the baseline say?",
                client_turn_id=uuid.uuid4(),
                chat_backend=StubChatBackend(),
            )
        assert raised.value.code == "run_active"
    finally:
        _cleanup(engine, task_id)


class _ReadThenCite:
    """A scripted model: one tool call per turn, then an answer citing what it read.

    ``calls`` holds the tool calls in order; the answer cites the first chunk
    a document tool's last result named, or says the evidence is not held.
    """

    mode = "stub"

    def __init__(self, calls: list[dict[str, Any]]) -> None:
        self.calls = calls
        self.offered: list[Any] = []
        self.system: list[str] = []
        self.results: list[dict[str, Any]] = []

    def chat_turn(
        self, messages: list[dict[str, str]], transcript: list[Any], *, force_emit: bool,
        **kwargs: Any,
    ) -> Any:
        self.offered.append(kwargs.get("tools"))
        self.system.append(messages[0]["content"])
        if len(transcript) < len(self.calls) and not force_emit:
            return {"answer": None, "tool_calls": [self.calls[len(transcript)]]}, None
        self.results = [exchange["result"] for exchange in transcript]
        last = self.results[-1]
        hits = last.get("hits") or [{}]
        groups = last.get("chunks") or hits[0].get("chunks")
        if not groups or "chunk_id" not in groups[0]:
            return {
                "answer": ChatAnswerWire(
                    prose="Not held.", citations=[], claims=[], evidence_not_held=True
                ),
                "tool_calls": [],
            }, None
        claim = "The source describes itself as a test source"
        return {
            "answer": ChatAnswerWire(
                prose=f"{claim} [1].",
                citations=[ChatCitationWire(id=groups[0]["chunk_id"], quote="test source")],
                claims=[ChatClaimWire(text=claim, citation_indexes=[1])],
            ),
            "tool_calls": [],
        }, None


def test_scoping_chat_answers_from_a_document_with_no_vectors(engine: Engine) -> None:
    """The document tools find and read the text; the citation survives the floor."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        capability_run_id = _paused_scoping_walk(engine, task_id=task_id, scope_id=scope_id)
        titles = _seeded_chunk_titles(engine, task_id)
        with engine.begin() as conn:
            conn.execute(
                chunk_embedding.delete().where(
                    chunk_embedding.c.chunk_id.in_([uuid.UUID(c) for c in titles])
                )
            )
        scope = resolve_run_components(engine, task_id, capability_run_id=capability_run_id)
        assert scope is not None
        backend = _ReadThenCite(
            [{"tool": "search_text", "arguments": {"words": "test source"}}]
        )

        _prose, payload = answer_over_scope(
            engine,
            task_id=task_id,
            trace_session_id=task_id,
            scope=scope,
            entry_artefact_id=None,
            window=[],
            question="How does the source describe itself?",
            backends=AnswerBackends(chat=backend),
            trace_run_id=uuid.uuid4(),
        )

        hit = backend.results[0]["hits"][0]
        read = backend.results[0]
        assert "Synthetic Policy Atlas test source." in hit["lines"]
        assert [citation["id"] for citation in payload.citations] == [
            read["hits"][0]["chunks"][0]["chunk_id"]
        ]
        assert payload.citations[0]["source_title"] == titles[payload.citations[0]["id"]]
        assert payload.stripped == []
        # The model was offered the document tools, not the passage search,
        # and told how to read with them.
        offered = {tool["name"] for tool in backend.offered[0]}
        assert {"catalogue", "document_notes", "search_text", "read_lines"} <= offered
        assert "search_chunks" not in offered
        assert backend.system[0].endswith(CHAT_SCOPING_TOOLS_NOTE)
    finally:
        _cleanup(engine, task_id)


def test_scoping_chat_stores_each_line_read(engine: Engine) -> None:
    """A line read cites the chunk it returned and is stored as the chat's read."""
    from policy_atlas.core.schema import document_read
    from policy_atlas.options_scoping.reads.handles import document_handle

    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        capability_run_id = _paused_scoping_walk(engine, task_id=task_id, scope_id=scope_id)
        with engine.connect() as conn:
            tss_id = conn.execute(
                select(task_source_snapshot.c.task_source_snapshot_id)
                .where(task_source_snapshot.c.task_id == task_id)
                .limit(1)
            ).scalar_one()
        scope = resolve_run_components(engine, task_id, capability_run_id=capability_run_id)
        assert scope is not None
        backend = _ReadThenCite(
            [
                {
                    "tool": "read_lines",
                    "arguments": {
                        "document": document_handle(tss_id),
                        "line_from": 1,
                        "line_to": 1,
                    },
                }
            ]
        )

        _prose, payload = answer_over_scope(
            engine,
            task_id=task_id,
            trace_session_id=task_id,
            scope=scope,
            entry_artefact_id=None,
            window=[],
            question="What does the first line say?",
            backends=AnswerBackends(chat=backend),
            trace_run_id=uuid.uuid4(),
        )

        assert payload.citations[0]["id"] == backend.results[0]["chunks"][0]["chunk_id"]
        with engine.connect() as conn:
            reads = conn.execute(
                select(document_read.c.purpose, document_read.c.line_from)
                .where(document_read.c.task_id == task_id)
            ).all()
        assert [(row.purpose, row.line_from) for row in reads] == [("chat", 1)]
    finally:
        _cleanup(engine, task_id)


def test_evidence_search_chat_still_searches_passages(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An Evidence search chat keeps its passage search and the standard tool set."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id, _conversation_id = _chat(engine)
        _walk(engine, task_id=task_id, scope_id=scope_id, status="succeeded")
        scope = resolve_terminal_run_components(engine, task_id=task_id)
        assert scope is not None
        backend = _ReadThenCite([{"tool": "search_chunks", "arguments": {"query": "housing"}}])
        given: dict[str, Any] = {}
        real_build = synthesis_tools.build_section_tools

        def recording_build(**kwargs: Any) -> Any:
            given.update(kwargs)
            return real_build(**kwargs)

        monkeypatch.setattr(answer_core, "build_section_tools", recording_build)

        answer_over_scope(
            engine,
            task_id=task_id,
            trace_session_id=task_id,
            scope=scope,
            entry_artefact_id=None,
            window=[],
            question="What works for housing?",
            backends=AnswerBackends(chat=backend),
            trace_run_id=uuid.uuid4(),
        )

        # The passage search ran: its result is a chunk list, not a refusal.
        assert isinstance(backend.results[0].get("chunks"), list)
        assert "error" not in backend.results[0]
        assert backend.offered == [None, None]
        assert not backend.system[0].endswith(CHAT_SCOPING_TOOLS_NOTE)
        # Chat keeps its own reading budget and the plain cut, not the report writer's.
        assert given["char_budget"] == 24_000
        assert "already_returned" not in backend.results[0]
        assert all("description" not in c for c in backend.results[0]["chunks"])
    finally:
        _cleanup(engine, task_id)

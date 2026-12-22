"""Shared test helpers — not fixtures, plain functions."""

import json
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Literal, cast

from openai._models import construct_type
from openai.types.responses import Response, ResponseStreamEvent
from sqlalchemy import delete, select, text, update
from sqlalchemy.engine import Connection, Engine

from policy_atlas.core.usage import UsageResult
from policy_atlas.evidence_search.sourcing.search_loop import CallVerb, ExecutedCall, QueryOrigin
from policy_atlas.evidence_search.sourcing.search_prompts import (
    QueriesPayload,
    ReformulatePayload,
    SearchQueriesWire,
    SearchSuggestWire,
    SuggestPayload,
)
from policy_atlas.runtime.step_io import StepIO

if TYPE_CHECKING:
    import pytest

    from policy_atlas.evidence_search.extract.icf_records import ICFRecordWire

EVIDENCE_TYPE = "RCTs and Quasi-Experimental Studies"
IOF_PROFILE_ID = "eb_iof_base_v1"
ICF_PROFILE_ID = "eb_icf_base_v1"

_UNSET: Any = object()


def now() -> datetime:
    return datetime.now(UTC)


def a_session_waits_on_a_lock(engine: Engine) -> bool:
    """Whether a session of this test database waits on a lock now."""
    # Autocommit: each look is its own transaction, so it sees the sessions as they are now.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        return conn.execute(
            text(
                "SELECT 1 FROM pg_stat_activity WHERE datname = current_database() "
                "AND wait_event_type = 'Lock'"
            )
        ).first() is not None


# --- Fake OpenAI client for the Responses endpoint ---
#
# ``core.openai_client`` sends every model request through ``client.responses.create``.
# ``FakeResponsesClient`` stands in for that client: it records each request and hands
# back canned answers built with the builders below. ``spy_calls`` records the
# chat-style request a call site hands to ``send_turn`` / ``stream_turn`` /
# ``parse_structured`` (what the site built, before the module translates it).


class FakeStream:
    """A streamed answer for :class:`FakeResponsesClient`: its events, in order.

    Args:
        events: The stream events (see :func:`text_stream_events`).
        fail_after: When set, raise ``error`` instead of handing out the event
            at this index (a connection dropped midway).
        error: The error raised at ``fail_after`` (``ConnectionError`` by default).
    """

    def __init__(
        self,
        events: Sequence[Any],
        *,
        fail_after: int | None = None,
        error: BaseException | None = None,
    ) -> None:
        self._events = events
        self._fail_after = fail_after
        self._error = error
        self.closed = False

    def __iter__(self) -> Iterator[Any]:
        for index, event in enumerate(self._events):
            if index == self._fail_after:
                raise self._error or ConnectionError("stream dropped")
            yield event

    def close(self) -> None:
        self.closed = True


class FakeResponsesClient:
    """Test double for an OpenAI client exposing only ``responses.create``.

    Each request's keyword arguments are recorded on :attr:`calls`, in order. The
    answers are handed out in order and the last one repeats. An answer may be a
    response object, a :class:`FakeStream` (or a plain list of stream events), an
    exception to raise, or a function of the request returning one of those.

    Args:
        *answers: The canned answers.
    """

    def __init__(self, *answers: Any) -> None:
        if not answers:
            raise ValueError("FakeResponsesClient needs at least one answer")
        self._answers = answers
        self.calls: list[dict[str, Any]] = []
        self.responses = SimpleNamespace(create=self._create)

    def _create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        answer = self._answers[min(len(self.calls), len(self._answers)) - 1]
        if callable(answer):
            answer = answer(kwargs)
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, list):
            return FakeStream(answer)
        return answer


def spy_calls(monkeypatch: "pytest.MonkeyPatch", module: Any, name: str) -> list[dict[str, Any]]:
    """Record the keyword arguments of every call to ``module.name``, then call through.

    Patch the name where the call site imports it (for example the site's
    ``send_turn``), so the recorded request is the chat-style one the site built.

    Returns:
        The recorded keyword arguments, one dict per call, in order.
    """
    real = getattr(module, name)
    calls: list[dict[str, Any]] = []

    def _spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, _spy)
    return calls


# --- Responses-endpoint answer builders ---
#
# Small builders for the answer shape ``client.responses.create`` returns, as real SDK
# objects (built without validation, as the SDK builds them). Fakes return them from
# ``responses.create``; tests that fake the network send ``.to_dict()`` instead.


def response_usage(
    *,
    input_tokens: int = 10,
    output_tokens: int = 5,
    cached: int = 0,
    cache_write: int | None = None,
    reasoning: int = 0,
) -> dict[str, Any]:
    """A Responses usage block; ``cache_write`` is sent only when given."""
    input_details: dict[str, int] = {"cached_tokens": cached}
    if cache_write is not None:
        input_details["cache_write_tokens"] = cache_write
    return {
        "input_tokens": input_tokens,
        "input_tokens_details": input_details,
        "output_tokens": output_tokens,
        "output_tokens_details": {"reasoning_tokens": reasoning},
        "total_tokens": input_tokens + output_tokens,
    }


def _response(
    output: list[dict[str, Any]],
    usage: dict[str, Any] | None,
    status: str = "completed",
    **extra: Any,
) -> Response:
    return Response.construct(
        id="resp_test",
        object="response",
        created_at=0,
        model="gpt-test",
        status=status,
        output=output,
        usage=usage,
        parallel_tool_calls=True,
        tool_choice="auto",
        tools=[],
        **extra,
    )


def _message(text: str) -> dict[str, Any]:
    return {
        "type": "message",
        "id": "msg_test",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }


def text_response(text: str, *, usage: dict[str, Any] | None = None) -> Response:
    """A non-streamed answer holding one text message."""
    return _response([_message(text)], usage if usage is not None else response_usage())


def structured_response(value: Any, *, usage: dict[str, Any] | None = None) -> Response:
    """A structured answer: ``value`` (a Pydantic model or plain data) as its JSON text."""
    text = value.model_dump_json() if hasattr(value, "model_dump_json") else json.dumps(value)
    return text_response(text, usage=usage)


def cut_off_response(text: str, *, usage: dict[str, Any] | None = None) -> Response:
    """A non-streamed answer stopped at the output-token limit, holding ``text`` so far."""
    return _response(
        [_message(text)],
        usage if usage is not None else response_usage(),
        "incomplete",
        incomplete_details={"reason": "max_output_tokens"},
    )


def _refusal_message(refusal: str) -> dict[str, Any]:
    return {
        "type": "message",
        "id": "msg_test",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "refusal", "refusal": refusal}],
    }


def refusal_response(refusal: str = "I can't help with that.") -> Response:
    """A non-streamed answer in which the model refuses."""
    return _response([_refusal_message(refusal)], response_usage())


def refusal_stream_events(refusal: str = "I can't help with that.") -> list[ResponseStreamEvent]:
    """The events of a streamed answer in which the model refuses (no text pieces)."""
    events: list[dict[str, Any]] = [
        {"type": "response.created", "response": _response([], None, "in_progress").to_dict()},
        {"type": "response.refusal.delta", "item_id": "msg_test", "output_index": 0,
         "content_index": 0, "delta": refusal},
        {"type": "response.refusal.done", "item_id": "msg_test", "output_index": 0,
         "content_index": 0, "refusal": refusal},
        {"type": "response.completed",
         "response": _response([_refusal_message(refusal)], response_usage()).to_dict()},
    ]
    return [
        cast(ResponseStreamEvent, construct_type(
            type_=ResponseStreamEvent, value={**event, "sequence_number": number}
        ))
        for number, event in enumerate(events)
    ]


def tool_call_response(
    *calls: tuple[str, Any], text: str = "", usage: dict[str, Any] | None = None
) -> Response:
    """An answer calling each ``(name, arguments)`` in order; ids are ``call_0``, ``call_1``..."""
    output = [_message(text)] if text else []
    output += [
        {
            "type": "function_call",
            "id": f"fc_{index}",
            "call_id": f"call_{index}",
            "name": name,
            "arguments": arguments if isinstance(arguments, str) else json.dumps(arguments),
            "status": "completed",
        }
        for index, (name, arguments) in enumerate(calls)
    ]
    return _response(output, usage if usage is not None else response_usage())


def text_stream_events(
    pieces: Sequence[str],
    *,
    ending: Literal["completed", "incomplete", "failed"] = "completed",
    usage: dict[str, Any] | None = None,
) -> list[ResponseStreamEvent]:
    """The events of a streamed text answer: one delta per piece, then ``ending``'s event."""
    usage = usage if usage is not None else response_usage()
    text = "".join(pieces)
    final = {
        "completed": _response([_message(text)], usage),
        "incomplete": _response(
            [_message(text)],
            usage,
            "incomplete",
            incomplete_details={"reason": "max_output_tokens"},
        ),
        "failed": _response(
            [], usage, "failed", error={"code": "server_error", "message": "The model failed."}
        ),
    }[ending]
    events: list[dict[str, Any]] = [
        {"type": "response.created", "response": _response([], None, "in_progress").to_dict()}
    ]
    events += [
        {"type": "response.output_text.delta", "item_id": "msg_test", "output_index": 0,
         "content_index": 0, "delta": piece, "logprobs": []}
        for piece in pieces
    ]
    events.append({"type": f"response.{ending}", "response": final.to_dict()})
    return [
        cast(ResponseStreamEvent, construct_type(
            type_=ResponseStreamEvent, value={**event, "sequence_number": number}
        ))
        for number, event in enumerate(events)
    ]


def executed_calls_for(
    backends: "Sequence[Any]",
    query: str,
    *,
    verb: "CallVerb" = "search",
    query_origin: "QueryOrigin" = "verbatim",
) -> list[ExecutedCall]:
    """Build one ``ExecutedCall`` per backend via a direct ``backend.search(query)`` call.

    Mirrors the removed ``acquire.py`` legacy none-fabrication path (task 023 C3
    cut): production always supplies ``executed_calls`` to ``acquire_sources``
    now, so tests that exercised the old omitted-``executed_calls`` branch
    build their own executed-call stream here, upstream of ``acquire_sources``.

    Args:
        backends: Backend instances to call ``search`` on, in order.
        query: Query text passed to each backend's ``search``.
        verb: Recorded call verb; defaults to ``"search"``.
        query_origin: Recorded query origin; defaults to ``"verbatim"``.

    Returns:
        One ``ExecutedCall`` per backend, ``status="error"`` if ``search`` raised.
    """
    calls: list[ExecutedCall] = []
    for backend in backends:
        status: Literal["ok", "error"]
        error: str | None
        try:
            records = backend.search(query)
            status, error = "ok", None
        except Exception as exc:
            records = []
            status, error = "error", str(exc)
        calls.append(
            ExecutedCall(
                backend_name=backend.name,
                verb=verb,
                query=query,
                query_origin=query_origin,
                wire_params={},
                records=records,
                status=status,
                error=error,
            )
        )
    return calls


def make_icf_wire_record(**overrides: Any) -> "ICFRecordWire":
    """Build an ICF wire record with sane defaults; override per test."""
    from policy_atlas.evidence_search.extract.icf_records import ICFRecordWire
    from policy_atlas.evidence_search.extract.iof_records import IOFAnchorWire

    values: dict[str, Any] = {
        "context_type": "barrier",
        "claim": "Training gaps slowed delivery of the programme.",
        "context_label": None,
        "intervention": "home visiting",
        "outcome": None,
        "unit": "families with young children",
        "setting": "primary care",
        "study_geography": "England",
        "study_design": "process evaluation",
        "claim_level": "study",
        "claim_basis": "studied",
        "level": "provider",
        "resource_requirements": None,
        "workforce_requirements": "additional staff training",
        "anchors": [
            IOFAnchorWire(
                segment_id="s1",
                quote="Training gaps slowed delivery of the programme.",
            )
        ],
    }
    values.update(overrides)
    return ICFRecordWire.model_validate(values)


def profile_counts(
    summary: dict[str, Any], profile_id: str = IOF_PROFILE_ID
) -> dict[str, Any]:
    """Return a profile's count block from a Phase-B extraction summary."""
    return cast("dict[str, Any]", summary["counts"]["profiles"][profile_id])


def profile_findings(
    summary: dict[str, Any], profile_id: str = IOF_PROFILE_ID
) -> dict[str, int]:
    """Return a profile's finding counters from a Phase-B extraction summary."""
    return cast("dict[str, int]", profile_counts(summary, profile_id)["findings"])


def profile_docs(
    summary: dict[str, Any], profile_id: str = IOF_PROFILE_ID
) -> list[dict[str, Any]]:
    """Return old-style document outcome entries for a profile summary."""
    return [
        {
            "tss_id": doc["tss_id"],
            "basis": doc["basis"],
            **doc["profiles"][profile_id],
        }
        for doc in summary["docs"]
        if profile_id in doc["profiles"]
    ]


def profile_doc(
    summary: dict[str, Any], index: int = 0, profile_id: str = IOF_PROFILE_ID
) -> dict[str, Any]:
    """Return one profile-projected document entry from a summary."""
    return profile_docs(summary, profile_id)[index]


def profile_provenance(
    summary: dict[str, Any], profile_id: str = IOF_PROFILE_ID
) -> dict[str, Any]:
    """Return a profile's provenance block from a Phase-B extraction summary."""
    return cast("dict[str, Any]", summary["provenance"]["profiles"][profile_id])


def profile_vetted_out(
    summary: dict[str, Any], profile_id: str = IOF_PROFILE_ID
) -> dict[str, Any]:
    """Return a profile's vetted-out accounting block from a summary."""
    return cast("dict[str, Any]", summary["profiles"][profile_id]["vetted_out"])


def delete_task_data(conn: Connection, task_id: uuid.UUID, *, lock_timeout: str = "60s") -> None:
    """Delete every row belonging to a task, FK-ordered.

    Used by tests that must genuinely commit (e.g. commit-survival) and then clean up,
    since the rolled-back ``conn`` fixture can't isolate committed rows. A cleanup that
    waits on a walk still running fails after ``lock_timeout`` instead of hanging (the
    walk may itself wait on a row the cleanup already deleted).

    Args:
        conn: Open database connection, inside a transaction.
        task_id: Task whose rows to remove.
        lock_timeout: Longest wait for any one lock (a Postgres interval).

    Raises:
        sqlalchemy.exc.OperationalError: A lock was not granted in time.
    """
    conn.execute(text("SELECT set_config('lock_timeout', :wait, true)"), {"wait": lock_timeout})
    from policy_atlas.core.schema import (
        addressable_unit,
        annotation,
        artefact,
        block,
        capability_run,
        characterisation_result,
        chat_turn,
        chunk_embedding,
        conversation,
        event_log,
        evidence_scope,
        extraction_result,
        grouping_result,
        implementation_context_finding,
        intervention_outcome_finding,
        intervention_profile_record,
        longlist_result,
        option,
        option_membership,
        option_relation,
        runs,
        search_coverage_record,
        selection_result,
        source_appraisal_result,
        source_classification_result,
        source_extraction_record,
        source_screening_result,
        source_snapshot,
        source_tag,
        synthesis_result,
        task,
        task_agent_transcript,
        task_link,
        task_plan,
        task_source_snapshot,
    )
    from policy_atlas.core.schema import (
        chunk as chunk_table,
    )
    from policy_atlas.core.schema import (
        citation as citation_table,
    )

    # Capture snapshot IDs associated with this task before any deletes.
    # Union of envelope + full-text snapshot ids (plan-review finding 5:
    # full-text snapshots are task-less rows reachable only through the
    # link; capturing only the envelope id orphans them).
    snapshot_ids_set: set[uuid.UUID] = set()
    for env_id, ft_id in conn.execute(
        select(
            task_source_snapshot.c.source_snapshot_id,
            task_source_snapshot.c.full_text_snapshot_id,
        ).where(task_source_snapshot.c.task_id == task_id)
    ).fetchall():
        snapshot_ids_set.add(env_id)
        if ft_id is not None:
            snapshot_ids_set.add(ft_id)
    snapshot_ids = list(snapshot_ids_set)

    block_ids_subq = select(block.c.block_id).where(
        block.c.artefact_id.in_(
            select(artefact.c.artefact_id).where(artefact.c.task_id == task_id)
        )
    )
    annotation_ids_subq = select(annotation.c.annotation_id).where(
        annotation.c.block_id.in_(block_ids_subq)
    )

    # Task 054 theory-of-change rows first: judgements name documents and walks.
    for toc_table in (
        "labs_object",
        "task_upload",
        "toc_proposal",
        "toc_figure",
        "toc_item_evidence",
        "toc_pathway_link",
        "toc_pathway",
        "toc_link",
        "toc_box",
        "toc_band_item",
        # Options scoping reads and baseline rows: they name documents and walks.
        "document_read",
        "scoping_paper",
        # A paper names its assessment; an assessment and a report name the
        # option, the walk, the intent record and the artefact.
        "option_assessment",
        "scoping_report",
        "baseline_measure",
        "baseline_driver",
        "baseline_power",
    ):
        conn.execute(text(f"DELETE FROM {toc_table} WHERE task_id = :tid"), {"tid": task_id})
    # Task 045 option records first: membership and relation FK onto option;
    # option FKs onto runs and is named by task_link.option_id (cleared here,
    # the link rows themselves go below); longlist_result FKs onto scope/runs;
    # the profile records FK onto source_extraction_record.
    conn.execute(delete(option_membership).where(option_membership.c.task_id == task_id))
    conn.execute(delete(option_relation).where(option_relation.c.task_id == task_id))
    conn.execute(
        task_link.update()
        .where(task_link.c.target_task_id == task_id)
        .values(option_id=None)
    )
    conn.execute(delete(option).where(option.c.task_id == task_id))
    conn.execute(delete(longlist_result).where(longlist_result.c.task_id == task_id))
    conn.execute(delete(intervention_profile_record).where(
        intervention_profile_record.c.task_id == task_id
    ))
    # Task 013 row first: FKs onto artefact and all four upstream result tables
    # (characterisation/selection/extraction/grouping) plus scope/runs.
    conn.execute(delete(synthesis_result).where(
        synthesis_result.c.task_id == task_id
    ))
    # citation → annotation → addressable_unit → block (then event_log, artefact, runs)
    conn.execute(delete(citation_table).where(
        citation_table.c.annotation_id.in_(annotation_ids_subq)
    ))
    conn.execute(delete(annotation).where(annotation.c.block_id.in_(block_ids_subq)))
    conn.execute(delete(addressable_unit).where(addressable_unit.c.block_id.in_(block_ids_subq)))
    # Task 012 row: FKs onto extraction_result/scope/runs.
    conn.execute(delete(grouping_result).where(
        grouping_result.c.task_id == task_id
    ))
    # Task 011 rows first: findings FK onto extraction records, which FK onto
    # tss/runs; extraction_result FKs onto scope/runs.
    conn.execute(delete(implementation_context_finding).where(
        implementation_context_finding.c.task_id == task_id
    ))
    conn.execute(delete(intervention_outcome_finding).where(
        intervention_outcome_finding.c.task_id == task_id
    ))
    conn.execute(delete(source_extraction_record).where(
        source_extraction_record.c.task_id == task_id
    ))
    conn.execute(delete(extraction_result).where(
        extraction_result.c.task_id == task_id
    ))
    # Task 009 rows first: tags/characterisation FK onto tss/runs; embeddings FK onto chunk
    conn.execute(delete(source_tag).where(source_tag.c.task_id == task_id))
    # Task 010 row: same FK class as characterisation_result (scope + runs guards).
    conn.execute(delete(selection_result).where(
        selection_result.c.task_id == task_id
    ))
    conn.execute(delete(characterisation_result).where(
        characterisation_result.c.task_id == task_id
    ))
    # source_appraisal_result → source_classification_result → source_screening_result
    # (FK-safe order)
    conn.execute(delete(source_appraisal_result).where(
        source_appraisal_result.c.task_id == task_id
    ))
    conn.execute(delete(source_classification_result).where(
        source_classification_result.c.task_id == task_id
    ))
    conn.execute(delete(source_screening_result).where(
        source_screening_result.c.task_id == task_id
    ))
    conn.execute(delete(search_coverage_record).where(
        search_coverage_record.c.task_id == task_id
    ))
    conn.execute(delete(event_log).where(event_log.c.task_id == task_id))
    conn.execute(
        delete(block).where(
            block.c.artefact_id.in_(
                select(artefact.c.artefact_id).where(artefact.c.task_id == task_id)
            )
        )
    )
    conn.execute(delete(artefact).where(artefact.c.task_id == task_id))
    # task_source_snapshot before runs: acquired links carry run_id (FK to runs);
    # upload links carry run_id=NULL, which is why the old runs-first order never bit.
    conn.execute(delete(task_source_snapshot).where(
        task_source_snapshot.c.task_id == task_id
    ))
    conn.execute(delete(runs).where(runs.c.task_id == task_id))
    # chat_turn before capability_run (chat_turn.capability_run_id FKs onto it).
    conn.execute(delete(chat_turn).where(
        chat_turn.c.conversation_id.in_(
            select(conversation.c.id).where(conversation.c.task_id == task_id)
        )
    ))
    # capability_run after runs (runs.capability_run_id FKs onto it) and before
    # evidence_scope/task (its composite scope FK + task FK target them).
    conn.execute(delete(capability_run).where(capability_run.c.task_id == task_id))
    if snapshot_ids:
        conn.execute(delete(chunk_embedding).where(
            chunk_embedding.c.chunk_id.in_(
                select(chunk_table.c.chunk_id).where(
                    chunk_table.c.source_snapshot_id.in_(snapshot_ids)
                )
            )
        ))
        conn.execute(delete(chunk_table).where(
            chunk_table.c.source_snapshot_id.in_(snapshot_ids)
        ))
        conn.execute(delete(source_snapshot).where(
            source_snapshot.c.source_snapshot_id.in_(snapshot_ids)
        ))
    # Links in BOTH directions before their task parent (task 044): a link
    # row names two tasks, and either end blocks the delete.
    conn.execute(delete(task_link).where(task_link.c.source_task_id == task_id))
    conn.execute(delete(task_link).where(task_link.c.target_task_id == task_id))
    # Durable task_agent turns before their task parent.
    conn.execute(delete(task_agent_transcript).where(
        task_agent_transcript.c.task_id == task_id
    ))
    # The two tables point at each other (task 044): plan.evidence_scope_id one
    # way, evidence_scope.plan_id the other. Break the second edge first, or
    # deleting the plan trips fk_scope_plan_task.
    conn.execute(
        evidence_scope.update()
        .where(evidence_scope.c.task_id == task_id)
        .values(plan_id=None)
    )
    # task_plan before evidence_scope (fk_plan_scope_task) and
    # before conversation (task_plan.conversation_id FKs onto it).
    conn.execute(delete(task_plan).where(
        task_plan.c.task_id == task_id
    ))
    # conversation after its FK dependants (chat_turn above,
    # task_agent_transcript/task_plan above) and before task.
    conn.execute(delete(conversation).where(conversation.c.task_id == task_id))
    conn.execute(delete(evidence_scope).where(evidence_scope.c.task_id == task_id))
    conn.execute(delete(task).where(task.c.task_id == task_id))


def seed_ingested_full_text(
    conn: Connection,
    *,
    tss_id: uuid.UUID,
    chunks: list[str],
) -> uuid.UUID:
    """Insert an ingested full-text snapshot with chunks + embeddings; link it to ``tss_id``.

    Returns the full-text snapshot id.
    """
    from policy_atlas.core.embeddings import EMBEDDING_PROFILE, UNIT_POLICY, StubEmbeddingBackend
    from policy_atlas.core.hashing import content_hash
    from policy_atlas.core.schema import chunk as chunk_table
    from policy_atlas.core.schema import chunk_embedding, source_snapshot, task_source_snapshot
    from policy_atlas.core.tokens import word_tokens

    full_snapshot_id = uuid.uuid4()
    conn.execute(
        source_snapshot.insert().values(
            source_snapshot_id=full_snapshot_id,
            content_hash=content_hash("\n".join(chunks)),
            text_basis="full_text",
            source_locator=f"full-text-{full_snapshot_id}",
            metadata={"title": "Full text fixture", "abstract": "Full text abstract."},
            created_at=now(),
        )
    )
    conn.execute(
        update(task_source_snapshot)
        .where(task_source_snapshot.c.task_source_snapshot_id == tss_id)
        .values(full_text_snapshot_id=full_snapshot_id, full_text_status="ingested")
    )
    embedder = StubEmbeddingBackend()
    vectors = embedder.embed_texts(chunks)
    for index, content in enumerate(chunks):
        chunk_id = uuid.uuid4()
        conn.execute(
            chunk_table.insert().values(
                chunk_id=chunk_id,
                source_snapshot_id=full_snapshot_id,
                sequence=index,
                content=content,
                content_hash=content_hash(content),
                locator={},
                segmentation_policy="manual_v1",
                created_at=now(),
            )
        )
        conn.execute(
            chunk_embedding.insert().values(
                chunk_embedding_id=uuid.uuid4(),
                chunk_id=chunk_id,
                embedding_profile=EMBEDDING_PROFILE,
                unit_policy=UNIT_POLICY,
                unit_index=0,
                unit_locator={"start": 0, "end": len(content)},
                embedding=vectors[index],
                tokens=sorted(word_tokens(content)),
                created_at=now(),
            )
        )
    return full_snapshot_id


def seed_source(
    conn: Connection, task_id: uuid.UUID, meta: dict[str, Any] | None = None
) -> tuple[uuid.UUID, uuid.UUID]:
    """Insert source_snapshot + task_source_snapshot; return (source_snapshot_id, tss_id)."""
    from policy_atlas.core.schema import source_snapshot, task_source_snapshot

    snap_id = uuid.uuid4()
    tss_id = uuid.uuid4()
    conn.execute(source_snapshot.insert().values(
        source_snapshot_id=snap_id,
        content_hash=str(uuid.uuid4()),
        text_basis="full_text",
        source_locator="test.pdf",
        metadata=meta or {},
        created_at=now(),
    ))
    conn.execute(task_source_snapshot.insert().values(
        task_source_snapshot_id=tss_id,
        task_id=task_id,
        source_snapshot_id=snap_id,
        origin="uploaded",
        run_id=None,
        ingested_at=now(),
    ))
    return snap_id, tss_id


def seed_scope(
    conn: Connection,
    task_id: uuid.UUID,
    context: dict[str, Any] | None = None,
    *,
    intent: str = "Test intent",
    purpose: str | None = None,
    plan_id: uuid.UUID | None = None,
    created_at: datetime | None = None,
) -> uuid.UUID:
    """Insert a evidence_scope (an intent record); return scope_id.

    ``purpose`` and ``plan_id`` are written only when given, so migration
    tests can seed at revisions that predate those columns.
    """
    from policy_atlas.core.schema import evidence_scope

    scope_id = uuid.uuid4()
    values: dict[str, Any] = {
        "evidence_scope_id": scope_id,
        "task_id": task_id,
        "intent": intent,
        "context": context or {},
        "created_at": created_at or now(),
    }
    if purpose is not None:
        values["purpose"] = purpose
    if plan_id is not None:
        values["plan_id"] = plan_id
    conn.execute(evidence_scope.insert().values(**values))
    return scope_id


@dataclass(frozen=True)
class SeededWalk:
    """The ids :func:`seed_walk` wrote."""

    scope_id: uuid.UUID
    plan_id: uuid.UUID
    walk_id: uuid.UUID
    run_id: uuid.UUID | None


def seed_walk(
    conn: Connection,
    task_id: uuid.UUID,
    *,
    capability: str = "options_scoping",
    purpose: str | None = None,
    status: str = "succeeded",
    parent: uuid.UUID | None = None,
    plan_payload: dict[str, Any] | None = None,
    plan_created_by: str = "user",
    scope_id: uuid.UUID | None = None,
    plan_id: uuid.UUID | None = None,
    plan_version: int = 1,
    walk_id: uuid.UUID | None = None,
    context: dict[str, Any] | None = None,
    intent: str | None = None,
    scope_created_at: datetime | None = None,
    started_at: datetime | None = None,
    ended_at: datetime | None = None,
    with_run: bool = False,
) -> SeededWalk:
    """Insert a walk (a ``capability_run`` row) and what it hangs off.

    A walk needs an intent record and a plan. Each is created unless given:

    - ``scope_id`` absent: an ``evidence_scope`` of ``purpose`` is inserted.
    - ``plan_payload`` given: an approved ``task_plan`` row is inserted at
      ``plan_version``; otherwise the walk points at ``plan_id`` (or a fresh id
      with no row; the walk table carries no foreign key to the plan).

    A walk in a terminal status ends at ``ended_at`` (default: when it
    started); a ``queued``, ``running`` or ``paused`` walk has not ended. ``with_run``
    adds one ``runs`` row under the walk, in the walk's status.
    """
    from policy_atlas.core.schema import capability_run, task_plan

    started = started_at or now()
    plan_id = plan_id or uuid.uuid4()
    if plan_payload is not None:
        conn.execute(
            task_plan.insert().values(
                plan_id=plan_id,
                task_id=task_id,
                version=plan_version,
                status="approved",
                payload=plan_payload,
                created_at=started,
                created_by=plan_created_by,
            )
        )
    if scope_id is None:
        scope_id = seed_scope(
            conn,
            task_id,
            context,
            intent=intent or f"{purpose or 'es'} intent",
            purpose=purpose,
            created_at=scope_created_at,
        )
    walk_id = walk_id or uuid.uuid4()
    ended = None if status in ("queued", "running", "paused") else (ended_at or started)
    values: dict[str, Any] = {
        "capability_run_id": walk_id,
        "task_id": task_id,
        "evidence_scope_id": scope_id,
        "capability": capability,
        "plan_id": plan_id,
        "plan_version": plan_version,
        "status": status,
        "started_at": started,
        "ended_at": ended,
    }
    if parent is not None:
        values["parent_capability_run_id"] = parent
    conn.execute(capability_run.insert().values(**values))
    run_id = (
        seed_run(conn, task_id, capability_run_id=walk_id, status=status, started_at=started)
        if with_run
        else None
    )
    return SeededWalk(scope_id=scope_id, plan_id=plan_id, walk_id=walk_id, run_id=run_id)


def seed_screening_result(
    conn: Connection,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    scope_id: uuid.UUID,
    tss_id: uuid.UUID,
    status: str = "relevant",
    *,
    screen_stage: int = 1,
    screen_basis: str = "title_abstract",
    screen_generation: int = 0,
) -> uuid.UUID:
    """Insert a source_screening_result row; return its id.

    ``screen_stage`` defaults to 1; pass 2 to seed a stage-2 row (e.g. a
    demotion or confirmation) atop a doc's stage-1 row. ``screen_generation``
    defaults to the inert 0; pass a higher value to seed a re-screen generation
    (task 024 generation supersession).
    """
    from policy_atlas.core.schema import source_screening_result

    if status == "failed":
        basis = None
        confidence = None
    else:
        basis = screen_basis
        confidence = 0.9 if status == "relevant" else 0.95
    row_id = uuid.uuid4()
    conn.execute(source_screening_result.insert().values(
        source_screening_result_id=row_id,
        evidence_scope_id=scope_id,
        task_source_snapshot_id=tss_id,
        task_id=task_id,
        screened_by_run_id=run_id,
        status=status,
        screen_basis=basis,
        screen_decision_confidence=confidence,
        screen_stage=screen_stage,
        screen_generation=screen_generation,
        screened_at=now(),
    ))
    return row_id


def seed_task_and_run(conn: Connection) -> tuple[uuid.UUID, uuid.UUID]:
    """Insert a task + running run; return (task_id, run_id).

    Revision-aware: migration roundtrip tests call this at downgraded
    revisions where the 025 lifecycle columns don't exist yet, so the
    lifecycle values are included only when the live table carries them.
    """
    from sqlalchemy import inspect

    from policy_atlas.core.schema import task

    pid = uuid.uuid4()
    values: dict[str, object] = {"task_id": pid, "created_at": now()}
    live_columns = {col["name"] for col in inspect(conn).get_columns("task")}
    if "name" in live_columns:
        values.update(name="Test task", status="active", updated_at=now())
    conn.execute(task.insert().values(**values))
    return pid, seed_run(conn, pid)


def seed_run(
    conn: Connection,
    task_id: uuid.UUID,
    *,
    capability_run_id: uuid.UUID | None = None,
    status: str = "running",
    started_at: datetime | None = None,
) -> uuid.UUID:
    """Insert an additional run for an existing task (running by default); return run_id.

    ``capability_run_id`` files the run under a walk; it is written only when
    given, so migration tests can seed at revisions that predate the column.
    """
    from policy_atlas.core.schema import runs

    rid = uuid.uuid4()
    values: dict[str, Any] = {
        "run_id": rid,
        "task_id": task_id,
        "status": status,
        "started_at": started_at or now(),
    }
    if capability_run_id is not None:
        values["capability_run_id"] = capability_run_id
    conn.execute(runs.insert().values(**values))
    return rid


def seed_select_doc(
    conn: Connection,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    scope_id: uuid.UUID,
    *,
    title: str,
    evidence_type: str | None = EVIDENCE_TYPE,
    abstract: str | None = None,
    quality: int | None = 3,
    unrated: bool = False,
    year: int = 2026,
    origin: str = "uploaded",
    text_basis: str = "full_text",
) -> uuid.UUID:
    """Insert a screened-relevant source ready for select, with optional classification.

    ``unrated=True`` writes an Unrated appraisal row (no score, task 056) and
    ignores ``quality``.
    """
    from policy_atlas.core.schema import (
        source_appraisal_result,
        source_classification_result,
        source_snapshot,
        task_source_snapshot,
    )

    snap_id, tss_id = seed_source(
        conn,
        task_id,
        meta={"title": title, "abstract": abstract or f"Abstract for {title}.", "year": year},
    )
    conn.execute(
        update(task_source_snapshot)
        .where(task_source_snapshot.c.task_source_snapshot_id == tss_id)
        .values(origin=origin)
    )
    conn.execute(
        update(source_snapshot)
        .where(source_snapshot.c.source_snapshot_id == snap_id)
        .values(text_basis=text_basis)
    )
    seed_screening_result(conn, task_id, run_id, scope_id, tss_id, status="relevant")
    if evidence_type is not None:
        conn.execute(source_classification_result.insert().values(
            source_classification_result_id=uuid.uuid4(),
            evidence_scope_id=scope_id,
            task_source_snapshot_id=tss_id,
            task_id=task_id,
            classified_by_run_id=run_id,
            primary_evidence_type=evidence_type,
            classified_at=now(),
        ))
    if quality is not None or unrated:
        conn.execute(source_appraisal_result.insert().values(
            source_appraisal_result_id=uuid.uuid4(),
            evidence_scope_id=scope_id,
            task_source_snapshot_id=tss_id,
            task_id=task_id,
            appraised_by_run_id=run_id,
            quality_score=None if unrated else quality,
            unrated=unrated,
            rubric_version="test-rubric",
            appraised_at=now(),
        ))
    return tss_id


def seed_characterisation(
    conn: Connection,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    themes: dict[str, list[uuid.UUID]],
    unclustered: list[uuid.UUID] | None = None,
) -> None:
    """Insert a characterisation_result row with the given theme membership."""
    from policy_atlas.core.schema import characterisation_result

    conn.execute(characterisation_result.insert().values(
        characterisation_id=uuid.uuid4(),
        task_id=task_id,
        evidence_scope_id=scope_id,
        run_id=run_id,
        grouping_provenance={"backend_mode": "stub"},
        coverage={"base": "screened"},
        themes={
            "themes": [
                {
                    "name": name,
                    "description": f"{name} documents",
                    "member_ids": [str(tss_id) for tss_id in ids],
                    "size": len(ids),
                }
                for name, ids in themes.items()
            ],
            "unclustered_ids": [str(tss_id) for tss_id in (unclustered or [])],
        },
        created_at=now(),
    ))


def run_select(
    conn: Connection,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    characterisation_run_id: uuid.UUID,
    *,
    context: dict[str, Any] | None = None,
    backend: Any = None,
) -> tuple[dict[str, Any], Any, uuid.UUID]:
    """Seed a fresh run and execute select_scope; return (summary, persisted row, run_id)."""
    from policy_atlas.core.schema import selection_result
    from policy_atlas.evidence_search.corpus.select import SelectContext, select_scope

    run_id = seed_run(conn, task_id)
    summary = select_scope(
        StepIO.over_connection(conn, task_id=task_id, run_id=run_id),
        task_id=task_id,
        run_id=run_id,
        context=SelectContext(
            scope_id=scope_id,
            intent="Select the best evidence.",
            context=context or {},
            characterisation_run_id=characterisation_run_id,
        ),
        ranking_backend=backend,
    )
    row = conn.execute(
        select(selection_result)
        .where(selection_result.c.task_id == task_id)
        .where(selection_result.c.run_id == run_id)
    ).one()
    return summary, row, run_id


# --- Search backend/record test doubles ---


def _inverted_index(text: str) -> dict[str, list[int]]:
    """Build an OpenAlex-style abstract_inverted_index from plain text."""
    index: dict[str, list[int]] = {}
    for position, token in enumerate(text.split()):
        index.setdefault(token, []).append(position)
    return index


def oa_record(
    suffix: str | None = None,
    *,
    rid: str | None = None,
    title: str | None = _UNSET,
    abstract: str | None = "relevant evidence abstract",
    index: dict[str, list[int]] | None = _UNSET,
    doi: str | None = None,
    year: int | None = 2020,
    is_oa: bool = False,
    referenced_works: list[str] | None = None,
    source_name: str = "Willow Journal",
) -> dict[str, Any]:
    """Build a sanitized-shape OpenAlex Work record for acquire/search-loop tests.

    Identity: pass ``rid`` for a full record id (acquire-style dedup tests),
    or a bare ``suffix`` for an ``https://openalex.org/W{suffix}`` id
    (search-loop scripted-backend tests); ``rid`` wins if both are given.
    ``title`` defaults to a per-suffix ``"OpenAlex record {suffix}"`` when a
    suffix is given (so scripted multi-record tests get distinct
    dedup-relevant titles), else a fixed placeholder. Pass ``title=None``
    explicitly (not omitted) to exercise the no-title/unusable path.

    Abstract: ``abstract`` (whitespace-tokenized into word positions) builds
    ``abstract_inverted_index`` by default. Pass ``index`` directly — even
    ``None``, to exercise the missing-abstract path — to bypass that.
    """
    if rid is None:
        rid = (
            f"https://openalex.org/W{suffix}"
            if suffix is not None
            else "https://example.org/W1"
        )
    if title is _UNSET:
        title = f"OpenAlex record {suffix}" if suffix is not None else "Quartz meadow lantern"
    if index is _UNSET:
        index = _inverted_index(abstract) if abstract is not None else None
    record: dict[str, Any] = {
        "id": rid,
        "display_name": title,
        "abstract_inverted_index": index,
        "publication_year": year,
        "publication_date": f"{year}-01-01" if year else None,
        "doi": doi,
        "language": "en",
        "type": "article",
        "primary_location": {"source": {"display_name": source_name}},
        "open_access": {"is_oa": is_oa},
        "authorships": [],
    }
    if referenced_works is not None:
        record["referenced_works"] = referenced_works
    return record


class ScriptedGenerationBackend:
    """SearchGenerationBackend double with payload capture.

    ``reformulations``/``suggestions`` left at their ``None`` default means
    the corresponding verb is never expected to be called for this test's
    depth — an unexpected call raises ``AssertionError``. Pass an explicit
    list (even ``[]``) to allow calls; once exhausted, further calls return
    an empty wire result. ``queries`` always falls back to an empty result
    when omitted or exhausted — several deep-loop tests rely on that.
    """

    mode = "scripted"

    def __init__(
        self,
        *,
        queries: list[SearchQueriesWire | BaseException] | None = None,
        reformulations: list[SearchQueriesWire | BaseException] | None = None,
        suggestions: list[SearchSuggestWire | BaseException] | None = None,
    ) -> None:
        self._queries = list(queries or [])
        self._reformulations_allowed = reformulations is not None
        self._reformulations = list(reformulations or [])
        self._suggestions_allowed = suggestions is not None
        self._suggestions = list(suggestions or [])
        self.query_payloads: list[QueriesPayload] = []
        self.reformulate_payloads: list[ReformulatePayload] = []
        self.suggest_payloads: list[SuggestPayload] = []

    @staticmethod
    def _pop_wire[T](queue: list[T | BaseException], fallback: T) -> T:
        item = queue.pop(0) if queue else fallback
        if isinstance(item, BaseException):
            raise item
        return item

    def generate_queries(self, payload: QueriesPayload) -> UsageResult[SearchQueriesWire]:
        self.query_payloads.append(payload)
        return (
            self._pop_wire(
                self._queries,
                SearchQueriesWire(queries=[], overton_paraphrases=[]),
            ),
            None,
        )

    def reformulate(self, payload: ReformulatePayload) -> UsageResult[SearchQueriesWire]:
        if not self._reformulations_allowed:
            raise AssertionError("reformulate was not expected to be called")
        self.reformulate_payloads.append(payload)
        return (
            self._pop_wire(
                self._reformulations,
                SearchQueriesWire(queries=[], overton_paraphrases=[]),
            ),
            None,
        )

    def suggest(self, payload: SuggestPayload) -> UsageResult[SearchSuggestWire]:
        if not self._suggestions_allowed:
            raise AssertionError("suggest was not expected to be called")
        self.suggest_payloads.append(payload)
        return self._pop_wire(self._suggestions, SearchSuggestWire(papers=[])), None


def seed_toc_task(conn: Connection, *, judgement: bool = True) -> dict[str, uuid.UUID]:
    """Insert a theory-of-change task with a small graph, a walk and one judgement.

    Two boxes joined by one link, a third box named as a case study, one kept
    pathway over the link, one band item, and one judgement of the link
    against one document by a ``toc`` check walk (task 054).

    Returns:
        The ids: ``task_id``, ``source``, ``target``, ``case_box``, ``link``,
        ``pathway``, ``walk``, ``tss``, ``evidence``.
    """
    from policy_atlas.core.schema import (
        task,
        toc_band_item,
        toc_box,
        toc_item_evidence,
        toc_link,
        toc_pathway,
        toc_pathway_link,
    )

    stamp = {"created_at": now(), "updated_at": now()}
    ids = {name: uuid.uuid4() for name in ("task_id", "source", "target", "case_box", "link")}
    ids["pathway"], ids["evidence"] = uuid.uuid4(), uuid.uuid4()
    task_id = ids["task_id"]
    conn.execute(
        task.insert().values(
            task_id=task_id,
            name="Test theory",
            status="active",
            capability="theory_of_change",
            **stamp,
        )
    )
    for key, layer in (("source", "input"), ("target", "output"), ("case_box", "outcome_short")):
        conn.execute(
            toc_box.insert().values(
                box_id=ids[key],
                task_id=task_id,
                layer=layer,
                text=f"{layer} box",
                result_criteria=[],
                origin="drafted",
                **stamp,
            )
        )
    conn.execute(
        toc_link.insert().values(
            link_id=ids["link"],
            task_id=task_id,
            source_box_id=ids["source"],
            target_box_id=ids["target"],
            if_text="if",
            for_text="for",
            then_text="then",
            because_text="because",
            origin="drafted",
            **stamp,
        )
    )
    conn.execute(
        toc_pathway.insert().values(
            pathway_id=ids["pathway"],
            task_id=task_id,
            kind="success",
            status="kept",
            label="Main route",
            origin="drafted",
            **stamp,
        )
    )
    conn.execute(
        toc_pathway_link.insert().values(
            pathway_id=ids["pathway"], task_id=task_id, position=0, link_id=ids["link"], **stamp
        )
    )
    conn.execute(
        toc_band_item.insert().values(
            item_id=uuid.uuid4(),
            task_id=task_id,
            band="context",
            text="Context line",
            sort_order=0,
            origin="drafted",
            **stamp,
        )
    )
    ids["walk"] = seed_walk(
        conn,
        task_id,
        capability="theory_of_change",
        purpose="toc",
        context={"toc_walk": "check"},
        plan_payload={},
    ).walk_id
    _snap, ids["tss"] = seed_source(
        conn,
        task_id,
        {
            "title": "A school meals trial",
            "abstract": "Schools in Leeds took part. It worked. Lunch uptake rose.",
            "provider_fields": {"authorships": [{"author_name": "Ada Lovelace"}]},
        },
    )
    if not judgement:  # e.g. below a revision that changed the judgement row
        return ids
    conn.execute(
        toc_item_evidence.insert().values(
            evidence_id=ids["evidence"],
            task_id=task_id,
            link_id=ids["link"],
            case_box_id=ids["case_box"],
            task_source_snapshot_id=ids["tss"],
            capability_run_id=ids["walk"],
            support="weak",
            quote="It worked.",
            relevance=2,
            item_hash="h1",
            **stamp,
        )
    )
    return ids


# --- A stored baseline (options scoping) ---


def seed_baseline(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    run_id: uuid.UUID,
    key_findings: str = "Youth unemployment is high.",
    sections: Sequence[tuple[str, str, str | None]] = (
        ("The problem now", "The full text of the problem now.", "One in eight are out of work."),
    ),
    measures: Sequence[dict[str, Any]] = (),
    drivers: Sequence[dict[str, Any]] = (),
    powers: Sequence[dict[str, Any]] = (),
) -> list[uuid.UUID]:
    """Store a baseline as its writer does: the artefact, the sections and the rows.

    The baseline walk is the walk of ``run_id``. ``sections`` are
    ``(heading, full text, summary)``; each measure, driver and power dict
    overrides the defaults of its row (a driver's ``measures`` are indexes
    into ``measures``).

    Returns:
        The measure ids, in stored order.
    """
    from datetime import timedelta

    from policy_atlas.core.schema import (
        artefact,
        baseline_driver,
        baseline_measure,
        baseline_power,
        block,
        runs,
        synthesis_result,
    )

    walk_id = conn.execute(
        select(runs.c.capability_run_id).where(runs.c.run_id == run_id)
    ).scalar_one()
    artefact_id = uuid.uuid4()
    conn.execute(
        artefact.insert().values(
            artefact_id=artefact_id,
            task_id=task_id,
            capability_run_id=walk_id,
            title="Baseline",
            created_at=now(),
        )
    )
    specs = []
    rows = [("Key findings", key_findings, None, "key_findings"), *[
        (heading, content, summary, "standard") for heading, content, summary in sections
    ]]
    for heading, content, summary, role in rows:
        block_id = uuid.uuid4()
        conn.execute(
            block.insert().values(
                block_id=block_id,
                artefact_id=artefact_id,
                content=content,
                content_hash=str(uuid.uuid4()),
                created_at=now(),
                summary=summary,
                summary_status="verified" if summary else None,
            )
        )
        specs.append({"block_id": str(block_id), "title": heading, "role": role})
    conn.execute(
        synthesis_result.insert().values(
            synthesis_result_id=uuid.uuid4(),
            task_id=task_id,
            evidence_scope_id=scope_id,
            run_id=run_id,
            artefact_id=artefact_id,
            synthesis_provenance={},
            blocks=specs,
            counts={"template": "baseline"},
            flags={},
            created_at=now(),
        )
    )
    start = now()
    measure_ids: list[uuid.UUID] = []
    for index, values in enumerate(measures):
        measure_id = uuid.uuid4()
        at = start + timedelta(microseconds=index)
        conn.execute(
            baseline_measure.insert().values(
                **{
                    "baseline_measure_id": measure_id,
                    "task_id": task_id,
                    "capability_run_id": walk_id,
                    "name": f"Measure {index + 1}",
                    "what_it_does": "It does something.",
                    "responsible_body": "The government",
                    "applies_in": "England",
                    "tier": "national",
                    "state": "in_force",
                    "events": [],
                    "sources": [],
                    "origin": "model",
                    "removed": False,
                    "created_at": at,
                    "updated_at": at,
                    **values,
                }
            )
        )
        measure_ids.append(measure_id)
    for position, values in enumerate(drivers):
        driver = {"name": f"Driver {position + 1}", "evidence": "Some evidence.", **values}
        driver["measures"] = [str(measure_ids[i]) for i in driver.get("measures", [])]
        conn.execute(
            baseline_driver.insert().values(
                baseline_driver_id=uuid.uuid4(),
                task_id=task_id,
                capability_run_id=walk_id,
                sources=[],
                position=position,
                created_at=now(),
                **driver,
            )
        )
    for position, values in enumerate(powers):
        conn.execute(
            baseline_power.insert().values(
                **{
                    "baseline_power_id": uuid.uuid4(),
                    "task_id": task_id,
                    "capability_run_id": walk_id,
                    "level": "national",
                    "body": "The government",
                    "powers": "Employment support",
                    "sources": [],
                    "position": position,
                    "created_at": now(),
                    **values,
                }
            )
        )
    return measure_ids


def run_queued(worker: Any, *task_ids: uuid.UUID, backends: Any = None) -> None:
    """Run what is queued now for ``task_ids``, to the end, on a worker.

    The worker takes runs from the whole (shared) test database, so waiting
    runs of other tasks, left behind by earlier tests, are first set aside as
    ``interrupted``. Then the worker claims and runs until nothing waits: a run
    that queues another (a follow-on) is run too.

    Args:
        worker: A :class:`policy_atlas.runtime.worker.Worker`, or an app whose
            state holds one.
        task_ids: The tasks whose runs should run; none sets nothing aside.
        backends: Run with these runner backends instead, on a second worker
            over the same engine (a test that stubs the backends).
    """
    from policy_atlas.api.run_queue import execute_claim
    from policy_atlas.core.schema import capability_run
    from policy_atlas.runtime.worker import Worker

    worker = getattr(getattr(worker, "state", None), "worker", worker)
    own = None
    if backends is not None:
        own = worker = Worker(
            worker.engine,
            worker.config,
            execute=lambda w, claim: execute_claim(w, claim, backends=backends, run_resume=False),
        )
        own.register()
    try:
        while True:
            if task_ids:
                with worker.engine.begin() as conn:
                    conn.execute(
                        update(capability_run)
                        .where(capability_run.c.status == "queued")
                        .where(capability_run.c.task_id.not_in(task_ids))
                        .values(status="interrupted", ended_at=now())
                    )
            claimed = worker.scan()
            worker.wait_idle()
            if not claimed:
                return
    finally:
        if own is not None:
            own.stop()


def take_over_lost_runs(
    engine: Any, *task_ids: uuid.UUID, backends: Any = None, resume: bool = False
) -> None:
    """Let a worker with a full heartbeat streak take every run of ``task_ids`` whose worker died.

    A ``running`` run with no live worker (or none at all) is one whose lease
    ran out. Other tasks' waiting and running runs, left behind by earlier
    tests on the shared database, are first set aside as ``interrupted``.

    Args:
        engine: The database engine.
        task_ids: The tasks whose lost runs are taken.
        backends: The runner backends a resumed run walks with.
        resume: The ``RUN_RESUME`` setting the worker runs with.
    """
    from policy_atlas.api.run_queue import execute_claim
    from policy_atlas.core.schema import capability_run
    from policy_atlas.runtime.worker import Worker, WorkerConfig

    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.status.in_(("queued", "running")))
            .where(capability_run.c.task_id.not_in(task_ids))
            .values(status="interrupted", ended_at=now())
        )
    clock = [1000.0]
    taker = Worker(
        engine,
        WorkerConfig(cap=4, ceiling=100),
        execute=lambda w, claim: execute_claim(w, claim, backends=backends, run_resume=resume),
        clock=lambda: clock[0],
        heartbeat_engine=engine,
    )
    taker.register()
    try:
        for _ in range(10):
            clock[0] += 10
            taker.heartbeat()
        while taker.scan():
            taker.wait_idle()
    finally:
        taker.stop()


def start_and_run(
    engine: Any,
    *,
    task_id: uuid.UUID,
    plan_row: dict[str, Any],
    backends: Any,
    user_id: str = "test-user",
) -> None:
    """Store a run as the Start button does, then run it and what follows it, to the end.

    Args:
        engine: The database engine.
        task_id: The task.
        plan_row: Its approved plan row.
        backends: The runner backends the walks run with.
        user_id: Who starts it.
    """
    from policy_atlas.api.run_queue import queue_run
    from policy_atlas.api.toc_start import start_scope
    from policy_atlas.core.schema import task
    from policy_atlas.runtime.worker import Worker, WorkerConfig

    with engine.begin() as conn:
        capability = conn.execute(
            select(task.c.capability).where(task.c.task_id == task_id)
        ).scalar_one()
        scope_id = (
            start_scope(conn, task_id=task_id, plan_row=plan_row)
            if capability == "theory_of_change"
            else plan_row["evidence_scope_id"]
        )
        queue_run(
            conn,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan_row=plan_row,
            started_by=user_id,
            start_surface="start",
        )
    worker = Worker(
        engine, WorkerConfig(cap=2, ceiling=100), execute=lambda _w, _c: None,
        heartbeat_engine=engine,
    )
    try:
        run_queued(worker, task_id, backends=backends)
    finally:
        worker.stop()


def continue_answered(
    engine: Any, *, task_id: uuid.UUID, capability_run_id: uuid.UUID, backends: Any, io: Any
) -> Any:
    """Claim a run a check-in answer queued again, as a worker does, and continue it with ``io``.

    Other tasks' waiting runs on the shared database are set aside first.

    Returns:
        The continued walk's outcome.
    """
    from policy_atlas.api import continuation
    from policy_atlas.core.schema import capability_run
    from policy_atlas.runtime import fencing
    from policy_atlas.runtime.worker import Worker, WorkerConfig

    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.status == "queued")
            .where(capability_run.c.capability_run_id != capability_run_id)
            .values(status="interrupted", ended_at=now())
        )
    worker = Worker(
        engine, WorkerConfig(cap=2, ceiling=100), execute=lambda _w, _c: None,
        heartbeat_engine=engine,
    )
    worker.register()
    try:
        claim = worker.claim()
        assert claim is not None and claim.capability_run_id == capability_run_id
        pointer = claim.queue_payload["continuation"]
        with fencing.holding(claim.held):
            with fencing.fenced_begin(engine) as conn:
                continuation.record_claim(
                    conn,
                    task_id=task_id,
                    capability_run_id=capability_run_id,
                    requested_event_id=uuid.UUID(pointer["requested_event_id"]),
                    decision_event_id=uuid.UUID(pointer["decision_event_id"]),
                )
            return continuation.execute_continuation(
                engine,
                task_id=task_id,
                capability_run_id=capability_run_id,
                backends=backends,
                io=io,
            )
    finally:
        worker.stop()

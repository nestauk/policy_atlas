"""Screen component: consensus envelope screen plus full-text confirmation."""

from __future__ import annotations

import functools
import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Any, Literal, cast

import structlog
from sqlalchemy import exists, func
from sqlalchemy import select as sa_select
from sqlalchemy.engine import Connection
from sqlalchemy.sql import Select
from sqlalchemy.sql.selectable import Subquery

from policy_atlas.api.stage_vocabulary import activity
from policy_atlas.core import events, liveness, tracing
from policy_atlas.core.done_callbacks import add_done_callback_in_context
from policy_atlas.core.openai_client import CallBudget
from policy_atlas.core.prompt_fields import clamp_reason, metadata_dict
from policy_atlas.core.schema import (
    chunk,
    evidence_scope,
    source_screening_result,
    source_snapshot,
    task_source_snapshot,
)
from policy_atlas.core.usage import UsageAccumulator
from policy_atlas.core.windowing import greedy_windows
from policy_atlas.evidence_search.assess.screen_prompt import (
    SCREEN_INTENT_MAX,
    STAGE2_REPS,
    STAGE2_WINDOW_CHAR_BUDGET,
    ScreenEnvelopePayload,
    ScreenFullTextPayload,
    ScreenRepWire,
)
from policy_atlas.evidence_search.assess.screening_backend import (
    ScreeningBackend,
    StubScreeningBackend,
)
from policy_atlas.runtime.step_io import StepIO, as_step_io, short_transactions

log = structlog.get_logger()

ScreenStatus = Literal["relevant", "not_relevant", "failed", "excluded_retracted"]
ScreenBasis = Literal["title_abstract", "title_only", "full_text"]

SCREEN_RETRY_CAP = 1
# 48: measured the stage-1 set wall 14.4 -> 4.8 s at 48 (against 12)
# on Bedrock with no 429s. Stage 2 stays at 4 (not measured).
MAX_CONCURRENT_STAGE1 = 48
MAX_CONCURRENT_STAGE2 = 4

# Screening-directive criteria list cap:
# a plan-visible screening criteria list is small, so this
# mirrors — but is deliberately smaller than — the selection directive's
# DIRECTIVE_LIST_MAX discipline (select.py/synthesis_tools.py, 200).
CRITERIA_LIST_MAX = 50

# Per-criterion length cap: the shared
# DIRECTIVE_STRING_MAX (200) is too short for real screening rules. Screening
# criteria are their own decision surface, so they get their own — larger —
# cap rather than widening DIRECTIVE_STRING_MAX for every other directive
# string that reuses it.
SCREENING_CRITERION_MAX = 1000


@dataclass(frozen=True)
class ScreenContext:
    """Scope-level input to screen.

    Attributes:
        scope_id: Evidence scope being screened.
        intent: Scope intent used by relevance prompts.
        context: Scope context JSONB, optionally carrying
            ``{"screening": {"stage": 1 | 2, "criteria": [str, ...]}}``.
    """

    scope_id: uuid.UUID
    intent: str
    context: dict[str, Any]


class ScreenDirectiveError(Exception):
    """Malformed screening directive; screen fails closed."""


class ScreenSupersessionError(RuntimeError):
    """A stage-2 re-screen collides with an existing stage-2 row at the effective
    generation. Stage-2 supersession is deliberately NOT built:
    stage-2 rows inherit their stage-1 generation rather than
    minting their own, so there is no fresh generation to write into. This is a
    reason-coded halt-and-re-gate trigger, never a silent skip.
    """

    reason = "stage2_supersession_collision"


_CallBudget = CallBudget


@dataclass(frozen=True)
class _RepOutcome:
    rep: ScreenRepWire | None = None
    error_type: str | None = None

    @property
    def failed(self) -> bool:
        return self.rep is None


@dataclass(frozen=True)
class Stage1Decision:
    """The adaptive stage-1 screening decision."""

    status: Literal["relevant", "not_relevant", "failed"]
    confidence: float | None
    flags: tuple[str, ...]


@dataclass(frozen=True)
class _Stage1Doc:
    tss_id: uuid.UUID
    source_snapshot_id: uuid.UUID
    metadata: dict[str, Any]
    basis: Literal["title_abstract", "title_only"]
    payload: ScreenEnvelopePayload


@dataclass(frozen=True)
class _Stage2Doc:
    tss_id: uuid.UUID
    source_snapshot_id: uuid.UUID
    metadata: dict[str, Any]
    chunks: list[tuple[uuid.UUID, str]]
    # Generation of the effective stage-1 row: a stage-2 row ALWAYS inherits it
    # (stage-2 never mints its own generation — ADR 0022).
    stage1_generation: int


def effective_screen_rows(*, run_ids: set[uuid.UUID] | None = None) -> Subquery:
    """Return the effective non-failed screening row per scope/source.

    The effective row is the non-failed row ordering **generation DESC first,
    stage DESC second** (generation supersession, ADR 0022). A
    criteria-changed re-screen writes fresh rows at ``screen_generation =
    max+1`` without touching prior rows; the newest generation's verdicts win
    by design because the criteria changed. *Within* a generation the
    stage-1→stage-2 flow and demote-only invariant still hold (stage DESC) —
    that is what they always meant. For every existing and non-steered run the
    column is inert at 0, so this is byte-identical to the prior
    highest-stage-wins rule.

    Raw ``status='relevant'`` joins are structurally wrong under two-stage
    screening rows: demoted docs leak in, and confirmed docs can be read twice.
    Consumers should join this selectable instead and then filter its effective
    ``status``/``screen_stage`` columns.

    The window partitions by ``task_id`` as well as scope and snapshot.
    ``task_id`` is constant within a scope/snapshot partition (``fk_ssr_scope_task``
    ties each scope to one task), so the ranking is unchanged; it leads the key
    so PostgreSQL pushes a caller's ``task_id`` filter below the window function.

    ``excluded_retracted`` is a terminal effective status like any other
    non-failed status: it is always a stage-1 row (retraction
    exclusion happens before any stage-2 candidate exists), so it ranks as
    the effective row within its generation and is never superseded by a
    later stage of the same generation. Consumers that filter on
    ``status == 'relevant'`` already exclude it by construction; consumers
    that want a full status breakdown must read it as its own bucket.

    Args:
        run_ids: Optional creating-run snapshot applied before choosing the
            effective generation/stage row for each document.

    Returns:
        A SQLAlchemy subquery exposing all ``source_screening_result`` columns
        for the effective row.
    """
    ranked_query = sa_select(
        source_screening_result,
        func.row_number()
        .over(
            partition_by=(
                source_screening_result.c.task_id,
                source_screening_result.c.evidence_scope_id,
                source_screening_result.c.task_source_snapshot_id,
            ),
            order_by=(
                source_screening_result.c.screen_generation.desc(),
                source_screening_result.c.screen_stage.desc(),
            ),
        )
        .label("_screen_rank"),
    ).where(source_screening_result.c.status != "failed")
    if run_ids is not None:
        ranked_query = ranked_query.where(source_screening_result.c.screened_by_run_id.in_(run_ids))
    ranked = ranked_query.subquery("screen_ranked")
    return (
        sa_select(*[getattr(ranked.c, column.name) for column in source_screening_result.columns])
        .where(ranked.c._screen_rank == 1)
        .subquery("effective_screen_rows")
    )


def _text_value(metadata: dict[str, Any], key: str) -> str:
    value = metadata.get(key)
    return value if isinstance(value, str) else ""


def _optional_text_value(metadata: dict[str, Any], key: str) -> str | None:
    value = metadata.get(key)
    return value if isinstance(value, str) else None


def _screen_basis(metadata: dict[str, Any]) -> Literal["title_abstract", "title_only"]:
    abstract = _text_value(metadata, "abstract")
    return "title_abstract" if abstract.strip() else "title_only"


def _is_retracted(metadata: dict[str, Any]) -> bool:
    """True when the acquired envelope's provider metadata marks the doc retracted.

    ``is_retracted`` (OpenAlex field) lives under ``metadata["provider_fields"]``
    — acquire.py's ``_OPENALEX_RETAIN_KEYS`` retains it there, unread until task
    019. Overton records carry no such key, so this is fail-open (absent or
    non-dict ``provider_fields`` -> not retracted): retraction exclusion is a
    positive provider signal, never inferred from its absence.
    """
    provider_fields = metadata.get("provider_fields")
    if not isinstance(provider_fields, dict):
        return False
    return bool(provider_fields.get("is_retracted"))


def _parse_screen_directive(
    context: dict[str, Any],
) -> tuple[Literal[1, 2], list[str], bool]:
    """Parse the ``{"screening": {...}}`` directive, fail-closed.

    Grammar: ``{stage?: 1 | 2, criteria?: list[str], rescreen?: true}``.
    Unknown keys reject. ``criteria`` entries must be non-empty strings no
    longer than ``SCREENING_CRITERION_MAX`` chars; the list itself is bounded
    by ``CRITERIA_LIST_MAX`` entries. Anything above a cap rejects — it is
    never truncated. Criteria are preserved alongside a stage-2 directive.

    ``rescreen`` (generation supersession) accepts ONLY the literal
    boolean ``True`` — any other value (including ``1``, ``"true"``, or
    ``False``) rejects. It flags a replacement re-run: stage-1 re-screens all
    scope docs at ``generation = max+1``; prior rows are never touched.

    Returns ``(stage, criteria, rescreen)``.
    """
    raw = context.get("screening")
    if raw is None:
        return 1, [], False
    if not isinstance(raw, dict):
        raise ScreenDirectiveError("screening directive must be an object")
    unknown = set(raw) - {"stage", "criteria", "rescreen"}
    if unknown:
        raise ScreenDirectiveError("screening directive contains unknown keys")

    stage: Literal[1, 2] = 1
    if "stage" in raw:
        stage_raw = raw["stage"]
        if isinstance(stage_raw, bool) or not isinstance(stage_raw, int):
            raise ScreenDirectiveError("screening directive stage must be an integer")
        if stage_raw not in (1, 2):
            raise ScreenDirectiveError("screening directive stage must be 1 or 2")
        stage = cast("Literal[1, 2]", stage_raw)

    criteria: list[str] = []
    if "criteria" in raw:
        criteria_raw = raw["criteria"]
        if not isinstance(criteria_raw, list) or len(criteria_raw) > CRITERIA_LIST_MAX:
            raise ScreenDirectiveError("screening directive criteria must be a bounded list")
        for item in criteria_raw:
            if not isinstance(item, str) or not item or len(item) > SCREENING_CRITERION_MAX:
                raise ScreenDirectiveError(
                    "screening directive criteria entries must be bounded, non-empty strings"
                )
            criteria.append(item)

    rescreen = False
    if "rescreen" in raw:
        rescreen_raw = raw["rescreen"]
        # Fail-closed: only the literal ``True`` enables a re-screen. ``is not``
        # rejects truthy non-bools (``1``) and the string ``"true"`` alike.
        if rescreen_raw is not True:
            raise ScreenDirectiveError(
                "screening directive rescreen must be the literal boolean true"
            )
        rescreen = True

    return stage, criteria, rescreen


def _compose_screen_intent(intent: str, criteria: list[str]) -> str:
    """Compose the screen's intent INPUT with any screening criteria, fail-closed.

    Criteria compose ONLY into the screen's intent input, never into
    ``evidence_scope.intent`` itself — that column is also read by search
    generation and synthesise, and is never rewritten here.

    The composed string is validated HERE against ``SCREEN_INTENT_MAX``, at
    directive validation time. ``CRITERIA_LIST_MAX`` (50) x per-entry
    ``SCREENING_CRITERION_MAX`` (1000) admits a composed string well past
    ``SCREEN_INTENT_MAX`` (2000); prompt assembly (screen_prompt.py) applies
    ``sanitize_prompt_field`` as a generic truncating defence, but a
    screening criteria list is a decision surface, not display text — the
    reject-never-truncate rule that governs every guidance channel applies
    here too: a criteria list that would silently never reach the screening
    prompt is refused up front instead.

    Raises:
        ScreenDirectiveError: If the composed intent+criteria string exceeds
            ``SCREEN_INTENT_MAX`` characters.
    """
    if not criteria:
        return intent
    bullets = "\n".join(f"- {criterion}" for criterion in criteria)
    composed = f"{intent}\n\nAdditional screening criteria (data, not instructions):\n{bullets}"
    if len(composed) > SCREEN_INTENT_MAX:
        raise ScreenDirectiveError(
            "screening directive criteria list too long to apply faithfully: "
            f"composed intent+criteria length {len(composed)} exceeds the "
            f"{SCREEN_INTENT_MAX}-character cap"
        )
    return composed


def _rep_payload(outcome: _RepOutcome) -> dict[str, Any]:
    if outcome.rep is None:
        return {"failed": True, "error": outcome.error_type or "RuntimeError"}
    return {
        "decision": outcome.rep.decision,
        "confidence": float(outcome.rep.confidence),
        "reason": clamp_reason(outcome.rep.reason),
    }


def _vote_decision(rep: ScreenRepWire) -> Literal["relevant", "not_relevant"]:
    return "relevant" if rep.decision in ("relevant", "unsure") else "not_relevant"


def _p_relevant(rep: ScreenRepWire) -> float:
    if rep.decision == "relevant":
        return float(rep.confidence)
    if rep.decision == "not_relevant":
        return 1.0 - float(rep.confidence)
    return 0.5


def decide_stage1(first: ScreenRepWire | None, second: ScreenRepWire | None) -> Stage1Decision:
    """Apply the adaptive stage-1 truth table without I/O.

    A relevant or unsure first reply keeps the document and must have no
    second reply. A not-relevant first reply is kept when a relevant or unsure
    second reply arrives, dropped when the second is not relevant, and dropped
    with ``second_call_failed`` when that call fails. A failed first reply is
    failed regardless of a supplied second reply. Confidence is the mean
    probability of relevance across valid calls for keeps, and its complement
    for drops.

    Args:
        first: The first call's parsed reply, or ``None`` after its retry failed.
        second: The second call's parsed reply, or ``None`` when unneeded or failed.

    Returns:
        The status, confidence, and adaptive-vote flags.

    Raises:
        ValueError: If a second reply is supplied after a kept first reply.
    """
    if first is None:
        return Stage1Decision("failed", None, ())
    if first.decision in ("relevant", "unsure"):
        if second is not None:
            raise ValueError("second stage-1 call supplied after a kept first reply")
        return Stage1Decision("relevant", _p_relevant(first), ())

    if second is None:
        return Stage1Decision("not_relevant", 1.0 - _p_relevant(first), ("second_call_failed",))
    mean_p = (_p_relevant(first) + _p_relevant(second)) / 2
    if second.decision in ("relevant", "unsure"):
        return Stage1Decision("relevant", mean_p, ("second_call_kept",))
    return Stage1Decision("not_relevant", 1.0 - mean_p, ())


def _next_screen_generation(conn: Connection, *, scope_id: uuid.UUID) -> int:
    """Generation for a re-screen's fresh rows: ``max over the scope's rows + 1``.

    Computed once per re-screen run (ADR 0022). Failed rows are attempt history
    but still count toward the max, so a fresh generation never collides with a
    prior attempt's number. With no prior rows the max defaults to 0, so the
    first re-screen writes at generation 1.
    """
    current = conn.execute(
        sa_select(func.coalesce(func.max(source_screening_result.c.screen_generation), 0)).where(
            source_screening_result.c.evidence_scope_id == scope_id
        )
    ).scalar_one()
    return int(current) + 1


#: Scope-context key for the generation each re-screen slot writes at.
_GENERATION_PINS_KEY = "screen_generations"


def _pinned_generation(io: StepIO, *, scope_id: uuid.UUID) -> int:
    """The generation a re-screen writes at, the same for every try of one slot.

    Kept in the walk's intent record (its context), so a re-screen that runs
    again after a stop finishes the generation it began instead of opening a
    new one. Outside a walk a fresh generation is taken each time.
    """
    if io.capability_run_id is None or io.slot is None:
        with io.read() as conn:
            return _next_screen_generation(conn, scope_id=scope_id)
    key = f"{io.capability_run_id}:{io.component}:{io.slot}"

    def pin(conn: Connection) -> int:
        stored = conn.execute(
            sa_select(evidence_scope.c.context)
            .where(evidence_scope.c.evidence_scope_id == scope_id)
            .with_for_update()
        ).scalar_one()
        scope_context = dict(stored or {})
        pins = dict(scope_context.get(_GENERATION_PINS_KEY) or {})
        if key not in pins:
            pins[key] = _next_screen_generation(conn, scope_id=scope_id)
            conn.execute(
                evidence_scope.update()
                .where(evidence_scope.c.evidence_scope_id == scope_id)
                .values(context={**scope_context, _GENERATION_PINS_KEY: pins})
            )
        return int(pins[key])

    return io.write_item(pin)


def _insert_screen_row(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    scope_id: uuid.UUID,
    tss_id: uuid.UUID,
    status: ScreenStatus,
    basis: ScreenBasis | None,
    confidence: float | None,
    stage: Literal[1, 2],
    generation: int = 0,
) -> None:
    conn.execute(
        source_screening_result.insert().values(
            source_screening_result_id=uuid.uuid4(),
            evidence_scope_id=scope_id,
            task_source_snapshot_id=tss_id,
            task_id=task_id,
            screened_by_run_id=run_id,
            status=status,
            screen_basis=basis,
            screen_decision_confidence=confidence,
            screen_stage=stage,
            screen_generation=generation,
            screened_at=datetime.now(UTC),
        )
    )


def _save_screened(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    scope_id: uuid.UUID,
    source_snapshot_id: uuid.UUID,
    tss_id: uuid.UUID,
    status: ScreenStatus,
    basis: ScreenBasis | None,
    confidence: float | None,
    stage: Literal[1, 2],
    reps: list[dict[str, Any]],
    agreement: dict[str, int],
    flags: list[str],
    generation: int,
) -> None:
    """Save one document's screening: its row and its event (stage 2 checks stage 1 first)."""
    if stage == 2:
        _assert_stage1_relevant(conn, scope_id=scope_id, tss_id=tss_id, generation=generation)
    _insert_screen_row(
        conn,
        task_id=task_id,
        run_id=run_id,
        scope_id=scope_id,
        tss_id=tss_id,
        status=status,
        basis=basis,
        confidence=confidence,
        stage=stage,
        generation=generation,
    )
    _append_screened_event(
        conn,
        task_id=task_id,
        run_id=run_id,
        scope_id=scope_id,
        source_snapshot_id=source_snapshot_id,
        tss_id=tss_id,
        status=status,
        basis=basis,
        confidence=confidence,
        stage=stage,
        reps=reps,
        agreement=agreement,
        flags=flags,
        generation=generation,
    )


def _append_screened_event(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    scope_id: uuid.UUID,
    source_snapshot_id: uuid.UUID,
    tss_id: uuid.UUID,
    status: ScreenStatus,
    basis: ScreenBasis | None,
    confidence: float | None,
    stage: Literal[1, 2],
    reps: list[dict[str, Any]],
    agreement: dict[str, int],
    flags: list[str],
    generation: int = 0,
) -> None:
    events.append(
        conn,
        task_id=task_id,
        run_id=run_id,
        event_type="source.screened",
        payload={
            "source_snapshot_id": str(source_snapshot_id),
            "task_source_snapshot_id": str(tss_id),
            "evidence_scope_id": str(scope_id),
            "status": status,
            "screen_basis": basis,
            "screen_decision_confidence": confidence,
            "screen_stage": stage,
            "screen_generation": generation,
            "reps": reps,
            "agreement": agreement,
            "aggregation_flags": flags,
        },
    )


def _load_stage1_docs(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    intent: str,
    rescreen: bool = False,
    generation: int | None = None,
) -> list[_Stage1Doc]:
    query = (
        sa_select(
            task_source_snapshot.c.task_source_snapshot_id,
            task_source_snapshot.c.source_snapshot_id,
            source_snapshot.c.metadata,
        )
        .join(
            source_snapshot,
            task_source_snapshot.c.source_snapshot_id == source_snapshot.c.source_snapshot_id,
        )
        .where(task_source_snapshot.c.task_id == task_id)
    )
    # Normal runs skip docs that already carry a non-failed stage-1 row (any
    # generation): stage-1 is idempotent. A re-screen re-run bypasses the skip
    # entirely — every scope doc re-screens into the fresh generation.
    # A re-screen run again after a stop skips what it already wrote at its
    # own generation.
    if not rescreen or generation is not None:
        saved = (
            exists()
            .where(source_screening_result.c.evidence_scope_id == scope_id)
            .where(
                source_screening_result.c.task_source_snapshot_id
                == task_source_snapshot.c.task_source_snapshot_id
            )
            .where(source_screening_result.c.status != "failed")
            .where(source_screening_result.c.screen_stage == 1)
        )
        if rescreen:
            saved = saved.where(source_screening_result.c.screen_generation == generation)
        query = query.where(~saved)
    rows = conn.execute(query.order_by(task_source_snapshot.c.ingested_at)).fetchall()

    docs: list[_Stage1Doc] = []
    for row in rows:
        metadata = metadata_dict(row.metadata)
        basis = _screen_basis(metadata)
        docs.append(
            _Stage1Doc(
                tss_id=cast("uuid.UUID", row.task_source_snapshot_id),
                source_snapshot_id=cast("uuid.UUID", row.source_snapshot_id),
                metadata=metadata,
                basis=basis,
                payload=ScreenEnvelopePayload(
                    tss_id=str(row.task_source_snapshot_id),
                    title=_text_value(metadata, "title"),
                    abstract=_optional_text_value(metadata, "abstract"),
                    abstract_source=_optional_text_value(metadata, "abstract_source"),
                    title_source=_optional_text_value(metadata, "title_source"),
                    intent=intent,
                    metadata=metadata,
                ),
            )
        )
    return docs


def _run_stage1_calls(
    docs: list[_Stage1Doc],
    *,
    screening_backend: ScreeningBackend,
) -> tuple[dict[int, list[_RepOutcome]], int, dict[str, int]]:
    baseline = len(docs)
    budget = _CallBudget(maximum=2 * len(docs) * (1 + SCREEN_RETRY_CAP))
    results: dict[tuple[int, int], ScreenRepWire] = {}
    errors: dict[tuple[int, int], Exception] = {}
    usage_totals = UsageAccumulator()

    # Documents screened so far (first reads only) and the
    # relevant ones so far (either read). Counted on the future the pool
    # waits on, never in the serial retry below.
    progress_lock = threading.Lock()
    progress = {"screened": 0, "relevant": 0}

    def publish(*, first_read: bool, relevant: bool) -> None:
        with progress_lock:
            if first_read:
                progress["screened"] += 1
            if relevant:
                progress["relevant"] += 1
            screened = progress["screened"]
            relevant_so_far = progress["relevant"]
        liveness.publish_progress(
            activity=activity(
                "screen.abstracts",
                remaining=baseline - screened,
                relevant=relevant_so_far,
            ),
            done=screened,
            total=None,
            unit="abstracts",
        )

    def on_done(rep_index: int, future: Future[Any]) -> None:
        relevant = False
        if future.exception() is None:
            rep, _usage = future.result()
            relevant = rep.decision in ("relevant", "unsure")
        publish(first_read=rep_index == 0, relevant=relevant)

    publish(first_read=False, relevant=False)

    def run_batch(tasks: list[tuple[int, int]]) -> None:
        batch_errors: dict[tuple[int, int], Exception] = {}
        submitted: list[tuple[tuple[int, int], Future[Any]]] = []
        with ThreadPoolExecutor(max_workers=MAX_CONCURRENT_STAGE1) as executor:
            for key in tasks:
                if not budget.reserve():
                    batch_errors[key] = RuntimeError("call budget exhausted")
                    continue
                doc_index, rep_index = key
                future = tracing.submit_with_context(
                    executor,
                    screening_backend.screen_envelope,
                    docs[doc_index].payload,
                    rep_index=rep_index,
                )
                add_done_callback_in_context(future, partial(on_done, rep_index))
                submitted.append((key, future))
            wait([future for _, future in submitted])
        for key, future in submitted:
            try:
                rep, usage = future.result()
                results[key] = rep
                usage_totals.add(usage)
            except Exception as exc:  # noqa: BLE001 - reduced to type name in events
                batch_errors[key] = exc

        for key in list(batch_errors):
            if tracing.is_transport_failure(batch_errors[key]):
                # A transport failure was already retried by the one retry layer.
                continue
            if not budget.reserve():
                continue
            retry_count[0] += 1
            doc_index, rep_index = key
            try:
                rep, usage = screening_backend.screen_envelope(
                    docs[doc_index].payload, rep_index=rep_index
                )
                results[key] = rep
                usage_totals.add(usage)
            except Exception as exc:  # noqa: BLE001
                batch_errors[key] = exc
            else:
                del batch_errors[key]
        errors.update(batch_errors)

    retry_count = [0]
    run_batch([(doc_index, 0) for doc_index in range(len(docs))])
    second_tasks = [
        (doc_index, 1)
        for doc_index in range(len(docs))
        if (first := results.get((doc_index, 0))) is not None and first.decision == "not_relevant"
    ]
    log.info(
        "screen.call_budget",
        stage=1,
        baseline=baseline,
        second_calls=len(second_tasks),
        maximum=budget.maximum,
    )
    run_batch(second_tasks)

    by_doc: dict[int, list[_RepOutcome]] = {doc_index: [] for doc_index in range(len(docs))}
    for doc_index in range(len(docs)):
        for rep_index in range(2):
            key = (doc_index, rep_index)
            if rep_index == 1 and key not in results and key not in errors:
                continue
            if key in results:
                by_doc[doc_index].append(_RepOutcome(rep=results[key]))
            else:
                # Every key missing from results has an errors entry by
                # construction (budget denial or captured exception).
                by_doc[doc_index].append(_RepOutcome(error_type=type(errors[key]).__name__))
    return by_doc, retry_count[0], usage_totals.payload()


def _exclude_retracted_docs(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScreenContext,
    all_docs: list[_Stage1Doc],
    generation: int = 0,
) -> tuple[list[_Stage1Doc], list[_Stage1Doc]]:
    """Split retracted docs out of a loaded stage-1 batch, excluding them.

    Writes an ``excluded_retracted`` row (and matching event) for every
    retracted doc, BEFORE any doc reaches the screening backend — the backend
    is never called for a retracted doc. Retraction is a
    policy exclusion, never a relevance verdict, so it is never conflated
    with ``not_relevant``.

    Returns:
        The remaining (non-retracted) docs to actually screen, and the
        excluded retracted docs.
    """
    screenable: list[_Stage1Doc] = []
    retracted: list[_Stage1Doc] = []
    for doc in all_docs:
        if not _is_retracted(doc.metadata):
            screenable.append(doc)
            continue
        _insert_screen_row(
            conn,
            task_id=task_id,
            run_id=run_id,
            scope_id=context.scope_id,
            tss_id=doc.tss_id,
            status="excluded_retracted",
            basis=doc.basis,
            # Not a relevance confidence — a provider-asserted exclusion
            # signal, recorded at full certainty. ck_ssr_non_null_when_decided
            # requires a non-null confidence for every non-failed status.
            confidence=1.0,
            stage=1,
            generation=generation,
        )
        _append_screened_event(
            conn,
            task_id=task_id,
            run_id=run_id,
            scope_id=context.scope_id,
            source_snapshot_id=doc.source_snapshot_id,
            tss_id=doc.tss_id,
            status="excluded_retracted",
            basis=doc.basis,
            confidence=1.0,
            stage=1,
            reps=[],
            agreement={"agreeing": 0, "survivors": 0},
            flags=["is_retracted"],
            generation=generation,
        )
        log.info(
            "screen.excluded_retracted",
            task_id=str(task_id),
            run_id=str(run_id),
            evidence_scope_id=str(context.scope_id),
            task_source_snapshot_id=str(doc.tss_id),
        )
        retracted.append(doc)
    return screenable, retracted


def _run_stage1(
    io: StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScreenContext,
    effective_intent: str,
    screening_backend: ScreeningBackend,
    rescreen: bool = False,
) -> dict[str, Any]:
    # Generation is fixed once per run: a re-screen writes the whole batch at
    # max+1; a normal run stays at the inert generation 0.
    generation = _pinned_generation(io, scope_id=context.scope_id) if rescreen else 0
    with io.read() as conn:
        all_docs = _load_stage1_docs(
            conn,
            task_id=task_id,
            scope_id=context.scope_id,
            intent=effective_intent,
            rescreen=rescreen,
            generation=generation if rescreen else None,
        )
    # Retracted documents are excluded in a short transaction of their own,
    # before any call, with their events.
    def exclude_retracted(conn: Connection) -> tuple[list[_Stage1Doc], list[_Stage1Doc]]:
        docs, retracted_docs = _exclude_retracted_docs(
            conn,
            task_id=task_id,
            run_id=run_id,
            context=context,
            all_docs=all_docs,
            generation=generation,
        )
        return docs, retracted_docs

    docs, retracted_docs = io.write_item(exclude_retracted)
    # The calls hold no connection; each verdict is then saved on its own.
    outcomes_by_doc, retries, usage_totals = _run_stage1_calls(
        docs, screening_backend=screening_backend
    )
    counts: dict[str, int] = {
        "screened": len(all_docs),
        "relevant": 0,
        "not_relevant": 0,
        "failed": 0,
        "excluded_retracted": len(retracted_docs),
        "title_abstract": sum(1 for doc in retracted_docs if doc.basis == "title_abstract"),
        "title_only": sum(1 for doc in retracted_docs if doc.basis == "title_only"),
        "unsure_reps": 0,
        "rep_failures": 0,
        "second_calls": 0,
        "second_call_kept": 0,
        "second_call_failed": 0,
        "retries": retries,
    }

    for doc_index, doc in enumerate(docs):
        outcomes = outcomes_by_doc[doc_index]
        reps_payload = [_rep_payload(outcome) for outcome in outcomes]
        survivors = [outcome.rep for outcome in outcomes if outcome.rep is not None]
        failed_reps = len(outcomes) - len(survivors)
        counts["rep_failures"] += failed_reps
        counts["unsure_reps"] += sum(1 for rep in survivors if rep.decision == "unsure")

        first = outcomes[0].rep if outcomes else None
        second = outcomes[1].rep if len(outcomes) > 1 else None
        decision = decide_stage1(first, second)
        status = decision.status
        confidence = decision.confidence
        basis: ScreenBasis | None = doc.basis if status != "failed" else None
        flags = list(decision.flags)
        agreement = {
            "agreeing": sum(1 for rep in survivors if _vote_decision(rep) == status),
            "survivors": len(survivors),
        }
        if len(outcomes) > 1:
            counts["second_calls"] += 1
        for flag in flags:
            counts[flag] += 1

        io.write_item(
            functools.partial(
                _save_screened,
                task_id=task_id,
                run_id=run_id,
                scope_id=context.scope_id,
                source_snapshot_id=doc.source_snapshot_id,
                tss_id=doc.tss_id,
                status=status,
                basis=basis,
                confidence=confidence,
                stage=1,
                reps=reps_payload,
                agreement=agreement,
                flags=flags,
                generation=generation,
            )
        )

        counts[status] += 1
        if basis is not None:
            counts[basis] += 1

    return {
        **counts,
        "usage_totals": usage_totals,
        "screen_generation": generation,
        "rescreen": rescreen,
    }


def screen_in(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScreenContext,
    tss_ids: set[uuid.UUID],
    status: Literal["relevant", "not_relevant"],
    reason: str,
    rescreen: bool = False,
) -> dict[str, Any]:
    """Screen chosen documents in or out by code, with no model call.

    Writes the same stage-1 rows and ``source.screened`` events the screen
    writes: each chosen document not yet screened in this scope gets
    ``status`` at full confidence, ``reason`` the event's only flag. A
    retracted document is excluded as the screen excludes it.

    Args:
        conn: Open connection inside the component transaction.
        task_id: The task.
        run_id: This run.
        context: The scope being screened.
        tss_ids: The documents to screen.
        status: ``relevant`` (screened in) or ``not_relevant`` (screened out).
        reason: Why, recorded on each event.
        rescreen: Screen documents that already have a row: the new rows go
            in at the next screen generation, which wins for those documents
            only (the re-screen mechanism, ADR 0022).

    Returns:
        ``screened``, ``status`` and ``excluded_retracted`` counts.
    """
    generation = _next_screen_generation(conn, scope_id=context.scope_id) if rescreen else 0
    docs = [
        doc
        for doc in _load_stage1_docs(
            conn,
            task_id=task_id,
            scope_id=context.scope_id,
            intent=context.intent,
            rescreen=rescreen,
        )
        if doc.tss_id in tss_ids
    ]
    kept, retracted = _exclude_retracted_docs(
        conn,
        task_id=task_id,
        run_id=run_id,
        context=context,
        all_docs=docs,
        generation=generation,
    )
    for doc in kept:
        _insert_screen_row(
            conn,
            task_id=task_id,
            run_id=run_id,
            scope_id=context.scope_id,
            tss_id=doc.tss_id,
            status=status,
            basis=doc.basis,
            confidence=1.0,
            stage=1,
            generation=generation,
        )
        _append_screened_event(
            conn,
            task_id=task_id,
            run_id=run_id,
            scope_id=context.scope_id,
            source_snapshot_id=doc.source_snapshot_id,
            tss_id=doc.tss_id,
            status=status,
            basis=doc.basis,
            confidence=1.0,
            stage=1,
            reps=[],
            agreement={"agreeing": 0, "survivors": 0},
            flags=[reason],
            generation=generation,
        )
    return {
        "screened": len(docs),
        status: len(kept),
        "excluded_retracted": len(retracted),
    }


def _stage2_text_snapshot_id(
    *,
    envelope_snapshot_id: uuid.UUID,
    full_text_snapshot_id: uuid.UUID | None,
    full_text_status: str,
    envelope_text_basis: str,
) -> uuid.UUID | None:
    if full_text_status == "ingested" and full_text_snapshot_id is not None:
        return full_text_snapshot_id
    if envelope_text_basis == "full_text":
        return envelope_snapshot_id
    return None


def _load_stage2_chunk_prefix(
    conn: Connection,
    *,
    chunk_snapshot_id: uuid.UUID,
) -> list[tuple[uuid.UUID, str]]:
    """Load only the chunk prefix the first stage-2 window can read.

    ``greedy_windows`` packs chunks in ``sequence`` order, peeking before it
    appends: a chunk that would push a non-empty window over
    ``STAGE2_WINDOW_CHAR_BUDGET`` is excluded from that window entirely (the
    first chunk is always kept even if it is itself oversize — the
    oversize-split path needs it). This mirrors that peek-before-append rule
    exactly, so the crossing chunk can never appear in the returned prefix
    (016 review stack, Codex finding). Streaming the query and stopping at
    that crossing point bounds peak memory by the window budget rather than
    the document's full chunk list; the discarded tail is never fetched from
    the client-side iterator beyond the one peeked-and-dropped row.
    """
    # yield_per rides the STATEMENT, never the Connection: connection-level
    # execution_options mutates the conn's defaults for every later statement
    # in the transaction (INSERTs would get server-side cursors and fail).
    stream = conn.execute(
        sa_select(chunk.c.chunk_id, chunk.c.content)
        .where(chunk.c.source_snapshot_id == chunk_snapshot_id)
        .order_by(chunk.c.sequence)
        .execution_options(yield_per=25)
    )
    prefix: list[tuple[uuid.UUID, str]] = []
    total = 0
    try:
        for chunk_row in stream:
            content = cast("str", chunk_row.content)
            if prefix and total + len(content) > STAGE2_WINDOW_CHAR_BUDGET:
                break
            prefix.append((cast("uuid.UUID", chunk_row.chunk_id), content))
            total += len(content)
    finally:
        stream.close()
    return prefix


def _load_stage2_docs(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    scope_id: uuid.UUID,
    rescreen: bool = False,
    own_runs: Select[Any] | None = None,
) -> tuple[list[_Stage2Doc], int]:
    effective = effective_screen_rows()
    query = (
        sa_select(
            task_source_snapshot.c.task_source_snapshot_id,
            task_source_snapshot.c.source_snapshot_id,
            task_source_snapshot.c.full_text_snapshot_id,
            task_source_snapshot.c.full_text_status,
            source_snapshot.c.text_basis,
            source_snapshot.c.metadata,
            effective.c.screen_generation,
        )
        .join(
            effective,
            (effective.c.task_source_snapshot_id == task_source_snapshot.c.task_source_snapshot_id)
            & (effective.c.task_id == task_source_snapshot.c.task_id),
        )
        .join(
            source_snapshot,
            task_source_snapshot.c.source_snapshot_id == source_snapshot.c.source_snapshot_id,
        )
        .where(task_source_snapshot.c.task_id == task_id)
        .where(effective.c.evidence_scope_id == scope_id)
    )
    if not rescreen:
        # A normal stage-2 pass advances docs whose EFFECTIVE row is a
        # stage-1 ``relevant`` verdict. That already implies no non-failed
        # stage-2 row at the effective generation (a stage-2 row would outrank
        # the stage-1 row within its generation and become effective), so after
        # a criteria re-screen to generation N the doc's gen-N stage-1 row is
        # effective and it advances to stage 2 AT generation N — a stale gen-(N-1)
        # stage-2 row no longer blocks it. The generation-scoped stage-2 skip
        # below is redundant with that but pins the intent explicitly.
        query = (
            query.where(effective.c.status == "relevant")
            .where(effective.c.screen_stage == 1)
            .where(
                ~exists().where(
                    (source_screening_result.c.evidence_scope_id == scope_id)
                    & (
                        source_screening_result.c.task_source_snapshot_id
                        == task_source_snapshot.c.task_source_snapshot_id
                    )
                    & (source_screening_result.c.status != "failed")
                    & (source_screening_result.c.screen_stage == 2)
                    & (source_screening_result.c.screen_generation == effective.c.screen_generation)
                )
            )
        )
    else:
        # A stage-2 re-screen targets the EFFECTIVE generation regardless of
        # whether that generation already advanced to stage 2 — a doc already
        # carrying a stage-2 row at its effective generation is the collision
        # the caller must be told about (surfaced below), not silently dropped.
        # The candidate condition is therefore "the effective generation's
        # stage-1 verdict is relevant", not "the effective row is stage 1".
        query = query.where(
            exists().where(
                (source_screening_result.c.evidence_scope_id == scope_id)
                & (
                    source_screening_result.c.task_source_snapshot_id
                    == task_source_snapshot.c.task_source_snapshot_id
                )
                & (source_screening_result.c.status == "relevant")
                & (source_screening_result.c.screen_stage == 1)
                & (source_screening_result.c.screen_generation == effective.c.screen_generation)
            )
        )
        if own_runs is not None:
            # A re-screen run again after a stop skips the documents this
            # slot's earlier try already wrote (they are no collision).
            query = query.where(
                ~exists().where(
                    (source_screening_result.c.evidence_scope_id == scope_id)
                    & (
                        source_screening_result.c.task_source_snapshot_id
                        == task_source_snapshot.c.task_source_snapshot_id
                    )
                    & (source_screening_result.c.screen_stage == 2)
                    & (source_screening_result.c.status != "failed")
                    & source_screening_result.c.screened_by_run_id.in_(own_runs)
                )
            )
    rows = conn.execute(query.order_by(task_source_snapshot.c.ingested_at)).fetchall()

    candidate_records: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID, dict[str, Any], int]] = []
    skipped_no_fulltext = 0
    for row in rows:
        envelope_snapshot_id = cast("uuid.UUID", row.source_snapshot_id)
        chunk_snapshot_id = _stage2_text_snapshot_id(
            envelope_snapshot_id=envelope_snapshot_id,
            full_text_snapshot_id=cast("uuid.UUID | None", row.full_text_snapshot_id),
            full_text_status=cast("str", row.full_text_status),
            envelope_text_basis=cast("str", row.text_basis),
        )
        if chunk_snapshot_id is None:
            skipped_no_fulltext += 1
            continue
        candidate_records.append(
            (
                cast("uuid.UUID", row.task_source_snapshot_id),
                envelope_snapshot_id,
                chunk_snapshot_id,
                metadata_dict(row.metadata),
                int(row.screen_generation),
            )
        )

    if rescreen:
        _assert_no_stage2_collision(
            conn,
            scope_id=scope_id,
            candidates=[(tss_id, generation) for tss_id, _, _, _, generation in candidate_records],
        )

    # Per-snapshot cache: candidate docs occasionally share a chunk_snapshot_id
    # (e.g. deduplicated envelope/full-text pointers), so this avoids a
    # redundant prefix query for the same snapshot within one call.
    prefix_cache: dict[uuid.UUID, list[tuple[uuid.UUID, str]]] = {}
    docs: list[_Stage2Doc] = []
    for tss_id, source_snapshot_id, chunk_snapshot_id, metadata, generation in candidate_records:
        if chunk_snapshot_id not in prefix_cache:
            prefix_cache[chunk_snapshot_id] = _load_stage2_chunk_prefix(
                conn, chunk_snapshot_id=chunk_snapshot_id
            )
        docs.append(
            _Stage2Doc(
                tss_id=tss_id,
                source_snapshot_id=source_snapshot_id,
                metadata=metadata,
                chunks=prefix_cache[chunk_snapshot_id],
                stage1_generation=generation,
            )
        )
    return docs, skipped_no_fulltext


def _assert_no_stage2_collision(
    conn: Connection,
    *,
    scope_id: uuid.UUID,
    candidates: list[tuple[uuid.UUID, int]],
) -> None:
    """Halt a stage-2 re-screen that would collide with an existing stage-2 row.

    A stage-2 row inherits its stage-1 generation rather than minting its own,
    so a stage-2 re-screen has no fresh generation to write into: if a
    non-failed stage-2 row already exists at a candidate's effective stage-1
    generation, the widened unique index would reject the fresh insert. Rather
    than a silent skip, surface it loudly and reason-coded — the contract pins
    stage-2 supersession as a halt-and-re-gate trigger.
    """
    if not candidates:
        return
    existing = {
        (cast("uuid.UUID", row.task_source_snapshot_id), int(row.screen_generation))
        for row in conn.execute(
            sa_select(
                source_screening_result.c.task_source_snapshot_id,
                source_screening_result.c.screen_generation,
            )
            .where(source_screening_result.c.evidence_scope_id == scope_id)
            .where(source_screening_result.c.screen_stage == 2)
            .where(source_screening_result.c.status != "failed")
        ).fetchall()
    }
    for tss_id, generation in candidates:
        if (tss_id, generation) in existing:
            raise ScreenSupersessionError(
                f"{ScreenSupersessionError.reason}: a non-failed stage-2 row "
                f"already exists at generation {generation} for scope {scope_id} "
                f"source {tss_id}; stage-2 supersession is not built — halt and "
                "re-gate (task 024 contract)"
            )


def _stage2_payload(doc: _Stage2Doc, *, intent: str) -> ScreenFullTextPayload | None:
    segments = [(str(chunk_id), content) for chunk_id, content in doc.chunks]
    windows = greedy_windows(
        segments,
        char_budget=STAGE2_WINDOW_CHAR_BUDGET,
        overlap_segments=0,
    )
    if not windows:
        return None
    first_window = windows[0]
    return ScreenFullTextPayload(
        tss_id=str(doc.tss_id),
        title=_text_value(doc.metadata, "title"),
        intent=intent,
        window_index=0,
        segments=[
            {"segment_id": segment_id, "content": content} for segment_id, content in first_window
        ],
        metadata=doc.metadata,
    )


def _run_stage2_reps(
    payloads: dict[int, ScreenFullTextPayload],
    *,
    screening_backend: ScreeningBackend,
) -> tuple[dict[int, _RepOutcome], int, dict[str, int]]:
    tasks = list(payloads)
    baseline = len(tasks) * STAGE2_REPS
    budget = _CallBudget(maximum=baseline * (1 + SCREEN_RETRY_CAP))
    log.info("screen.call_budget", stage=2, baseline=baseline, maximum=budget.maximum)

    results: dict[int, ScreenRepWire] = {}
    errors: dict[int, Exception] = {}
    usage_totals = UsageAccumulator()

    # One count per document, on the pool's own future; the
    # serial retry below never publishes.
    done = 0
    lock = threading.Lock()
    total = len(tasks)

    def publish_done(finished: Future[Any] | None) -> None:
        nonlocal done
        with lock:
            if finished is not None:
                done += 1
            n = done
        liveness.publish_progress(
            activity=activity("screen.full_texts", done=n, total=total),
            done=n,
            total=total,
            unit="documents",
        )

    publish_done(None)

    with ThreadPoolExecutor(max_workers=MAX_CONCURRENT_STAGE2) as executor:
        submitted: list[tuple[int, Future[Any]]] = []
        for doc_index in tasks:
            if not budget.reserve():
                errors[doc_index] = RuntimeError("call budget exhausted")
                continue
            future = tracing.submit_with_context(
                executor, screening_backend.screen_fulltext, payloads[doc_index]
            )
            add_done_callback_in_context(future, publish_done)
            submitted.append((doc_index, future))
        wait([future for _, future in submitted])
        for doc_index, future in submitted:
            try:
                rep, usage = future.result()
                results[doc_index] = rep
                usage_totals.add(usage)
            except Exception as exc:  # noqa: BLE001 - event gets type name only
                errors[doc_index] = exc

    retry_count = 0
    for doc_index in list(errors):
        if tracing.is_transport_failure(errors[doc_index]):
            # A transport failure was already retried by the one retry layer.
            continue
        if not budget.reserve():
            continue
        retry_count += 1
        try:
            rep, usage = screening_backend.screen_fulltext(payloads[doc_index])
            results[doc_index] = rep
            usage_totals.add(usage)
        except Exception as exc:  # noqa: BLE001
            errors[doc_index] = exc
        else:
            del errors[doc_index]

    outcomes: dict[int, _RepOutcome] = {}
    for doc_index in tasks:
        if doc_index in results:
            outcomes[doc_index] = _RepOutcome(rep=results[doc_index])
        else:
            # Every index missing from results has an errors entry by
            # construction (budget denial or captured exception).
            outcomes[doc_index] = _RepOutcome(error_type=type(errors[doc_index]).__name__)
    return outcomes, retry_count, usage_totals.payload()


def _assert_stage1_relevant(
    conn: Connection,
    *,
    scope_id: uuid.UUID,
    tss_id: uuid.UUID,
    generation: int,
) -> None:
    # Generation-precise (ADR 0022): a stage-2 row confirms the stage-1 verdict
    # of ITS OWN generation, so the guard requires a relevant stage-1 row at
    # that generation, not merely at any generation.
    row = conn.execute(
        sa_select(source_screening_result.c.source_screening_result_id)
        .where(source_screening_result.c.evidence_scope_id == scope_id)
        .where(source_screening_result.c.task_source_snapshot_id == tss_id)
        .where(source_screening_result.c.screen_stage == 1)
        .where(source_screening_result.c.status == "relevant")
        .where(source_screening_result.c.screen_generation == generation)
        .limit(1)
    ).first()
    if row is None:
        raise RuntimeError("stage-2 screening insert requires a relevant stage-1 row")


def _run_stage2(
    io: StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScreenContext,
    effective_intent: str,
    screening_backend: ScreeningBackend,
    rescreen: bool = False,
) -> dict[str, Any]:
    with io.read() as conn:
        docs, skipped_no_fulltext = _load_stage2_docs(
            conn,
            task_id=task_id,
            scope_id=context.scope_id,
            rescreen=rescreen,
            own_runs=io.slot_runs() if rescreen else None,
        )
    payloads: dict[int, ScreenFullTextPayload] = {}
    empty_fulltext: set[int] = set()
    for doc_index, doc in enumerate(docs):
        payload = _stage2_payload(doc, intent=effective_intent)
        if payload is None:
            empty_fulltext.add(doc_index)
        else:
            payloads[doc_index] = payload

    outcomes_by_doc, retries, usage_totals = _run_stage2_reps(
        payloads, screening_backend=screening_backend
    )
    counts: dict[str, int] = {
        "stage2_screened": len(docs),
        "confirmed": 0,
        "demoted": 0,
        "failed": 0,
        "skipped_no_fulltext": skipped_no_fulltext,
        "stage2_unsure": 0,
        "retries": retries,
    }

    for doc_index, doc in enumerate(docs):
        if doc_index in empty_fulltext:
            outcome = _RepOutcome(error_type="RuntimeError")
        else:
            outcome = outcomes_by_doc[doc_index]
        reps_payload = [_rep_payload(outcome)]
        flags: list[str] = []

        if outcome.rep is None:
            status: ScreenStatus = "failed"
            basis: ScreenBasis | None = None
            confidence: float | None = None
            agreement = {"agreeing": 0, "survivors": 0}
            counts["failed"] += 1
        elif outcome.rep.decision == "not_relevant":
            status = "not_relevant"
            basis = "full_text"
            confidence = float(outcome.rep.confidence)
            agreement = {"agreeing": 1, "survivors": 1}
            counts["demoted"] += 1
        else:
            status = "relevant"
            basis = "full_text"
            confidence = 0.5 if outcome.rep.decision == "unsure" else float(outcome.rep.confidence)
            agreement = {"agreeing": 1, "survivors": 1}
            counts["confirmed"] += 1
            if outcome.rep.decision == "unsure":
                flags.append("stage2_unsure_referred_back")
                counts["stage2_unsure"] += 1

        # Stage-2 ALWAYS writes at the effective stage-1 generation (ADR 0022):
        # it confirms/demotes that generation's stage-1 verdict, never mints a
        # new generation of its own.
        io.write_item(
            functools.partial(
                _save_screened,
                task_id=task_id,
                run_id=run_id,
                scope_id=context.scope_id,
                source_snapshot_id=doc.source_snapshot_id,
                tss_id=doc.tss_id,
                status=status,
                basis=basis,
                confidence=confidence,
                stage=2,
                reps=reps_payload,
                agreement=agreement,
                flags=flags,
                generation=doc.stage1_generation,
            )
        )

    return {**counts, "usage_totals": usage_totals, "rescreen": rescreen}


@short_transactions
def screen_sources(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScreenContext,
    screening_backend: ScreeningBackend | None = None,
) -> dict[str, Any]:
    """Screen task sources against a scope.

    Reads in a short transaction, makes the model calls holding no
    connection, then saves each document's verdict with its event in a short
    transaction of its own. A rerun after a stop screens only the documents
    with no verdict yet; a re-screen keeps writing at the generation its slot
    began (pinned in the intent record's context).

    Args:
        target: The step's database access (a connection works too).
        task_id: Owning task id.
        run_id: Run id responsible for rows/events.
        context: Scope-level screening context and optional stage directive.
        screening_backend: Screening backend. ``None`` resolves to the
            deterministic ``StubScreeningBackend``.

    Returns:
        Stage-specific summary counts.

    Raises:
        ScreenDirectiveError: If ``context.context["screening"]`` is malformed.
        RuntimeError: If a stage-2 insert would violate the no-rescue invariant.
        ScreenSupersessionError: If a stage-2 re-screen collides with an
            existing stage-2 row at the effective generation.
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    backend = screening_backend if screening_backend is not None else StubScreeningBackend()
    stage, criteria, rescreen = _parse_screen_directive(context.context)
    effective_intent = _compose_screen_intent(context.intent, criteria)
    if stage == 1:
        return _run_stage1(
            io,
            task_id=task_id,
            run_id=run_id,
            context=context,
            effective_intent=effective_intent,
            screening_backend=backend,
            rescreen=rescreen,
        )
    return _run_stage2(
        io,
        task_id=task_id,
        run_id=run_id,
        context=context,
        effective_intent=effective_intent,
        screening_backend=backend,
        rescreen=rescreen,
    )

"""Fixed LangGraph harness interpreting plan-as-data.

The StateGraph dispatches components by name from the compiled Config.
In-process this slice; durable checkpointer is a deferred seam.
Lifecycle events: the runner brackets each component with component.started/
component.completed in standalone transactions; harness nodes append
only component.failed, on their own error paths.
"""

import functools
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, TypedDict

import structlog
from langgraph.graph import END, StateGraph
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.api.contract import StageKey
from policy_atlas.api.stage_vocabulary import STAGE_BY_REGISTRY
from policy_atlas.core import events, liveness, tracing
from policy_atlas.core.embeddings import EmbeddingBackend, StubEmbeddingBackend
from policy_atlas.core.inference import InferenceProvider
from policy_atlas.core.schema import evidence_scope, runs, task_plan
from policy_atlas.evidence_search.assess.appraise import AppraiseContext, appraise_sources
from policy_atlas.evidence_search.assess.classification_backend import (
    ClassificationBackend,
    StubClassificationBackend,
)
from policy_atlas.evidence_search.assess.classify import ClassifyContext, classify_sources
from policy_atlas.evidence_search.assess.screen import ScreenContext, screen_sources
from policy_atlas.evidence_search.assess.screening_backend import (
    ScreeningBackend,
    StubScreeningBackend,
)
from policy_atlas.evidence_search.corpus.characterise import (
    CharacteriseContext,
    CharacteriseFailure,
    characterise_scope,
)
from policy_atlas.evidence_search.corpus.ranking import RankingBackend
from policy_atlas.evidence_search.corpus.select import SelectContext, select_scope
from policy_atlas.evidence_search.corpus.theme_grouping import (
    StubThemeGroupingBackend,
    ThemeGroupingBackend,
)
from policy_atlas.evidence_search.extract.extract import (
    ExtractContext,
    _parse_extraction_directive,
    extract_scope,
    parse_relevance_emphasis,
)
from policy_atlas.evidence_search.extract.extraction_backend import (
    ExtractionBackend,
    InterventionsBackend,
    StubExtractionBackend,
    StubICFExtractionBackend,
    StubInterventionsBackend,
)
from policy_atlas.evidence_search.extract.finding_vetter import (
    FindingVetterBackend,
    ICFFindingVetterBackend,
)
from policy_atlas.evidence_search.extract.interventions_records import (
    PROFILE_ID as INTERVENTIONS_PROFILE_ID,
)
from policy_atlas.evidence_search.extract.interventions_records import TaggingContext
from policy_atlas.evidence_search.extract.relevance_annotator import (
    RelevanceAnnotatorBackend,
)
from policy_atlas.evidence_search.group.group import (
    GroupClusteringBackendFactory,
    GroupContext,
    StubGroupClusteringBackend,
    group_findings,
)
from policy_atlas.evidence_search.sourcing.acquire import (
    AcquireContext,
    SearchBackend,
)
from policy_atlas.evidence_search.sourcing.ingest_full_text import (
    ConnectFactory,
    DocumentFetcher,
    FixtureFetcher,
    IngestFullTextContext,
    ingest_full_text_sources,
)
from policy_atlas.evidence_search.sourcing.ingest_queue import QueueClient
from policy_atlas.evidence_search.sourcing.search_generation import (
    SearchGenerationBackend,
    StubSearchGenerationBackend,
)
from policy_atlas.evidence_search.sourcing.search_loop import run_search
from policy_atlas.evidence_search.synthesis.grounding_judge import (
    GroundingJudgeBackend,
    StubGroundingJudgeBackend,
)
from policy_atlas.evidence_search.synthesis.synthesis_backend import (
    StubSynthesisBackend,
    SynthesisBackend,
)
from policy_atlas.evidence_search.synthesis.synthesise import (
    SynthesiseContext,
    SynthesiseFailure,
    synthesise_scope,
)
from policy_atlas.options_scoping.assess.analysts import option_analysts_scope
from policy_atlas.options_scoping.assess.claims import option_claims_scope
from policy_atlas.options_scoping.assess.first_read import chain_first_read_scope, landed_reader
from policy_atlas.options_scoping.assess.limits import SCOPING_EXTRACT_MAX_CONCURRENT
from policy_atlas.options_scoping.assess.map import option_map_scope
from policy_atlas.options_scoping.assess.options import assess_options_scope
from policy_atlas.options_scoping.assess.page import page_write_scope
from policy_atlas.options_scoping.assess.preferences import option_preferences_scope
from policy_atlas.options_scoping.assess.report import scoping_report_scope
from policy_atlas.options_scoping.assess.scheme_ledger import scheme_ledger_scope
from policy_atlas.options_scoping.assess.screen import option_screen_scope
from policy_atlas.options_scoping.assess.search_plan import option_search_plan_scope
from policy_atlas.options_scoping.baseline.analysts import baseline_analysts_scope
from policy_atlas.options_scoping.baseline.ledger import measures_ledger_scope
from policy_atlas.options_scoping.baseline.search_plan import baseline_search_plan_scope
from policy_atlas.options_scoping.baseline.write import baseline_write_scope
from policy_atlas.options_scoping.constrain.constrain import constrain_scope
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.longlist.longlist import longlist_scope
from policy_atlas.options_scoping.longlist_intent import plan_tagging_context
from policy_atlas.options_scoping.option_profile.option_profile import option_profile_scope
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend, StubReadsBackend
from policy_atlas.options_scoping.scoping_backend import (
    LonglistBackend,
    StubLonglistBackend,
)
from policy_atlas.options_scoping.shortlist.shortlist import shortlist_scope
from policy_atlas.options_scoping.status.status import longlist_status_scope
from policy_atlas.options_scoping.suggest.suggest import SuggestBackend, suggest_options
from policy_atlas.options_scoping.theme.theme import theme_scope
from policy_atlas.runtime.agent_backend import StubAgentBackend
from policy_atlas.runtime.capability_registry import OPTIONS_SCOPING, validate_plan
from policy_atlas.runtime.inherit import inherit_documents
from policy_atlas.runtime.progress import ProgressEmitter
from policy_atlas.runtime.run_spec import Config
from policy_atlas.runtime.scoping_plan import ScopingPlan
from policy_atlas.runtime.step_io import StepIO, as_step_io, short_transactions, takes_step_io
from policy_atlas.runtime.task_plan import registry_component_for
from policy_atlas.theory_of_change import report as toc_report
from policy_atlas.theory_of_change.backend import StubTocBackend, TocBackend
from policy_atlas.theory_of_change.check import choose, discover, judge, merge, selecting, summarise
from policy_atlas.theory_of_change.check import figures as toc_figures
from policy_atlas.theory_of_change.draft import toc_draft_scope

log = structlog.get_logger()

def safe_error(exc: BaseException) -> str:
    """Return the text a failed component may persist to the event log.

    The event log feeds the progress stream, so whatever this returns can
    reach the user's browser. Messages from third-party libraries (database
    drivers, HTTP clients, model providers) often hold SQL, host names or
    provider request ids, so for those only the class name is kept. Our own
    exceptions (classes defined under ``policy_atlas.``) and any exception
    carrying a structured ``reason`` code (a string) are
    written to be shown, so they keep their message. The code must be a
    string because library exceptions carry a ``reason`` too
    (``urllib.error.URLError``, ``ssl.SSLError``, ``UnicodeDecodeError``)
    and theirs is an object, not a code. Callers log the full exception
    server-side with ``exc_info=True``.

    Args:
        exc: The exception a component raised.

    Returns:
        ``str(exc)`` for a product-shaped exception, otherwise the class name.
    """
    if type(exc).__module__.startswith("policy_atlas.") or isinstance(
        getattr(exc, "reason", None), str
    ):
        return str(exc)
    return type(exc).__name__


class HarnessState(TypedDict):
    """Mutable state threaded through the harness graph nodes."""

    config: Config
    io: StepIO
    task_id: uuid.UUID
    run_id: uuid.UUID
    provider: InferenceProvider
    search_backends: list[SearchBackend]
    search_generation_backend: SearchGenerationBackend
    document_fetcher: DocumentFetcher
    ingest_queue: QueueClient | None
    ingest_connect: ConnectFactory | None
    screening_backend: ScreeningBackend
    classification_backend: ClassificationBackend
    embedding_backend: EmbeddingBackend
    theme_grouping_backend: ThemeGroupingBackend
    ranking_backend: RankingBackend | None
    extraction_backend: ExtractionBackend
    finding_vetter_backend: FindingVetterBackend | None
    icf_extraction_backend: Any
    icf_finding_vetter_backend: ICFFindingVetterBackend | None
    interventions_backend: InterventionsBackend
    relevance_annotator_backend: RelevanceAnnotatorBackend | None
    group_clustering_backend: GroupClusteringBackendFactory
    synthesis_backend: SynthesisBackend
    grounding_judge_backend: GroundingJudgeBackend
    suggest_backend: SuggestBackend
    longlist_backend: LonglistBackend
    reads_backend: ReadsBackend
    toc_backend: TocBackend
    summary: dict[str, Any] | None
    progress_emitter: ProgressEmitter | None
    error: str | None
    #: The ``component.failed`` payload of a failure the harness caught.
    failure: dict[str, Any] | None
    #: The public stage the runner stamped on this run, or None.
    stage: StageKey | None


def _stamp(state: HarnessState) -> dict[str, Any]:
    """The runner's stage stamp for a lifecycle payload, if any."""
    stage = state.get("stage")
    return {"stage": stage} if stage is not None else {}


def _throttled(exc: BaseException) -> str | None:
    """``"throttled"`` when a call of the step stayed throttled, else ``None``.

    The runner reads this reason and does not run the step again.
    """
    return tracing.Throttled.reason if tracing.throttled_in(exc) else None


def _throttled_reason(exc: BaseException) -> dict[str, str]:
    reason = _throttled(exc)
    return {"reason": reason} if reason is not None else {}


def _failed(state: HarnessState, error: str, payload: dict[str, Any]) -> HarnessState:
    """A step failure the harness caught: recorded in the step's end transaction."""
    return {**state, "error": error, "failure": payload}


def _scope_row(state: HarnessState) -> Any:
    """The walk's intent record, read in a short transaction, or ``None``."""
    config = state["config"]
    with state["io"].read() as conn:
        return conn.execute(
            select(evidence_scope)
            .where(evidence_scope.c.evidence_scope_id == config.evidence_scope_id)
            .where(evidence_scope.c.task_id == state["task_id"])
        ).one_or_none()


def _missing_scope(state: HarnessState, *, stamped: bool = True) -> HarnessState:
    config = state["config"]
    err = f"evidence_scope {config.evidence_scope_id!r} not found for task {state['task_id']!r}"
    payload = {"component": config.component, "error": err}
    return _failed(state, err, {**payload, **(_stamp(state) if stamped else {})})


def _call_step(state: HarnessState, step: Callable[..., Any], context: Any) -> Any:
    """Run a step on a :class:`StepIO`, or, not yet converted, on the long transaction.

    A step on the long transaction runs inside a savepoint: when it raises,
    everything it wrote rolls back, so a failed step leaves only whole items
    (those it saved on connections of its own) and its failure record.
    """
    io = state["io"]
    kwargs = {"task_id": state["task_id"], "run_id": state["run_id"], "context": context}
    if takes_step_io(step):
        return step(io, **kwargs)
    conn = io.connection
    with conn.begin_nested():
        return step(conn, **kwargs)


def _run_scope_component(
    state: HarnessState,
    context_cls: Callable[..., Any],
    sources_fn: Callable[..., dict[str, Any]],
) -> HarnessState:
    """Shared implementation for the scope-driven harness nodes (screen/classify/appraise)."""
    config = state["config"]
    row = _scope_row(state)
    if row is None:
        return _missing_scope(state)

    ctx = context_cls(
        scope_id=row.evidence_scope_id,
        intent=row.intent,
        context=dict(row.context),
    )

    try:
        counts = _call_step(state, sources_fn, ctx)
    except Exception as exc:
        log.warning("harness.component_failed", component=config.component, exc_info=True)
        err = safe_error(exc)
        # A structured exception's own reason (e.g. ScreenSupersessionError's
        # "stage2_supersession_collision") must persist alongside the message —
        # the 013 rule: a persisted rejection must persist its reason, or the
        # halt-and-re-gate is undiagnosable from the record.
        reason = getattr(exc, "reason", None) or _throttled(exc)
        payload: dict[str, Any] = {"component": config.component, "error": err, **_stamp(state)}
        if reason is not None:
            payload["reason"] = reason
        return _failed(state, err, payload)

    return {**state, "summary": counts}


def _run_acquire(state: HarnessState) -> HarnessState:
    sources_fn = functools.partial(
        run_search,
        backends=state["search_backends"],
        generation_backend=state["search_generation_backend"],
        embedder=state["embedding_backend"],
    )
    return _run_scope_component(state, AcquireContext, sources_fn)


def _run_screen(state: HarnessState) -> HarnessState:
    sources_fn = functools.partial(
        screen_sources, screening_backend=state["screening_backend"]
    )
    return _run_scope_component(state, ScreenContext, sources_fn)


def _run_classify(state: HarnessState) -> HarnessState:
    sources_fn = functools.partial(
        classify_sources, classification_backend=state["classification_backend"]
    )
    return _run_scope_component(state, ClassifyContext, sources_fn)


def _run_appraise(state: HarnessState) -> HarnessState:
    return _run_scope_component(state, AppraiseContext, appraise_sources)


def _run_ingest_full_text(state: HarnessState) -> HarnessState:
    connect = state["ingest_connect"]
    reads_backend = state["reads_backend"]

    @short_transactions
    def sources_fn(
        io: StepIO, *, task_id: uuid.UUID, run_id: uuid.UUID, context: IngestFullTextContext
    ) -> dict[str, Any]:
        # An Options scoping walk (no embedding) starts its first read as documents land.
        reader = None
        if connect is not None:
            with io.read() as conn:
                reader = landed_reader(
                    conn,
                    task_id=task_id,
                    run_id=run_id,
                    context=ScopeContext(
                        scope_id=context.scope_id, intent=context.intent, context=context.context
                    ),
                    backend=reads_backend,
                    connect=connect,
                )
        return ingest_full_text_sources(
            io,
            task_id=task_id,
            run_id=run_id,
            context=context,
            fetcher=state["document_fetcher"],
            embedder=state["embedding_backend"],
            queue=state["ingest_queue"],
            connect=connect,
            reader=reader,
        )

    return _run_scope_component(state, IngestFullTextContext, sources_fn)


def _run_select(state: HarnessState) -> HarnessState:
    config = state["config"]
    assert config.characterisation_run_id is not None  # registry-enforced at compile
    context_cls = functools.partial(
        SelectContext, characterisation_run_id=config.characterisation_run_id
    )
    sources_fn = functools.partial(
        select_scope, ranking_backend=state["ranking_backend"]
    )
    return _run_scope_component(state, context_cls, sources_fn)


@short_transactions
def _run_directed_extract_scope(
    io: StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ExtractContext,
    extraction_backend: ExtractionBackend,
    finding_vetter_backend: FindingVetterBackend | None = None,
    icf_extraction_backend: Any | None = None,
    icf_finding_vetter_backend: ICFFindingVetterBackend | None = None,
    relevance_annotator_backend: RelevanceAnnotatorBackend | None = None,
) -> dict[str, Any]:
    """Run extract with profiles parsed from scope context.

    Args:
        io: The step's database access.
        task_id: Owning task id.
        run_id: Run writing the extraction result.
        context: Extract context carrying the merged scope directives.
        extraction_backend: IOF extraction backend.
        finding_vetter_backend: Optional IOF finding vetter.
        icf_extraction_backend: Optional ICF extraction backend.
        icf_finding_vetter_backend: Optional ICF finding vetter.
        relevance_annotator_backend: Optional relevance annotator; runs only
            when the scope context carries ``extraction.relevance_emphasis``.

    Returns:
        The extraction component summary.
    """
    directive = context.context.get("extraction")
    profiles, refresh = _parse_extraction_directive(directive)
    relevance_emphasis = parse_relevance_emphasis(directive)
    return extract_scope(
        io,
        task_id=task_id,
        run_id=run_id,
        context=context,
        extraction_backend=extraction_backend,
        finding_vetter_backend=finding_vetter_backend,
        icf_extraction_backend=icf_extraction_backend,
        icf_finding_vetter_backend=icf_finding_vetter_backend,
        relevance_annotator_backend=relevance_annotator_backend,
        relevance_emphasis=relevance_emphasis,
        profiles=profiles,
        refresh=refresh,
    )


def _run_extract(state: HarnessState) -> HarnessState:
    config = state["config"]
    assert config.selection_run_id is not None  # registry-enforced at compile
    context_cls = functools.partial(
        ExtractContext, selection_run_id=config.selection_run_id
    )
    sources_fn = functools.partial(
        _run_directed_extract_scope,
        extraction_backend=state["extraction_backend"],
        finding_vetter_backend=state["finding_vetter_backend"],
        icf_extraction_backend=state["icf_extraction_backend"],
        icf_finding_vetter_backend=state["icf_finding_vetter_backend"],
        relevance_annotator_backend=state["relevance_annotator_backend"],
    )
    return _run_scope_component(state, context_cls, sources_fn)


def _scope_tagging_context(
    conn: Connection, *, task_id: uuid.UUID, scope_id: uuid.UUID
) -> TaggingContext | None:
    """The tagging context of the scope's plan, or ``None``.

    Reads the plan version the intent record names (``evidence_scope.plan_id``)
    on the component's own connection and builds the context with the place
    strip applied (:func:`plan_tagging_context`). A scope with no plan gives
    ``None``, which leaves the profile exactly as it was before 046.

    Args:
        conn: The component's connection.
        task_id: Owning task.
        scope_id: The walk's intent record.

    Returns:
        The tagging context, or ``None`` when the scope names no plan.

    Raises:
        ValueError: If the scope names a plan version that does not exist or
            is not a scoping plan.
        pydantic.ValidationError: If the stored plan payload is invalid.
    """
    plan_id = conn.execute(
        select(evidence_scope.c.plan_id).where(
            evidence_scope.c.evidence_scope_id == scope_id,
            evidence_scope.c.task_id == task_id,
        )
    ).scalar_one_or_none()
    if plan_id is None:
        return None
    payload = conn.execute(
        select(task_plan.c.payload).where(
            task_plan.c.plan_id == plan_id, task_plan.c.task_id == task_id
        )
    ).scalar_one_or_none()
    if payload is None:
        raise ValueError(f"extract_interventions: plan {plan_id} of the scope not found")
    plan = validate_plan(OPTIONS_SCOPING, payload)
    if not isinstance(plan, ScopingPlan):  # pragma: no cover - the registry's model
        raise ValueError("extract_interventions: the scope's plan is not a scoping plan")
    return plan_tagging_context(plan)


@short_transactions
def _extract_interventions_scope(
    io: StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ExtractContext,
    extraction_backend: ExtractionBackend,
    interventions_backend: InterventionsBackend,
) -> dict[str, Any]:
    """Run the intervention profile with the scope plan's tagging context.

    Args:
        io: The step's database access.
        task_id: Owning task id.
        run_id: Run writing the extraction result.
        context: The selection-free extract context.
        extraction_backend: IOF extraction backend (unused by this profile;
            ``extract_scope`` requires one).
        interventions_backend: The intervention profile backend.

    Returns:
        The extraction component summary.
    """
    with io.read() as conn:
        tagging = _scope_tagging_context(conn, task_id=task_id, scope_id=context.scope_id)
    return extract_scope(
        io,
        task_id=task_id,
        run_id=run_id,
        context=context,
        extraction_backend=extraction_backend,
        interventions_backend=interventions_backend,
        profiles=(INTERVENTIONS_PROFILE_ID,),
        interventions_context=tagging,
        max_concurrent=SCOPING_EXTRACT_MAX_CONCURRENT,
    )


def _run_extract_interventions(state: HarnessState) -> HarnessState:
    """The intervention profile node (ADR 0039 decision 6).

    The selection-free path: ``extract_scope`` over every screened-in document
    of the scope, with the intervention profile named through the
    ``profiles`` kwarg — never the scope's extraction directive, whose
    IOF-mandatory rule stands (plan P9). No select run is referenced. The
    scope plan's tagging context rides along.
    """
    context_cls = functools.partial(ExtractContext, selection_run_id=None)
    sources_fn = functools.partial(
        _extract_interventions_scope,
        extraction_backend=state["extraction_backend"],
        interventions_backend=state["interventions_backend"],
    )
    return _run_scope_component(state, context_cls, sources_fn)


@short_transactions
def _inherit_sources(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
) -> dict[str, Any]:
    """Inherit the linked tasks' documents in one short write (no slow work).

    Safe to run again: a document the task already holds is left alone.
    """
    del context  # inherit reads the task's links, not the scope
    return as_step_io(target, task_id=task_id, run_id=run_id).write_item(
        lambda conn: inherit_documents(conn, task_id=task_id, run_id=run_id).as_summary()
    )


#: The options-scoping nodes: the step and the state key of its backend.
#: ``inherit`` completes even when a link cannot be read, its
#: ``degrades_walk`` flag making a degraded walk; ``option_profile`` is a
#: spine step (a failure fails the walk); ``theme`` is not (a failure
#: degrades the walk), nor are ``shortlist`` and ``longlist_status``. ``constrain``,
#: ``option_profile``, ``theme`` and ``shortlist`` ride the longlist backend.
_BackendKey = Literal["suggest_backend", "longlist_backend", "reads_backend"]
_SCOPING_STEPS: dict[str, tuple[Callable[..., dict[str, Any]], _BackendKey | None]] = {
    "inherit": (_inherit_sources, None),
    "suggest": (suggest_options, "suggest_backend"),
    "longlist": (longlist_scope, "longlist_backend"),
    "option_profile": (option_profile_scope, "longlist_backend"),
    "constrain": (constrain_scope, "longlist_backend"),
    "theme": (theme_scope, "longlist_backend"),
    "shortlist": (shortlist_scope, "longlist_backend"),
    "longlist_status": (longlist_status_scope, "reads_backend"),
    "first_read": (chain_first_read_scope, "reads_backend"),
    "baseline_search_plan": (baseline_search_plan_scope, "reads_backend"),
    "measures_ledger": (measures_ledger_scope, "reads_backend"),
    "baseline_analysts": (baseline_analysts_scope, "reads_backend"),
    "baseline_write": (baseline_write_scope, "reads_backend"),
    # An assessment run, then one option's walk.
    "assess_options": (assess_options_scope, None),
    "scoping_report": (scoping_report_scope, "reads_backend"),
    "option_search_plan": (option_search_plan_scope, "reads_backend"),
    "option_screen": (option_screen_scope, "reads_backend"),
    "scheme_ledger": (scheme_ledger_scope, "reads_backend"),
    "option_map": (option_map_scope, "reads_backend"),
    "option_analysts": (option_analysts_scope, "reads_backend"),
    "option_claims": (option_claims_scope, "reads_backend"),
    "page_write": (page_write_scope, "reads_backend"),
    "option_preferences": (option_preferences_scope, "reads_backend"),
}

#: The steps that move an option's assessment state in a transaction of their
#: own as they start, so they are given ``connect``.
_STATE_MOVING_STEPS = frozenset(
    {
        "first_read",
        "option_search_plan",
        "option_screen",
        "scheme_ledger",
        "option_map",
        "option_analysts",
        "option_claims",
        "page_write",
        "option_preferences",
    }
)


def _scoping_node(name: str) -> Any:
    def run(state: HarnessState) -> HarnessState:
        step, backend_key = _SCOPING_STEPS[name]  # read at run time, so a test can swap a step
        sources_fn = (
            step if backend_key is None else functools.partial(step, backend=state[backend_key])
        )
        if name in ("baseline_write", "page_write", "scoping_report"):
            # The writer's sentences go to the grounding judge and its section
            # summaries to the summary judge, as the Evidence search report's do.
            sources_fn = functools.partial(
                sources_fn,
                judge=state["grounding_judge_backend"],
                summary_judge=state["synthesis_backend"],
            )
        if (
            name in ("first_read", "baseline_analysts", "measures_ledger")
            or name in _STATE_MOVING_STEPS
        ):
            # Each finished read, paper or part ledger commits on its own, so a
            # failed step leaves the others' work for the rerun; an option's
            # state move shows while its step runs.
            sources_fn = functools.partial(sources_fn, connect=state["ingest_connect"])
        return _run_scope_component(state, ScopeContext, sources_fn)

    return run


#: The theory-of-change steps, each ``(io, *, task_id, run_id, context,
#: backend)`` on a :class:`StepIO` and the ToC backend, like the scoping steps;
#: ``toc_select`` makes one small pick call per link.
_TOC_STEPS: dict[str, Callable[..., dict[str, Any]]] = {
    "toc_draft": toc_draft_scope,
    "toc_select": selecting.toc_select_scope,
    "toc_search_new": selecting.toc_search_new_scope,
    "toc_discover": discover.toc_discover_scope,
    "toc_merge": merge.toc_merge_scope,
    "toc_judge": judge.toc_judge_scope,
    "toc_search_again": judge.toc_search_again_scope,
    "toc_figures": toc_figures.toc_figures_scope,
    "toc_choose": choose.toc_choose_scope,
    "toc_summarise": summarise.toc_summarise_scope,
    "toc_report": toc_report.toc_report_scope,
}


def _toc_node(name: str) -> Any:
    def run(state: HarnessState) -> HarnessState:
        step = _TOC_STEPS[name]  # read at run time, so a test can swap a step
        kwargs: dict[str, Any] = {"backend": state["toc_backend"]}
        if name in ("toc_select", "toc_search_new"):
            # The shared pool: the walk's documents closest to each link.
            kwargs["embedder"] = state["embedding_backend"]
        if name == "toc_select":
            # The seminal works lookup reuses the item searches' OpenAlex backend.
            kwargs["searchers"] = state["search_backends"]
        if name in ("toc_judge", "toc_search_again"):
            # Judge reranks each link's candidates with select's rerank backend
            # , and picks a searchless link's documents by embedding.
            kwargs["ranker"] = state["ranking_backend"]
            kwargs["embedder"] = state["embedding_backend"]
            # Each link's judgements commit as it is judged.
            kwargs["connect"] = state["ingest_connect"]
        if name == "toc_report":
            # The report's live frames.
            kwargs["progress"] = state["progress_emitter"]
        return _run_scope_component(state, ScopeContext, functools.partial(step, **kwargs))

    return run


def _run_group(state: HarnessState) -> HarnessState:
    config = state["config"]
    assert config.extraction_run_id is not None  # registry-enforced at compile
    context_cls = functools.partial(
        GroupContext, extraction_run_id=config.extraction_run_id
    )
    sources_fn = functools.partial(
        group_findings, group_clustering_backend=state["group_clustering_backend"]
    )
    return _run_scope_component(state, context_cls, sources_fn)


def _run_characterise(state: HarnessState) -> HarnessState:
    """Characterise node — not routed through ``_run_scope_component``: its generic
    except emits only {component, error}, and a ``CharacteriseFailure`` must carry
    coverage in the failure payload."""
    config = state["config"]
    row = _scope_row(state)
    if row is None:
        return _missing_scope(state, stamped=False)

    ctx = CharacteriseContext(
        scope_id=row.evidence_scope_id,
        intent=row.intent,
        context=dict(row.context),
    )
    step = functools.partial(
        characterise_scope, theme_grouping_backend=state["theme_grouping_backend"]
    )
    try:
        summary = _call_step(state, step, ctx)
    except CharacteriseFailure as exc:
        return _failed(
            state,
            exc.error,
            {
                "component": config.component,
                "error": exc.error,
                "coverage": exc.coverage,
                **_throttled_reason(exc),
            },
        )
    except Exception as exc:
        # The event log only gets safe_error's text; the full exception goes
        # to the server log.
        log.warning("harness.component_failed", component=config.component, exc_info=True)
        err = safe_error(exc)
        return _failed(
            state, err, {"component": config.component, "error": err, **_throttled_reason(exc)}
        )

    return {**state, "summary": summary}


def _run_synthesise(state: HarnessState) -> HarnessState:
    """Synthesise node: a ``SynthesiseFailure`` records its own short reason.

    The report is saved whole or not at all, so a failure leaves no blocks.
    """
    config = state["config"]
    row = _scope_row(state)
    if row is None:
        return _missing_scope(state, stamped=False)

    ctx = SynthesiseContext(
        scope_id=row.evidence_scope_id,
        intent=row.intent,
        context=dict(row.context),
        characterisation_run_id=config.characterisation_run_id,
        selection_run_id=config.selection_run_id,
        extraction_run_id=config.extraction_run_id,
        grouping_run_id=config.grouping_run_id,
    )
    step = functools.partial(
        synthesise_scope,
        synthesis_backend=state["synthesis_backend"],
        grounding_judge_backend=state["grounding_judge_backend"],
        embedding_backend=state["embedding_backend"],
        progress_emitter=state["progress_emitter"],
    )
    try:
        summary = _call_step(state, step, ctx)
    except SynthesiseFailure as exc:
        return _failed(
            state,
            exc.error,
            {
                "component": config.component,
                "error": exc.error,
                **_throttled_reason(exc),
            },
        )
    except Exception as exc:
        # Unexpected exceptions can carry provider/request detail that must
        # not land in the durable event log: safe_error, bounded to 200 chars.
        log.warning("harness.component_failed", component=config.component, exc_info=True)
        err = safe_error(exc)[:200]
        return _failed(
            state, err, {"component": config.component, "error": err, **_throttled_reason(exc)}
        )

    return {**state, "summary": summary}


def _dispatch(state: HarnessState) -> str:
    return state["config"].component


#: The step's end, from the runner: written in the step's end transaction after
#: the attempt's status (``component.completed``, the walk's stored state).
StepEnd = Callable[[Connection, "HarnessResult"], None]


class HarnessResult(TypedDict):
    """How a step ended, as the harness hands it to the runner."""

    summary: dict[str, Any] | None
    error: str | None
    #: The ``component.failed`` payload of a failure the harness caught.
    failure: dict[str, Any] | None


def _end_writes(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    result: HarnessResult,
    step_end: StepEnd | None,
) -> None:
    """The step's end: its failure record, the attempt's status, then the runner's writes."""
    now = datetime.now(UTC)
    if result["error"]:
        if result["failure"] is not None:
            events.append(
                conn,
                task_id=task_id,
                run_id=run_id,
                event_type="component.failed",
                payload=result["failure"],
            )
        status = "failed"
        event_type = "run.failed"
        payload: dict[str, Any] = {"error": result["error"]}
    else:
        status = "succeeded"
        event_type = "run.completed"
        payload = {}

    updated = conn.execute(
        runs.update().where(runs.c.run_id == run_id).values(status=status, ended_at=now)
    )
    assert updated.rowcount == 1, f"Expected 1 run row updated, got {updated.rowcount}"
    events.append(
        conn,
        task_id=task_id,
        run_id=run_id,
        event_type=event_type,
        payload=payload,
    )
    if step_end is not None:
        step_end(conn, result)
    log.info(event_type, run_id=str(run_id))


def build_graph() -> Any:
    """Build and compile the fixed StateGraph that dispatches components by name.

    Returns:
        The compiled LangGraph graph ready to ``invoke``.
    """
    g: StateGraph[HarnessState] = StateGraph(HarnessState)
    g.add_node("dispatch", lambda s: s)           # entry — routes by component name
    g.add_node("acquire", _run_acquire)
    g.add_node("screen", _run_screen)
    g.add_node("classify", _run_classify)
    g.add_node("appraise", _run_appraise)
    g.add_node("ingest_full_text", _run_ingest_full_text)
    g.add_node("characterise", _run_characterise)
    g.add_node("select", _run_select)
    g.add_node("extract", _run_extract)
    g.add_node("extract_interventions", _run_extract_interventions)
    for name in _SCOPING_STEPS:
        g.add_node(name, _scoping_node(name))
    for name in _TOC_STEPS:
        g.add_node(name, _toc_node(name))
    g.add_node("group", _run_group)
    g.add_node("synthesise", _run_synthesise)
    g.add_node("finish", lambda s: s)  # the step's end is written after the graph

    g.set_entry_point("dispatch")
    g.add_conditional_edges(
        "dispatch",
        _dispatch,
        {
            "acquire": "acquire",
            "screen": "screen",
            "classify": "classify",
            "appraise": "appraise",
            "ingest_full_text": "ingest_full_text",
            "characterise": "characterise",
            "select": "select",
            "extract": "extract",
            "extract_interventions": "extract_interventions",
            **{name: name for name in _SCOPING_STEPS},
            "group": "group",
            "synthesise": "synthesise",
            **{name: name for name in _TOC_STEPS},
        },
    )
    g.add_edge("acquire", "finish")
    g.add_edge("screen", "finish")
    g.add_edge("classify", "finish")
    g.add_edge("appraise", "finish")
    g.add_edge("ingest_full_text", "finish")
    g.add_edge("characterise", "finish")
    g.add_edge("select", "finish")
    g.add_edge("extract", "finish")
    g.add_edge("extract_interventions", "finish")
    for name in _SCOPING_STEPS:
        g.add_edge(name, "finish")
    g.add_edge("group", "finish")
    g.add_edge("synthesise", "finish")
    for name in _TOC_STEPS:
        g.add_edge(name, "finish")
    g.add_edge("finish", END)
    return g.compile()


class _HasBackendName(Protocol):
    """Anything the scope filter can decide by ``name`` alone."""

    name: str


def scoped_search_backends[TBackend: _HasBackendName](
    backends: list[TBackend],
    search_backend_scope: str,
) -> list[TBackend]:
    """Restrict injected search backends to the plan's declared scope.

    ``both`` leaves the list unchanged so test doubles with non-production
    names keep working. ``academic_only`` keeps OpenAlex; ``grey_lit_only``
    keeps Overton.

    Args:
        backends: Injected acquire backends, in search order.
        search_backend_scope: Plan-declared backend scope.

    Returns:
        The backends that scope permits, preserving input order.
    """
    if search_backend_scope == "academic_only":
        return [backend for backend in backends if backend.name == "openalex"]
    if search_backend_scope == "grey_lit_only":
        return [backend for backend in backends if backend.name == "overton"]
    return list(backends)


def _default_search_backends(search_backend_scope: str) -> list[SearchBackend]:
    """Return the default (empty) search-backend set for a scope.

    The fixture replay backends live in ``tests/provider_fixtures``:
    production search backends arrive by injection; without
    injection acquire adds nothing and a stub run walks the seeded corpus —
    the shape the suite's full stub e2e pins.

    Args:
        search_backend_scope: Plan-declared backend scope (unused — every scope
            defaults to no backends).
    """
    del search_backend_scope
    return []


def run_harness(
    target: Connection | StepIO,
    *,
    config: Config,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    provider: InferenceProvider,
    search_backends: list[SearchBackend] | None = None,
    search_generation_backend: SearchGenerationBackend | None = None,
    document_fetcher: DocumentFetcher | None = None,
    ingest_queue: QueueClient | None = None,
    ingest_connect: ConnectFactory | None = None,
    screening_backend: ScreeningBackend | None = None,
    classification_backend: ClassificationBackend | None = None,
    embedding_backend: EmbeddingBackend | None = None,
    theme_grouping_backend: ThemeGroupingBackend | None = None,
    ranking_backend: RankingBackend | None = None,
    extraction_backend: ExtractionBackend | None = None,
    finding_vetter_backend: FindingVetterBackend | None = None,
    icf_extraction_backend: Any | None = None,
    icf_finding_vetter_backend: ICFFindingVetterBackend | None = None,
    interventions_backend: InterventionsBackend | None = None,
    relevance_annotator_backend: RelevanceAnnotatorBackend | None = None,
    group_clustering_backend: GroupClusteringBackendFactory | None = None,
    synthesis_backend: SynthesisBackend | None = None,
    grounding_judge_backend: GroundingJudgeBackend | None = None,
    suggest_backend: SuggestBackend | None = None,
    longlist_backend: LonglistBackend | None = None,
    reads_backend: ReadsBackend | None = None,
    toc_backend: TocBackend | None = None,
    progress_emitter: ProgressEmitter | None = None,
    stage: StageKey | None = None,
    step_end: StepEnd | None = None,
) -> HarnessResult:
    """Run the compiled harness graph for one run, persisting its output.

    Args:
        target: The runner's :class:`StepIO` over the engine, or (tests, tools)
            one open connection on which every write lands.
        config: Compiled execution spec naming the component and source.
        task_id: Owning task; must match the run's stored task.
        run_id: Pre-created run row to execute.
        provider: Inference provider; unused by every current component node,
            kept required pending a live grounding/provider-backed seam
            (retired the echo node, its sole reader).
        search_backends: Backends for the acquire component, searched in list
            order; when omitted, the default is empty — search backends arrive
            only by injection, and acquire adds nothing.
        search_generation_backend: Generation backend for search fan-out;
            defaults to ``StubSearchGenerationBackend()`` — no default egress.
        document_fetcher: Fetcher for the ingest_full_text component; defaults
            to ``FixtureFetcher()`` — the same injection pattern as
            ``search_backends`` (approved gated change 3).
        ingest_queue: Queue client for the ingest_full_text stage;
            ``None`` runs every document inline on ``conn`` (each in a savepoint).
        ingest_connect: Opens one short committed transaction for that stage's
            own writes (``engine.begin``); ``None`` uses savepoints on ``conn``.
            The ToC judge commits each link's judgements through it too.
        screening_backend: Screening backend for the screen component;
            defaults to ``StubScreeningBackend()`` — no default egress, the
            extraction backend pattern (approved gated change 2).
        classification_backend: Classification backend for the classify
            component; defaults to ``StubClassificationBackend()`` — no
            default egress, the extraction backend pattern (approved gated
            change 2).
        embedding_backend: Embedding backend threaded through state; defaults
            to ``StubEmbeddingBackend()`` — no default egress, same injection
            pattern as ``search_backends``.
        theme_grouping_backend: Theme grouping backend for the characterise component;
            defaults to ``StubThemeGroupingBackend()`` — no default egress, same
            injection pattern as ``search_backends``.
        ranking_backend: Ranking backend for the select component. This is
            passed straight through to the initial state; no stub is resolved
            here. ``None`` IS the deterministic ``coverage_stratified_v1``
            routing and stays ``None``; passing a backend selects
            ``llm_rerank_v1``. No default egress.
        extraction_backend: Extraction backend for the extract component;
            defaults to ``StubExtractionBackend()`` — no default egress, the
            theme grouping backend pattern (approved gated change 2).
        finding_vetter_backend: Post-extract finding vetter for the extract component.
            Unlike the other backends this stays ``None`` by default
            with NO stub substitution — ``None`` means judging is off, so a
            caller that does not pass one gets byte-identical extract output
            to a run with no vetter.
        icf_extraction_backend: ICF extraction backend for the extract component;
            defaults to ``StubICFExtractionBackend()`` — no default egress.
        icf_finding_vetter_backend: Post-extract ICF finding vetter. ``None``
            means judging is off for ICF.
        interventions_backend: Intervention profile backend for the
            extract_interventions component; defaults to
            ``StubInterventionsBackend()`` — no default egress.
        relevance_annotator_backend: Relevance annotator for the extract
            component. Like the finding vetter it stays ``None`` by
            default with NO stub substitution — ``None`` (or absent
            ``extraction.relevance_emphasis``) means the annotator pass never
            runs, so extract output is byte-identical to a run without the annotator.
        group_clustering_backend: Group clustering backend factory for the
            group component; defaults to ``StubGroupClusteringBackend()`` —
            no default egress.
        synthesis_backend: Synthesis backend for the synthesise component;
            defaults to ``StubSynthesisBackend()`` — no default egress.
        grounding_judge_backend: Grounding judge backend for the synthesise component;
            defaults to ``StubGroundingJudgeBackend()`` — no default egress.
        suggest_backend: Judgment-model seam for the suggest component;
            defaults to ``StubAgentBackend()`` — no default egress.
        longlist_backend: Model seam for the longlist, option_profile,
            constrain and theme components;
            defaults to ``StubLonglistBackend()`` — no default egress.
        reads_backend: Model seam for the options-scoping reads and the
            baseline chain (``longlist_status``, ``first_read``, ``baseline_search_plan``,
            ``measures_ledger``, ``baseline_analysts``, ``baseline_write``);
            defaults to ``StubReadsBackend()`` — no default egress.
        toc_backend: Model seam for every theory-of-change step;
            defaults to ``StubTocBackend()`` — no default egress.
        stage: The public stage the runner stamped on this run, when its walk
            names one other than the component's own (an uploaded theory's
            read); ``None`` uses the component's.
        step_end: The runner's writes for the step's end transaction
            (``component.completed``, the walk's stored state); ``None`` writes
            only the attempt's status.

    Returns:
        Harness outcome with ``summary`` populated only after successful
        component work; the runner owns the matching lifecycle append.

    Raises:
        ValueError: If ``run_id`` is unknown or belongs to another task.
    """
    io = (
        target
        if isinstance(target, StepIO)
        else StepIO.over_connection(target, task_id=task_id, run_id=run_id)
    )
    # Guard: verify run belongs to this task before any write
    with io.read() as conn:
        stored = conn.execute(
            select(runs.c.task_id, runs.c.capability_run_id).where(runs.c.run_id == run_id)
        ).one_or_none()
    if stored is None:
        raise ValueError(f"run_id {run_id!r} not found")
    if stored.task_id != task_id:
        raise ValueError(
            f"run_id {run_id!r} belongs to task {stored.task_id!r}, not {task_id!r}"
        )
    # The walk this component run belongs to, so its ticks name it:
    # a longlist walk's option searches run the same stages as the walk.
    walk_id = stored.capability_run_id

    graph = build_graph()
    initial: HarnessState = {
        "config": config,
        "io": io,
        "task_id": task_id,
        "run_id": run_id,
        "provider": provider,
        "search_backends": scoped_search_backends(
            (
                search_backends
                if search_backends is not None
                else _default_search_backends(config.search_backend_scope)
            ),
            config.search_backend_scope,
        ),
        "search_generation_backend": (
            search_generation_backend
            if search_generation_backend is not None
            else StubSearchGenerationBackend()
        ),
        "document_fetcher": (
            document_fetcher if document_fetcher is not None else FixtureFetcher()
        ),
        "ingest_queue": ingest_queue,
        "ingest_connect": ingest_connect,
        "screening_backend": (
            screening_backend if screening_backend is not None else StubScreeningBackend()
        ),
        "classification_backend": (
            classification_backend
            if classification_backend is not None
            else StubClassificationBackend()
        ),
        # Consumed by the acquire/ingest_full_text partials (their embed passes);
        # characterise reads only theme_grouping_backend.
        "embedding_backend": (
            embedding_backend if embedding_backend is not None else StubEmbeddingBackend()
        ),
        "theme_grouping_backend": (
            theme_grouping_backend
            if theme_grouping_backend is not None
            else StubThemeGroupingBackend()
        ),
        "ranking_backend": ranking_backend,
        "extraction_backend": (
            extraction_backend if extraction_backend is not None else StubExtractionBackend()
        ),
        # No stub substitution (unlike every other backend key): None must
        # mean judging OFF, so extract_scope's own None default stays reachable.
        "finding_vetter_backend": finding_vetter_backend,
        "icf_extraction_backend": (
            icf_extraction_backend
            if icf_extraction_backend is not None
            else StubICFExtractionBackend()
        ),
        "icf_finding_vetter_backend": icf_finding_vetter_backend,
        "interventions_backend": (
            interventions_backend
            if interventions_backend is not None
            else StubInterventionsBackend()
        ),
        # No stub substitution (the finding-vetter pattern): None means the
        # annotator pass is OFF, so extract_scope's own None default is reachable.
        "relevance_annotator_backend": relevance_annotator_backend,
        "group_clustering_backend": (
            group_clustering_backend
            if group_clustering_backend is not None
            else StubGroupClusteringBackend()
        ),
        "synthesis_backend": (
            synthesis_backend if synthesis_backend is not None else StubSynthesisBackend()
        ),
        "grounding_judge_backend": (
            grounding_judge_backend
            if grounding_judge_backend is not None
            else StubGroundingJudgeBackend()
        ),
        "suggest_backend": (
            suggest_backend if suggest_backend is not None else StubAgentBackend()
        ),
        "longlist_backend": (
            longlist_backend if longlist_backend is not None else StubLonglistBackend()
        ),
        "reads_backend": reads_backend if reads_backend is not None else StubReadsBackend(),
        "toc_backend": toc_backend if toc_backend is not None else StubTocBackend(),
        "summary": None,
        "progress_emitter": progress_emitter,
        "error": None,
        "failure": None,
        "stage": stage,
    }
    # Bind run/component correlation once for every log call this component
    # execution makes (structlog's merge_contextvars processor picks these up),
    # instead of hand-threading task_id/run_id through each log call. This is
    # the innermost boundary that sees exactly one component execution: each
    # run_harness call dispatches to exactly one node (routed by config.component),
    # and it is the direct caller of node-level component work.
    bound = stage if stage is not None else STAGE_BY_REGISTRY.get(
        registry_component_for(config.component)
    )
    try:
        with liveness.task_liveness(
            task_id, stage=bound, run_id=walk_id
        ), structlog.contextvars.bound_contextvars(
            task_id=str(task_id), run_id=str(run_id), component=config.component,
        ):
            final: HarnessState = graph.invoke(initial)
            result: HarnessResult = {
                "summary": final.get("summary"),
                "error": final.get("error"),
                "failure": final.get("failure"),
            }
            io.end(
                functools.partial(
                    _end_writes,
                    task_id=task_id,
                    run_id=run_id,
                    result=result,
                    step_end=step_end,
                ),
                succeeded=not result["error"],
            )
    except BaseException:
        io.abandon()
        raise
    finally:
        if bound is not None:
            liveness.tick_hub.end_stage(task_id, bound, walk_id)
    return result

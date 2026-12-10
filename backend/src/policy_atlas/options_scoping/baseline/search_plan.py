"""The ``baseline_search_plan`` step: one call plans the baseline's searches.

The plan's groups (one for each department, nation or tier, and need) are
stored on the scope's intent record under
:data:`~policy_atlas.evidence_search.sourcing.search_loop.SEARCH_PLAN_KEY`. The
baseline's acquire directive carries ``planned_queries: true``, so the built
search runner runs these queries as written in place of generated ones. A
scope that already holds a plan makes no call.

:func:`runnable_groups` is the one check, for this plan and an option's, that
leaves out a query the runner would refuse, so one bad query cannot fail the walk.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import structlog
from sqlalchemy import cast as sa_cast
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection

from policy_atlas.core.prompt_fields import scrub_nul
from policy_atlas.core.schema import evidence_scope
from policy_atlas.core.usage import UsageAccumulator
from policy_atlas.evidence_search.sourcing.search_loop import (
    SEARCH_PLAN_KEY,
    SearchDirectiveError,
    parse_planned_queries,
)
from policy_atlas.options_scoping.baseline.search_plan_prompt import (
    BASELINE_SEARCH_PLAN_MAX_OUTPUT_TOKENS,
    BASELINE_SEARCH_PLAN_PROMPT_VERSION,
    BaselineSearchPlanWire,
    build_baseline_search_plan_messages,
)
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.model_calls import call_with_retry
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.options_scoping.suggest.suggest import walk_plan
from policy_atlas.runtime.step_io import StepIO, as_step_io, short_transactions

log = structlog.get_logger()

#: The route step of the search plan call.
BASELINE_SEARCH_PLAN_STEP = "baseline_search_plan"


def runnable_groups(groups: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Leave out of a search plan every query the search runner would refuse.

    Each query is put to the runner's own reader
    (:func:`~policy_atlas.evidence_search.sourcing.search_loop.parse_planned_queries`):
    one it refuses (empty, too long, an unknown source, a bad year) is left
    out. A group left with no query stays, empty; a plan left with no query at
    all is an empty plan, which searches nothing.

    Args:
        groups: The plan's groups, each with its ``queries``.

    Returns:
        ``(groups, dropped)``: the groups with only queries the runner takes,
        and how many were left out.
    """
    dropped = 0
    kept_groups: list[dict[str, Any]] = []
    for group in groups:
        kept: list[Any] = []
        for query in group.get("queries", []):
            probe = {
                "search": {"planned_queries": True},
                SEARCH_PLAN_KEY: {"groups": [{"queries": [query]}]},
            }
            try:
                parse_planned_queries(probe)
            except SearchDirectiveError:
                dropped += 1
                continue
            kept.append(query)
        kept_groups.append({**group, "queries": kept})
    if not any(group["queries"] for group in kept_groups):
        return [], dropped
    return kept_groups, dropped


def _summary(stored: dict[str, Any], **extra: Any) -> dict[str, Any]:
    groups = stored.get("groups", [])
    return {
        "groups": len(groups),
        "queries": sum(len(group.get("queries", [])) for group in groups),
        "covers": [group.get("covers") for group in groups],
        **extra,
    }


def merge_scope_context(
    conn: Connection, *, task_id: uuid.UUID, scope_id: uuid.UUID, values: dict[str, Any]
) -> None:
    """Set keys of an intent record's context, leaving its other keys as they are now.

    A merge in the database, not a write-back of a copy read earlier, so a key
    another writer set meanwhile is kept.

    Args:
        conn: Open connection inside a write transaction.
        task_id: The task.
        scope_id: The intent record.
        values: The keys to set.
    """
    conn.execute(
        evidence_scope.update()
        .where(evidence_scope.c.evidence_scope_id == scope_id)
        .where(evidence_scope.c.task_id == task_id)
        .values(context=evidence_scope.c.context.op("||")(sa_cast(values, JSONB)))
    )


@short_transactions
def baseline_search_plan_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
) -> dict[str, Any]:
    """Plan the baseline's searches and store the plan on the scope.

    Args:
        target: The step's database access (or one open connection). It reads
            in a short transaction, calls holding no connection, and merges the
            plan into the scope's context with the step's end.
        task_id: The scoping task.
        run_id: This component run.
        context: The walk's intent record (the scope).
        backend: The reads model seam.

    Returns:
        ``groups``, ``queries``, ``covers`` (what each group covers),
        ``queries_dropped`` (refused by the runner's check) and
        ``usage_totals``; ``already_planned`` when a stored plan was found.

    Raises:
        RuntimeError: If the call fails, or plans no query, after its retry.
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    with io.read() as conn:
        scope_context = dict(
            conn.execute(
                select(evidence_scope.c.context)
                .where(evidence_scope.c.evidence_scope_id == context.scope_id)
                .where(evidence_scope.c.task_id == task_id)
            ).scalar_one()
        )
        if isinstance(scope_context.get(SEARCH_PLAN_KEY), dict):
            return _summary(scope_context[SEARCH_PLAN_KEY], already_planned=True)
        plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
    messages = build_baseline_search_plan_messages(
        question=plan.question,
        where=plan.where.text,
        outcomes=[outcome.text for outcome in plan.outcomes],
        today=date.today().isoformat(),
    )
    outcome = call_with_retry(
        BASELINE_SEARCH_PLAN_STEP,
        lambda: backend.structured(
            step=BASELINE_SEARCH_PLAN_STEP,
            messages=messages,
            wire=BaselineSearchPlanWire,
            max_output_tokens=BASELINE_SEARCH_PLAN_MAX_OUTPUT_TOKENS,
            prompt_version=BASELINE_SEARCH_PLAN_PROMPT_VERSION,
        ),
        lambda wire: wire if any(group.queries for group in wire.groups) else None,
        event="baseline_search_plan",
    )
    usage = UsageAccumulator()
    for call_usage in outcome.usages:
        usage.add(call_usage)
    if outcome.value is None:
        raise RuntimeError("the baseline search plan call failed after its retry")
    groups = [
        {
            "covers": scrub_nul(group.covers),
            "need": group.need,
            "queries": [
                {**query.model_dump(mode="json"), "query": scrub_nul(query.query)}
                for query in group.queries
            ],
        }
        for group in outcome.value.groups
    ]
    groups, dropped = runnable_groups(groups)
    stored = {"prompt_version": BASELINE_SEARCH_PLAN_PROMPT_VERSION, "groups": groups}
    io.at_end(
        lambda conn: merge_scope_context(
            conn, task_id=task_id, scope_id=context.scope_id, values={SEARCH_PLAN_KEY: stored}
        )
    )
    summary = _summary(stored, queries_dropped=dropped, usage_totals=usage.payload())
    log.info("baseline_search_plan.stored", groups=summary["groups"], queries=summary["queries"])
    return summary

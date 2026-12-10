"""The ``option_search_plan`` step: one call plans the option's searches in six lanes.

The call reads the plan's question and place, the option's design, how it
relates to what is in place (from its status), what the longlist recorded
about it and the whole baseline, with no citations. The whole answer (the mechanism, the
lanes, the schemes named from memory and the relatives) is stored on
``option_assessment.search_plan``. The queries go on the option walk's intent
record (``search_plan``), one group for each lane, where ``acquire`` runs them
as written (its directive carries ``planned_queries: true``).

A plan stored by any generation of the same option and design version is used
again with no call. An answer that leaves out a lane is malformed: it is tried
once more, then the step fails.

Before the queries go on the intent record, a query the search runner would
refuse is left out and counted (the shared check of
:func:`~policy_atlas.options_scoping.baseline.search_plan.runnable_groups`), and
so is a query an earlier generation of the option already ran: a rerun reuses
those searches' documents (:func:`~policy_atlas.options_scoping.assess.inputs.scope_documents`
reads every generation's) and asks no source again.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.core.prompt_fields import scrub_nul_deep
from policy_atlas.core.schema import event_log, option_assessment
from policy_atlas.core.usage import UsageAccumulator
from policy_atlas.evidence_search.sourcing.search_loop import SEARCH_PLAN_KEY
from policy_atlas.options_scoping.assess.inputs import (
    longlist_findings,
    option_row,
    option_scopes,
    option_text,
    status_text,
)
from policy_atlas.options_scoping.assess.limits import OPTION_LANE_SEARCH_LIMIT
from policy_atlas.options_scoping.assess.search_plan_prompt import (
    LANES,
    OPTION_SEARCH_PLAN_MAX_OUTPUT_TOKENS,
    OPTION_SEARCH_PLAN_PROMPT_VERSION,
    OptionSearchPlanWire,
    build_option_search_plan_messages,
)
from policy_atlas.options_scoping.assess.store import (
    assessment_for_step,
    move_state,
    stored_for_option,
)
from policy_atlas.options_scoping.baseline.search_plan import merge_scope_context, runnable_groups
from policy_atlas.options_scoping.baseline.text import baseline_full_text
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.model_calls import call_with_retry
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.options_scoping.suggest.suggest import walk_plan
from policy_atlas.runtime.step_io import StepIO, as_step_io, short_transactions

log = structlog.get_logger()

#: The route step of the option search plan call.
OPTION_SEARCH_PLAN_STEP = "option_search_plan"


def _all_lanes(wire: OptionSearchPlanWire) -> OptionSearchPlanWire | None:
    return wire if {lane.lane for lane in wire.lanes} >= set(LANES) else None


def planned_groups(search_plan: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    """The stored plan's queries as the search runner takes them: one group for each lane.

    Each lane keeps its first :data:`OPTION_LANE_SEARCH_LIMIT` searches.

    Args:
        search_plan: ``option_assessment.search_plan``.

    Returns:
        ``[{"lane", "covers", "queries": [...]}]`` in the order of :data:`LANES`,
        and how many searches the limit left out.
    """
    planned = {
        name: [
            search["search"]
            for lane in search_plan.get("lanes", [])
            if lane.get("lane") == name
            for search in lane.get("searches", [])
        ]
        for name in LANES
    }
    cut = sum(max(0, len(queries) - OPTION_LANE_SEARCH_LIMIT) for queries in planned.values())
    groups = [
        {"lane": name, "covers": name, "queries": queries[:OPTION_LANE_SEARCH_LIMIT]}
        for name, queries in planned.items()
    ]
    return groups, cut


def _already_run(
    conn: Connection, *, task_id: uuid.UUID, scope_id: uuid.UUID
) -> set[tuple[str, str]]:
    """``(source, query)`` of every search an earlier generation of the option ran."""
    earlier = [s for s in option_scopes(conn, task_id=task_id, scope_id=scope_id)
               if s != str(scope_id)]
    if not earlier:
        return set()
    return {
        (str(payload.get("backend")), str(payload.get("query")).strip())
        for payload in conn.execute(
            select(event_log.c.payload)
            .where(event_log.c.task_id == task_id)
            .where(event_log.c.event_type == "search.executed")
            .where(event_log.c.payload["evidence_scope_id"].astext.in_(earlier))
        ).scalars()
    }


@short_transactions
def option_search_plan_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
) -> dict[str, Any]:
    """Move the assessment to ``searching``, plan the option's searches and store the plan.

    Args:
        target: The step's database access (or one open connection). The
            call runs holding no connection; the plan commits with the step's end.
        task_id: The task.
        run_id: This component run.
        context: The option walk's intent record; it names the assessment row.
        backend: The reads model seam.
        connect: Opens one short committed transaction (the state move).

    Returns:
        ``queries`` (to run now), ``lanes``, ``queries_dropped`` (refused by
        the runner's check), ``queries_cut`` (past a lane's
        ``OPTION_LANE_SEARCH_LIMIT``), ``already_run`` (run by an earlier generation),
        ``made`` (1 when this run made the plan, 0 when it reused one) and
        ``usage_totals``.

    Raises:
        RuntimeError: If the call fails, or leaves out a lane, after its retry.
    """
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    with io.read() as conn:
        row = assessment_for_step(conn, task_id=task_id, context=context)
    move_state(
        connect, task_id=task_id, option_assessment_id=row.option_assessment_id, state="searching"
    )
    usage = UsageAccumulator()
    plan: dict[str, Any]
    with io.read() as conn:
        stored = stored_for_option(
            conn, task_id=task_id, option_id=row.option_id, design_version=row.design_version
        )
        ran = _already_run(conn, task_id=task_id, scope_id=context.scope_id)
        if stored.search_plan is None:
            scoping_plan, _ = walk_plan(
                conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id
            )
            option = option_row(conn, task_id=task_id, option_id=row.option_id)
            messages = build_option_search_plan_messages(
                question=scoping_plan.question,
                where=scoping_plan.where.text,
                today=date.today().isoformat(),
                option=option_text(option),
                status=status_text(option),
                longlist_findings=longlist_findings(
                    conn, task_id=task_id, option_id=row.option_id
                ),
                baseline=baseline_full_text(conn, task_id, cited=False),
            )
    if stored.search_plan is not None:
        plan = dict(stored.search_plan)
    else:
        outcome = call_with_retry(
            OPTION_SEARCH_PLAN_STEP,
            lambda: backend.structured(
                step=OPTION_SEARCH_PLAN_STEP,
                messages=messages,
                wire=OptionSearchPlanWire,
                max_output_tokens=OPTION_SEARCH_PLAN_MAX_OUTPUT_TOKENS,
                prompt_version=OPTION_SEARCH_PLAN_PROMPT_VERSION,
            ),
            _all_lanes,
            event="option_search_plan",
        )
        for call_usage in outcome.usages:
            usage.add(call_usage)
        if outcome.value is None:
            raise RuntimeError("the option search plan call failed or left out a lane")
        plan = {
            "prompt_version": OPTION_SEARCH_PLAN_PROMPT_VERSION,
            **scrub_nul_deep(outcome.value.model_dump(mode="json")),
        }
    planned, cut = planned_groups(plan)
    groups, dropped = runnable_groups(planned)
    groups = [
        {
            **group,
            "queries": [
                query
                for query in group["queries"]
                if (str(query.get("source")), str(query.get("query")).strip()) not in ran
            ],
        }
        for group in groups
    ]
    reused = sum(len(group["queries"]) for group in planned) - dropped - sum(
        len(group["queries"]) for group in groups
    )
    if not any(group["queries"] for group in groups):
        groups = []

    def save(conn: Connection) -> None:
        conn.execute(
            option_assessment.update()
            .where(option_assessment.c.task_id == task_id)
            .where(option_assessment.c.option_assessment_id == row.option_assessment_id)
            .values(search_plan=plan)
        )
        merge_scope_context(
            conn,
            task_id=task_id,
            scope_id=context.scope_id,
            values={
                SEARCH_PLAN_KEY: {"prompt_version": plan.get("prompt_version"), "groups": groups}
            },
        )

    io.at_end(save)
    summary = {
        "queries": sum(len(group["queries"]) for group in groups),
        "lanes": len(groups),
        "queries_dropped": dropped,
        "queries_cut": cut,
        "already_run": reused,
        "made": int(stored.search_plan is None),
        "usage_totals": usage.payload(),
    }
    log.info("option_search_plan.stored", queries=summary["queries"], made=summary["made"])
    return summary

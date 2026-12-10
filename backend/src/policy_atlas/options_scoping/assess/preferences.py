"""The ``option_preferences`` step: the option against the plan's preferences; then ``assessed``.

The plan's preferences are numbered ``pref-1``, ``pref-2`` ... in the plan's
order, the default transferability preference included: the longlist's
constrain step leaves it out, so it is checked here. One call checks them against the
``takes`` and ``here`` papers and the page's ratings. Each is stored on
``option_assessment.preference_checks`` as ``{id, preference, result,
reason}``; an id the plan did not give is dropped, and a preference the answer
leaves out is stored as ``cannot_check`` with the reason "Not checked.". A plan
with no preference makes no call.

A preference never changes the option's place on the shortlist and never stops
the assessment. It is the option's last step: the assessment is ``assessed``
when it ends.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import structlog
from sqlalchemy.engine import Connection

from policy_atlas.core.embeddings import ConnectFactory
from policy_atlas.core.prompt_fields import scrub_nul
from policy_atlas.core.usage import UsageAccumulator
from policy_atlas.options_scoping.assess.inputs import option_row, option_text
from policy_atlas.options_scoping.assess.preferences_prompt import (
    OPTION_PREFERENCES_MAX_OUTPUT_TOKENS,
    OPTION_PREFERENCES_PROMPT_VERSION,
    OptionPreferencesWire,
    build_option_preferences_messages,
)
from policy_atlas.options_scoping.assess.store import (
    assessment_for_step,
    set_assessment,
    set_state,
    stored_for_option,
)
from policy_atlas.options_scoping.constrain.constrain import _constraint_lists
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.model_calls import call_with_retry
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.options_scoping.suggest.suggest import walk_plan
from policy_atlas.runtime.step_io import StepIO, as_step_io, short_transactions

log = structlog.get_logger()

#: The route step of the preferences call.
OPTION_PREFERENCES_STEP = "option_preferences"

#: The reason stored for a preference the answer left out.
NOT_CHECKED = "Not checked."


@short_transactions
def option_preferences_scope(
    target: Connection | StepIO,
    *,
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ScopeContext,
    backend: ReadsBackend,
    connect: ConnectFactory,
) -> dict[str, Any]:
    """Check the option against the plan's preferences, store the checks, mark it ``assessed``.

    Args:
        target: The step's database access (or one open connection). The
            call runs holding no connection; the checks and the state commit
            with the step's end.
        task_id: The task.
        run_id: This component run.
        context: The option walk's intent record; it names the assessment row.
        backend: The reads model seam.
        connect: Unused: the end state commits with the step, not before it.

    Returns:
        ``checked`` (preferences stored), ``by_result`` and ``usage_totals``.

    Raises:
        RuntimeError: If the call fails after its retry.
    """
    del connect
    io = as_step_io(target, task_id=task_id, run_id=run_id)
    with io.read() as conn:
        row = assessment_for_step(conn, task_id=task_id, context=context)
        plan, _ = walk_plan(conn, task_id=task_id, run_id=run_id, scope_id=context.scope_id)
        stored = stored_for_option(
            conn, task_id=task_id, option_id=row.option_id, design_version=row.design_version
        )
        option = option_row(conn, task_id=task_id, option_id=row.option_id)
    _, preferences = _constraint_lists(plan, with_transferability=True)
    usage = UsageAccumulator()
    checks: list[dict[str, Any]] = []
    if preferences:
        findings = "\n\n".join(
            [
                *(str(stored.papers[kind].content) for kind in ("takes", "here")
                  if kind in stored.papers),
                "RATINGS: " + json.dumps(row.ratings or {}, ensure_ascii=False),
            ]
        )
        messages = build_option_preferences_messages(
            where=plan.where.text,
            option=option_text(option),
            preferences_json=json.dumps(
                [{"id": p["id"], "preference": p["text"]} for p in preferences],
                ensure_ascii=False,
                indent=1,
            ),
            findings=findings,
        )
        outcome = call_with_retry(
            OPTION_PREFERENCES_STEP,
            lambda: backend.structured(
                step=OPTION_PREFERENCES_STEP,
                messages=messages,
                wire=OptionPreferencesWire,
                max_output_tokens=OPTION_PREFERENCES_MAX_OUTPUT_TOKENS,
                prompt_version=OPTION_PREFERENCES_PROMPT_VERSION,
            ),
            lambda wire: wire,
            event="option_preferences",
        )
        for call_usage in outcome.usages:
            usage.add(call_usage)
        if outcome.value is None:
            raise RuntimeError("the preferences call failed after its retry")
        answered: dict[str, Any] = {}
        for item in outcome.value.checks:
            answered.setdefault(item.id.strip(), item)
        for preference in preferences:
            found = answered.get(preference["id"])
            checks.append(
                {
                    "id": preference["id"],
                    "preference": preference["text"],
                    "result": found.result if found is not None else "cannot_check",
                    "reason": scrub_nul(found.reason) if found is not None else NOT_CHECKED,
                }
            )
    def save(conn: Connection) -> None:
        set_assessment(
            conn, task_id=task_id, option_assessment_id=row.option_assessment_id,
            preference_checks=checks,
        )
        set_state(
            conn, task_id=task_id, option_assessment_id=row.option_assessment_id, state="assessed"
        )

    io.at_end(save)
    by_result = {
        result: sum(1 for check in checks if check["result"] == result)
        for result in ("met", "not_met", "cannot_check")
    }
    log.info("option_preferences.stored", checked=len(checks), **by_result)
    return {"checked": len(checks), "by_result": by_result, "usage_totals": usage.payload()}

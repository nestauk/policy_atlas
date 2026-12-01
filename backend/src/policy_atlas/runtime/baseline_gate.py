"""The options-scoping baseline gate's deterministic card content.

The gate is the one steer point on the scoping lattice
(``baseline_confirm``, after the baseline writer). Its card is built from state
that already exists — the baseline artefact and four fields of the approved
plan — so nothing here calls a model, and the same walk always renders the
same card.

The runner builds the bundle at the boundary and persists the render on the
pause event (the check-in content of record); ``api/check_ins_read.py`` projects
the bundle's display fields back out for the card.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core.schema import synthesis_result
from policy_atlas.runtime.scoping_plan import RISK_APPETITE_LABELS, ScopingPlan

#: The card's heading.
GATE_HEADING = "Does the plan still look right now you have the baseline?"


def baseline_settings(plan: ScopingPlan) -> dict[str, Any]:
    """Return the five plan settings the gate shows beside the baseline.

    Args:
        plan: The approved scoping plan the walk ran from.

    Returns:
        ``target_unit``, ``where``, ``outcomes`` (plain strings, tags dropped —
        the card shows what was run, the plan document shows where it came
        from), ``depth`` and ``risk_appetite`` (the label the user sees).
    """
    return {
        "target_unit": plan.target_unit.text,
        "where": plan.where.text,
        "outcomes": [outcome.text for outcome in plan.outcomes],
        "depth": plan.depth,
        "risk_appetite": RISK_APPETITE_LABELS[plan.risk_appetite],
    }


def read_baseline(
    conn: Connection, *, task_id: uuid.UUID, synthesise_run_id: uuid.UUID | None
) -> uuid.UUID | None:
    """Read the baseline artefact id.

    Args:
        conn: Open read connection.
        task_id: The scoping task.
        synthesise_run_id: The writer run the boundary fired for, or ``None``
            when the writer left no successful run.

    Returns:
        The artefact id, or ``None`` when the run or its result is absent.
    """
    if synthesise_run_id is None:
        return None
    artefact_id: uuid.UUID | None = conn.execute(
        select(synthesis_result.c.artefact_id)
        .where(synthesis_result.c.task_id == task_id)
        .where(synthesis_result.c.run_id == synthesise_run_id)
    ).scalar_one_or_none()
    return artefact_id


def build_baseline_bundle(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    plan: ScopingPlan,
    synthesise_run_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Build the gate's deterministic decision bundle.

    Args:
        conn: Open read connection.
        task_id: The scoping task.
        plan: The approved scoping plan.
        synthesise_run_id: The writer run the boundary fired for.

    Returns:
        ``artefact_id`` (str or ``None``) and the four ``settings``.
    """
    artefact_id = read_baseline(conn, task_id=task_id, synthesise_run_id=synthesise_run_id)
    return {
        "artefact_id": str(artefact_id) if artefact_id is not None else None,
        "settings": baseline_settings(plan),
    }


# Screen words for the one dial (never the internal key on a rendered card).
DEPTH_LABEL: dict[str, str] = {"rapid": "Rapid scoping", "standard": "Standard scoping"}


def render_baseline_gate(bundle: dict[str, Any]) -> str:
    """Render the gate card deterministically from its bundle.

    Args:
        bundle: A :func:`build_baseline_bundle` result, or any mapping shaped
            like one (a projected read-model bundle renders identically).

    Returns:
        The heading and the four settings, one per line.
    """
    lines = [GATE_HEADING]
    settings = bundle.get("settings")
    if isinstance(settings, dict):
        outcomes = settings.get("outcomes")
        lines.extend(
            [
                "Settings",
                f"Target unit: {settings.get('target_unit')}",
                f"Where: {settings.get('where')}",
                "Outcomes: "
                + ("; ".join(str(item) for item in outcomes) if isinstance(outcomes, list) else ""),
                f"Depth: {DEPTH_LABEL.get(str(settings.get('depth')), settings.get('depth'))}",
            ]
        )
    return "\n".join(lines)

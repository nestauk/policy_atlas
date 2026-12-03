"""The baseline scope's intent text, compiled from the plan by code.

The intent is read by the search, screening and appraisal steps as the
question the baseline answers, so its wording is prompt text and is pinned.
"""

from __future__ import annotations

# The deterministic intent text compiled from the plan for the baseline's
# intent record (never written by a model).
BASELINE_INTENT_TEMPLATE = (
    "What is the current situation, and the trend if nothing changes, for "
    "{target_unit} in {where}, with respect to {intended_change}? Outcomes of "
    "interest: {outcomes}."
)


def compile_intent(
    *, target_unit: str, where: str, intended_change: str, outcomes: list[str]
) -> str:
    """Compile the baseline intent record's text from the plan.

    Args:
        target_unit: Who or what should change.
        where: The jurisdiction.
        intended_change: What we are trying to change.
        outcomes: The outcomes evidence is read against.

    Returns:
        The intent text.
    """
    return BASELINE_INTENT_TEMPLATE.format(
        target_unit=target_unit.strip(),
        where=where.strip(),
        intended_change=intended_change.strip().rstrip("."),
        outcomes="; ".join(o.strip() for o in outcomes) or "as stated in the question",
    )

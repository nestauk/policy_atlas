"""What an options-scoping plan compiles to.

Contract § Acceptance checks "compile" (task 044). Two properties carry the
weight: the chain is fixed (nothing the user says adds or removes a component),
and every directive this composer emits **parses under the component's own
fail-closed grammar** — a plan that validates here and is refused at the
component boundary is an approved plan that cannot run.
"""

from __future__ import annotations

from typing import Any

import pytest

from policy_atlas.evidence_search.sourcing.search_loop import (
    SearchDirectiveError,
    parse_record_cap,
    parse_search_directive,
)
from policy_atlas.evidence_search.synthesis.synthesis_tools import (
    SynthesisDirectiveError,
    parse_synthesis_directive,
)
from policy_atlas.options_scoping.assess.store import OPTION_ASSESSMENT_KEY
from policy_atlas.options_scoping.reads.limits import BASELINE_ACQUIRE_PER_SOURCE
from policy_atlas.runtime.scoping_plan import (
    ASSESSMENT_PURPOSE,
    ScopingPlan,
    build_scoping_plan,
    compose_scoping,
)
from policy_atlas.runtime.task_agent_prompt import CountryGroupDraft
from policy_atlas.runtime.task_agent_scoping_prompt import (
    ScopingConstraintWire,
    ScopingPlanDraftWire,
    TaggedText,
)


def _plan(**overrides: object) -> ScopingPlan:
    values: dict[str, object] = {
        "title": "Youth employment options",
        "question": "What could reduce the number of young people not in work?",
        "intended_change": TaggedText(
            text="Reduce the number of young people not in work",
            origin="from_your_question",
        ),
        "target_unit": TaggedText(text="16 to 24 year olds", origin="your_call"),
        "outcomes": [TaggedText(text="the NEET rate", origin="assumed")],
    }
    values.update(overrides)
    return build_scoping_plan(ScopingPlanDraftWire.model_validate(values))


def _delta(plan: ScopingPlan, component: str) -> dict[str, Any]:
    return next(
        step.directive_delta
        for step in compose_scoping(plan).steps
        if step.component == component
    )


# --- the chain --------------------------------------------------------------


# --- acquire ----------------------------------------------------------------


def test_acquire_asks_each_source_for_its_target_and_runs_the_planned_queries() -> None:
    search = _delta(_plan(), "acquire")["search"]
    assert search["record_cap"] == BASELINE_ACQUIRE_PER_SOURCE
    assert search["planned_queries"] is True


def test_an_option_acquire_asks_each_source_for_150_documents() -> None:
    chain = compose_scoping(
        _plan(), ASSESSMENT_PURPOSE, {OPTION_ASSESSMENT_KEY: "an-option-assessment"}
    )
    acquire = next(step for step in chain.steps if step.component == "acquire")
    assert acquire.directive_delta["search"]["record_cap"] == 150


def test_the_acquire_directive_parses_under_the_search_grammar() -> None:
    context = _delta(_plan(), "acquire")
    depth, filters, guidance = parse_search_directive(context)
    assert depth == "rapid"
    assert guidance is None
    assert parse_record_cap(context) == BASELINE_ACQUIRE_PER_SOURCE
    assert filters is None


def test_a_record_cap_above_the_deepest_rung_is_refused() -> None:
    with pytest.raises(SearchDirectiveError, match="record_cap"):
        parse_search_directive({"search": {"depth": "rapid", "record_cap": 10_000}})


def test_an_absent_record_cap_leaves_the_depth_rung_alone() -> None:
    """Additive: today's Evidence search directives are unchanged."""
    assert parse_record_cap({"search": {"depth": "standard"}}) is None
    assert parse_search_directive({}) == ("rapid", None, None)


def test_an_evidence_restriction_lands_on_acquire_as_scope_constraints() -> None:
    plan = _plan(
        constraints=[
            ScopingConstraintWire(
                text="OECD evidence only",
                kind="evidence_restriction",
                origin="your_call",
                checked_at="retrieval",
                country_group=CountryGroupDraft(label="OECD members", countries=None),
            ),
            ScopingConstraintWire(
                text="since 2015",
                kind="evidence_restriction",
                origin="from_your_question",
                checked_at="retrieval",
                published_after="2015-01-01",
            ),
        ]
    )
    filters = _delta(plan, "acquire")["search"]["filters"]
    assert filters["shared"]["published_after"] == "2015-01-01"
    assert filters["overton"]["publisher_region"] == "OECD members"
    assert filters["openalex"]["author_affiliation_countries"]


def test_a_language_restriction_is_on_the_plan_and_not_in_the_search(  # C8
) -> None:
    plan = _plan(
        constraints=[
            ScopingConstraintWire(
                text="English-language only",
                kind="evidence_restriction",
                origin="from_your_question",
                checked_at="retrieval",
                languages=["English"],
            )
        ]
    )
    assert plan.constraints[0].languages == ["English"]
    assert "filters" not in _delta(plan, "acquire")["search"]


def test_a_boundary_never_reaches_the_search() -> None:
    """Requirements bite at the longlist, which this release does not run."""
    plan = _plan(
        constraints=[
            ScopingConstraintWire(
                text="only options a local authority can run",
                kind="boundary",
                origin="from_your_question",
                checked_at="longlist",
            )
        ]
    )
    assert "filters" not in _delta(plan, "acquire")["search"]


# --- screen -----------------------------------------------------------------


def test_screening_names_the_target_unit_and_where() -> None:
    criteria = _delta(_plan(), "screen_abstract")["screening"]["criteria"]
    assert len(criteria) == 1
    assert "16 to 24 year olds" in criteria[0]
    assert "United Kingdom" in criteria[0]


def test_a_source_origin_restriction_is_also_a_screening_criterion() -> None:
    plan = _plan(
        constraints=[
            ScopingConstraintWire(
                text="OECD evidence only",
                kind="evidence_restriction",
                origin="your_call",
                checked_at="retrieval",
                country_group=CountryGroupDraft(label="OECD members", countries=None),
            )
        ]
    )
    assert _delta(plan, "screen_abstract")["screening"]["criteria"][1] == "OECD evidence only"


def test_a_year_restriction_is_not_repeated_as_a_screening_criterion() -> None:
    """The search grammar already excluded them; re-judging would double-count."""
    plan = _plan(
        constraints=[
            ScopingConstraintWire(
                text="since 2015",
                kind="evidence_restriction",
                origin="from_your_question",
                checked_at="retrieval",
                published_after="2015-01-01",
            )
        ]
    )
    assert len(_delta(plan, "screen_abstract")["screening"]["criteria"]) == 1


def test_an_unknown_template_is_refused() -> None:
    with pytest.raises(SynthesisDirectiveError, match="template"):
        parse_synthesis_directive({"synthesis": {"template": "briefing"}}, grouping_group_ids=None)


def test_outside_template_mode_the_section_budget_still_caps_the_list() -> None:
    """The Evidence search meaning of ``section_budget`` is untouched."""
    with pytest.raises(SynthesisDirectiveError, match="1..2 items"):
        parse_synthesis_directive(
            {
                "synthesis": {
                    "section_budget": 2,
                    "sections": [
                        {"title": f"S{i}", "focus": "f"} for i in range(3)
                    ],
                }
            },
            grouping_group_ids=None,
        )

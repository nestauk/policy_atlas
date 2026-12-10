"""TaskAgent-turn and plan-draft contract.

`PlanDraft` mirrors the runtime `TaskPlan`
(`policy_atlas.runtime.task_plan`) field-by-field, but this package
never imports that module — the contract is standalone. The enum
vocabularies below (`BackendScope`, `SearchEffort`, `AnalysisDepth`,
`SteeringMode`, `GroupingFacet`, `ExtractProfile`,
`DiscretionaryComponent`) are copies of the runtime's string values, pinned
here independently; a guard test should keep the two from drifting.

Every field on `PlanDraft` except `steps`/`ready` may be `None`/absent while
the Task Agent conversation is still converging (spec § Task Agent turns) — never
trust an optional field as "finalised".
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .chat import AnswerPayloadOut
from .tasks import LatestRun

#: Search backend scope. Mirrors `task_plan.BackendScope`.
TASK_AGENT_MESSAGE_MAX = 10_000

BackendScope = Literal["academic_only", "grey_lit_only", "both"]

#: Acquisition effort rung. Mirrors `task_plan.SearchEffort`.
SearchEffort = Literal["rapid", "standard", "deep"]

#: Analysis component/budget rung. Mirrors `task_plan.AnalysisDepth`.
AnalysisDepth = Literal["landscape", "standard", "deep"]

#: Finding profile short name. Mirrors `task_plan.ExtractProfile`.
ExtractProfile = Literal["iof", "icf"]

#: Discretionary chain component. Mirrors `task_plan.DiscretionaryComponent`.
DiscretionaryComponent = Literal[
    "characterise",
    "screen_full",
    "select",
    "extract",
    "group",
]

#: Grouping facet. Mirrors `task_plan.GroupingFacet`.
GroupingFacet = Literal[
    "intervention",
    "outcome",
    "unit",
    "barrier_theme",
    "enabler_theme",
    "mechanism_theme",
]

#: Steering mode. Mirrors `task_plan.SteeringMode`.
SteeringMode = Literal["frequent", "moderate", "minimal", "unattended"]

# Mirrors ``sse.StageKey`` without importing it: the SSE module itself carries
# ``PlanDraft`` frames, so a direct import would make the standalone contract
# package circular.
PlanStageKey = Literal[
    "acquire",
    "screen",
    "classify",
    "appraise",
    "ingest",
    "characterise",
    "select",
    "extract",
    "group",
    "synthesise",
    "inherit",
    "suggest",
    "option_searches",
    "extract_interventions",
    "longlist",
    "longlist_status",
    "option_profile",
    "constrain",
    "theme",
    "shortlist",
    "baseline_search_plan",
    "first_read",
    "measures_ledger",
    "baseline_analysts",
    "baseline_write",
    "option_assessments",
    "assess_options",
    "scoping_report",
    "option_search_plan",
    "option_screen",
    "scheme_ledger",
    "option_map",
    "option_analysts",
    "option_claims",
    "page_write",
    "option_preferences",
    "toc_draft",
    "toc_read",
    "toc_item_searches",
    "toc_select",
    "toc_discover",
    "toc_merge",
    "toc_search_new",
    "toc_new_link_searches",
    "toc_judge",
    "toc_search_again",
    "toc_retry_searches",
    "toc_figures",
    "toc_choose",
    "toc_summarise",
    "toc_report",
]

#: Country-group membership provenance. Mirrors
#: `task_plan.CountryGroupAuthorship`.
CountryGroupAuthorship = Literal["pinned-table", "planner-proposed", "user-amended"]

#: What one Task Agent turn is. A `reply` plans; an `answer` answers from the
#: paused walk's evidence (or, once a longlist exists, the longlist's and its
#: option searches'); a `decision` records the option a gate turn chose; an
#: `action` records a longlist verb the user confirmed. Absent on
#: turns stored before turns recorded a kind, which are all replies.
TaskAgentTurnKind = Literal["reply", "answer", "decision", "action"]

#: The longlist verbs a confirmed turn applies.
LonglistVerb = Literal["add", "exclude", "include_again", "assess"]


class CountryGroupDraft(BaseModel):
    """Draft mirror of the runtime `CountryGroup`.

    Args:
        label: Pinned Tier-1 label, or a user/task_agent label for an explicit
            Tier-2 country list. `None` while undecided.
        countries: Explicit ISO-3166 alpha-2 country list for Tier-2 groups.
        authorship: Provenance of the group membership, when settled.
    """

    label: str | None = None
    countries: list[str] | None = None
    authorship: CountryGroupAuthorship | None = None


class ScopeConstraintsDraft(BaseModel):
    """Draft mirror of the runtime `ScopeConstraints`.

    Args:
        published_after: Optional lower publication-date bound (`YYYY-MM-DD`).
        published_before: Optional upper publication-date bound (`YYYY-MM-DD`).
        publisher_country: Optional Overton publisher-country filter.
        author_affiliation_countries: Optional OpenAlex author-affiliation
            country filter (2-letter alpha codes).
        country_group: Optional named group applied to both search backends.
        publisher_source: Optional Overton source-collection filter; the only
            supported value is `apo` (Australian Policy Online).
    """

    published_after: str | None = None
    published_before: str | None = None
    publisher_country: str | None = None
    publisher_source: Literal["apo"] | None = None
    author_affiliation_countries: list[str] | None = None
    country_group: CountryGroupDraft | None = None


class PlanStep(BaseModel):
    """One user-visible step in the composed chain, for progress display.

    Args:
        label: Short user-visible step label (presentation; may change).
        blurb: Longer user-visible step description (presentation; may
            change).
        stage: Composed-chain stage name the step corresponds to.
        row: The card row the step belongs to (task 058, N17). Steps that
            share a row key render as one row, with the row's label; the
            client groups by this key and decides nothing about rows.
    """

    label: str
    blurb: str
    stage: PlanStageKey
    row: str


class PlanDraft(BaseModel):
    """Draft or approved task plan, as surfaced to the client.

    Mirrors the runtime `TaskPlan` field-by-field. Every field
    except `steps`/`ready` may be `None`/absent while drafting.

    Args:
        title: Short user-visible title for the run.
        question: Refined evidence question.
        scoping_notes: User-expressed scoping notes.
        screening_criteria: Visible inclusion/exclusion criteria for screening.
        backend_scope: Search backend scope.
        scope_constraints: Optional recency and publisher-geography constraints.
        search_effort: Acquisition effort rung.
        analysis_depth: Analysis component and budget rung.
        components: Discretionary plan components only.
        component_rationale: Visible intent-fit rationale keyed by
            discretionary component.
        grouping_facets: Optional grouping facets, valid only when `group`
            runs.
        extract_profiles: Optional finding profile short names, valid only
            when `extract` runs.
        steering_mode: Steering mode for the run.
        assumptions: Visible assumptions and open guesses.
        expected_artefact_shape: Deterministic forecast derived from components.
        time_band: Deterministic wall-clock band derived from the two axes.
        section_budget: Optional future synthesis cap for ordinary sections.
        steps: The composed chain, presentation-labelled, in execution order.
        ready: Whether the draft has validated fail-closed into an
            executable plan.
    """

    title: str | None = None
    question: str | None = None
    scoping_notes: list[str] | None = None
    screening_criteria: list[str] | None = None
    backend_scope: BackendScope | None = None
    scope_constraints: ScopeConstraintsDraft | None = None
    search_effort: SearchEffort | None = None
    analysis_depth: AnalysisDepth | None = None
    components: list[DiscretionaryComponent] | None = None
    component_rationale: dict[str, str] | None = None
    grouping_facets: list[GroupingFacet] | None = None
    extract_profiles: list[ExtractProfile] | None = None
    steering_mode: SteeringMode | None = None
    assumptions: list[str] | None = None
    expected_artefact_shape: str | None = None
    time_band: str | None = None
    section_budget: int | None = Field(default=None, ge=2, le=8)
    steps: list[PlanStep] = Field(default_factory=list)
    ready: bool = False


# --- Options scoping --------------------------------------------
#
# The second plan shape. It mirrors the runtime `ScopingPlan` field-by-field
# the way `PlanDraft` mirrors `TaskPlan`, and — like it — this package imports
# no runtime module: the vocabularies below are independent copies pinned by a
# guard test.

#: Where a scoping plan field came from. Mirrors `scoping_plan.Origin`.
Origin = Literal["from_your_question", "assumed", "your_call"]

#: What a constraint is about. Mirrors `scoping_plan.ConstraintKind`. A
#: `boundary` is what the screen calls a requirement.
ConstraintKind = Literal["boundary", "consideration", "preference", "evidence_restriction"]

#: The line a consideration speaks of. Mirrors `scoping_plan.ConsiderationAspect`.
ConsiderationAspect = Literal[
    "cost",
    "time_to_set_up",
    "time_to_effect",
    "workforce",
    "who_decides",
    "dependencies",
    "coordination",
    "delivery_complexity",
    "potential_impact",
    "transferability",
]

#: When a constraint bites. Mirrors `scoping_plan.CheckedAt`.
CheckedAt = Literal["longlist", "assessment", "retrieval"]

#: How far the shortlist may reach beyond options tried elsewhere.
#: Mirrors `scoping_plan.RiskAppetite`.
ScopingRiskAppetite = Literal["tried_only", "mostly_tried", "open_to_untested"]

#: One entry's kind in Your context. Mirrors `scoping_plan.YourContextEntry`.
YourContextType = Literal["present_fact", "commitment"]

#: A code-minted default constraint's marker. Mirrors `scoping_plan.DefaultPreference`.
DefaultPreference = Literal["transferability"]


class TaggedOut(BaseModel):
    """One scoping plan field with the origin tag the user sees.

    Args:
        text: The field's content, in plain words.
        origin: Where it came from.
    """

    text: str
    origin: Origin


class ScopingConstraintOut(BaseModel):
    """One typed constraint or preference on a scoping plan.

    Args:
        text: The user's ask.
        kind: What the constraint is about.
        origin: Where it came from.
        checked_at: When it bites; fixed by `kind`.
        aspect: The line a consideration speaks of; required on a
            consideration, `null` on every other kind.
        hard: True on a consideration that states a limit; false on every
            other kind.
        country_group: Source-origin restriction, when there is one.
        published_after: ISO date floor, when there is one.
        published_before: ISO date ceiling, when there is one.
        languages: Language names. Stored and shown as not yet applied at
            retrieval — the search grammar has no language filter.
        setting: True on a boundary naming the delivery setting the
            options must be delivered through; the longlist search carries it.
        default: `transferability` on the default transferability preference
            every scoping plan carries (checked at assessment, assumed, follows
            Where until edited); `null` on a constraint the user asked for.
            Omitting the default from a patch removes it.
    """

    text: str
    kind: ConstraintKind
    origin: Origin
    checked_at: CheckedAt
    aspect: ConsiderationAspect | None = None
    hard: bool = False
    country_group: CountryGroupDraft | None = None
    published_after: str | None = None
    published_before: str | None = None
    languages: list[str] | None = None
    setting: bool = False
    default: DefaultPreference | None = None


class YourContextOut(BaseModel):
    """One entry of the user's own context, verbatim.

    Args:
        text: The user's words, exactly as written.
        type: Something true now, or something they plan or promise.
        turn_index: The Task Agent turn the entry came from.
        test_as_condition: Whether they asked for it to be tested.
    """

    text: str
    type: YourContextType
    turn_index: int
    test_as_condition: bool = False


class OptionDesignOut(BaseModel):
    """A specified design Policy Atlas proposed back from an option's words.

    Args:
        name: A short option name.
        description: One sentence: what is done, by whom, for whom.
        design_features: The features that define the option.
        outcomes_served: Which of the plan's outcomes the option is for.
        assumed: The features Policy Atlas supplied rather than the user
            stated; shown as assumed.
        version: The design's version.
    """

    name: str
    description: str
    design_features: list[str]
    outcomes_served: list[str] = Field(default_factory=list)
    assumed: list[str] = Field(default_factory=list)
    version: int = 1


class YourOptionOut(BaseModel):
    """One option the user already has in mind.

    Args:
        text: The user's words, verbatim.
        design: The proposed design; `null` until proposed.
        turn_index: The Task Agent turn it came from; `null` on a draft not
            yet approved.
    """

    text: str
    design: OptionDesignOut | None = None
    turn_index: int | None = None


class YourOptionIn(BaseModel):
    """One option in a scoping plan edit: the user's words only.

    Args:
        text: The user's words, verbatim. Unchanged words keep their design;
            new or changed words get a design proposed back.
    """

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=TASK_AGENT_MESSAGE_MAX)


class ScopingSteerPointDefaultOut(BaseModel):
    """One standing instruction on a scoping plan.

    Args:
        steer_point: The check-in point the rule covers.
        action: `proceed_flag` — the only value; unattended records the gate and continues.
    """

    steer_point: str
    action: Literal["proceed_flag"]


class BaselineConfirmedOut(BaseModel):
    """The record that a plan version was confirmed against a baseline.

    Args:
        artefact_id: The baseline artefact the user read.
        plan_version: The plan version they confirmed.
    """

    artefact_id: uuid.UUID
    plan_version: int


class TocPlanDraft(BaseModel):
    """Draft or approved theory-of-change plan, as surfaced to the client (task 054).

    Mirrors the runtime `TocPlan`. Every field except `ready` may be absent
    while drafting.

    Args:
        title: Short user-visible name for the task.
        question: The user's ask.
        entry_point: `outcome_first`, `intervention_first` or `existing_theory`.
        intended_change: The impact, in measurable words.
        target_population: Who the change is for.
        intervention: What would be done.
        dosage: How much of the intervention each beneficiary gets.
        existing_theory_text: The user's own theory, verbatim.
        where: The place the theory is for.
        time_horizon: When the impact is expected.
        context: What the user said about the setting.
        published_after: The evidence searched starts at this date (`YYYY-MM-DD`);
            `None` means any year.
        published_before: The evidence searched ends at this date, or `None`.
        assumptions: Every guess the plan is making.
        ready: Whether the draft has validated into an executable plan.
    """

    title: str | None = None
    question: str | None = None
    entry_point: Literal["outcome_first", "intervention_first", "existing_theory"] | None = None
    intended_change: str | None = None
    target_population: str | None = None
    intervention: str | None = None
    dosage: str | None = None
    existing_theory_text: str | None = None
    #: The user's uploaded diagram behind the existing theory.
    upload_id: uuid.UUID | None = None
    where: str | None = None
    time_horizon: str | None = None
    context: str | None = None
    published_after: str | None = None
    published_before: str | None = None
    assumptions: list[str] = Field(default_factory=list)
    ready: bool = False


class ScopingPlanDraft(BaseModel):
    """Draft or approved options-scoping plan, as surfaced to the client.

    Mirrors the runtime `ScopingPlan` field-by-field. Every field except
    `steps`/`ready` may be `None`/absent while drafting.

    Args:
        title: Short user-visible name for the task.
        question: The user's ask.
        intended_change: What we are trying to change.
        target_unit: Who or what should change.
        where: The jurisdiction the policy would apply to.
        outcomes: The outcomes evidence is read against.
        constraints: Typed constraints and preferences, including the default
            transferability preference (marked by `default`).
        your_context: The user's own situation, verbatim.
        your_options: Options the user already has in mind, each with its
            proposed design.
        entry_branch: `explore` is the only branch in this release.
        linked_task_ids: The tasks this plan starts from.
        steering_mode: Check-in cadence for the run.
        steer_point_defaults: Standing instructions.
        assumptions: Every guess the plan is making.
        steps: The three display steps, in order.
        time_band: The coarse compute band for the baseline.
        baseline_confirmed: The confirm-baseline record, once written.
        risk_appetite: How far the shortlist may reach beyond options tried
            elsewhere (task 055); set on every approved plan.
        ready: Whether the draft has validated into an executable plan.
    """

    title: str | None = None
    question: str | None = None
    intended_change: TaggedOut | None = None
    target_unit: TaggedOut | None = None
    where: TaggedOut | None = None
    outcomes: list[TaggedOut] | None = None
    constraints: list[ScopingConstraintOut] | None = None
    your_context: list[YourContextOut] | None = None
    your_options: list[YourOptionOut] | None = None
    entry_branch: Literal["explore"] | None = None
    linked_task_ids: list[uuid.UUID] | None = None
    steering_mode: SteeringMode | None = None
    steer_point_defaults: list[ScopingSteerPointDefaultOut] | None = None
    assumptions: list[str] | None = None
    steps: list[PlanStep] = Field(default_factory=list)
    time_band: str | None = None
    baseline_confirmed: BaselineConfirmedOut | None = None
    risk_appetite: ScopingRiskAppetite | None = None
    ready: bool = False

    @model_validator(mode="before")
    @classmethod
    def steps_are_the_codes(cls, data: Any) -> Any:
        """Replace stored steps with today's copy, as ``ScopingPlan`` does.

        2026-11-09: a chat turn stored before task 058 carried a draft whose
        steps had no ``row``, and loading the Agent tab's history failed (500).
        """
        # ponytail: lazy import, the runtime module imports this one.
        from policy_atlas.runtime.scoping_plan import with_current_steps

        return with_current_steps(data)


class TocPlanPatch(BaseModel):
    """Typed replace-field edits for a theory-of-change plan (task 054).

    Omitted fields stay as they are; an empty string clears an optional field.
    Allowed only until the draft is on the canvas (S7). `published_after` and
    `published_before` (`YYYY-MM-DD`) set the years of evidence searched; an
    empty `published_after` means any year.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    intended_change: str | None = Field(default=None, max_length=300)
    target_population: str | None = Field(default=None, max_length=300)
    intervention: str | None = Field(default=None, max_length=300)
    dosage: str | None = Field(default=None, max_length=300)
    where: str | None = Field(default=None, max_length=120)
    time_horizon: str | None = Field(default=None, max_length=120)
    context: str | None = Field(default=None, max_length=2000)
    published_after: str | None = None
    published_before: str | None = None


class ScopingPlanPatch(BaseModel):
    """Typed replace-field edits for a scoping plan.

    Omitted fields stay as they are; a supplied field replaces its counterpart
    outright. The merged result must still be a valid executable scoping plan.

    Args:
        intended_change: Replacement intended change.
        target_unit: Replacement target unit.
        where: Replacement jurisdiction.
        outcomes: Replacement outcome list.
        constraints: Replacement constraint list. Omitting the default
            transferability preference removes it for good.
        your_context: Replacement Your context list.
        your_options: Replacement options list, by the user's words.
        steering_mode: Replacement check-in cadence.
        steer_point_defaults: Replacement standing instructions.
        assumptions: Replacement assumptions.
        risk_appetite: Replacement risk appetite (task 055). The longlist
            does not read it, so a patch carrying only this field never makes
            the longlist out of date.
    """

    model_config = ConfigDict(extra="forbid")

    intended_change: TaggedOut | None = None
    target_unit: TaggedOut | None = None
    where: TaggedOut | None = None
    outcomes: list[TaggedOut] | None = None
    constraints: list[ScopingConstraintOut] | None = None
    your_context: list[YourContextOut] | None = None
    your_options: list[YourOptionIn] | None = None
    steering_mode: SteeringMode | None = None
    steer_point_defaults: list[ScopingSteerPointDefaultOut] | None = None
    assumptions: list[str] | None = None
    risk_appetite: ScopingRiskAppetite | None = None


class ConfirmBaselineIn(BaseModel):
    """Inbound body for `POST /api/v1/tasks/{id}/plan/confirm-baseline`.

    Args:
        artefact_id: The baseline artefact the user read.
        plan_version: The plan version they are confirming.
    """

    model_config = ConfigDict(extra="forbid")

    artefact_id: uuid.UUID
    plan_version: int = Field(ge=1)


class TaskAgentTurnCreate(BaseModel):
    """Inbound body for `POST /api/v1/tasks/{id}/task-agent-turns`.

    Args:
        message: The user's chat message for this task_agent turn.
        client_turn_id: Caller-minted UUID making double-submit idempotent —
            resubmitting the same `client_turn_id` returns the same turn
            rather than re-running the task_agent.
    """

    model_config = ConfigDict(extra="forbid")

    # Turns are durable and every prior message re-enters each task_agent call
    # (rehydration), so an unbounded message inflates storage AND every future
    # turn's prompt forever (security review).
    message: str = Field(min_length=1, max_length=TASK_AGENT_MESSAGE_MAX)
    client_turn_id: uuid.UUID


class PartOptionOut(BaseModel):
    """One selectable option on a sequential task_agent part.

    Args:
        id: Stable option identifier within the part.
        label: Short user-visible option label.
        sub: Optional outcome and time-band sub-label.
        primary: Whether this is the single recommended option.
        reason: Optional explanation for the recommendation.
    """

    id: str
    label: str
    sub: str | None = None
    primary: bool
    reason: str | None = None


class PartChipOut(BaseModel):
    """One typed, editable chip attached to a task_agent part.

    Args:
        label: Short user-visible chip label.
        kind: Editor type for the chip value.
        value: Machine-readable value consumed by that editor.
    """

    label: str
    kind: Literal["text", "date_range", "country_list"]
    value: str


class PartProposalOut(BaseModel):
    """One structured proposal in the sequential task_agent conversation.

    Args:
        id: The proposed task_agent part.
        step_label: User-visible position and context for the proposal.
        title: Plain-language proposal heading.
        body: Optional supporting explanation.
        chips: Optional typed scope chips.
        options: The available response options.
    """

    id: str
    step_label: str
    title: str
    body: str | None = None
    chips: list[PartChipOut] | None = None
    options: list[PartOptionOut]


class TurnDecisionOut(BaseModel):
    """The recorded decision a gate turn resolved a paused walk with.

    Args:
        option_id: The check-in option the user chose.
        label: That option's user-visible label, as offered.
        check_in_id: The check-in the decision answered.
        capability_run_id: The walk the check-in belongs to.
        plan_version: The plan version the decision was taken against.
        opened_run: The longlist walk "Confirm plan and build longlist" opened,
            when this decision opened one. Absent on every other decision.
    """

    option_id: str
    label: str
    check_in_id: uuid.UUID
    capability_run_id: uuid.UUID
    plan_version: int
    opened_run: LatestRun | None = None


class TurnActionOut(BaseModel):
    """The longlist verb a Task Agent turn applied, once the user confirmed it.

    Args:
        verb: ``add``, ``exclude``, ``include_again`` or ``assess``.
        option_id: The option the verb applied to (the new option, for
            ``add``); absent for ``assess``, which covers the shortlist.
        label: That option's name; for ``assess``, the action's title.
        capability_run_id: The walk the verb opened, so the thread can follow
            it: ``add``'s option search (a walk with no parent), or
            ``assess``'s assessment. Absent for the other verbs.
    """

    verb: LonglistVerb
    option_id: uuid.UUID | None = None
    label: str
    capability_run_id: uuid.UUID | None = None


class CitedSourceOut(BaseModel):
    """One source a Task Agent line cites with ``[n]`` (task 054: the sense check).

    Args:
        n: The marker's number.
        title: The document's title.
        url: Where to read it, when known.
        year: Its publication year, when known.
        quote: The passage that supports the line, checked against the document.
    """

    n: int
    title: str
    url: str | None = None
    year: str | None = None
    quote: str


class TaskAgentTurnOut(BaseModel):
    """Response body for one task_agent turn.

    A turn is one of four things, named by ``kind``: a planning ``reply``, a
    grounded ``answer`` from the paused walk's evidence (or the longlist's), a
    recorded ``decision`` at a gate, or an applied longlist ``action`` (task
    045). They are additive optional fields rather than a discriminated union,
    so every existing reader keeps working and a turn stored before task 044
    stays valid with ``kind`` absent.

    Args:
        reply: The task_agent's conversational reply for this turn.
        plan: The full current draft plan.
        question: The planner's clarifying question, when this turn asks one
            (task 058, N10); the ``suggestions`` answer it. Null otherwise.
        suggestions: The task_agent's suggested answers to its clarifying
            question, rendered as tappable quick replies. Empty when none.
        part: Structured sequential-task_agent proposal, when this turn carries one.
        conversation_id: Task Agent conversation that produced this turn.
        capability: The owning task's capability, when known. Absent on turns
            stored before task 044.
        scoping_plan: The full current scoping draft, on an options-scoping
            turn. `plan` is null for those turns, and this is null for
            Evidence search turns.
        toc_plan: The full current theory-of-change draft, on a theory-of-change
            turn (task 054).
        kind: What this turn is. Absent on turns stored before task 044,
            which are all replies.
        answer: The cited answer, on an `answer` turn.
        decision: The recorded gate decision, on a `decision` turn.
        action: The applied longlist verb, on an `action` turn.
        sources: The sources the reply's `[n]` markers cite, on a theory-of-change
            turn whose sense check found evaluations (task 054).
    """

    reply: str
    plan: PlanDraft | None = None
    question: str | None = None
    suggestions: list[str] = Field(default_factory=list)
    part: PartProposalOut | None = None
    conversation_id: uuid.UUID | None = None
    capability: str | None = None
    scoping_plan: ScopingPlanDraft | None = None
    toc_plan: TocPlanDraft | None = None
    kind: TaskAgentTurnKind | None = None
    answer: AnswerPayloadOut | None = None
    decision: TurnDecisionOut | None = None
    action: TurnActionOut | None = None
    sources: list[CitedSourceOut] = Field(default_factory=list)


class TaskAgentProgressEvent(BaseModel):
    """What the planner is doing now, sent before its reply starts (task 058, N9).

    Args:
        label: The user-facing activity line, such as "Drafting the plan".
    """

    type: Literal["progress"] = "progress"
    label: str


class TaskAgentDeltaEvent(BaseModel):
    """One new piece of the planner's reply; the pieces joined are the reply.

    Args:
        text: The next piece of reply text.
    """

    type: Literal["delta"] = "delta"
    text: str


class TaskAgentCompletedEvent(BaseModel):
    """The one successful last event: the finished, stored turn.

    Args:
        turn: The turn exactly as a read of it returns it.
    """

    type: Literal["completed"] = "completed"
    turn: TaskAgentTurnOut


class TaskAgentFailedEventError(BaseModel):
    """Failure details that are safe to show the caller.

    Args:
        code: A stable error code (``task_agent_turn_failed``, or a conflict
            or capacity code such as ``run_active``).
        message: A short plain explanation.
    """

    code: str
    message: str


class TaskAgentFailedEvent(BaseModel):
    """The one failed last event, sent after the response has started.

    Args:
        error: What went wrong, in public-safe terms.
        turn_index: The failed turn's place in the conversation; the stored
            row is marked failed and may be retried with the same client turn id.
    """

    type: Literal["failed"] = "failed"
    error: TaskAgentFailedEventError
    turn_index: int


#: One NDJSON line of ``POST /tasks/{id}/task-agent-turns``:
#: progress and delta lines, then exactly one completed or failed line.
TaskAgentStreamEvent = Annotated[
    TaskAgentProgressEvent | TaskAgentDeltaEvent | TaskAgentCompletedEvent | TaskAgentFailedEvent,
    Field(discriminator="type"),
]


class TaskAgentTranscriptTurnOut(BaseModel):
    """One durable task_agent-transcript turn shown in chronological order.

    Args:
        turn_index: Monotonic per-task conversation coordinate.
        conversation_id: Owning task_agent conversation, absent only on legacy rows.
        client_turn_id: The caller's idempotency key for this turn — returned
            so a reloaded client can retry its own incomplete latest turn.
        user_message: Submitted user message.
        reply: Task Agent reply, absent until a pending turn completes.
        question: The planner's clarifying question, read back off the stored
            turn (task 058, N10). Null when the turn asked none.
        suggestions: Task Agent quick-reply suggestions, if the turn completed.
        part: Structured sequential-task_agent proposal, absent for legacy turns.
        capability: The owning task's capability, absent on legacy turns.
        status: Durable execution state for this turn.
        created_at: Receipt timestamp, retained as display metadata.
        completed_at: Terminal timestamp, absent while still pending.
        kind: What this turn is. Absent on turns stored before task 044,
            which are all replies.
        answer: The cited answer, on an `answer` turn.
        decision: The recorded gate decision, on a `decision` turn.
        action: The applied longlist verb, on an `action` turn.
        sources: The sources the reply's `[n]` markers cite, on a theory-of-change
            turn whose sense check found evaluations (task 054).
    """

    turn_index: int
    conversation_id: uuid.UUID | None = None
    client_turn_id: uuid.UUID
    user_message: str
    reply: str | None
    question: str | None = None
    suggestions: list[str] = Field(default_factory=list)
    part: PartProposalOut | None = None
    capability: str | None = None
    status: Literal["pending", "completed", "failed"]
    created_at: datetime
    completed_at: datetime | None
    kind: TaskAgentTurnKind | None = None
    answer: AnswerPayloadOut | None = None
    decision: TurnDecisionOut | None = None
    action: TurnActionOut | None = None
    sources: list[CitedSourceOut] = Field(default_factory=list)


class PlanOut(BaseModel):
    """Response body for `GET`/`PATCH /api/v1/tasks/{id}/plan`.

    Args:
        plan: The current Evidence search plan, or null on a scoping task.
        scoping: The current options-scoping plan, or null on an Evidence
            search task.
        toc: The current theory-of-change plan (task 054), or null.
        capability: Which of the two the task is, so a reader never has to
            infer it from which field is null.
        version: Plan row version.
        status: Plan status (e.g. `draft`, `approved`).
        opened_run: The walk a plan write opened: the longlist walk
            `POST .../plan/confirm-baseline` opened, or the shortlist walk a
            `PATCH .../plan` that changed the risk appetite opened (task 055).
            Null on every other plan read, and when the opener was refused.
    """

    plan: PlanDraft | None = None
    scoping: ScopingPlanDraft | None = None
    toc: TocPlanDraft | None = None
    capability: str = "evidence_search"
    version: int
    status: str
    opened_run: LatestRun | None = None


class PlanPatchIn(BaseModel):
    """Inbound body for `PATCH /api/v1/tasks/{id}/plan`.

    Omitted fields stay as they are. An empty string on a date or geography
    field clears that constraint. The merged result must still be a valid
    executable plan.

    Args:
        question: Replacement evidence question.
        backend_scope: Search backend scope.
        search_effort: Acquisition effort rung.
        analysis_depth: Analysis component and budget rung.
        steering_mode: Check-in cadence for the run.
        screening_criteria: Replacement inclusion/exclusion criteria.
        published_after: Lower publication-date bound (`YYYY-MM-DD`), or
            empty to clear.
        published_before: Upper publication-date bound (`YYYY-MM-DD`), or
            empty to clear.
        geography: Country, ISO code, or pinned group label, or empty to
            clear geography filters.
        scoping: Options-scoping edits. Mutually exclusive with every field
            above: an Evidence search field on a scoping task, or `scoping` on
            an Evidence search task, is a 422.
        toc: Theory-of-change edits (task 054), the same way: only on a
            theory-of-change task, and alone.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: str | None = Field(default=None, min_length=1)
    backend_scope: BackendScope | None = None
    search_effort: SearchEffort | None = None
    analysis_depth: AnalysisDepth | None = None
    steering_mode: SteeringMode | None = None
    screening_criteria: list[str] | None = None
    published_after: str | None = None
    published_before: str | None = None
    geography: str | None = None
    scoping: ScopingPlanPatch | None = None
    toc: TocPlanPatch | None = None

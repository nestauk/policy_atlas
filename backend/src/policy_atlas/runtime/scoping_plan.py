"""The options-scoping plan model and its deterministic chain composer.

The second plan payload shape in the same ``plan`` table (task 044, D1). It is
validated and composed exclusively through
:mod:`policy_atlas.runtime.capability_registry`, so no reader ever guesses
which of the two models a stored payload belongs to (C9).

Where the Evidence search plan is a set of rungs the user turns, the scoping
plan is a *description of the problem*: what we are trying to change, who or
what should change, where, and against which outcomes — each tagged with where
it came from, so a thin-context plan stays honest (a guess shown as a guess is
a fine plan; a guess shown as a fact is not).

The chain it compiles to is chosen by the intent record's ``purpose`` (task
045, ADR 0039 decision 2) and is otherwise fixed:

- ``baseline`` (or no purpose): :data:`BASELINE_CHAIN`, from the search plan
  through the first read of every document, the measures ledger and the five
  working papers to the one writer;
- ``longlist``: ``inherit → suggest → acquire → screen_abstract → classify →
  appraise → extract_interventions → longlist → option_profile → constrain →
  theme`` — the
  option searches are dispatched and joined (before ``screen_abstract``) by
  the runner, not by a component (task 046, ADR 0040 decision 1);
- ``targeted``: an option search a longlist walk dispatched carries
  ``acquire_only: true`` in its intent record's context and runs ``acquire``
  alone; the verb *add*'s parentless search runs ``acquire →
  screen_abstract → classify → appraise → extract_interventions``.

No longlist or targeted chain ingests full text (task 046, R13): task 3 fetches
it for shortlisted options.

The shortlist is described in :data:`SCOPING_STEPS` and not composed.

This module deliberately does **not** import the capability registry (the
registry imports the plan models, so the dependency runs one way only). The
scoping steer-point names are therefore pinned here as a literal frozenset, in
the way ``task_plan.STEER_POINTS`` is; a guard test asserts the two agree with
the registry's ``options_scoping`` entry.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self, get_args

import structlog
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from policy_atlas.api.contract.task_agent import PlanStep
from policy_atlas.core import tracing
from policy_atlas.core.embeddings import NO_EMBEDDING_KEY
from policy_atlas.evidence_search.assess.screen import (
    ScreenDirectiveError,
    _compose_screen_intent,
)
from policy_atlas.evidence_search.sourcing.country_filters import TIER1_GROUPS
from policy_atlas.options_scoping.assess.limits import OPTION_DOCUMENT_LIMIT
from policy_atlas.options_scoping.assess.store import OPTION_ASSESSMENT_KEY, REPORT_ONLY_KEY
from policy_atlas.options_scoping.design import OptionDesign
from policy_atlas.options_scoping.longlist_intent import (
    compile_longlist_intent,
    longlist_screening_criteria,
)
from policy_atlas.options_scoping.reads.limits import BASELINE_ACQUIRE_PER_SOURCE
from policy_atlas.options_scoping.suggest.suggest_prompt import (
    SUGGEST_BOUND as _PROMPT_SUGGEST_BOUND,
)
from policy_atlas.runtime.task_agent_scoping_prompt import (
    ScopingConstraintWire,
    ScopingPlanDraftWire,
    TaggedText,
)
from policy_atlas.runtime.task_plan import (
    ComponentStep,
    ComposedChain,
    CountryGroup,
    ScopeConstraints,
    SteeringMode,
    _require_clean_string,
)

if TYPE_CHECKING:
    from policy_atlas.runtime.agent_backend import AgentBackend

log = structlog.get_logger()

#: Where one plan field came from. Shown to the user beside the field.
Origin = Literal["from_your_question", "assumed", "your_call"]

#: What a constraint sentence is *about*: what the option is or
#: must not be (``boundary``; the screen calls it a requirement), what the
#: adopter has or lacks, who can act or how far evidence from elsewhere applies
#: (``consideration``; it never excludes an option), what the option achieves
#: (``preference``), or where evidence may come from.
ConstraintKind = Literal["boundary", "consideration", "preference", "evidence_restriction"]

#: When a constraint bites. Fixed by the kind, never chosen independently.
CheckedAt = Literal["longlist", "assessment", "retrieval"]

#: kind → the one stage it is checked at. A constraint
#: typed one way and checked at another silently changes what the run excludes,
#: so the pairing is validated rather than trusted. A consideration is checked
#: at assessment, with no stage of its own.
CHECKED_AT_BY_KIND: dict[ConstraintKind, CheckedAt] = {
    "boundary": "longlist",
    "consideration": "assessment",
    "preference": "assessment",
    "evidence_restriction": "retrieval",
}

#: The lines of an option's profile, in the order they are shown
#: (``potential_impact`` last). A consideration's ``aspect`` names one of them, or
#: ``transferability``.
ProfileLineKey = Literal[
    "cost",
    "time_to_set_up",
    "time_to_effect",
    "workforce",
    "who_decides",
    "dependencies",
    "coordination",
    "delivery_complexity",
    "potential_impact",
]
PROFILE_LINE_KEYS: tuple[str, ...] = get_args(ProfileLineKey)

#: The line a consideration speaks of: one of :data:`PROFILE_LINE_KEYS`, or
#: ``transferability``.
ConsiderationAspect = Literal[ProfileLineKey, "transferability"]

#: How far the shortlist may reach beyond options already tried elsewhere
#: (S3). It sets the mix of tested and untested places,
#: never an order. ``api.contract.task_agent.ScopingRiskAppetite`` mirrors it.
RiskAppetite = Literal["tried_only", "mostly_tried", "open_to_untested"]

#: The plan's appetite when the user has not chosen one: the middle.
DEFAULT_RISK_APPETITE: RiskAppetite = "mostly_tried"

#: The three answers in the words the user sees. The frontend
#: holds the same words once in ``planVocabulary.ts``.
RISK_APPETITE_LABELS: dict[str, str] = {
    "tried_only": "Cautious: only options that have been evaluated somewhere",
    "mostly_tried": "Balanced: mostly evaluated, plus one or two not yet evaluated",
    "open_to_untested": "Ambitious: the biggest ideas, even those never implemented",
}

#: The scoping steering lattice's point names. Pinned here, not imported from
#: the registry, which imports this module.
SCOPING_STEER_POINTS: frozenset[str] = frozenset({"baseline_confirm"})

#: The one steer point this slice's chain carries.
BASELINE_CONFIRM = "baseline_confirm"

#: The baseline step the check-in pauses after: the writer.
BASELINE_GATE_STEP = "baseline_write"

#: The broad search's per-backend acquisition target (a compile constant).
#: The number was chosen after measurement.
LONGLIST_ACQUISITION_TARGET = 50

#: One option search's per-backend acquisition target.
OPTION_SEARCH_TARGET = 10

#: At most this many option searches per longlist walk: the user's own
#: options and the report-derived ones always run, suggestions fill the rest.
OPTION_SEARCH_CAP = 15

#: How many option searches run at once (the cross-walk bound's width).
#: Each child walk holds one database connection, so the width is part of
#: the connection budget.
OPTION_SEARCH_WIDTH = 10

#: The suggest step proposes at most this many options, within the cap.
#: The prompt module's constant is the value; re-exported here beside the
#: other compile constants.
SUGGEST_BOUND = _PROMPT_SUGGEST_BOUND

#: The coarse band the plan document shows; never a promise of a number.
BASELINE_TIME_BAND = "A few minutes · then a check-in"

#: The default jurisdiction, tagged ``assumed`` so the user is asked to check it.
DEFAULT_WHERE_TEXT = "United Kingdom"

#: The marker of a code-minted default constraint. One value
#: in this slice: the transferability preference every scoping plan carries.
DefaultPreference = Literal["transferability"]

#: The default transferability preference's marker.
TRANSFERABILITY_DEFAULT: DefaultPreference = "transferability"


def default_transferability_text(where_text: str) -> str:
    """Return the default preference's text for a Where (D22).

    Args:
        where_text: The plan's Where.

    Returns:
        "Transferable to <Where>".
    """
    return f"Transferable to {where_text}"

def scoping_scope_context(context: Mapping[str, Any]) -> dict[str, Any]:
    """Return an options-scoping intent record's context, with embedding off.

    No scope of an options-scoping task writes a vector: its documents are
    read as numbered lines by the analysts and by chat, never by passage
    search. Every scope the capability opens takes its context from here.

    Args:
        context: The record's own context keys.

    Returns:
        The context with ``no_embedding`` set.
    """
    return {**context, NO_EMBEDDING_KEY: True}


#: The intent-record purposes that select a chain. ``variant`` (admitted by
#: ``ck_scope_purpose``) is task 3's and composes nothing yet.
BASELINE_PURPOSE = "baseline"
LONGLIST_PURPOSE = "longlist"
TARGETED_PURPOSE = "targeted"
#: A shortlist walk: the one ``shortlist`` step, opened by a risk-appetite
#: change or by Suggest more.
SHORTLIST_PURPOSE = "shortlist"
#: An assessment run and each of its option walks: the parent's record lists
#: its assessment rows, an option walk's names its one row.
ASSESSMENT_PURPOSE = "assessment"

#: The baseline walk's chain. Every step is spine: a failure fails the walk.
#: The search runs the planned queries; ``first_read`` reads every document that
#: passed the screen, up to ``BASELINE_READ_LIMIT``.
BASELINE_CHAIN: tuple[str, ...] = (
    "baseline_search_plan",
    "acquire",
    "screen_abstract",
    "classify",
    "appraise",
    "ingest_full_text",
    "first_read",
    "measures_ledger",
    "baseline_analysts",
    "baseline_write",
)

#: The longlist walk's chain, with each step's spine flag. ``inherit``,
#: ``suggest`` and ``theme`` degrade the walk
#: when they fail; every other step fails it. ``option_profile`` runs between
#: ``longlist`` and ``constrain``: ``longlist`` makes the list,
#: ``option_profile`` writes what is said about each option.
#: ``theme`` runs after ``constrain`` has committed, so its failure cannot
#: touch the verdicts. ``shortlist`` runs last, after the
#: themes are stored, and degrades the walk when it fails: the longlist, the
#: verdicts and the themes stand, and the previous places stay.
#: No step ingests full text.
LONGLIST_CHAIN: tuple[tuple[str, bool], ...] = (
    ("inherit", False),
    ("suggest", False),
    ("acquire", True),
    ("screen_abstract", True),
    ("classify", True),
    ("appraise", True),
    ("extract_interventions", True),
    ("longlist", True),
    ("longlist_status", False),
    ("option_profile", True),
    ("constrain", True),
    ("theme", False),
    ("shortlist", False),
)

#: The shortlist walk's chain: one non-spine step, so a failed
#: proposal ends the walk ``degraded`` and leaves the previous places.
SHORTLIST_CHAIN: tuple[tuple[str, bool], ...] = (("shortlist", False),)

#: An assessment run's chain: every option walk (started and waited for by the
#: runner just before ``assess_options``), then the report. ``assess_options``
#: is spine; the report is not, so a failed report degrades the run and the
#: pages stand.
ASSESS_CHAIN: tuple[tuple[str, bool], ...] = (("assess_options", True), ("scoping_report", False))

#: A report rewrite: the report step alone, over the options already
#: assessed (no search, screen, read, analyst or page call).
REPORT_CHAIN: tuple[tuple[str, bool], ...] = (("scoping_report", False),)

#: One option's walk. Every step is spine: a failure fails the walk and the
#: option's assessment, never the other options. ``classify`` and ``appraise``
#: are the built steps: the balance of each claim reads each document's stored
#: appraisal. ``acquire``, ``ingest_full_text`` and ``first_read`` run on the
#: option's own intent record, with no embedding.
ASSESS_OPTION_CHAIN: tuple[str, ...] = (
    "option_search_plan",
    "acquire",
    "option_screen",
    "classify",
    "appraise",
    "ingest_full_text",
    "first_read",
    "scheme_ledger",
    "option_map",
    "option_analysts",
    "option_claims",
    "page_write",
    "option_preferences",
)

#: The verb *add*'s option search (a targeted walk with no parent). Every step
#: is spine for that walk. Its intent is the option's design.
TARGETED_CHAIN: tuple[str, ...] = (
    "acquire",
    "screen_abstract",
    "classify",
    "appraise",
    "extract_interventions",
)

#: An option search a longlist walk dispatched: it only
#: acquires. Its documents join the task's pool, and the longlist scope's one
#: screen judges them after the runner's join. A failed child only degrades
#: its parent.
ACQUIRE_ONLY_CHAIN: tuple[str, ...] = ("acquire",)

#: The intent-record context key that marks a longlist walk's option search
#: . Written by ``option_search.run_option_search`` when the
#: walk has a parent; read by :func:`compose_scoping`.
ACQUIRE_ONLY_KEY = "acquire_only"

#: The three steps the plan document shows. Code-supplied, never authored by
#: the Task Agent: only the first runs in this slice, and a model that could
#: write these sentences could promise work the build does not do.
SCOPING_STEPS: tuple[PlanStep, ...] = (
    PlanStep(
        label="Baseline",
        row="baseline",
        blurb=(
            "What is in place, the trend, who is affected and what is "
            "contested, from Overton and OpenAlex. The run pauses for you to "
            "question it and confirm the plan."
        ),
        stage="baseline_write",
    ),
    PlanStep(
        label="Longlist",
        row="longlist",
        blurb=(
            "Suggest options, search widely, read every abstract for the "
            "interventions it covers, cluster them into options, apply your "
            "constraints."
        ),
        stage="acquire",
    ),
    PlanStep(
        label="Shortlist",
        row="shortlist",
        blurb=(
            "Policy Atlas proposes about five places for close reading, one "
            "reason each, mixed to your risk appetite. Add, remove, ask for "
            "more. Assessment of the shortlisted options is not in this "
            "release."
        ),
        stage="shortlist",
    ),
)


def with_current_steps(data: Any) -> Any:
    """Replace a stored plan's steps with today's copy of each, by stage.

    Shared by the runtime ``ScopingPlan`` and the wire ``ScopingPlanDraft``,
    so both read a plan stored before a step field existed (``row``, task 058).
    A step whose stage the code does not know is left as it is.
    """
    if not isinstance(data, Mapping) or not isinstance(data.get("steps"), list):
        return data
    by_stage = {step.stage: step for step in SCOPING_STEPS}
    steps = [
        by_stage[step["stage"]].model_dump()
        if isinstance(step, Mapping) and step.get("stage") in by_stage
        else step
        for step in data["steps"]
    ]
    return {**data, "steps": steps}


def _clean(field_name: str) -> AfterValidator:
    """A text that is not empty and not padded with whitespace."""
    return AfterValidator(lambda value: _require_clean_string(value, field_name=field_name))


def _not_blank(field_name: str) -> AfterValidator:
    """A verbatim text: kept as written, but never blank."""

    def check(value: str) -> str:
        if not value.strip():
            raise ValueError(f"{field_name} must not be blank")
        return value

    return AfterValidator(check)


class Tagged(BaseModel):
    """One plan field with the origin tag the user sees.

    Args:
        text: The field's content, in plain words.
        origin: Where it came from.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    text: Annotated[str, _clean("text")]
    origin: Origin


class ScopingConstraint(BaseModel):
    """One constraint or preference, typed by what it is about.

    The retrieval fields (``country_group``, the publication-date bounds,
    ``languages``) belong to an evidence restriction alone; any other kind
    carrying them would claim to filter retrieval and would not.

    Args:
        text: The user's ask, in their words or a plain paraphrase.
        kind: What the constraint is about.
        origin: Where it came from.
        checked_at: When it bites. Pinned to ``kind``.
        aspect: The line a consideration speaks of (R34, B1). Required on a
            consideration, ``None`` on every other kind.
        hard: True on a consideration that states a limit (an amount, a
            date, "only"). False on every other kind.
        country_group: Source-origin restriction, as the ES takes it.
        published_after: ISO date floor for a year restriction.
        published_before: ISO date ceiling for a year restriction.
        languages: Language names. **Stored and shown as not yet applied at
            retrieval** — the ES search grammar has no language filter (C8).
        setting: True only on a boundary that names the delivery setting
            the options must be delivered through (D21). The longlist intent
            carries such a boundary as its S; nothing else reads a setting.
        default: The marker of a code-minted default constraint (D22), or
            ``None`` for a constraint the user asked for. Only the default
            transferability preference carries one in this slice.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    text: Annotated[str, _clean("constraint.text")]
    kind: ConstraintKind
    origin: Origin
    checked_at: CheckedAt
    aspect: ConsiderationAspect | None = None
    hard: bool = False
    country_group: CountryGroup | None = None
    published_after: str | None = None
    published_before: str | None = None
    languages: list[str] | None = None
    setting: bool = False
    default: DefaultPreference | None = None

    @field_validator("languages")
    @classmethod
    def validate_languages(cls, value: list[str] | None) -> list[str] | None:
        """Validate the stored language list.

        Args:
            value: Candidate language names, or ``None``.

        Returns:
            The validated list, or ``None``.

        Raises:
            ValueError: If the list is empty or an entry is blank.
        """
        if value is None:
            return None
        if not value:
            raise ValueError("constraint.languages must not be empty; omit the field instead")
        return [_require_clean_string(item, field_name="constraint.languages") for item in value]

    @model_validator(mode="after")
    def validate_kind_pairing(self) -> Self:
        """Pin ``checked_at`` to ``kind`` and fence the kind-bound fields.

        Returns:
            The validated constraint.

        Raises:
            ValueError: If ``checked_at`` does not match ``kind``, a
                non-restriction carries a retrieval field, a setting is not a
                boundary, a consideration has no aspect, another kind carries
                an aspect or ``hard``, or the transferability default is not
                a preference.
        """
        if self.kind == "consideration":
            if self.aspect is None:
                raise ValueError("a consideration must name the aspect it speaks of")
        else:
            if self.aspect is not None:
                raise ValueError(
                    f"only a consideration may carry an aspect; kind is {self.kind!r}"
                )
            if self.hard:
                raise ValueError(f"only a consideration may be hard; kind is {self.kind!r}")
        if self.setting and self.kind != "boundary":
            raise ValueError(f"only a boundary may name a setting; kind is {self.kind!r}")
        if self.default == TRANSFERABILITY_DEFAULT and self.kind != "preference":
            raise ValueError(
                f"the transferability default is a preference; kind is {self.kind!r}"
            )
        expected = CHECKED_AT_BY_KIND[self.kind]
        if self.checked_at != expected:
            raise ValueError(
                f"constraint kind {self.kind!r} is checked at {expected!r}, "
                f"not {self.checked_at!r}"
            )
        if self.kind != "evidence_restriction":
            supplied = [
                name
                for name in ("country_group", "published_after", "published_before", "languages")
                if getattr(self, name) is not None
            ]
            if supplied:
                raise ValueError(
                    f"only an evidence_restriction may carry {sorted(supplied)}; "
                    f"kind is {self.kind!r}"
                )
        return self


class YourContextEntry(BaseModel):
    """One entry of the user's own context, kept verbatim.

    Args:
        text: The user's words, exactly as written.
        type: Something true now, or something they plan or promise.
        turn_index: The Task Agent turn the entry came from. Kept at entry
            grain (not field grain) because the trust rules read it (C16).
        test_as_condition: True only when the user asked for it to be tested
            against the evidence.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    text: Annotated[str, _not_blank("your_context.text")]
    type: Literal["present_fact", "commitment"]
    turn_index: int = Field(ge=0)
    test_as_condition: bool = False


class YourOption(BaseModel):
    """One option the user already has in mind (task 045, D19).

    Args:
        text: The user's words for the option, verbatim — never stripped,
            never tidied.
        design: The specified design ``option_design_v1`` proposed back from
            the words, or ``None`` until it has been proposed. Dropped when
            the words change, so it is proposed again.
        turn_index: The Task Agent turn that approved the plan version the
            option first appeared in.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    text: Annotated[str, _not_blank("your_options.text")]
    design: OptionDesign | None = None
    turn_index: int = Field(ge=0)


class ScopingSteerPointDefault(BaseModel):
    """A pre-declared standing instruction for a scoping check-in point.

    The Evidence search ``SteerPointDefault`` shape, validated against the
    *scoping* steer points rather than the ES ones (A18d): a flat, global
    point table would let an ES plan pre-declare ``baseline_confirm`` and a
    scoping plan pre-declare ``synthesis_shape``, neither of which their chain
    ever reaches.

    Args:
        steer_point: The point the rule covers.
        action: ``proceed_flag`` — continue and flag. The scoping lattice's only
            point is the baseline gate, and an unattended scoping run always
            records, flags and CONTINUES there (D11, A9), so the hard ``stop``
            the Evidence search table allows is not a declarable scoping action.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    steer_point: str
    action: Literal["proceed_flag"]

    @field_validator("steer_point")
    @classmethod
    def validate_steer_point(cls, value: str) -> str:
        """Validate the point name against the scoping lattice.

        Args:
            value: Candidate point name.

        Returns:
            The validated name.

        Raises:
            ValueError: If it is not a scoping steer point.
        """
        value = _require_clean_string(value, field_name="steer_point")
        if value not in SCOPING_STEER_POINTS:
            raise ValueError(f"steer_point must be one of {sorted(SCOPING_STEER_POINTS)}")
        return value


class BaselineConfirmed(BaseModel):
    """The user's record that a plan version was confirmed against a baseline.

    Written by ``POST /tasks/{id}/plan/confirm-baseline`` as a new approved
    plan version, because the confirmation is plan-scoped: the walk has already
    ended, so there is no ``capability_run`` for a steering event to hang on
    (S4, X5).

    Args:
        artefact_id: The baseline artefact the user read.
        plan_version: The plan version they confirmed.
    """

    # Not strict: this model round-trips through the stored JSON payload, where
    # a UUID is a string. Every other scoping model stays strict.
    model_config = ConfigDict(extra="forbid")

    artefact_id: uuid.UUID
    plan_version: int = Field(ge=1)


class ScopingPlan(BaseModel):
    """The approved options-scoping proposal, compiled into a baseline walk.

    Args:
        title: Short user-visible name for the task.
        question: The user's ask.
        intended_change: What we are trying to change, as one plain sentence.
        target_unit: Who or what should change.
        where: The jurisdiction the policy would apply to.
        outcomes: The outcomes evidence is read against; at least one.
        constraints: Typed constraints and preferences, including the default
            transferability preference unless the user removed it (D22).
        your_context: The user's own situation, verbatim.
        your_options: Options the user already has in mind, verbatim, each
            with its proposed design (D19). Optional.
        removed_defaults: The default constraints the user removed. A
            removed default is never minted again on a later version.
        entry_branch: ``explore`` is the only branch in this slice.
        linked_task_ids: The Evidence search tasks this plan starts from.
        steering_mode: As the ES. The scoping default is ``moderate``.
        steer_point_defaults: Standing instructions; ``baseline_confirm``
            accepts one only under ``unattended`` (D11).
        assumptions: Every guess the plan is making, stated plainly.
        steps: The three display steps. Code-supplied.
        time_band: The coarse compute band. Code-supplied.
        source_turn_index: The Task Agent turn that approved this version.
        baseline_confirmed: The confirm-baseline record, once written.
        risk_appetite: How far the shortlist may reach beyond options tried
            elsewhere (task 055, S2). A payload stored before the field
            existed reads as the default, ``mostly_tried``. The longlist does
            not read it, so changing it alone never makes the longlist stale
            (see :func:`longlist_inputs`).
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    title: Annotated[str, _clean("title")]
    question: Annotated[str, _clean("question")]
    intended_change: Tagged
    target_unit: Tagged
    where: Tagged = Field(
        default_factory=lambda: Tagged(text=DEFAULT_WHERE_TEXT, origin="assumed")
    )
    outcomes: list[Tagged] = Field(min_length=1)
    constraints: list[ScopingConstraint] = Field(default_factory=list)
    your_context: list[YourContextEntry] = Field(default_factory=list)
    your_options: list[YourOption] = Field(default_factory=list)
    removed_defaults: list[DefaultPreference] = Field(default_factory=list)
    entry_branch: Literal["explore"] = "explore"
    # Lax for the same reason ``BaselineConfirmed`` is: the stored payload
    # carries these as strings. The relaxation must sit on the ITEM type — a
    # ``strict=False`` on the list field alone leaves the inner UUID strict, and
    # the 044 live check's first linked plan could not be read back (500 on
    # ``GET /plan``).
    linked_task_ids: list[Annotated[uuid.UUID, Field(strict=False)]] = Field(
        default_factory=list
    )
    steering_mode: SteeringMode = "moderate"
    steer_point_defaults: list[ScopingSteerPointDefault] = Field(default_factory=list)
    assumptions: list[Annotated[str, _clean("assumptions")]] = Field(default_factory=list)
    steps: list[PlanStep] = Field(default_factory=lambda: list(SCOPING_STEPS))

    @model_validator(mode="before")
    @classmethod
    def steps_are_the_codes(cls, data: Any) -> Any:
        """Replace a stored plan's steps with today's copy of each, by stage.

        The steps are code-supplied presentation, never the model's: a plan
        saved before a step field existed (``row``, task 058) still validates,
        and every reader shows today's words (2026-11-09: opening an older
        scoping task failed its live-updates stream on the missing ``row``).
        A step whose stage the code does not know is left as it is.
        """
        return with_current_steps(data)

    @model_validator(mode="before")
    @classmethod
    def stored_depth_is_ignored(cls, data: Any) -> Any:
        """Drop the ``depth`` a plan stored before the plan had none.

        The one tolerance for an older payload: the value is ignored, not
        converted.
        """
        if isinstance(data, dict) and "depth" in data:
            return {key: value for key, value in data.items() if key != "depth"}
        return data

    time_band: str = BASELINE_TIME_BAND
    source_turn_index: int | None = None
    baseline_confirmed: BaselineConfirmed | None = None
    risk_appetite: RiskAppetite = DEFAULT_RISK_APPETITE

    @model_validator(mode="after")
    def validate_default_constraints(self) -> Self:
        """Carry each default constraint at most once, and never a removed one.

        Returns:
            The validated plan.

        Raises:
            ValueError: If a default is carried twice, or carried after the
                user removed it.
        """
        markers = [c.default for c in self.constraints if c.default is not None]
        if len(set(markers)) != len(markers):
            raise ValueError("a default constraint may appear only once")
        revived = set(markers) & set(self.removed_defaults)
        if revived:
            raise ValueError(f"removed default constraints are carried again: {sorted(revived)}")
        return self

    @model_validator(mode="after")
    def validate_standing_defaults(self) -> Self:
        """Bind the ``baseline_confirm`` standing default to unattended (D11).

        The baseline gate pauses in every attended mode, so a standing default
        there would be a rule that never fires — and, worse, would read on the
        plan as though the run might not stop. Under ``unattended`` the
        converse holds: the run does not pause, and an *undeclared* default
        never happens here, so the rule must be written down.

        Returns:
            The validated plan.

        Raises:
            ValueError: If unattended omits the default, an attended mode
                carries one, or a point is declared twice.
        """
        points = [rule.steer_point for rule in self.steer_point_defaults]
        if len(set(points)) != len(points):
            raise ValueError("steer_point_defaults must not declare a point twice")
        declared = BASELINE_CONFIRM in points
        if self.steering_mode == "unattended" and not declared:
            raise ValueError(
                "an unattended scoping plan must declare a "
                f"{BASELINE_CONFIRM!r} standing default: the run will not pause "
                "at the baseline, and an undeclared default never happens"
            )
        if self.steering_mode != "unattended" and declared:
            raise ValueError(
                f"a {BASELINE_CONFIRM!r} standing default is only valid under "
                f"steering_mode 'unattended'; {self.steering_mode!r} pauses at "
                "the baseline"
            )
        return self


#: The plan fields the longlist chain reads: the fields
#: ``compose_scoping`` and the longlist components take from the plan. A
#: change to any of them makes a built longlist out of date; a change to any
#: other field (the appetite, the steering mode, the title) does not. The
#: question is one: suggest, constrain, theme, the profile and the shortlist
#: all read it.
LONGLIST_INPUT_FIELDS: frozenset[str] = frozenset(
    {
        "question",
        "intended_change",
        "target_unit",
        "where",
        "outcomes",
        "constraints",
        "your_options",
        "your_context",
        "linked_task_ids",
        "removed_defaults",
    }
)


def longlist_inputs(plan: ScopingPlan) -> dict[str, Any]:
    """Return the part of a plan the longlist was built from (task 055, A6).

    Two plan versions whose projections are equal would build the same
    longlist, so the "Rebuild longlist" prompt compares these rather than
    version numbers. A payload stored before a field existed has already been
    given that field's default by validation, so an older plan projects with
    defaults.

    Args:
        plan: A validated scoping plan.

    Returns:
        The eleven longlist input fields as plain JSON-ready values.
    """
    return plan.model_dump(mode="json", include=set(LONGLIST_INPUT_FIELDS))


def shortlist_proposal_stale(provenance: Mapping[str, Any], plan: ScopingPlan | None) -> bool:
    """Whether the stored shortlist proposal is out of date (task 055, PG1).

    It is when there is none yet (no appetite recorded) or when it was made
    under another risk appetite than the plan's. A plan that cannot be read
    (``None``) leaves a recorded proposal as it is.

    Args:
        provenance: ``longlist_result.shortlist["provenance"]``.
        plan: The current approved plan, or ``None``.

    Returns:
        Whether a new proposal is due.
    """
    if "appetite" not in provenance:
        return True
    return plan is not None and provenance["appetite"] != plan.risk_appetite


def _tagged_from_wire(value: TaggedText, *, field_name: str) -> Tagged:
    """Map one wire-tagged field onto the closed plan vocabulary.

    Args:
        value: The Task Agent's loose ``{text, origin}`` pair.
        field_name: The plan field, for the error message.

    Returns:
        The validated tagged value.

    Raises:
        ValidationError: If ``origin`` is not one of the three tags.
    """
    del field_name
    return Tagged.model_validate({"text": value.text, "origin": value.origin})


def _constraint_from_wire(wire: ScopingConstraintWire, index: int) -> ScopingConstraint:
    """Map one wire constraint onto the closed plan vocabulary, fail-closed.

    Args:
        wire: The Task Agent's constraint.
        index: Position in the list, for the error message.

    Returns:
        The validated constraint.

    Raises:
        ValidationError: If the kind, aspect, origin or checked_at is not a
            known value, or the pairing rules reject it.
    """
    del index
    group = None
    if wire.country_group is not None:
        raw = wire.country_group.model_dump(exclude_none=True)
        # A pinned Tier-1 label's membership comes from the pinned table, not
        # from the Task Agent, and ``CountryGroup`` refuses any other claim
        # about where it came from.
        raw.setdefault(
            "authorship",
            "pinned-table" if raw.get("label") in TIER1_GROUPS else "planner-proposed",
        )
        group = CountryGroup.model_validate(raw)
    return ScopingConstraint.model_validate(
        {
            "text": wire.text,
            "kind": wire.kind,
            "origin": wire.origin,
            "checked_at": wire.checked_at,
            "aspect": wire.aspect,
            "hard": wire.hard,
            "country_group": group,
            "published_after": wire.published_after,
            "published_before": wire.published_before,
            "languages": wire.languages,
            "setting": wire.setting,
        }
    )


# The six inputs the baseline is built from:
# a change to any of them leaves the baseline stale against the plan that did
# not produce it. Compared deterministically between plan versions; the
# sentence is code-authored so the Task Agent never guesses at it.
BASELINE_INPUT_NAMES: dict[str, str] = {
    "question": "the question",
    "intended_change": "the intended change",
    "target_unit": "who or what should change",
    "where": "Where",
    "outcomes": "the outcomes",
    "evidence_restrictions": "an evidence restriction",
}


def baseline_inputs_changed(previous: ScopingPlan, current: ScopingPlan) -> list[str]:
    """Return the screen names of the baseline inputs that differ between two plans.

    Args:
        previous: The plan version the baseline was built from.
        current: The plan version just approved.

    Returns:
        Names in ``BASELINE_INPUT_NAMES`` order; empty when no input moved.
    """

    def restrictions(plan: ScopingPlan) -> list[tuple[Any, ...]]:
        return sorted(
            (
                c.text,
                c.country_group.model_dump(mode="json") if c.country_group else None,
                c.published_after,
                c.published_before,
                tuple(c.languages or ()),
            )
            for c in plan.constraints
            if c.kind == "evidence_restriction"
        )

    probes: dict[str, tuple[Any, Any]] = {
        "question": (previous.question, current.question),
        "intended_change": (previous.intended_change.text, current.intended_change.text),
        "target_unit": (previous.target_unit.text, current.target_unit.text),
        "where": (previous.where.text, current.where.text),
        "outcomes": ([o.text for o in previous.outcomes], [o.text for o in current.outcomes]),
        "evidence_restrictions": (restrictions(previous), restrictions(current)),
    }
    return [BASELINE_INPUT_NAMES[k] for k, (a, b) in probes.items() if a != b]


def baseline_inputs_sentence(changed: list[str], built_from: int) -> str:
    """The code-authored sentence the Task Agent's reply carries after a plan change.

    Args:
        changed: The output of :func:`baseline_inputs_changed`.
        built_from: The plan version the existing baseline was built from.
    """
    if changed:
        return (
            f"This change touches what the baseline (built from plan version {built_from}) "
            f"was built from: {', '.join(changed)}. You can rebuild the baseline, or confirm "
            "the plan against it as it stands."
        )
    return (
        f"This change does not touch what the baseline (built from plan version {built_from}) "
        "was built from. You can confirm the plan against it as it stands, or rebuild it."
    )


def wire_draft_from_plan(plan: ScopingPlan) -> dict[str, Any]:
    """Project an approved scoping plan back into the Task Agent's wire draft.

    The successor conversation after a finished walk is seeded from the
    executed plan (as the Evidence search seeds from ``TaskPlan``): the draft
    the model sees is the plan's own fields in ``ScopingPlanDraftWire`` shape,
    so an edit after the baseline starts from what ran, not from nothing.

    Args:
        plan: The approved scoping plan.

    Returns:
        A ``ScopingPlanDraftWire``-shaped dict (JSON types only).
    """
    every = "__all__"
    payload = plan.model_dump(
        mode="json",
        include={
            "title": True,
            "question": True,
            "intended_change": True,
            "target_unit": True,
            "where": True,
            "outcomes": True,
            "constraints": {every: set(_WIRE_CONSTRAINT_FIELDS) | {"default"}},
            "your_context": {every: {"text", "type", "test_as_condition"}},
            "your_options": {every: {"text"}},
            "steering_mode": True,
            "steer_point_defaults": {every: {"steer_point", "action"}},
            "assumptions": True,
        },
    )
    # A code-minted default is the product's, never the Task Agent's
    # (v3: "Never put it in your draft's constraints").
    payload["constraints"] = [
        c for c in payload["constraints"] if c.pop("default") is None
    ]
    for c in payload["constraints"]:
        if c["country_group"] is not None:
            c["country_group"] = {
                "label": c["country_group"]["label"],
                "countries": c["country_group"]["countries"],
            }
    payload["steer_point_defaults"] = payload["steer_point_defaults"] or None
    payload["assumptions"] = payload["assumptions"] or None
    return payload


#: The constraint fields the Task Agent's wire draft carries, in wire order.
_WIRE_CONSTRAINT_FIELDS: tuple[str, ...] = (
    "text",
    "kind",
    "origin",
    "checked_at",
    "aspect",
    "hard",
    "country_group",
    "published_after",
    "published_before",
    "languages",
    "setting",
)


# --- The default transferability preference ---------------


def find_default(plan: ScopingPlan, marker: DefaultPreference) -> ScopingConstraint | None:
    """Return the plan's default constraint with ``marker``, if it carries one.

    Args:
        plan: The scoping plan.
        marker: The default's marker.

    Returns:
        The constraint, or ``None`` when the plan does not carry it.
    """
    return next((c for c in plan.constraints if c.default == marker), None)


def _mint_transferability(where_text: str) -> ScopingConstraint:
    return ScopingConstraint(
        text=default_transferability_text(where_text),
        kind="preference",
        origin="assumed",
        checked_at="assessment",
        default=TRANSFERABILITY_DEFAULT,
    )


def _follows_where(default: ScopingConstraint, where_text: str) -> bool:
    """Whether a default's text is still the code-authored one for ``where_text``."""
    return default.text == default_transferability_text(where_text)


def default_preference_for(
    where_text: str, previous: ScopingPlan | None
) -> ScopingConstraint | None:
    """Return the default transferability preference a new plan version carries.

    The rule (D22): minted on every scoping plan; **follows Where until the
    user edits it** (a previous default whose text is still the code-authored
    one for the previous Where is re-texted to the new Where; an edited one is
    kept as the user left it); **not re-minted** once the user removed it. A
    plan from before the default existed (task 044) gets one minted on its
    next version.

    Args:
        where_text: The new version's Where.
        previous: The latest approved version, or ``None`` for the first.

    Returns:
        The constraint to carry, or ``None`` when the user removed it.
    """
    if previous is None:
        return _mint_transferability(where_text)
    if TRANSFERABILITY_DEFAULT in previous.removed_defaults:
        return None
    prior = find_default(previous, TRANSFERABILITY_DEFAULT)
    if prior is None:
        return _mint_transferability(where_text)
    if _follows_where(prior, previous.where.text):
        return prior.model_copy(update={"text": default_transferability_text(where_text)})
    return prior


def duplicates_default(constraint: ScopingConstraint) -> bool:
    """Whether a Task Agent-authored constraint restates the transferability default.

    The prompt tells the Task Agent never to author it; this is the code-side
    fence for when it does anyway: a preference whose text begins
    "Transferable to" is the default's family, and would double the row.

    Args:
        constraint: A constraint from the Task Agent's draft.

    Returns:
        True when the constraint should be dropped in favour of the default.
    """
    return constraint.kind == "preference" and constraint.text.casefold().startswith(
        "transferable to"
    )


def settle_patched_defaults(patched: ScopingPlan, previous: ScopingPlan) -> ScopingPlan:
    """Settle the default preference after a direct edit of an approved plan.

    A patch replaces the constraint list outright, so here — unlike the
    Task Agent's draft, which never carries the default — a missing default
    **is** a removal and is recorded, so no later version mints it again. A
    patch that carries the default back restores it. A default left
    unedited keeps following Where: a Where edit re-texts it unless its text
    was already the user's own.

    Args:
        patched: The merged plan, validated.
        previous: The approved version the patch applied to.

    Returns:
        The plan with its default constraints and ``removed_defaults`` settled.
    """
    prior = find_default(previous, TRANSFERABILITY_DEFAULT)
    current = find_default(patched, TRANSFERABILITY_DEFAULT)
    removed = set(previous.removed_defaults) | set(patched.removed_defaults)
    others = [c for c in patched.constraints if c.default is None]
    if current is None:
        if prior is not None:
            removed.add(TRANSFERABILITY_DEFAULT)
        elif TRANSFERABILITY_DEFAULT not in removed:
            current = _mint_transferability(patched.where.text)
    else:
        removed.discard(TRANSFERABILITY_DEFAULT)
        if (
            prior is not None
            and current.text == prior.text
            and _follows_where(prior, previous.where.text)
        ):
            current = current.model_copy(
                update={"text": default_transferability_text(patched.where.text)}
            )
    constraints = [*others, current] if current is not None else others
    return ScopingPlan.model_validate(
        {
            **patched.model_dump(),
            "constraints": [c.model_dump() for c in constraints],
            "removed_defaults": sorted(removed),
        }
    )


# --- Options you already have in mind -----------------------


def merge_your_options(
    texts: list[str], previous: list[YourOption], *, turn_index: int
) -> list[YourOption]:
    """Carry each option's design across a plan change, keyed by its verbatim words.

    An option whose words are unchanged keeps its design and its turn; one
    whose words changed (or that is new) starts with no design, so it is
    proposed again (D19).

    Args:
        texts: The options' words, in order, as the new version states them.
        previous: The previous version's options.
        turn_index: The turn index a new option records.

    Returns:
        The new version's options, in ``texts`` order.
    """
    pool = list(previous)
    merged: list[YourOption] = []
    for text in texts:
        match = next((option for option in pool if option.text == text), None)
        if match is not None:
            pool.remove(match)
            merged.append(match)
        else:
            merged.append(YourOption(text=text, design=None, turn_index=turn_index))
    return merged


#: Option design calls in flight at once.
OPTION_DESIGN_MAX_CONCURRENT = 4


def propose_option_designs(
    texts: list[str],
    *,
    question: str,
    target_unit: str,
    outcomes: list[str],
    backend: AgentBackend,
    session_id: uuid.UUID | None = None,
) -> dict[str, OptionDesign]:
    """Propose a design for each distinct text through ``option_design_v1``.

    One judgment-model call per distinct text, at most
    :data:`OPTION_DESIGN_MAX_CONCURRENT` at a time. A failed call is logged and the
    text is left without a design — a plan approval never fails for a side
    call — so a reader that needs a design (the longlist walk's entrants)
    proposes it again through :func:`ensure_option_designs`.

    Args:
        texts: The options' words.
        question: The plan's question.
        target_unit: The plan's target unit.
        outcomes: The plan's outcomes.
        backend: The agent backend.
        session_id: The Langfuse session (the task id).

    Returns:
        ``{text: design}`` for each text a design was proposed for.
    """

    def _propose(text: str) -> OptionDesign | None:
        try:
            wire = backend.propose_option_design(
                text,
                question=question,
                target_unit=target_unit,
                outcomes=outcomes,
                session_id=session_id,
            )
            return OptionDesign.from_wire(wire)
        except Exception as exc:  # noqa: BLE001 - a side call never fails the approval
            log.warning("option_design_failed", error_type=type(exc).__name__)
            return None

    distinct = list(dict.fromkeys(texts))
    if not distinct:
        return {}
    with ThreadPoolExecutor(max_workers=min(len(distinct), OPTION_DESIGN_MAX_CONCURRENT)) as pool:
        futures = [tracing.submit_with_context(pool, _propose, text) for text in distinct]
        proposed = [future.result() for future in futures]
    return {
        text: design for text, design in zip(distinct, proposed, strict=True) if design is not None
    }


def with_option_designs(plan: ScopingPlan, designs: dict[str, OptionDesign]) -> ScopingPlan:
    """Return ``plan`` with each design-less option given its design from ``designs``.

    Args:
        plan: The scoping plan.
        designs: Designs keyed by the options' verbatim words.

    Returns:
        The plan; unchanged when nothing applied.
    """
    if not any(o.design is None and o.text in designs for o in plan.your_options):
        return plan
    options = [
        option.model_copy(update={"design": designs[option.text]})
        if option.design is None and option.text in designs
        else option
        for option in plan.your_options
    ]
    return plan.model_copy(update={"your_options": options})


def ensure_option_designs(
    plan: ScopingPlan, backend: AgentBackend, *, session_id: uuid.UUID | None = None
) -> ScopingPlan:
    """Propose a design back for every option that has none yet (D19).

    Called when a plan version is approved (the Task Agent turn that makes a
    draft ready, and a direct plan edit), so a design exists when the plan is
    confirmed; outside any transaction, since each proposal is a model call.

    Args:
        plan: The scoping plan.
        backend: The agent backend.
        session_id: The Langfuse session (the task id).

    Returns:
        The plan with designs filled wherever a proposal succeeded.
    """
    missing = [o.text for o in plan.your_options if o.design is None]
    if not missing:
        return plan
    designs = propose_option_designs(
        missing,
        question=plan.question,
        target_unit=plan.target_unit.text,
        outcomes=[o.text for o in plan.outcomes],
        backend=backend,
        session_id=session_id,
    )
    return with_option_designs(plan, designs)


def build_scoping_plan(
    draft: ScopingPlanDraftWire,
    *,
    linked_task_ids: list[uuid.UUID] | None = None,
    source_turn_index: int | None = None,
    previous: ScopingPlan | None = None,
) -> ScopingPlan:
    """Build the executable scoping plan from a ready draft, fail-closed.

    Mirrors ``agent.build_plan``: the Task Agent's draft is loose (every field
    optional, every enum a bare string) and this is where it becomes a plan or
    fails. It supplies the code-owned fields — the three steps, the time band,
    the default ``where`` and the default transferability preference (D22) —
    which the prompt is explicitly told not to author. A draft constraint that
    restates the default is dropped while the plan carries it.

    ``your_options`` carry their designs across versions by their verbatim
    words (:func:`merge_your_options`); a new or reworded option has no design
    until :func:`ensure_option_designs` proposes one. A draft that leaves
    ``your_options`` null keeps the previous version's options.

    Args:
        draft: The Task Agent's ready plan draft.
        linked_task_ids: The tasks this plan starts from, from ``task_link``.
        source_turn_index: The turn that produced this payload.
        previous: The latest approved version, or ``None`` for the first. It
            carries the default's state and the options' designs forward.

    Returns:
        The validated scoping plan.

    Raises:
        ValueError: If a wire enum string is not a known value.
        ValidationError: If the draft is not a complete scoping plan (no
            target unit, no outcomes, an unattended plan without its
            standing default, …).
    """
    data: dict[str, Any] = {
        "title": draft.title or (draft.question or "").strip()[:80] or "Options scoping",
        "question": draft.question,
        "steps": [step.model_dump() for step in SCOPING_STEPS],
        "time_band": BASELINE_TIME_BAND,
        "linked_task_ids": list(linked_task_ids or []),
        "source_turn_index": source_turn_index,
    }
    if draft.intended_change is not None:
        data["intended_change"] = _tagged_from_wire(
            draft.intended_change, field_name="intended_change"
        )
    if draft.target_unit is not None:
        data["target_unit"] = _tagged_from_wire(draft.target_unit, field_name="target_unit")
    data["where"] = (
        _tagged_from_wire(draft.where, field_name="where")
        if draft.where is not None
        else Tagged(text=DEFAULT_WHERE_TEXT, origin="assumed")
    )
    if draft.outcomes is not None:
        data["outcomes"] = [
            _tagged_from_wire(item, field_name=f"outcomes[{i}]")
            for i, item in enumerate(draft.outcomes)
        ]
    constraints = [
        _constraint_from_wire(wire, index) for index, wire in enumerate(draft.constraints or [])
    ]
    where_text = data["where"].text
    default = default_preference_for(where_text, previous)
    if default is not None:
        duplicates = [c for c in constraints if duplicates_default(c)]
        if duplicates:
            log.warning("scoping_draft_default_duplicate_dropped", count=len(duplicates))
        constraints = [c for c in constraints if not duplicates_default(c)]
        constraints.append(default)
    data["constraints"] = constraints
    if previous is not None and previous.removed_defaults:
        data["removed_defaults"] = list(previous.removed_defaults)
    previous_options = previous.your_options if previous is not None else []
    if draft.your_options is not None:
        data["your_options"] = merge_your_options(
            [option.text for option in draft.your_options],
            previous_options,
            turn_index=source_turn_index or 0,
        )
    elif previous_options:
        data["your_options"] = list(previous_options)
    if draft.your_context is not None:
        data["your_context"] = [
            YourContextEntry.model_validate(
                {
                    "text": entry.text,
                    "type": entry.type,
                    "turn_index": source_turn_index or 0,
                    "test_as_condition": entry.test_as_condition,
                }
            )
            for entry in draft.your_context
        ]
    if draft.steering_mode is not None:
        data["steering_mode"] = draft.steering_mode
    if draft.steer_point_defaults is not None:
        data["steer_point_defaults"] = [
            {"steer_point": rule.steer_point, "action": rule.action}
            for rule in draft.steer_point_defaults
        ]
    if draft.assumptions is not None:
        data["assumptions"] = list(draft.assumptions)
    return ScopingPlan.model_validate({k: v for k, v in data.items() if v is not None})


def scope_constraints_for(plan: ScopingPlan) -> ScopeConstraints:
    """Compile the plan's evidence restrictions into the ES search grammar.

    Only the two dimensions the ES search grammar actually has survive:
    source-origin groups and publication years. A **language restriction is
    deliberately not passed** (C8) — the grammar has no language filter, and
    compiling one into a filter it does not have would claim a narrowing the
    run never performs. It stays on the plan and is shown as *not yet applied
    at retrieval*.

    Args:
        plan: The validated scoping plan.

    Returns:
        The compiled constraints; empty when the plan restricts nothing.
    """
    values: dict[str, Any] = {}
    for constraint in plan.constraints:
        if constraint.kind != "evidence_restriction":
            continue
        if constraint.country_group is not None:
            values["country_group"] = constraint.country_group
        if constraint.published_after is not None:
            values["published_after"] = constraint.published_after
        if constraint.published_before is not None:
            values["published_before"] = constraint.published_before
    return ScopeConstraints.model_validate(values)


def _screening_criteria(plan: ScopingPlan) -> list[str]:
    """Compose the baseline's visible screening criteria.

    One status-quo criterion always, plus each source-origin restriction as a
    setting criterion — mirroring the Evidence search's own OECD pattern, and
    only for restrictions the ES already expresses that way. A year restriction
    is already a retrieval filter; repeating it as a screening sentence would
    have the model re-judge what the search grammar has excluded. A language
    restriction is not a criterion at all (C8).

    Args:
        plan: The validated scoping plan.

    Returns:
        The screening criteria, in order.
    """
    criteria = [
        "The document reports on the current situation, trend or drivers for "
        f"{plan.target_unit.text} in {plan.where.text}, or on the same problem "
        "in a comparable setting."
    ]
    for constraint in plan.constraints:
        if constraint.kind == "evidence_restriction" and constraint.country_group is not None:
            criteria.append(constraint.text)
    return criteria


def _scoping_directive_delta(component: str, plan: ScopingPlan) -> dict[str, Any]:
    if component == "acquire":
        # The queries are the ones the search plan step stored on the scope.
        return {
            "search": {
                **_search_directive(plan, BASELINE_ACQUIRE_PER_SOURCE),
                "planned_queries": True,
            }
        }
    if component == "screen_abstract":
        return {"screening": {"criteria": _screening_criteria(plan)}}
    return {}


def _option_directive_delta(component: str, plan: ScopingPlan) -> dict[str, Any]:
    """Return one option-walk step's directive delta.

    The acquire runs the queries the option's search plan stored on its intent
    record, each source asked for as many documents as the first read covers.
    """
    if component == "acquire":
        return {
            "search": {**_search_directive(plan, OPTION_DOCUMENT_LIMIT), "planned_queries": True}
        }
    return {}


def _search_directive(plan: ScopingPlan, record_cap: int) -> dict[str, Any]:
    """Return one acquire directive: the per-backend target and the restrictions.

    The shape the baseline has always used (``search_loop`` admits only
    ``depth · filters · guidance · record_cap``): depth ``rapid`` (search is
    a single pass at every depth since task 051), capped per backend, with
    the plan's evidence restrictions as ``filters``.
    """
    search: dict[str, Any] = {"depth": "rapid", "record_cap": record_cap}
    filters = scope_constraints_for(plan).to_filters()
    if filters:
        search["filters"] = filters
    return search


def compose_longlist_screen_intent(plan: ScopingPlan) -> str:
    """Return the longlist screen's composed intent input, fail-closed.

    The PICO-shaped intent plus the longlist screening criteria, through the
    screen's own composer, so the 2,000-character ceiling is checked exactly
    as the screen will check it (reject, never truncate). The start surfaces
    call this before opening a longlist walk, so an over-long plan is refused
    before any search is spent.

    Args:
        plan: The validated scoping plan.

    Returns:
        The composed screen intent.

    Raises:
        ValueError: If the composed string exceeds the screen's ceiling.
    """
    try:
        return _compose_screen_intent(
            compile_longlist_intent(plan), longlist_screening_criteria(plan)
        )
    except ScreenDirectiveError as exc:
        raise ValueError(str(exc)) from exc


def _walk_directive_delta(component: str, plan: ScopingPlan, record_cap: int) -> dict[str, Any]:
    """Return one longlist-chain or option-search step's directive delta.

    The acquire carries ``record_cap`` (the broad search target, or
    the option search target) and the evidence restrictions;
    the screen carries the longlist screening criteria (the wide target unit
    and the outcomes; no setting, no place — task 046, S7, AM1). The intents
    themselves (:func:`compile_longlist_intent`, an entrant's
    ``OptionDesign.as_intent()``) are the intent records' own text, written by
    the start surface and the option search tool, not directives. The other
    steps' components read no directive; an acquire-only search composes its
    acquire step alone.
    """
    if component == "acquire":
        return {"search": _search_directive(plan, record_cap)}
    if component == "screen_abstract":
        return {"screening": {"criteria": longlist_screening_criteria(plan)}}
    return {}


def compose_scoping(
    plan: ScopingPlan,
    purpose: str | None = None,
    context: Mapping[str, Any] | None = None,
) -> ComposedChain:
    """Compose an approved scoping plan into the chain its intent record names.

    Args:
        plan: The validated scoping plan.
        purpose: The intent record's ``purpose``. ``None`` or ``"baseline"``
            compose the baseline; ``"longlist"`` and ``"targeted"`` compose
            the longlist walk's chain and one option search's chain;
            ``"shortlist"`` composes the shortlist walk's one step;
            ``"assessment"`` composes an assessment run's chain, or one
            option's walk when the context names its assessment row.
        context: The intent record's ``context``. A ``targeted`` record whose
            context carries ``acquire_only: true`` (a longlist walk's option
            search, task 046, AM4) composes :data:`ACQUIRE_ONLY_CHAIN`; without
            it (the verb *add*'s search) :data:`TARGETED_CHAIN`. Ignored for
            every other purpose.

    Returns:
        The composed chain. The baseline is :data:`BASELINE_CHAIN`, every step
        spine. The longlist and targeted chains set ``spine`` on every step.
        There are no discretionary components.

    Raises:
        ValueError: If the purpose names no chain this build composes.
    """
    if purpose is None or purpose == BASELINE_PURPOSE:
        return ComposedChain(
            steps=[
                ComponentStep(
                    component=component,
                    directive_delta=_scoping_directive_delta(component, plan),
                    spine=True,
                )
                for component in BASELINE_CHAIN
            ]
        )
    if purpose == LONGLIST_PURPOSE:
        return ComposedChain(
            steps=[
                ComponentStep(
                    component=component,
                    directive_delta=_walk_directive_delta(
                        component, plan, LONGLIST_ACQUISITION_TARGET
                    ),
                    spine=spine,
                )
                for component, spine in LONGLIST_CHAIN
            ]
        )
    if purpose == SHORTLIST_PURPOSE:
        return ComposedChain(
            steps=[
                ComponentStep(component=component, directive_delta={}, spine=spine)
                for component, spine in SHORTLIST_CHAIN
            ]
        )
    if purpose == ASSESSMENT_PURPOSE:
        if context is not None and OPTION_ASSESSMENT_KEY in context:
            return ComposedChain(
                steps=[
                    ComponentStep(
                        component=component,
                        directive_delta=_option_directive_delta(component, plan),
                        spine=True,
                    )
                    for component in ASSESS_OPTION_CHAIN
                ]
            )
        report_only = bool(context is not None and context.get(REPORT_ONLY_KEY) is True)
        return ComposedChain(
            steps=[
                ComponentStep(component=component, directive_delta={}, spine=spine)
                for component, spine in (REPORT_CHAIN if report_only else ASSESS_CHAIN)
            ]
        )
    if purpose == TARGETED_PURPOSE:
        acquire_only = bool(context is not None and context.get(ACQUIRE_ONLY_KEY) is True)
        chain = ACQUIRE_ONLY_CHAIN if acquire_only else TARGETED_CHAIN
        return ComposedChain(
            steps=[
                ComponentStep(
                    component=component,
                    directive_delta=_walk_directive_delta(component, plan, OPTION_SEARCH_TARGET),
                    spine=True,
                )
                for component in chain
            ]
        )
    raise ValueError(f"no options-scoping chain for intent-record purpose {purpose!r}")

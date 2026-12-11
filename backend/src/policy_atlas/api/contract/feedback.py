"""In-app feedback contract: one inbound model per feedback kind.

``POST /api/v1/feedback`` takes a body whose ``kind`` field selects the model
(a discriminated union). Each model holds the kind-specific fields. The server
adds the envelope: the user, the run, the trace and the application version.

Free text (a note, a description, the research question) goes to Postgres and
to the Langfuse score comment only.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

#: Upper bounds keep a POST from accepting arbitrarily large strings.
FEEDBACK_NOTE_MAX = 2000
FEEDBACK_DESCRIPTION_MAX = 5000
FEEDBACK_SHORT_TEXT_MAX = 500
#: How many follow-ups the card on the tasks list shows, so how many "shown"
#: marks one request can hold.
FOLLOW_UP_CARD_ROWS = 3

FeedbackKind = Literal[
    "citation_flag",
    "missing_paper",
    "screening_override",
    "use_intent",
    "claim_flag",
    "problem_report",
    "rating",
    "use_outcome",
    "strength_flag",
]

MissingPaperFailureStage = Literal[
    "unresolved",
    "cited",
    "not_cited",
    "not_selected",
    "screened_out_s2",
    "screened_out_s1",
    "acquired_only",
    "not_retrieved",
]
UseIntent = Literal["as_is", "with_edits", "no", "dismissed"]
UseIntentChangeReason = Literal[
    "missing_evidence",
    "wrong_emphasis",
    "accuracy_concern",
    "length",
    "tone_or_format",
    "other",
]
#: "What would need to change?" on a theory of change, and on an options
#: report. A code that is shared with :data:`UseIntentChangeReason` has the
#: same spelling, so that answers compare across capabilities.
TocChangeReason = Literal[
    "missing_steps",
    "implausible_links",
    "missing_evidence",
    "accuracy_concern",
    "other",
]
ScopingChangeReason = Literal[
    "missing_options",
    "wrong_assessment",
    "missing_evidence",
    "wrong_emphasis",
    "accuracy_concern",
    "length",
    "tone_or_format",
    "other",
]
UseOutcome = Literal["as_is", "with_edits", "no", "not_yet", "dismissed"]
#: "How did you use it?", after a "Yes" to the follow-up question.
HowUsed = Literal["shared", "informed_briefing", "starting_point", "background", "other"]
#: "Why not?", after a "No" to the follow-up question: the change reasons of
#: the task's capability, and these two.
WhyNotOnlyReason = Literal["no_longer_needed", "used_another_source"]
CitationFlagReason = Literal["off_topic", "wrong_population", "not_evidence", "duplicate", "other"]


class CitationFlagIn(BaseModel):
    """Element A: "Useful" or "Not relevant" on one cited or screened-in document.

    A toggle: a second submit for the same document replaces the first. The
    reason and the note refine a "Not relevant" flag and are optional.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["citation_flag"]
    surface: Literal["report_references", "sources_all"]
    task_id: uuid.UUID
    artefact_id: uuid.UUID | None = Field(
        default=None,
        description="The report that the flag was given on. It names the run. "
        "Absent on the Sources tab: the task's latest run is used.",
    )
    source_id: uuid.UUID = Field(description="The document: its task source identity.")
    action: Literal["useful", "not_relevant"]
    reason: CitationFlagReason | None = None
    note: str | None = Field(default=None, max_length=FEEDBACK_NOTE_MAX)


class ProblemClientInfo(BaseModel):
    """What the browser attaches to a problem report."""

    model_config = ConfigDict(extra="forbid")

    browser: str = Field(max_length=FEEDBACK_SHORT_TEXT_MAX, description="The user agent.")
    time: datetime = Field(description="The browser's clock when the report was sent.")


class ProblemReportIn(BaseModel):
    """Element E: "Report a problem", from the app header on any page."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["problem_report"]
    surface: Literal["app_header"]
    task_id: uuid.UUID | None = Field(
        default=None,
        description="The task that was open. Absent on a page with no task: the "
        "report is then stored with no run.",
    )
    problem_kind: Literal["error", "stalled", "unusable", "other"]
    description: str = Field(default="", max_length=FEEDBACK_DESCRIPTION_MAX)
    page: str = Field(max_length=FEEDBACK_SHORT_TEXT_MAX, description="The page path.")
    step_reached: str | None = Field(default=None, max_length=FEEDBACK_SHORT_TEXT_MAX)
    step_status: str | None = Field(default=None, max_length=FEEDBACK_SHORT_TEXT_MAX)
    query_text: str | None = Field(
        default=None,
        max_length=FEEDBACK_DESCRIPTION_MAX,
        description="The research question, when the user left its checkbox on.",
    )
    client: ProblemClientInfo
    email_copy: bool = Field(
        default=False,
        description="Whether the user asked for an email copy of the report.",
    )


class MissingPaperIn(BaseModel):
    """Element B: "A paper I expected is missing".

    The user gives a DOI, a URL or a title. The server resolves the paper and
    names the pipeline stage at which it was lost; the user never chooses one.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["missing_paper"]
    surface: Literal["report_foot", "sources_tab"]
    task_id: uuid.UUID
    artefact_id: uuid.UUID | None = Field(
        default=None,
        description="The report that the form is under. It names the run. "
        "Absent on the Sources tab: the task's latest run is used.",
    )
    raw_input: str = Field(
        min_length=1, max_length=FEEDBACK_SHORT_TEXT_MAX, description="A DOI, a URL or a title."
    )
    why: str | None = Field(default=None, max_length=FEEDBACK_NOTE_MAX)


class ScreeningOverrideIn(BaseModel):
    """Element B: "Should have been kept" on one screened-out document.

    A toggle with no free text. The server reads the screening stage.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["screening_override"]
    surface: Literal["screened_out_row"]
    task_id: uuid.UUID
    source_id: uuid.UUID = Field(description="The document: its task source identity.")


class StrengthFlagIn(BaseModel):
    """Disagreement with the evidence strength of one document, on the Sources tab.

    A toggle: one flag per user and document, which the user can change or
    retract. The note is the only input, so it is required. The server reads
    the strength that the document has at this time.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["strength_flag"]
    surface: Literal["sources_all"]
    task_id: uuid.UUID
    source_id: uuid.UUID = Field(description="The document: its task source identity.")
    note: str = Field(
        min_length=1, max_length=FEEDBACK_NOTE_MAX, description="Why the user disagrees."
    )


class UseIntentIn(BaseModel):
    """Element C: "Would you use this in your work?", on a completed output.

    The output is an Evidence search report, an Options scoping comparison
    report, or a theory of change. A toggle: one answer per user and report
    (per user and task for a theory), which the user can change.
    ``dismissed`` is "Not now": it is recorded so that the question is never
    asked again for that output.

    The server checks the fields against the capability of the task: the
    surface, whether ``artefact_id`` is given, and each change reason.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["use_intent"]
    surface: Literal["report_key_findings", "toc_result", "scoping_report"]
    task_id: uuid.UUID
    artefact_id: uuid.UUID | None = Field(
        default=None,
        description="The report that the answer is about. Absent for a theory of "
        "change, where the answer is about the task.",
    )
    use_intent: UseIntent
    change_reasons: list[UseIntentChangeReason | TocChangeReason | ScopingChangeReason] = Field(
        default_factory=list,
        description="What would need to change. Optional. Each code must belong "
        "to the capability of the task.",
    )
    note: str | None = Field(default=None, max_length=FEEDBACK_NOTE_MAX)
    shown_at: datetime = Field(description="When the browser first showed the question.")


class UseOutcomeIn(BaseModel):
    """The follow-up: "Did you use this in your work?", three weeks after an output.

    Only the owner of the task is asked, about the latest completed output of
    the task, while the follow-up is due. The output is named as for
    :class:`UseIntentIn`: ``artefact_id`` for a report, absent for a theory of
    change. A toggle: one answer per user and output, which the owner can
    change while the follow-up is due. ``not_yet`` and ``dismissed`` ("Not
    now") are recorded, so that the question is not asked again.

    The request has no ``shown_at``: the server stores the first show itself.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["use_outcome"]
    surface: Literal["tasks_list_follow_up", "output_follow_up"]
    task_id: uuid.UUID
    artefact_id: uuid.UUID | None = Field(
        default=None,
        description="The report that the answer is about. Absent for a theory of "
        "change, where the answer is about the task.",
    )
    use_outcome: UseOutcome
    how_used: list[HowUsed] = Field(
        default_factory=list,
        description="How the output was used. Optional, and only with a Yes answer.",
    )
    why_not: list[
        UseIntentChangeReason | TocChangeReason | ScopingChangeReason | WhyNotOnlyReason
    ] = Field(
        default_factory=list,
        description="Why the output was not used. Optional, and only with the "
        "answer ``no``. A change reason must belong to the capability of the task.",
    )
    note: str | None = Field(default=None, max_length=FEEDBACK_NOTE_MAX)


class ClaimFlagIn(BaseModel):
    """Element D: a report on one claim, from the foot of the claim's evidence sheet.

    A toggle: one flag per user and claim, which the user can change or
    retract. The form is one text box, so the note says what the problem is.
    The reason is optional: a flag needs a reason or a note. ``unsupported``
    ("Citation doesn't support it") needs at least one failing citation.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["claim_flag"]
    surface: Literal["report_claim_sidebar"]
    task_id: uuid.UUID
    artefact_id: uuid.UUID = Field(description="The report that holds the claim.")
    claim_id: uuid.UUID
    reason: Literal["wrong", "overstated", "unsupported"] | None = None
    failing_citation_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description="The claim's citations that the user ticked as not supporting it.",
    )
    provenance_viewed: list[uuid.UUID] = Field(
        default_factory=list,
        description="The claim's citations whose source the user had in view before the submit.",
    )
    note: str | None = Field(default=None, max_length=FEEDBACK_NOTE_MAX)


#: The outputs that take a rating. The route's table of rules by target type
#: (``RATING_RULES``) names the flag, the surface and the reasons of each one.
RatingTargetType = Literal[
    "claim", "chat_answer", "section", "finding", "toc_link", "assessment", "source", "toc_section"
]
#: The sections of a theory-of-change report that take a rating. The report
#: is one stored document with no row for each section, so a key names the
#: section.
TocSectionKey = Literal[
    "summary",
    "pathways",
    "how_it_could_fail",
    "tests",
    "found_routes",
    "supporting_activities",
    "assumptions",
]
RatingSurface = Literal[
    "report_claim_sidebar",
    "chat_answer",
    "report_section",
    "findings_row",
    "toc_link_panel",
    "scoping_assessment",
    "source_dossier",
]
#: The reasons after a thumbs-down, for each output. A code that two outputs
#: share has the same spelling, so that reasons compare across outputs.
ClaimRatingReason = Literal["wrong_fact", "overstated", "not_supported", "misses_nuance"]
ChatAnswerRatingReason = Literal["not_supported", "misses_question", "wrong_fact", "other"]
SectionRatingReason = Literal["not_supported", "missing_evidence", "wrong_emphasis", "other"]
FindingRatingReason = Literal["wrong_direction", "wrong_number", "not_in_source", "other"]
TocLinkRatingReason = Literal[
    "verdict_too_strong", "verdict_too_weak", "summary_wrong", "other"
]
AssessmentRatingReason = Literal["wrong_rating", "not_supported", "missing_evidence", "other"]
SourceRatingReason = Literal["not_relevant", "wrong_type", "wrong_strength", "other"]


class RatingIn(BaseModel):
    """A thumbs-up or a thumbs-down on one output, with optional reasons and a note.

    A toggle: one rating per user and output, which the user can change or
    retract. The server checks the fields against the target type: the
    surface, whether ``artefact_id`` is given, and each reason. The browser
    does not send the feature flag or the trace: the server reads both from
    the target type.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["rating"]
    surface: RatingSurface
    task_id: uuid.UUID
    artefact_id: uuid.UUID | None = Field(
        default=None,
        description="The report that holds the output. Required for a claim. "
        "Absent for each other output: the server finds the output by its id.",
    )
    target_type: RatingTargetType
    target_id: uuid.UUID = Field(
        description="The output: a claim id, a chat turn id, the block id of a "
        "section, a finding id, a link id, the id of an option assessment, a "
        "source id (``task_source_snapshot_id``), or the task id for a section of "
        "a theory-of-change report."
    )
    section_key: TocSectionKey | None = Field(
        default=None,
        description="Which section of the theory-of-change report. Required for "
        "the target type ``toc_section``. Absent for each other output.",
    )
    rating: Literal["up", "down"]
    reasons: list[
        ClaimRatingReason
        | ChatAnswerRatingReason
        | SectionRatingReason
        | FindingRatingReason
        | TocLinkRatingReason
        | AssessmentRatingReason
        | SourceRatingReason
    ] = Field(
        default_factory=list,
        description="Why the output is bad. Optional, and only with a thumbs-down. "
        "Each code must belong to the target type.",
    )
    note: str | None = Field(default=None, max_length=FEEDBACK_NOTE_MAX)


FeedbackIn = Annotated[
    CitationFlagIn
    | ProblemReportIn
    | MissingPaperIn
    | ScreeningOverrideIn
    | UseIntentIn
    | ClaimFlagIn
    | RatingIn
    | UseOutcomeIn
    | StrengthFlagIn,
    Field(discriminator="kind"),
]


class MissingPaperResolutionOut(BaseModel):
    """The resolver's answer for one missing-paper record.

    ``failure_stage`` is null while the resolver is still at work (pending).
    ``resolved_id`` is the document's task source identity when the task holds
    the paper, else the paper's own id (an OpenAlex address or a DOI).
    """

    failure_stage: MissingPaperFailureStage | None = None
    resolved_id: str | None = None
    resolver_confidence: float | None = None
    resolved_at: datetime | None = None


class FeedbackOut(BaseModel):
    """One stored feedback record of the caller."""

    feedback_event_id: uuid.UUID
    kind: FeedbackKind
    surface: str
    target_type: str
    target_id: str | None = None
    capability_run_id: uuid.UUID | None = None
    payload: dict[str, Any]
    created_at: datetime
    resolution: MissingPaperResolutionOut | None = Field(
        default=None, description="For a missing-paper record only."
    )


class FeedbackListOut(BaseModel):
    """The caller's active feedback records on one task."""

    data: list[FeedbackOut]


class FollowUpTarget(BaseModel):
    """The output that a follow-up is about."""

    model_config = ConfigDict(extra="forbid")

    target_type: Literal["report", "task"]
    target_id: uuid.UUID = Field(
        description="The report's ``artefact_id``, or the ``task_id`` of a theory of change."
    )


class FollowUpShownIn(BaseModel):
    """The follow-ups that the browser has just shown to the caller."""

    model_config = ConfigDict(extra="forbid")

    targets: list[FollowUpTarget] = Field(min_length=1, max_length=FOLLOW_UP_CARD_ROWS)


class FollowUpOut(BaseModel):
    """One follow-up question that is due for the caller."""

    task_id: uuid.UUID
    task_name: str
    capability: str
    target_type: Literal["report", "task"]
    target_id: uuid.UUID
    completed_at: datetime = Field(description="When the output was completed.")
    outcome_event_id: uuid.UUID | None = Field(
        default=None,
        description="The caller's stored answer. Always null in the list of every "
        "task, which leaves out an answered follow-up.",
    )


class FollowUpListOut(BaseModel):
    """The caller's due follow-ups, newest output first."""

    data: list[FollowUpOut]

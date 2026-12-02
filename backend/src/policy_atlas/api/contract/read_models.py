"""Owner-scoped read-model contract (spec § Read models).

These are the shapes served under `/api/v1/tasks/{id}/…` for `funnel`,
`landscape`, `groups`, `evidence`, `findings`, `decisions`, `artefact` and
`coverage`, plus the `chunk-context` seam. Read models render honest
absence: missing stages are `null`/absent, never faked.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .sse import DecidedBy
from .task_agent import ExtractProfile, OptionDesignOut, ScopingRiskAppetite
from .tasks import LatestRun

#: The longest user text an option route accepts (the option's words, a reason).
OPTION_TEXT_MAX = 1_000

#: Evidence acquisition/screening origin. Mirrors the acquisition backends.
EvidenceOrigin = Literal["OpenAlex", "Overton", "Uploaded"]

#: Evidence status ladder (spec § Read models; demo `evidence` shape).
EvidenceStatus = Literal[
    "found",
    "screened_out",
    "relevant",
    "not_selected",
    "selected",
    "read_in_full",
    "findings_extracted",
    "cited",
    "unavailable",
]

#: The `?status=Included` filter shortcut: every ladder position reached
#: once a source has been screened in, i.e. the full ladder minus the two
#: pre-decision positions `found` (not yet screened) and `screened_out`
#: (screened out) — spec § Read models filters.
EVIDENCE_STATUS_INCLUDED: tuple[EvidenceStatus, ...] = (
    "relevant",
    "not_selected",
    "selected",
    "read_in_full",
    "findings_extracted",
    "cited",
    "unavailable",
)

#: Values accepted by the evidence `status` query filter: the full ladder
#: plus the `Included` aggregate shortcut (repeatable; combinable with
#: `cited`).
EvidenceStatusFilter = Literal[
    "found",
    "screened_out",
    "relevant",
    "not_selected",
    "selected",
    "read_in_full",
    "findings_extracted",
    "cited",
    "unavailable",
    "Included",
]

#: Run-scoped B2' relevance mark on a finding.
FindingRelevance = Literal["priority", "normal"]

#: Artefact section role (page order: key_findings, case_studies, then
#: standard, then conclusions).
SectionRole = Literal["key_findings", "case_studies", "standard", "conclusions"]

#: Claim annotation type. Every annotation is a prose span; `citations` is
#: populated for `citation`-type claims only.
ClaimType = Literal["citation", "gap", "reasoning", "pattern", "theme", "unspanned_assertion"]


class FunnelOut(BaseModel):
    """The acquisition-to-citation funnel counts.

    Args:
        found: Total acquired.
        relevant: Passed abstract screening.
        screened_out: Excluded at screening.
        quality_checked: Passed appraisal.
        read_in_full: Full text ingested.
        selected: Passed selection.
        findings: Findings extracted.
        cited: Cited in the artefact.

    Any field is `None` before its stage has run — the funnel spans the
    full flow, unlike the screened-in-only `landscape`.
    """

    found: int | None = None
    relevant: int | None = None
    screened_out: int | None = None
    quality_checked: int | None = None
    read_in_full: int | None = None
    selected: int | None = None
    findings: int | None = None
    cited: int | None = None


class ThemeOut(BaseModel):
    """One landscape theme.

    Args:
        name: Theme name.
        size: Number of items in the theme.
        description: Short theme description.
        theme_id: Stable theme identity, absent for legacy characterisations.
    """

    name: str
    size: int
    description: str
    theme_id: uuid.UUID | None = None


class LandscapeOut(BaseModel):
    """Distributions over the screened-in set only (never the found count).

    Args:
        evidence_types: Counts by evidence type label.
        years: Counts by publication year.
        themes: Landscape themes.
        geographies: Optional counts by geography label.
    """

    evidence_types: dict[str, int] = Field(default_factory=dict)
    years: dict[str, int] = Field(default_factory=dict)
    themes: list[ThemeOut] = Field(default_factory=list)
    geographies: dict[str, int] | None = None


class GroupOut(BaseModel):
    """One group within a grouping facet.

    Args:
        label: Group label.
        description: Short group description.
        size: Number of members in the group.
    """

    label: str
    description: str
    size: int


class FacetGroupsOut(BaseModel):
    """Groups produced for one grouping facet.

    Args:
        facet: Grouping facet name.
        groups: Groups within the facet.
        ungrouped: Number of members not placed in any group.
    """

    facet: str
    groups: list[GroupOut] = Field(default_factory=list)
    ungrouped: int


class GroupsOut(BaseModel):
    """The `groups` read model.

    Args:
        facets: Per-facet group listings.
    """

    facets: list[FacetGroupsOut] = Field(default_factory=list)


class EvidenceItemOut(BaseModel):
    """One row of the paginated evidence/source list.

    Args:
        source_id: The source's identity.
        title: Source title.
        year: Publication year, or `None` if unknown.
        venue: Publication venue, or `None` if unknown.
        origin: Acquisition backend.
        status: Position on the evidence status ladder.
        status_reason: Optional human-readable reason for the current status
            (e.g. why screened out).
        evidence_type: Optional evidence type label.
        appraisal_tier: Optional appraisal tier label.
        cited: Whether this source is cited in the artefact.
        url: Optional source URL.
        full_text_url: The address the full text was collected from (an
            http(s) link a reader can open), or `None` when no full text was
            collected.
        full_text_status: Where the full text's fetch stands: `queued`
            while the ingest is pending (task 058, round 14).
    """

    source_id: uuid.UUID
    title: str
    year: int | None = None
    venue: str | None = None
    origin: EvidenceOrigin
    status: EvidenceStatus
    status_reason: str | None = None
    evidence_type: str | None = None
    appraisal_tier: str | None = None
    cited: bool
    url: str | None = None
    screen_confidence: float | None = None
    screen_basis: str | None = None
    screen_stage: int | None = None
    screen_status: Literal["relevant", "not_relevant", "excluded_retracted"] | None = None
    # 028 refinement (additive): the LLMs' one-sentence reasons, recovered
    # from the event log (they are event-payload-only, never result-row
    # columns), and the read depth the status ladder otherwise collapses.
    screen_reason: str | None = None
    classification_reason: str | None = None
    read_in_full: bool = False
    # The document's own description — the provider abstract, a snippet, or
    # the provider's LLM-written description (flagged as such).
    abstract: str | None = None
    abstract_source: Literal["provider", "llm_description"] | None = None
    # The publisher country by its one display name, the
    # value the Landscape chart's row shows and the `country` filter takes;
    # null when the provider sent none (the chart's "Not reported").
    country: str | None = None
    # Where the full text came from, for the All sources
    # "Full text" link; null unless the text was collected.
    full_text_url: str | None = None
    # Where the full text's fetch stands. `queued` is a
    # fetch handed to the ingest queue and not yet back ("Collecting…").
    full_text_status: Literal[
        "not_attempted", "queued", "ingested", "fetch_failed", "parse_failed"
    ] = "not_attempted"


class FindingBaseOut(BaseModel):
    """One row of the paginated findings list.

    Args:
        finding_id: The finding's identity.
        statement: The finding's text/claim statement.
        source_id: Identity of the source the finding was extracted from.
        source_title: Title of that source.
        profile: Extraction profile the finding came from.
        relevance: Run-scoped B2' relevance mark, when the run has them.
        chunk_id: Verified chunk identity from the first grounding anchor, or
            ``None`` for abstract-only findings.
    """

    finding_id: uuid.UUID
    statement: str
    source_id: uuid.UUID
    source_title: str
    profile: ExtractProfile
    relevance: FindingRelevance | None = None
    chunk_id: uuid.UUID | None = None


class IofStatisticsOut(BaseModel):
    """Reported IOF statistics, with authentic nulls for absent values."""

    effect_size: float | None = None
    effect_size_type: str | None = None
    ci_lower: float | None = None
    ci_upper: float | None = None
    standard_error: float | None = None
    p_value: float | None = None
    n: int | None = None
    k: int | None = None
    i_squared: float | None = None
    tau2: float | None = None


class IofFindingOut(FindingBaseOut):
    """An intervention-outcome finding, discriminated by ``profile='iof'``."""

    profile: Literal["iof"] = "iof"
    intervention: str
    outcome: str
    effect_direction: str
    statistics: IofStatisticsOut
    comparator: str | None = None
    estimate_level: str | None = None
    causality_by_design: str | None = None
    is_primary: bool | None = None
    stratum_qualifiers: list[dict[str, str]] = Field(default_factory=list)
    effect_basis: str | None = None
    study_geography: str | None = None
    unit: str | None = None
    setting: str | None = None
    study_design: str | None = None
    quote: str | None = None
    quote_verified: bool | None = None
    groups: dict[str, str] = Field(default_factory=dict)


class IcfFindingOut(FindingBaseOut):
    """An implementation-context finding, discriminated by ``profile='icf'``."""

    profile: Literal["icf"] = "icf"
    context_type: str
    claim: str
    context_label: str | None = None
    intervention: str
    outcome: str | None = None
    unit: str | None = None
    setting: str | None = None
    study_geography: str | None = None
    study_design: str | None = None
    claim_level: str | None = None
    claim_basis: str | None = None
    level: str | None = None
    resource_requirements: str | None = None
    workforce_requirements: str | None = None
    quote: str | None = None
    quote_verified: bool | None = None
    groups: dict[str, str] = Field(default_factory=dict)


type FindingOut = Annotated[IofFindingOut | IcfFindingOut, Field(discriminator="profile")]


class AuthorshipOut(BaseModel):
    """One author and their institutions, for display.

    Args:
        name: Author display name. For a policy document with no named
            people this is the issuing organisation (corporate author).
        institutions: Institution display names, possibly empty.
    """

    name: str
    institutions: list[str] = Field(default_factory=list)


class SourceTagOut(BaseModel):
    """One source tag assertion and its provenance."""

    tag: str
    tag_type: str
    asserted_by: str


class CitedInOut(BaseModel):
    """One latest-artefact claim which cites a source."""

    claim: str
    quote: str
    section_title: str


class SourceDossierOut(EvidenceItemOut):
    """The optional source dossier, including provenance and latest citations."""

    publisher: str | None = None
    record_type: str | None = None
    language: str | None = None
    doi: str | None = None
    cited_by_count: int | None = None
    fwci: float | None = None
    tags: list[SourceTagOut] = Field(default_factory=list)
    cited_in: list[CitedInOut] = Field(default_factory=list)
    authorships: list[AuthorshipOut] = Field(default_factory=list)


class DecisionOut(BaseModel):
    """One entry in the paginated decision log.

    Args:
        sequence: The underlying event's `event_log` sequence.
        occurred_at: When the decision was recorded.
        kind: Decision kind.
        summary: Human-readable summary of the decision.
        decided_by: Who decided, when known.
        detail: Optional structured detail.
        capability_run_id: The walk the underlying event belongs to, when
            the event carries a run (task 045) — lets the thread tell a
            hidden child walk's lines from its parent's. Null otherwise.
        actor_display: The display name of the person who acted (task 058,
            round 10), never an email; null for Policy Atlas's own acts. The
            summary already names them ("You" for the reader).
        actor_is_viewer: Whether the person who acted is the reader; null
            when no person acted (Policy Atlas's acts, a step's line).
    """

    sequence: int
    occurred_at: datetime
    kind: str
    summary: str
    decided_by: DecidedBy | None = None
    detail: dict[str, Any] | None = None
    capability_run_id: uuid.UUID | None = None
    actor_display: str | None = None
    actor_is_viewer: bool | None = None


class CitationOut(BaseModel):
    """One citation attached to a citation-type claim.

    Args:
        citation_id: Durable citation identity — the key for the
            chunk-context endpoint (`GET .../citations/{citation_id}/context`).
        n: Reference number (matches a `ReferenceOut.n`).
        source_id: The cited document's task source identity, when the
            citation resolves to one (joins to the sources/dossier surface).
        source_title: Cited source's title (envelope metadata).
        quote: The quoted span from the source.
        appraisal_label: Optional appraisal label.
        evidence_type: The cited document's classified evidence type — the
            input the appraisal rubric scores from.
        text_basis: The cited document's extraction basis (`abstract_only`
            or `full_text`), when known (task 046).
    """

    citation_id: uuid.UUID
    n: int
    source_id: uuid.UUID | None = None
    source_title: str
    quote: str
    appraisal_label: str | None = None
    evidence_type: str | None = None
    text_basis: str | None = None


class GapCaveatOut(BaseModel):
    """The evidence-coverage caveat accompanying a gap claim."""

    search_space: str | None = None
    adequacy_verdict: str | None = None
    verdict_origin: str | None = None


class GapOut(BaseModel):
    """A structured gap explanation attached to one claim."""

    grade: str | None = None
    caveat: GapCaveatOut | None = None
    inferred: bool | None = None


class ThemeSourceOut(BaseModel):
    """One source contributing to a theme or grouping reference.

    Args:
        source_id: The task's source identity.
        title: Display title of the source.
    """

    source_id: uuid.UUID
    title: str


class ThemeRefItemOut(BaseModel):
    """One named durable theme or grouping reference.

    Args:
        name: Display name for the theme or group.
        description: Optional concise description.
        size: Optional number of members.
        facet: Grouping facet, when this is a group reference.
        sources: Resolved member sources, when member identities are available.
    """

    name: str
    description: str | None = None
    size: int | None = None
    facet: str | None = None
    sources: list[ThemeSourceOut] | None = None


class ThemeRefOut(BaseModel):
    """The durable themes or groups a theme claim describes.

    Args:
        source: Whether the references are characterisation themes or groups.
        base: Optional source-data basis recorded by synthesis.
        items: Resolved named references.
    """

    source: Literal["characterisation", "grouping"]
    base: str | None = None
    items: list[ThemeRefItemOut]


class ClaimOut(BaseModel):
    """One span-anchored claim annotation within a block.

    Args:
        claim_id: The claim's identity.
        claim_type: Annotation type.
        text: The spanned text.
        span: Character offsets `[start, end]` into the block's `prose`, or
            `None`.
        citations: Citations attached to this claim (citation-type only).
        grounding_tier: The grounding judge's verdict on the claim, when it
            was checked (task 058, round 13: the claim's, not each citation's).
        grounding_rationale: The judge's recorded reason for the verdict.
        theme: Named themes or groups referenced by a theme claim.
        flags: Why a baseline sentence was flagged (for example ``numbers``:
            a figure not found in the cited lines); empty when it was not.
    """

    claim_id: uuid.UUID
    claim_type: ClaimType
    text: str
    span: tuple[int, int] | None = None
    citations: list[CitationOut] = Field(default_factory=list)
    grounding_tier: str | None = None
    grounding_rationale: str | None = None
    weakly_grounded: bool | None = None
    gap: GapOut | None = None
    theme: ThemeRefOut | None = None
    flags: list[str] = Field(default_factory=list)


class BlockOut(BaseModel):
    """One prose block within an artefact section.

    Args:
        block_id: The block's identity.
        prose: The block's final persisted prose.
        claims: Span-anchored claim annotations over `prose`.
        gaps: Deprecated legacy coverage gaps. New structured gaps are carried
            by `ClaimOut.gap`; this field remains empty for new artefacts.
    """

    block_id: uuid.UUID
    prose: str
    claims: list[ClaimOut] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)


class CaseStudyCardOut(BaseModel):
    """One case-study programme card within the case-studies section.

    Args:
        card_id: Stable card identity.
        title: Programme name (place — instrument).
        prose: Short mechanism prose.
        claims: Span-anchored claim annotations within `prose`.
        result_claim_id: The claim carrying the programme's primary result,
            or ``None`` when the binding degrades.
        strength: Appraisal label of the cited evidence, when known.
        design: Evidence type / study design, when known.
        since_year: Earliest cited publication year, when known.
    """

    card_id: uuid.UUID
    title: str
    prose: str
    claims: list[ClaimOut] = Field(default_factory=list)
    result_claim_id: uuid.UUID | None = None
    strength: str | None = None
    design: str | None = None
    since_year: int | None = None


class SectionOut(BaseModel):
    """One artefact section.

    Args:
        title: Section title.
        role: Section role (determines page position).
        nav_label: Short scannable name for the contents list, or `None` for
            an artefact produced before the label existed. Absence is a normal
            state: the client falls back to a shortened title.
        blocks: The section's prose blocks, in order.
        cards: Case-study cards (populated only for ``case_studies`` sections).
        summary: Verified summary for a single-block section, if available.
        summary_status: Summary production state for a single-block section.
    """

    title: str
    role: SectionRole
    focus: str | None = None
    nav_label: str | None = None
    blocks: list[BlockOut] = Field(default_factory=list)
    cards: list[CaseStudyCardOut] = Field(default_factory=list)
    summary: str | None = None
    summary_status: Literal["pending", "verified", "failed"] | None = None


class ReferenceOut(BaseModel):
    """One numbered reference in the artefact's reference list.

    Args:
        n: Reference number.
        source_id: The task's document, or `None` for a source with no task edge.
        title: Reference title.
        year: Publication year, or `None` if unknown.
        venue: Publication venue, or `None` if unknown.
        url: Optional reference URL.
        authorships: Authors and their institutions, for display.
    """

    n: int
    source_id: uuid.UUID | None = None
    title: str
    year: int | None = None
    venue: str | None = None
    url: str | None = None
    authorships: list[AuthorshipOut] = Field(default_factory=list)


class CoverageSnapshotOut(BaseModel):
    """The artefact's embedded coverage snapshot.

    Args:
        source_count: Number of sources underlying the artefact.
        study_types: Counts by study type.
        year_range: Inclusive `[min_year, max_year]`, or `None`.
        included: Number of sources included.
        screened_out: Number of sources screened out.
    """

    source_count: int | None = None
    study_types: dict[str, int] = Field(default_factory=dict)
    year_range: tuple[int, int] | None = None
    included: int | None = None
    screened_out: int | None = None


class MostRelevantNoteOut(BaseModel):
    """A grounded one-liner note for a top cited source.

    Args:
        source_id: The task source identity.
        note: One-sentence note restating only supplied evidence.
    """

    source_id: str
    note: str


class ArtefactOut(BaseModel):
    """The `artefact` read model — the synthesised evidence base.

    Args:
        artefact_id: The artefact's durable identity — the id a chat's
            entry-context chip binds to (029 strand 6).
        title: Artefact title.
        question: The evidence question the artefact answers.
        coverage_snapshot: Embedded coverage snapshot.
        sections: Artefact sections, in final page order.
        references: Numbered reference list.
        most_relevant_notes: Grounded notes for top cited sources.
        full_report_intro: Generated introduction to the full-report body, when present.
        summary: Artefact-level summary, if produced.
        summary_status: Artefact-level summary production state.
        template: Which write-up template produced this artefact
            (`"baseline"` for an options-scoping baseline; absent on every
            Evidence search report). Read straight off the roll-up — the
            client never derives it (task 044, C18).
        depth_label: How deep the pass behind this artefact went, in the
            words the roll-up recorded (`"scoping pass"` for a baseline).
        created_at: When the artefact was written.
    """

    artefact_id: uuid.UUID
    title: str
    question: str
    coverage_snapshot: CoverageSnapshotOut
    sections: list[SectionOut] = Field(default_factory=list)
    references: list[ReferenceOut] = Field(default_factory=list)
    most_relevant_notes: list[MostRelevantNoteOut] = Field(default_factory=list)
    full_report_intro: str | None = None
    summary: str | None = None
    summary_status: Literal["pending", "verified", "failed"] | None = None
    template: str | None = None
    depth_label: str | None = None
    created_at: datetime


class CoverageOut(BaseModel):
    """The `coverage` read model — the composed one-line coverage sentence.

    Args:
        sentence: The composed coverage sentence (stop condition + adequacy).
        base: Structured basis the sentence was composed from.
    """

    sentence: str
    base: dict[str, Any] = Field(default_factory=dict)
    backends: list[str] = Field(default_factory=list)
    backends_detail: list[CoverageBackendDetailOut] = Field(default_factory=list)


class CoverageQueryOut(BaseModel):
    """One completed query and its result count for a public backend.

    Args:
        query: The query as written.
        results: The records the call returned.
        query_id: The query's key for the sources filter
            (`GET /tasks/{id}/evidence?query=`; task 058, round 12).
    """

    query: str
    results: int
    query_id: int


class CoveragePassOut(BaseModel):
    """One citations or lookup pass of a finished search (task 058, round 11).

    Args:
        pass_: `citations` (the works citing the best-connected sources) or
            `lookup` (cited works or documents fetched by id). Serialised as
            `pass`.
        query: The pass in words, as a finished search names it: "Followed
            citations from 40 sources", "Looked up 120 cited works",
            "Looked up 30 cited documents". Never its ids.
        results: The records the pass's calls returned.
        query_id: The pass's key for the sources filter
            (`GET /tasks/{id}/evidence?query=`; task 058, round 12): the
            records every call of the pass returned.
    """

    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    pass_: Literal["citations", "lookup"] = Field(alias="pass")
    query: str
    results: int
    query_id: int


class CoverageBackendDetailOut(BaseModel):
    """Post-run source counts for one public backend.

    ``relevant`` is deliberately task-wide in C.1; per-query relevance
    was not recorded and is therefore absent. ``queries`` are the written
    searches (topic and semantic); ``passes`` the citations and lookup passes
    in the order they ran (round 11). ``results`` counts both.
    """

    backend: str
    results: int
    relevant: int
    queries: list[CoverageQueryOut] = Field(default_factory=list)
    passes: list[CoveragePassOut] = Field(default_factory=list)


class ChunkContextOut(BaseModel):
    """The chunk-context read model for a cited span (the 008 seam).

    Args:
        context: Context text, clamped to a character window around the
            cited span. Truncated edges are snapped to a word boundary and
            marked with ``...``.
        span_start: Start offset of the clamped context.
        span_end: End offset of the clamped context.
        clamped: Whether the window was clamped (hit a chunk boundary).
        previous: Short tail of the previous chunk, only when the window
            reaches the start of this chunk; otherwise omitted.
        next: Short head of the next chunk, only when the window reaches
            the end of this chunk; otherwise omitted.
        authorships: Authors and their institutions, for display.
    """

    context: str
    span_start: int
    span_end: int
    clamped: bool
    previous: str | None = None
    next: str | None = None
    year: int | None = None
    venue: str | None = None
    authorships: list[AuthorshipOut] = Field(default_factory=list)


# --- The options-scoping longlist (11) ---
#
# Assembled from the longlist walk's records, never written by a model:
# the option rows, the run-keyed ``longlist_result`` (themes, coverage,
# judgements, guesses, counts) and the membership rows. Names on the wire are
# the product's; nothing here ever says "how sure" (ruling 33).

#: Where an option came from: clustered from documents, suggested by Policy
#: Atlas, drawn from the linked Evidence search's report, or added by the user.
OptionOrigin = Literal["clustered", "suggested", "from_evidence_search", "added_by_you"]

#: An option's state. "No in-scope evidence" is a condition, not a state.
OptionState = Literal["included", "excluded"]

#: An option's place on the shortlist: a Policy Atlas pick, a
#: place the user added, or a pick the user removed. Mirrors
#: `schema.OPTION_SHORTLIST_STATES`.
ShortlistState = Literal["proposed", "added_by_you", "set_aside"]

#: How an option relates to the measures already in place, for the home
#: government. Mirrors `schema.OPTION_STATUSES`.
OptionStatus = Literal["in_place", "in_place_in_part", "announced", "ended", "none_found"]

#: Who excluded an option: the constrain step, or the user.
ExclusionBy = Literal["constrain", "user"]

#: What a document does with an option's intervention (comparators never
#: count as membership, so they have no value here).
OptionDocumentRole = Literal["evaluated", "described", "recommended", "mentioned"]

#: A constraint judgement's verdict.
JudgementVerdict = Literal["passes", "breaks", "cannot_check"]

#: A reasoned guess's leaning.
GuessLeaning = Literal["likely_meets", "likely_falls_short", "cannot_say"]

#: A relation from this option's side: ``part_of`` (this option is a part of
#: the other, a package) or ``has_part`` (this option is the package).
OptionRelationKind = Literal["part_of", "has_part"]


class LonglistCountsOut(BaseModel):
    """The list view's header counts.

    Read from the option rows as they stand (a user exclusion counts at
    once); ``themes`` is the longlist run's.

    Args:
        options: Options on the longlist.
        themes: Themes.
        included: Options included.
        excluded: Options excluded.
        no_in_scope: Included options with no in-scope evidence.
        none_fits: Options no lever type fits.
    """

    options: int
    themes: int
    included: int
    excluded: int
    no_in_scope: int
    none_fits: int


class LonglistThemeOut(BaseModel):
    """One theme: a generated grouping of options in the problem's own words.

    Args:
        theme_id: Stable theme identity.
        name: Theme name.
        description: One-line description.
        option_ids: The theme's options, in display order.
        document_count: The theme's distinct documents across its options,
            each counted once (task 058, round 14): the rows
            `GET /tasks/{id}/evidence?theme=` lists.
    """

    theme_id: uuid.UUID
    name: str
    description: str
    option_ids: list[uuid.UUID] = Field(default_factory=list)
    document_count: int = 0


class ExclusionOut(BaseModel):
    """Why an option is excluded.

    Args:
        constraint: The constraint it breaks, or "your decision".
        reason: The reason, in words.
        by: Who excluded it.
    """

    constraint: str
    reason: str
    by: ExclusionBy


class RelationOut(BaseModel):
    """A relation between two options, read from this option's side.

    Args:
        kind: ``part_of`` (this option is part of the other) or ``has_part``
            (the other is part of this one).
        other_option_id: The other option.
        other_name: The other option's name.
    """

    kind: OptionRelationKind
    other_option_id: uuid.UUID
    other_name: str


class EvaluatedCountryOut(BaseModel):
    """One country the option was evaluated in, for the evidence signal.

    Task 046, amendment 4 (R76; S29): the top level of the documents with an
    ``evaluated`` member, resolved to one short English name; a country the
    resolver does not know is kept as written.

    Args:
        country: The country's short English name.
        documents: Its evaluating documents (DOI-collapsed).
    """

    country: str
    documents: int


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
ProfileMark = Literal["less", "more"]
AuthorityLabel = Literal["within_your_power", "needs_action_by", "unclear"]


class ProfileLineOut(BaseModel):
    """One line of an option's profile (task 046, R37).

    Args:
        key: The line: cost, time to set up, time to effect, workforce, who
            decides, dependencies, coordination or delivery complexity.
        sentence: The line, in one sentence.
        mark: `less` · `more` when the option stands out on this line against
            the other options of the list; `null` otherwise, and always for
            `who_decides` and `dependencies`.
    """

    key: ProfileLineKey
    sentence: str
    mark: ProfileMark | None = None


class OptionProfileOut(BaseModel):
    """What the option would take, in eight lines and its delivery setting.

    Policy Atlas's estimate before assessment, not a finding.

    Args:
        lines: The eight lines, in display order.
        settings: The delivery setting, main first, then the second; empty
            when none is named (R41).
        acts_on: Whom the option acts on directly, the model's words in its
            order (task 058, round 12); empty for a whole-system instrument and
            for a profile written before round 12.
    """

    lines: list[ProfileLineOut]
    settings: list[str]
    acts_on: list[str] = Field(default_factory=list)


class AuthorityOut(BaseModel):
    """Who can act on the option (task 046, R43): a label, not a verdict.

    Args:
        label: `within_your_power` · `needs_action_by` · `unclear`.
        body: The body that must act, when the label is `needs_action_by`.
        reason: Why, in one sentence.
    """

    label: AuthorityLabel
    body: str | None = None
    reason: str | None = None


class OutcomeCountOut(BaseModel):
    """The documents of one plan outcome (task 046, amendment 3, R56).

    Args:
        outcome: The plan's outcome, in its words.
        documents: Documents of any role that report it (DOI-collapsed).
        evaluated: Of those, the documents that evaluate the option against it.
    """

    outcome: str
    documents: int
    evaluated: int = 0


class OutcomeCountsOut(BaseModel):
    """How many documents evaluate the option, and against which outcomes (R42).

    Args:
        evaluating_documents: Documents that evaluate the option.
        by_outcome: The count for each plan outcome, in the plan's order.
    """

    evaluating_documents: int = 0
    by_outcome: list[OutcomeCountOut] = Field(default_factory=list)


class ShortlistStateOut(BaseModel):
    """An option's place on the shortlist (task 055).

    Args:
        state: `proposed` (Policy Atlas's pick), `added_by_you`, or
            `set_aside` (a pick the user removed).
        reason: The one-line reason for a Policy Atlas pick; `null` otherwise.
    """

    state: ShortlistState
    reason: str | None = None


#: An option assessment's state: on its way, then ``assessed`` or ``failed``.
AssessmentState = Literal[
    "queued", "searching", "reading", "analysing", "writing", "assessed", "failed"
]


class OptionAssessmentStateOut(BaseModel):
    """The state of an option's latest assessment, as lists and cards show it.

    Args:
        state: Where the assessment stands.
        failure_reason: Why it failed, in plain words; `null` unless `failed`.
        current: Whether it is of the option's current design version.
        capability_run_id: The assessment run (the parent walk) that made
            it; `null` when that run is not known.
    """

    state: AssessmentState
    failure_reason: str | None = None
    current: bool
    capability_run_id: uuid.UUID | None = None


class AssessmentSearchOut(BaseModel):
    """One planned search of an assessment.

    Args:
        source: The source searched (``openalex`` or ``overton``).
        query: The query as run.
        why: Why it was planned.
    """

    source: str
    query: str
    why: str | None = None


class AssessmentLaneOut(BaseModel):
    """One lane of an assessment's search plan ("What we searched for").

    Args:
        lane: ``effects``, ``schemes``, ``here``, ``delivery``, ``against`` or ``relatives``.
        searches: The lane's searches.
    """

    lane: str
    searches: list[AssessmentSearchOut]


class AssessmentBasisOut(BaseModel):
    """What a page rests on.

    Args:
        searches_planned: Searches the plan named.
        searches_run: Searches run.
        documents_found: Documents the searches found.
        held: Documents kept after the screen.
        read_in_full: Kept documents read in full.
        abstract_only: Kept documents read as abstract only.
        lanes: The search plan, lane by lane.
    """

    searches_planned: int = 0
    searches_run: int = 0
    documents_found: int = 0
    held: int = 0
    read_in_full: int = 0
    abstract_only: int = 0
    lanes: list[AssessmentLaneOut] = Field(default_factory=list)


class ChainBoxOut(BaseModel):
    """One box of an option's chain, in a Theory of change layer.

    Args:
        key: The box's key in the chain.
        layer: ``input``, ``output``, ``outcome_short``, ``outcome_long`` or ``impact``.
        text: What happens there.
    """

    key: str
    layer: str
    text: str


class PlacementOut(BaseModel):
    """One document judged against one step of the chain.

    Args:
        document_id: The task's document (task source snapshot).
        document: Its handle, as the page's citations name it.
        title: Its title.
        support: ``strong``, ``weak``, ``mixed``, ``refutes`` or ``not_about``.
        quote: The words that show it; `null` for ``not_about``.
        line_from: The first line of the quote in the document, when found.
        line_to: The last line of the quote.
        relevance: How directly it tests the step, 0 to 3.
        relevance_reason: What set the relevance.
        weight: Its weight on the evidence plot, as Theory of change weighs a
            judged document: quality × relevance ÷ 9 (0 to 1).
    """

    document_id: uuid.UUID
    document: str
    title: str | None = None
    support: str
    quote: str | None = None
    line_from: int | None = None
    line_to: int | None = None
    relevance: int
    relevance_reason: str | None = None
    weight: float


class StepVerdictOut(BaseModel):
    """A step's balance: Theory of change's verdict over its placements, with its figures.

    Args:
        verdict: The verdict key.
        label: The verdict in words.
        near_threshold: One more document could change it.
        total_weight: The documents' total weight.
        mean_support: The weight-averaged support, -2 to +2.
        refute_share: The share of the weight that refutes.
        n_documents: Documents that support or refute the step in any way.
    """

    verdict: str
    label: str
    near_threshold: bool
    total_weight: float
    mean_support: float
    refute_share: float
    n_documents: int


class SchemeCountOut(BaseModel):
    """A step's placements counted by scheme: one scheme counts once.

    Args:
        supporting: Schemes whose documents support the step.
        mixed: Schemes whose documents are mixed.
        refuting: Schemes whose documents refute it.
        no_scheme: Placed documents on no scheme.
    """

    supporting: int = 0
    mixed: int = 0
    refuting: int = 0
    no_scheme: int = 0


class ChainStepOut(BaseModel):
    """One step of an option's chain: a claim, its documents and its balance.

    Args:
        key: The step's id, as the page's paragraphs name it.
        source: The box it leaves.
        target: The box it leads to.
        sentence: The claim.
        known: What is known about it, in plain words.
        conditions: At most two conditions it depends on.
        critical: Whether it is the leap (the critical link).
        verdict: Its balance.
        by_scheme: Its placements counted by scheme.
        placements: The documents judged against it.
    """

    key: str
    source: str
    target: str
    sentence: str
    known: str = ""
    conditions: list[str] = Field(default_factory=list)
    critical: bool
    verdict: StepVerdictOut
    by_scheme: SchemeCountOut
    placements: list[PlacementOut]


class OptionChainOut(BaseModel):
    """An option's chain, stacked from the option to the impact.

    Args:
        boxes: The boxes, from the option to the impact.
        steps: The steps, in order.
        leap: The key of the step that is the leap.
        leap_why: Why it is the leap.
        form_problems: Form problems the chain kept after its one repair.
    """

    boxes: list[ChainBoxOut]
    steps: list[ChainStepOut]
    leap: str | None = None
    leap_why: str | None = None
    form_problems: list[str] = Field(default_factory=list)


class PreferenceCheckOut(BaseModel):
    """One plan preference checked against the option.

    Args:
        id: The preference's id in the plan.
        preference: The preference in the user's words.
        result: ``met``, ``not_met`` or ``cannot_check``.
        reason: One sentence of reason.
    """

    id: str
    preference: str
    result: Literal["met", "not_met", "cannot_check"]
    reason: str


class OptionRatingsOut(BaseModel):
    """The page's line of ratings, in plain words."""

    potential_impact: str
    how_sure: str
    tried: str
    in_place_now: str
    cost: str
    main_condition: str


class RowCiteOut(BaseModel):
    """One citation of a table row.

    Args:
        document: The document's handle.
        task_source_snapshot_id: The task's document.
        line_from: The first cited line.
        line_to: The last cited line.
    """

    document: str
    task_source_snapshot_id: uuid.UUID
    line_from: int
    line_to: int


class SchemeRowOut(BaseModel):
    """One row of the schemes table ("Where it has been tried")."""

    scheme: str
    place: str
    period: str
    what_was_done: str
    state_now: str
    evaluated_by: str
    comparable_because: str | None = None
    cites: list[RowCiteOut]


class ConditionRowOut(BaseModel):
    """One row of the conditions table ("Would it work in ...")."""

    condition: str
    state_here: Literal["in_place", "could_be_arranged", "absent", "not_known"]
    basis: str
    cites: list[RowCiteOut]


class TakesRowOut(BaseModel):
    """One line of the "What it would take" table."""

    line: str
    words: str
    cites: list[RowCiteOut]


class EvidenceParagraphOut(BaseModel):
    """Which step of the chain one paragraph of "What the evidence shows" is about.

    Args:
        index: The paragraph's place in the section's block (blank-line separated), from 0.
        step: The step's key; `null` for a paragraph about no one step.
    """

    index: int
    step: str | None = None


class PageSectionOut(BaseModel):
    """One section of an option's page.

    Args:
        key: The section's key.
        heading: Its heading.
        summary: Its verified summary, or `null`.
        block_id: Its block in the page's artefact.
        paragraphs: For "What the evidence shows", the step of each paragraph.
    """

    key: str
    heading: str
    summary: str | None = None
    block_id: uuid.UUID
    paragraphs: list[EvidenceParagraphOut] = Field(default_factory=list)


class OptionAssessmentOut(BaseModel):
    """An option's latest assessment: of its current design version, else of any.

    The page fields are `null` (or empty) until the page is written.

    Args:
        option_assessment_id: The assessment.
        option_id: The option.
        state: Where the assessment stands.
        failure_reason: Why it failed, in plain words; `null` unless `failed`.
        generation: Which run of this option and design version it is (1 first).
        design_version: The design version assessed.
        current: Whether that is the option's current design version.
        headline: The page's one-line headline.
        ratings: The page's ratings, in plain words.
        basis: What the page rests on, with the search plan by lane.
        chain: The option's chain, its claims, their placements and balances.
        preference_checks: Each plan preference, met or not, with its reason.
        artefact_id: The page's artefact.
        page: The page in the shape ``GET /tasks/{task_id}/artefact`` returns.
        sections: The page's sections, with the step of each evidence paragraph.
        schemes: The schemes table.
        conditions: The conditions table.
        takes: The "What it would take" table.
    """

    option_assessment_id: uuid.UUID
    option_id: uuid.UUID
    state: AssessmentState
    failure_reason: str | None = None
    generation: int
    design_version: int
    current: bool
    headline: str | None = None
    ratings: OptionRatingsOut | None = None
    basis: AssessmentBasisOut | None = None
    chain: OptionChainOut | None = None
    preference_checks: list[PreferenceCheckOut] = Field(default_factory=list)
    artefact_id: uuid.UUID | None = None
    page: ArtefactOut | None = None
    sections: list[PageSectionOut] = Field(default_factory=list)
    schemes: list[SchemeRowOut] = Field(default_factory=list)
    conditions: list[ConditionRowOut] = Field(default_factory=list)
    takes: list[TakesRowOut] = Field(default_factory=list)


class AssessmentsStartedOut(BaseModel):
    """An assessment run just opened.

    Args:
        capability_run_id: The run's walk.
        option_assessment_ids: The assessments it makes, one for each option,
            in shortlist order.
    """

    capability_run_id: uuid.UUID
    option_assessment_ids: list[uuid.UUID]


#: What the evidence would support considering next for one option.
ReportNextStep = Literal[
    "full_appraisal",
    "pilot_with_evaluation",
    "only_in_some_settings",
    "wait_for_named_evidence",
    "set_aside",
]


class ReportCoverOut(BaseModel):
    """One option the report compares.

    Args:
        option_id: The option.
        name: Its name now.
        design_version: The design version the report compared.
    """

    option_id: uuid.UUID
    name: str
    design_version: int


class ReportComparisonRowOut(BaseModel):
    """One row of the report's comparison table, in plain words.

    The first row is current policy continuing (``current_policy`` true, no
    option); every other row is one compared option, in the report's order.

    Args:
        option_id: The option; `null` for the current-policy row.
        current_policy: Whether this is the current-policy row.
        name: The option's name now; `null` for the current-policy row.
        potential_impact: The cell.
        strength_of_evidence: The cell.
        cost: The cell.
        deliverability_and_timescale: The cell.
        main_risk: The cell.
        next_step: What the evidence would support considering next; `null`
            for the current-policy row.
    """

    option_id: uuid.UUID | None = None
    current_policy: bool
    name: str | None = None
    potential_impact: str
    strength_of_evidence: str
    cost: str
    deliverability_and_timescale: str
    main_risk: str
    next_step: ReportNextStep | None = None


class ScopingReportOut(BaseModel):
    """The task's latest report over the assessed options.

    Args:
        report_id: The report row.
        generation: Which report of the task it is (1 first).
        created_at: When it was written.
        scope_line: How many options it compares and where, and how many
            shortlisted options could not be assessed.
        covers: The options it compares, in its order.
        out_of_date: Whether the shortlisted options assessed now differ from
            those it covers: an option assessed since, an assessed option
            taken off, or a covered option's design moved on. Shortlisted
            options not assessed (see `to_assess`) do not count.
        comparison: The comparison table, current policy first.
        page: The report in the shape ``GET /tasks/{task_id}/artefact`` returns.
        sections: Its sections.
    """

    report_id: uuid.UUID
    generation: int
    created_at: datetime
    scope_line: str | None = None
    covers: list[ReportCoverOut]
    out_of_date: bool
    comparison: list[ReportComparisonRowOut]
    page: ArtefactOut | None = None
    sections: list[PageSectionOut] = Field(default_factory=list)


class ReportOptionOut(BaseModel):
    """An option named by the report read.

    Args:
        option_id: The option.
        name: Its name.
    """

    option_id: uuid.UUID
    name: str


class TaskReportOut(BaseModel):
    """The report read: the latest report, or why there is none.

    Args:
        report: The latest report; `null` when the task has none.
        reason: With no report: `none_assessed` (no shortlisted option is
            assessed), `one_assessed` (one is; see `option`) or `not_written`
            (two or more are, but no report was written). `null` with a report.
        option: With `one_assessed`, that option.
        to_assess: How many shortlisted options have no assessed assessment
            at their current design version.
    """

    report: ScopingReportOut | None = None
    reason: Literal["none_assessed", "one_assessed", "not_written"] | None = None
    option: ReportOptionOut | None = None
    to_assess: int


class ReportRewriteOut(BaseModel):
    """A report rewrite just opened.

    Args:
        capability_run_id: The walk that writes the report.
    """

    capability_run_id: uuid.UUID


class StatusBasisOut(BaseModel):
    """What an option's status rests on.

    Args:
        where: Where the matching measure applies; `null` for `none_found`.
        date: When it started, is due to start or ended (`YYYY`, `YYYY-MM`
            or `YYYY-MM-DD`); `null` when the measures give none.
        phrase: A few words naming what exists (`in_place_in_part`) or what
            was announced (`announced`); `null` otherwise.
        home_government: The government the status is for.
        measures: The names of the matching measures.
    """

    where: str | None = None
    date: str | None = None
    phrase: str | None = None
    home_government: str | None = None
    measures: list[str] = Field(default_factory=list)


class MaturityOut(BaseModel):
    """How well tried an option is, read from its coverage (task 055, item 7).

    Args:
        rung: `proposal_only` (no document names it) · `described` (documents
            describe or recommend it) · `evaluated` (a document measured an
            effect) · `reviewed` (a systematic review or meta-analysis did).
        design_mix: The evaluating documents' evidence types as text, most
            frequent first; empty when none evaluated it.
        none_in_your_setting: It was evaluated, but not in the plan's Where
            country.
        latest_evaluation_year: The newest evaluating document's year.
        stale: The newest evaluation is more than five years old.
    """

    rung: Literal["proposal_only", "described", "evaluated", "reviewed"]
    design_mix: str = ""
    none_in_your_setting: bool = False
    latest_evaluation_year: int | None = None
    stale: bool = False


class OptionSummaryOut(BaseModel):
    """One option as the list view and the grid show it.

    Args:
        option_id: Stable option identity.
        name: Option name.
        description: One-sentence description.
        outcomes_served: The plan's outcomes the option serves.
        origin: Where it came from.
        state: Included or excluded.
        exclusion: Why it is excluded; `null` when included.
        no_in_scope_evidence: Included, but none of its documents passes the
            plan's evidence restriction.
        primary_lever_type: The primary lever type; `null` when none fits or
            the option is not typed yet.
        lever_none_fits_reason: Why no lever type fits.
        secondary_lever_types: The other lever types it also touches.
        ambition: `less` · `more` · `null`: how big a proposal the option is
            against the baseline, compared with the other options of the list;
            `null` when it does not stand out or is not profiled yet.
        ambition_reason: The one-line justification.
        profile: What the option would take (task 046); `null` when the
            option has no complete profile.
        authority: Who can act on it (task 046, R43); `null` when none was
            recorded.
        taxonomy_version: The lever-type list version it was typed under.
        document_count: Its documents (DOI-collapsed).
        evaluated_count: Documents that evaluate it.
        relations: Its relations to other options.
        search_pending: An option added since the build whose own option
            search is still running or paused; its counts read zero until it ends.
        from_section: The Evidence search report section a *from your
            evidence search* option was drawn from; `null` for any other
            origin, or when the section was not recorded (task 045, F3).
        also_found_as: The names of the duplicates merged into this option
            (their documents are its documents); empty when none.
        lever_reason: One sentence on why the option has its lever type,
            when the typing pass recorded one; `null` otherwise (task 046,
            R29).
        evaluated_countries: The countries of its evaluating documents, the
            plan's Where country first, then most documents first (task 046,
            amendment 4, R76); empty when no evaluation gives a country.
        outcomes_evaluated: The plan outcomes at least one evaluating
            document measured (R76).
        outcomes_total: The outcome count of the plan the longlist was built
            from (R76).
        shortlist: Its place on the shortlist (task 055); `null` when it
            holds none.
        maturity: Its maturity rung (task 055); `null` for a longlist
            written before the rung existed.
        status: How it relates to the measures already in place; `null`
            until it is marked. Any status can be shortlisted.
        status_basis: What the status rests on; `null` until it is marked.
        status_also_in: The other places it is already in force.
        would_be_new: One sentence on what choosing it could still add;
            `null` until it is marked.
        assessment: Its latest assessment's state (of its current design
            version, else of any); `null` when it has none.
    """

    option_id: uuid.UUID
    name: str
    description: str
    outcomes_served: list[str] = Field(default_factory=list)
    origin: OptionOrigin
    state: OptionState
    exclusion: ExclusionOut | None = None
    no_in_scope_evidence: bool = False
    primary_lever_type: str | None = None
    lever_none_fits_reason: str | None = None
    lever_reason: str | None = None
    secondary_lever_types: list[str] = Field(default_factory=list)
    ambition: ProfileMark | None = None
    ambition_reason: str | None = None
    profile: OptionProfileOut | None = None
    authority: AuthorityOut | None = None
    taxonomy_version: str | None = None
    document_count: int = 0
    evaluated_count: int = 0
    relations: list[RelationOut] = Field(default_factory=list)
    search_pending: bool = False
    from_section: str | None = None
    also_found_as: list[str] = Field(default_factory=list)
    evaluated_countries: list[EvaluatedCountryOut] = Field(default_factory=list)
    outcomes_evaluated: int = 0
    outcomes_total: int = 0
    shortlist: ShortlistStateOut | None = None
    maturity: MaturityOut | None = None
    status: OptionStatus | None = None
    status_basis: StatusBasisOut | None = None
    status_also_in: list[str] = Field(default_factory=list)
    would_be_new: str | None = None
    assessment: OptionAssessmentStateOut | None = None


class LeverTypeOut(BaseModel):
    """One lever type of the taxonomy the options were typed against.

    Args:
        key: The stored value and display label.
        definition: One line saying how the state acts under this type.
    """

    key: str
    definition: str


class ShortlistOut(BaseModel):
    """The latest shortlist proposal on a longlist (task 055).

    Args:
        note: The proposal's short "what this leaves out" note; `null` before
            the first proposal.
        provenance: How the proposal was made (prompt version, model,
            appetite, plan version, …); empty before the first proposal.
        places_target: How many places a proposal fills to.
        stale: The proposal does not match the plan's current risk appetite,
            or a built longlist has no proposal yet. The view then asks the
            user to press Suggest more to re-propose.
        note_stale: The note was written against other places than the
            shortlist now holds (task 058, round 14): `POST
            /tasks/{id}/shortlist/note` rewrites it. `false` with no note.
    """

    note: str | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)
    places_target: int = 5
    stale: bool
    note_stale: bool = False


class LonglistOut(BaseModel):
    """The `longlist` read model: the options grouped by theme, with their states.

    Args:
        run_id: The longlist component run the longlist came from.
        capability_run_id: The longlist walk that run belonged to.
        plan_version: The plan version the longlist was built from.
        counts: The header counts.
        themes: The themes, in display order.
        unthemed_option_ids: Options in no theme (including options added
            since the build).
        options: Every option of the task, themed ones first in theme order.
        lever_types: The lever-type list the options were typed against, in
            order (the grid's rows).
        lever_type_definitions: The same list with each type's one-line
            definition (the list view's group headings).
        lever_type_definitions_by_version: Every lever-type taxonomy version's
            definitions, keyed by version, so an option typed under an
            earlier version can show that version's wording (task 046).
        taxonomy_version: The lever-type list version.
        depth_label: The depth label every longlist surface carries.
        shortlist: The latest shortlist proposal (task 055).
        plan_inputs_changed: The current approved plan differs from the plan
            the longlist was built from in a field the longlist reads, so a
            rebuild would give a different longlist. A change to the risk
            appetite alone leaves it false (task 055, A6).
        question: The current approved plan's question (the page heading).
        where: The current approved plan's setting, e.g. "England".
        risk_appetite: The current approved plan's risk appetite.

    The last three repeat plan fields so a public link, which cannot read
    the owner-only plan, shows the same heading and words as the owner.
    """

    run_id: uuid.UUID
    capability_run_id: uuid.UUID | None = None
    plan_version: int
    counts: LonglistCountsOut
    themes: list[LonglistThemeOut] = Field(default_factory=list)
    unthemed_option_ids: list[uuid.UUID] = Field(default_factory=list)
    options: list[OptionSummaryOut] = Field(default_factory=list)
    lever_types: list[str] = Field(default_factory=list)
    lever_type_definitions: list[LeverTypeOut] = Field(default_factory=list)
    lever_type_definitions_by_version: dict[str, list[LeverTypeOut]] = Field(
        default_factory=dict
    )
    taxonomy_version: str | None = None
    depth_label: Literal["scoping pass"] = "scoping pass"
    shortlist: ShortlistOut
    plan_inputs_changed: bool = False
    question: str | None = None
    where: str | None = None
    risk_appetite: ScopingRiskAppetite | None = None


class EvidenceProfileOut(BaseModel):
    """An option's source-quality profile — what the evidence base holds so far.

    Every count is of documents, DOI-collapsed. Display only; never a verdict.

    Args:
        outcome_counts: The documents that evaluate the option, by plan
            outcome (task 046, R42; amendment 4, R79).
    """

    outcome_counts: OutcomeCountsOut = Field(default_factory=OutcomeCountsOut)


class JudgementOut(BaseModel):
    """One constraint judgement on the option's current design version.

    Args:
        constraint_id: The constraint's id (`req-N`, or a default screen:
            `relevant` · `distinct` · `in_scope`).
        constraint_text: The constraint, in words.
        verdict: Passes, breaks or cannot be checked.
        reason: Why.
    """

    constraint_id: str
    constraint_text: str
    verdict: JudgementVerdict
    reason: str


class GuessOut(BaseModel):
    """One reasoned guess on a preference: Policy Atlas's reasoning, not evidence.

    Args:
        constraint_id: The preference's id (`pref-N`).
        constraint_text: The preference, in words.
        guess: The guess, in words.
        leaning: Which way it leans.
    """

    constraint_id: str
    constraint_text: str
    guess: str
    leaning: GuessLeaning


class InScopeOut(BaseModel):
    """The in-scope check against the plan's evidence restriction.

    Args:
        restriction: The restriction, in words.
        in_scope_documents: Its documents that pass the restriction.
        documents: Its documents.
    """

    restriction: str
    in_scope_documents: int
    documents: int


class OptionDocumentOut(BaseModel):
    """One document behind an option ("Show the documents"), one per document.

    Args:
        task_source_snapshot_id: This task's document row, when the task holds one.
        title: The document's title.
        role: What the document does with the intervention.
        evidence_type: Its evidence type, when classified.
        tier: Its quality tier label, when appraised.
        year: Its publication year, when the metadata has one.
        authors: Its authors' names, in order, as the reference line names
            them (task 058, round 12); empty when unknown.
        venue: Where it was published, as the evidence row's `venue`
            (task 058, round 12), or `None`.
        place: Where it was studied: its where-tried top level.
        programme_name: The programme name of its first member record under
            the option (by role order); `null` when none is given or the
            document is a linked finding (task 046, amendment 4, R81).
        tried_on_kind: That record's unit as its folded Tried on kind (its
            own word when the fold has none).
        measured: The plan outcome that record measures, in the plan's words,
            else its outcome as its folded Measures kind.
        place_detail: That record's place below the document's country, when
            it adds one.
        records_count: The document's member records under the option (0 for
            a linked finding).
    """

    task_source_snapshot_id: uuid.UUID | None = None
    title: str
    role: OptionDocumentRole
    evidence_type: str | None = None
    tier: str | None = None
    year: int | None = None
    authors: list[str] = Field(default_factory=list)
    venue: str | None = None
    place: str | None = None
    programme_name: str | None = None
    tried_on_kind: str | None = None
    measured: str | None = None
    place_detail: str | None = None
    records_count: int = 0


class OptionRecordOut(BaseModel):
    """One intervention profile record of a document, under one option (R67).

    The record in its own words, as the extraction wrote it: the source
    dossier's slot shows it in place of findings on an options-scoping task
    (task 046, amendment 3).

    Args:
        option_id: The option the record is a member of.
        option_name: That option's name.
        record_id: The intervention profile record.
        intervention: The intervention, as the document names it.
        setting: Where it was delivered, as the document says.
        unit: What it was tried on (the unit), as the document says.
        outcome: The outcomes measured, as the document says.
        study_geography: Where it was studied, as the document says.
        role: What the document does with the intervention.
    """

    option_id: uuid.UUID
    option_name: str
    record_id: uuid.UUID
    intervention: str
    setting: str | None = None
    unit: str | None = None
    outcome: str | None = None
    study_geography: str | None = None
    role: OptionDocumentRole


class SourceRecordsOut(BaseModel):
    """The `source records` read model: a document's records under the options.

    One entry per (option, record), the document's DOI twins in this task
    included; empty when no record of the document is a member of an option
    (the dossier then shows the document's findings, B8).

    Args:
        task_source_snapshot_id: The document row the dossier opened.
        records: The records, options by name, then by role, then oldest first.
    """

    task_source_snapshot_id: uuid.UUID
    records: list[OptionRecordOut] = Field(default_factory=list)


class PlaceSentenceOut(BaseModel):
    """One place of an option's evaluating documents and its sentence (task 046, amendment 4, R80).

    Args:
        place: The place: a country's short English name, or after the
            countries "Several countries", "Place not stated" or "Other".
        sentence: What the evaluations in that place are.
        generated: The sentence was generated and passed the trace check;
            ``false`` for the code-built template.
        where: The place is the plan's Where country.
    """

    place: str
    sentence: str
    generated: bool
    where: bool


class OptionOut(OptionSummaryOut):
    """The `option` read model: the option card, assembled (D15).

    Args:
        design: The specified design.
        design_features: The design's defining features.
        evidence: The source-quality profile.
        judgements: The constraint judgements on the current design version.
        guesses: The reasoned guesses on the current design version.
        in_scope: The in-scope check, when the plan restricts the evidence.
        documents: The documents behind it, one per membership row.
        run_id: The longlist component run its coverage came from; `null`
            before a longlist is built.
        capability_run_id: The longlist walk that run belonged to.
        plan_version: The plan version that longlist was built from.
        place_sentences: One sentence per place of its evaluating documents,
            in the card's order: the plan's Where country first, "No single
            place" last (task 046, amendment 4, R80).
    """

    design: OptionDesignOut
    design_features: list[str] = Field(default_factory=list)
    evidence: EvidenceProfileOut
    judgements: list[JudgementOut] = Field(default_factory=list)
    guesses: list[GuessOut] = Field(default_factory=list)
    in_scope: InScopeOut | None = None
    documents: list[OptionDocumentOut] = Field(default_factory=list)
    run_id: uuid.UUID | None = None
    capability_run_id: uuid.UUID | None = None
    plan_version: int | None = None
    place_sentences: list[PlaceSentenceOut] = Field(default_factory=list)


class OptionAddIn(BaseModel):
    """Add an option by hand: the user's words (the button's path, D13).

    Args:
        text: The option, in the user's words.
    """

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=OPTION_TEXT_MAX)


class OptionExcludeIn(BaseModel):
    """Exclude an option, optionally with the user's reason.

    Args:
        reason: Why, in the user's words; blank or absent is recorded empty.
    """

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=OPTION_TEXT_MAX)


class OptionIncludeIn(BaseModel):
    """Include an option again, optionally with the user's reason.

    Args:
        reason: Why, in the user's words.
    """

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=OPTION_TEXT_MAX)


class OptionAddedOut(BaseModel):
    """An option added by hand, and the option search it opened.

    Args:
        option: The new option's card.
        opened_run: The option search (a walk with no parent) it opened, or
            ``None`` while that search is still queued on the option-search
            pool (task 045, A4).
    """

    option: OptionOut
    opened_run: LatestRun | None = None


#: Where an option's own search stands: no child walk yet,
#: the walk running or paused, the walk finished with a result, or the walk
#: ended without one (failed, aborted or interrupted).
OptionSearchStatus = Literal["queued", "searching", "searched", "failed"]


class OptionProgressOut(BaseModel):
    """One option row while the longlist is being built (task 058, N22).

    Args:
        option_id: The option's identity.
        name: Its name.
        description: Its one-line description.
        origin: Where it came from.
        state: Included or excluded.
        merged_into_option_id: The kept option a duplicate was folded into,
            or `None`.
        search_status: Where the option's own search stands.
        found: How many sources that search found (its acquire count), or
            `None` until the search has finished acquiring.
    """

    option_id: uuid.UUID
    name: str
    description: str
    origin: OptionOrigin
    state: OptionState
    merged_into_option_id: uuid.UUID | None = None
    search_status: OptionSearchStatus
    found: int | None = None


class OptionsOut(BaseModel):
    """The `options` read: every option row of the task, with its search (N22).

    Served from the end of the suggest stage, before the longlist exists; an
    empty list before suggest has written any option.

    Args:
        options: The task's options, oldest first.
    """

    options: list[OptionProgressOut] = Field(default_factory=list)

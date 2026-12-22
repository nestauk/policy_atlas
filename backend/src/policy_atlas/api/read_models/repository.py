"""Batched SQLAlchemy Core projections for the API's durable read models."""

from __future__ import annotations

import html
import re
import uuid
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from functools import cmp_to_key
from typing import Any, Literal, cast
from urllib.parse import urlsplit

import structlog
from sqlalchemy import func, literal, or_, select, union_all
from sqlalchemy.engine import Connection

from policy_atlas.api.contract import (
    EVIDENCE_STATUS_INCLUDED,
    ArtefactOut,
    AuthorityOut,
    AuthorshipOut,
    BlockOut,
    CaseStudyCardOut,
    ChunkContextOut,
    CitationOut,
    CitedInOut,
    ClaimOut,
    CoverageBackendDetailOut,
    CoverageOut,
    CoveragePassOut,
    CoverageQueryOut,
    CoverageSnapshotOut,
    DecisionOut,
    EvidenceItemOut,
    EvidenceProfileOut,
    ExclusionOut,
    FacetGroupsOut,
    FindingOut,
    FunnelOut,
    GapOut,
    GroupOut,
    GroupsOut,
    GuessOut,
    IcfFindingOut,
    InScopeOut,
    IofFindingOut,
    IofStatisticsOut,
    JudgementOut,
    LandscapeOut,
    LeverTypeOut,
    LonglistCountsOut,
    LonglistOut,
    LonglistThemeOut,
    MaturityOut,
    MostRelevantNoteOut,
    OptionDesignOut,
    OptionDocumentOut,
    OptionOut,
    OptionProfileOut,
    OptionProgressOut,
    OptionRecordOut,
    OptionSearchStatus,
    OptionsOut,
    OptionSummaryOut,
    OutcomeCountOut,
    OutcomeCountsOut,
    Page,
    PageMeta,
    ProfileLineOut,
    ReferenceOut,
    RelationOut,
    SectionOut,
    ShortlistOut,
    ShortlistStateOut,
    SourceDossierOut,
    SourceRecordsOut,
    SourceTagOut,
    StatusBasisOut,
    ThemeOut,
    ThemeRefItemOut,
    ThemeRefOut,
    ThemeSourceOut,
)
from policy_atlas.api.contract.read_models import (
    EvaluatedCountryOut,
    OptionAssessmentStateOut,
    PlaceSentenceOut,
)
from policy_atlas.api.lifecycle import LIFECYCLE_EVENT_KINDS, both_generations
from policy_atlas.api.read_models import history
from policy_atlas.api.stage_vocabulary import activity
from policy_atlas.core import run_status
from policy_atlas.core.quote_match import build_basis, locate_unique_span
from policy_atlas.core.run_status import parentless_walk
from policy_atlas.core.schema import (
    GROUPING_FACETS,
    OPTION_SHORTLIST_STATES,
    addressable_unit,
    annotation,
    artefact,
    baseline_measure,
    block,
    capability_run,
    characterisation_result,
    chunk,
    citation,
    event_log,
    evidence_scope,
    extraction_result,
    finding_reference_union,
    grouping_result,
    implementation_context_finding,
    intervention_outcome_finding,
    intervention_profile_record,
    longlist_result,
    option,
    option_membership,
    option_relation,
    runs,
    search_coverage_record,
    selection_result,
    source_appraisal_result,
    source_classification_result,
    source_extraction_record,
    source_snapshot,
    source_tag,
    synthesis_result,
    task_link,
    task_plan,
    task_source_snapshot,
    tss_owns_snapshot,
)
from policy_atlas.evidence_search.assess.appraise import UNRATED_LABEL, appraisal_label
from policy_atlas.evidence_search.assess.screen import effective_screen_rows
from policy_atlas.evidence_search.extract.extract import record_ids_by_profile
from policy_atlas.evidence_search.extract.interventions_records import (
    PROFILE_ID as INTERVENTIONS_PROFILE_ID,
)
from policy_atlas.evidence_search.sourcing.ingest_full_text import (
    NOT_READ_YET_REASONS as _NOT_READ_YET_REASONS,
)
from policy_atlas.options_scoping.assess.store import OPTION_ASSESSMENT_IDS_KEY, latest_assessments
from policy_atlas.options_scoping.labels import DocumentLabels, labels_for_snapshots
from policy_atlas.options_scoping.longlist.coverage import (
    ROLE_BUCKETS,
    CoverageMember,
    document_key,
    empty_coverage,
    fold_kind,
    fold_lookup,
    fold_programme_names,
    normalise_doi,
    option_coverage,
    plan_outcome_named,
    stored_folds,
)
from policy_atlas.options_scoping.longlist.maturity import maturity_of
from policy_atlas.options_scoping.longlist.where_tried import (
    COUNTRY_DISPLAY_NAMES,
    NOT_STATED,
    country_level,
    document_where,
    names_country,
    resolve_country,
)
from policy_atlas.options_scoping.longlist_intent import longlist_plan_data
from policy_atlas.options_scoping.option_profile.lever_types import (
    LEVER_TYPE_KEYS,
    LEVER_TYPES,
    TAXONOMY_VERSION,
)
from policy_atlas.options_scoping.option_profile.option_profile import PLACE_SENTENCES_KEY
from policy_atlas.options_scoping.option_profile.place_sentences import (
    PlaceDocument,
    group_places,
    metadata_year,
    place_detail,
    place_name,
    template_sentence,
)
from policy_atlas.options_scoping.shortlist.shortlist import (
    SHORTLIST_PROPOSED as SHORTLIST_PROPOSED,
)
from policy_atlas.options_scoping.shortlist.shortlist_note import PLACE_STATES, note_stale
from policy_atlas.runtime.capability_registry import (
    OPTIONS_SCOPING,
    THEORY_OF_CHANGE,
    capability_of_task,
    expect_scoping_plan,
    latest_approved_plan_row,
    validate_plan,
)
from policy_atlas.runtime.scoping_plan import (
    ASSESSMENT_PURPOSE,
    PROFILE_LINE_KEYS,
    ScopingPlan,
    longlist_inputs,
    shortlist_proposal_stale,
)
from policy_atlas.runtime.steering_events import canonical_actor
from policy_atlas.runtime.steering_history import steering_history


def _metadata_text(metadata: Mapping[str, Any], key: str) -> str | None:
    value = metadata.get(key)
    return value if isinstance(value, str) and value else None


#: Roles saved after the body sections, in the order they are saved.
_LATE_SAVED_ROLES = ("key_findings", "case_studies")


def _save_rank(
    parsed_specs: Sequence[tuple[Mapping[str, Any], uuid.UUID]],
) -> dict[uuid.UUID, tuple[int, int]]:
    """Rank each block by the order synthesis saved it (task 058, round 7).

    The roll-up lists blocks in page order (key findings and case studies
    first); synthesis saves the body sections first, in that order, then the
    key findings, then the case studies.
    """
    ranks: dict[uuid.UUID, tuple[int, int]] = {}
    for position, (spec, block_id) in enumerate(parsed_specs):
        role = spec.get("role")
        group = _LATE_SAVED_ROLES.index(role) + 1 if role in _LATE_SAVED_ROLES else 0
        ranks[block_id] = (group, position)
    return ranks


def _annotation_order(
    row: Any, rank_by_block: Mapping[uuid.UUID, tuple[int, int]]
) -> tuple[tuple[int, int], int, int, str]:
    """Sort key for an annotation: its block's save rank, then its span, then its id."""
    locator = row.locator if isinstance(row.locator, Mapping) else {}
    start, end = locator.get("start"), locator.get("end")
    return (
        rank_by_block.get(row.block_id, (3, 0)),
        start if isinstance(start, int) else -1,
        end if isinstance(end, int) else -1,
        str(row.annotation_id),
    )


def _title(metadata: Mapping[str, Any], locator: str) -> str:
    title = _metadata_text(metadata, "title")
    return html.unescape(title) if title else locator


def _abstract_fields(
    metadata: Mapping[str, Any],
) -> tuple[str | None, Literal["provider", "llm_description"] | None]:
    """The document's description and its provenance label, dossier-identical."""
    abstract = _metadata_text(metadata, "abstract")
    if abstract is None:
        return None, None
    raw_source = _metadata_text(metadata, "abstract_source")
    return abstract, "llm_description" if raw_source == "llm_description" else "provider"


def _year(metadata: Mapping[str, Any]) -> int | None:
    value = metadata.get("publication_year", metadata.get("year"))
    return value if isinstance(value, int) and not isinstance(value, bool) else None


@dataclass(frozen=True)
class _LineRecord:
    """One intervention record behind a document line (task 046, amendment 4, R81; S30)."""

    record_id: uuid.UUID
    role: str
    created_at: Any
    programme_name: str | None
    unit: str | None
    outcome: str | None
    outcome_tag: str | None
    study_country: str | None
    study_geography: str | None
    setting: str | None = None


@dataclass(frozen=True)
class _LineContext:
    """What a document line's record fields are read through: the list's folds, the plan."""

    tried_on: Mapping[str, str]
    measures: Mapping[str, str]
    plan_outcomes: Sequence[str]


def _line_context(option_profile: object, plan_outcomes: Sequence[str]) -> _LineContext:
    """The stored folding maps (none before the profile has run) and the plan's outcomes."""
    folds = stored_folds(option_profile)
    return _LineContext(
        tried_on=fold_lookup(folds, "tried_on") or {},
        measures=fold_lookup(folds, "measures") or {},
        plan_outcomes=list(plan_outcomes),
    )


def clean_text(value: str | None) -> str | None:
    """Collapse a text's whitespace; ``None`` when nothing is left."""
    if value is None:
        return None
    text = " ".join(value.split())
    return text or None


def _folded_name(name: str | None, names: Mapping[str, str] | None) -> str | None:
    """The group's shown spelling of a programme name (task 046, amendment 4, R88; S33)."""
    if name is None or names is None:
        return name
    return names.get(name, name)


def _first_line_record(records: Sequence[_LineRecord]) -> _LineRecord:
    """The record a document line's fields come from: by role order, then its words.

    The same rule as the profile step's ``place_sentences._first_member``, so
    the document line and the place sentence read one record (review of task
    046, 2026-10-12); a membership row carries no creation time.
    """
    rank = {role: index for index, role in enumerate(ROLE_BUCKETS)}
    return min(
        records,
        key=lambda record: (
            rank.get(record.role, len(rank)),
            tuple(
                clean_text(value) or ""
                for value in (
                    record.programme_name,
                    record.unit,
                    record.outcome,
                    record.setting,
                    record.study_geography,
                    record.study_country,
                )
            ),
            str(record.record_id),
        ),
    )


def _record_line_fields(
    records: Sequence[_LineRecord],
    top: str,
    context: _LineContext,
    names: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """A document line's record fields from its member records under the option (S30).

    The first record by role order (:data:`ROLE_BUCKETS`, the option
    profile's order), then ``created_at``, then record id supplies them:
    the raw programme name; the unit through the Tried on map; the plan
    outcome's text when the outcome tag names one, else the outcome through
    the Measures map (the record's own word when a map lacks it); the
    geography when it is a place below the document's top level (not the
    record's own country, not under "multiple countries"). No record (a
    linked finding) gives no fields and a count of 0 (contract review C6).

    Args:
        records: The document's member records under the option, DOI twins
            together.
        top: The document's top level.
        context: The folds and the plan.
        names: The option's programme-name fold (``fold_programme_names``
            over every member record); the raw name when ``None``.

    Returns:
        ``programme_name`` · ``tried_on_kind`` · ``measured`` ·
        ``place_detail`` · ``records_count``.
    """
    if not records:
        return {
            "programme_name": None,
            "tried_on_kind": None,
            "measured": None,
            "place_detail": None,
            "records_count": 0,
        }
    first = _first_line_record(records)
    measured = plan_outcome_named(first.outcome_tag, context.plan_outcomes)
    if measured is None:
        measured = fold_kind(context.measures, first.outcome)
    detail = place_detail(first.study_country, first.study_geography, top)
    return {
        "programme_name": _folded_name(clean_text(first.programme_name), names),
        "tried_on_kind": fold_kind(context.tried_on, first.unit),
        "measured": measured,
        "place_detail": detail,
        "records_count": len(records),
    }


#: One record behind a document: ``(document key, document, quality score,
#: (study_country, study_geography), the intervention record or ``None`` for a
#: linked finding)``.
_DocumentEntry = tuple[
    str, OptionDocumentOut, int | None, tuple[str | None, str | None], _LineRecord | None
]


@dataclass(frozen=True)
class _DocumentLine:
    """One collapsed document line with what the place sentences read beside it.

    The first record's own ``unit``, ``setting``, ``outcome`` and
    ``study_geography`` (task 046, amendment 4, S31) and the quality score.
    """

    document: OptionDocumentOut
    quality_score: int | None
    unit: str | None = None
    setting: str | None = None
    outcome: str | None = None
    study_geography: str | None = None


def _collapse_document_lines(
    entries: list[_DocumentEntry], context: _LineContext | None = None
) -> list[_DocumentLine]:
    """One entry per document (task 046, amendment 3, R67), best first.

    Args:
        entries: ``(document key, document, quality score, (study_country,
            study_geography), record)`` per record.
        context: The folds and the plan the record fields are read through
            (task 046, amendment 4, S30); ``None`` reads them with no folds
            and no plan.

    Returns:
        One document per key: the task's own row as its id when any record
        has one, the highest role, the where-tried top level of all its
        records (R59, R72; a geography that is the record's own country is
        that country, S32), the first record's fields (S30), ordered
        evaluated first, then quality score descending (unrated last), then
        title and id; beside each, its quality score and its first record's
        own words (S31).
    """
    context = context or _LineContext(tried_on={}, measures={}, plan_outcomes=())
    rank = {role: index for index, role in enumerate(ROLE_BUCKETS)}
    groups: dict[str, list[tuple[OptionDocumentOut, int | None]]] = {}
    places: dict[str, list[tuple[str | None, str | None]]] = {}
    line_records: dict[str, list[_LineRecord]] = {}
    names = fold_programme_names(
        name
        for _key, _doc, _score, _place, record in entries
        if record is not None and (name := clean_text(record.programme_name)) is not None
    )
    for key, document, score, place, record in entries:
        groups.setdefault(key, []).append((document, score))
        places.setdefault(key, []).append(country_level(*place))
        if record is not None:
            line_records.setdefault(key, []).append(record)
    merged: list[_DocumentLine] = []
    for key, group in groups.items():
        best_role = min((doc.role for doc, _ in group), key=lambda role: rank[role])
        own = [item for item in group if item[0].task_source_snapshot_id is not None]
        document, score = min(
            own or group,
            key=lambda item: (
                -(item[1] if item[1] is not None else -1),
                item[0].title.casefold(),
                str(item[0].task_source_snapshot_id or ""),
            ),
        )
        top, _countries = document_where(places[key])
        records = line_records.get(key, [])
        fields = _record_line_fields(records, top, context, names)
        first = _first_line_record(records) if records else None
        merged.append(
            _DocumentLine(
                document=document.model_copy(update={"role": best_role, "place": top, **fields}),
                quality_score=score,
                unit=clean_text(first.unit) if first is not None else None,
                setting=clean_text(first.setting) if first is not None else None,
                outcome=clean_text(first.outcome) if first is not None else None,
                study_geography=(clean_text(first.study_geography) if first is not None else None),
            )
        )
    merged.sort(
        key=lambda line: (
            line.document.role != "evaluated",
            -(line.quality_score if line.quality_score is not None else -1),
            line.document.title.casefold(),
            str(line.document.task_source_snapshot_id or ""),
        )
    )
    return merged


def _venue(metadata: Mapping[str, Any]) -> str | None:
    return _metadata_text(metadata, "venue") or _metadata_text(metadata, "journal")


def _institution_names(raw: Any) -> list[str]:
    """Return string institution names; a non-list shape (e.g. a bare string,
    which would iterate per character) is malformed and yields none."""
    if not isinstance(raw, list):
        return []
    return [i for i in raw if isinstance(i, str) and i]


def _authorships(metadata: Mapping[str, Any]) -> list[AuthorshipOut]:
    """Return display authorships for a source, first non-empty rung wins.

    Args:
        metadata: Envelope (or chunk-owning envelope) metadata.

    Returns:
        Named authors with their institutions (OpenAlex-shaped provider
        data), else bare author names (a plainer provider shape), else a
        single Overton corporate author (the issuing organisation), else
        an empty list. Malformed provider shapes are skipped, never raised.
    """
    provider = metadata.get("provider_fields")
    provider = provider if isinstance(provider, Mapping) else {}
    raw_authorships = provider.get("authorships")
    if isinstance(raw_authorships, list):
        named = [
            AuthorshipOut(
                name=entry["author_name"],
                institutions=_institution_names(entry.get("institutions")),
            )
            for entry in raw_authorships
            if isinstance(entry, Mapping)
            and isinstance(entry.get("author_name"), str)
            and entry.get("author_name")
        ]
        if named:
            return named
    raw_authors = provider.get("authors")
    names: list[str] = []
    if isinstance(raw_authors, str) and raw_authors:
        names = [raw_authors]
    elif isinstance(raw_authors, list):
        names = [a for a in raw_authors if isinstance(a, str) and a]
    if names:
        return [AuthorshipOut(name=name) for name in names]
    publisher_org = _metadata_text(metadata, "publisher_org")
    if _metadata_text(metadata, "backend") == "overton" and publisher_org:
        return [AuthorshipOut(name=publisher_org)]
    return []


def _provider_landing_page(metadata: Mapping[str, Any]) -> str | None:
    """Return a retained provider URL without exposing provider metadata itself."""
    provider = metadata.get("provider_fields")
    if not isinstance(provider, Mapping):
        return None
    for key in ("document_url", "pdf_url"):
        value = provider.get(key)
        if isinstance(value, str) and value:
            return value
    for location_key in ("primary_location", "best_oa_location"):
        location = provider.get(location_key)
        if isinstance(location, Mapping):
            value = location.get("landing_page_url")
            if isinstance(value, str) and value:
                return value
    return None


def _url(metadata: Mapping[str, Any], source_locator: str | None = None) -> str | None:
    """Apply the public source-URL fallback ladder."""
    landing_page = _metadata_text(metadata, "landing_page_url")
    if landing_page is not None:
        return landing_page
    if source_locator:
        return source_locator
    provider_url = _provider_landing_page(metadata)
    if provider_url is not None:
        return provider_url
    doi = _metadata_text(metadata, "doi")
    return f"https://doi.org/{doi}" if doi is not None else None


#: The full-text snapshot, joined beside the envelope one (same table).
_full_text_snapshot = source_snapshot.alias("full_text_snapshot")

#: Where a collected full text came from: the per-task fetch address,
#: else the shared full-text snapshot's own locator (older rows).
_FULL_TEXT_LOCATOR = func.coalesce(
    task_source_snapshot.c.fetched_from, _full_text_snapshot.c.source_locator
).label("full_text_locator")

#: Europe PMC's full-text XML service address, which a reader is sent to as
#: the article's own page instead.
_EUROPE_PMC_XML_PATH = re.compile(r"^/europepmc/webservices/rest/(PMC\d+)/fullTextXML$")


def _full_text_url(full_text_status: str | None, locator: str | None) -> str | None:
    """The link a reader opens for a collected full text (task 058, round 12).

    Only when the text was collected (``ingested``) and the address is an
    http(s) URL with a host; the Europe PMC XML service maps to the article's
    reader page.

    Args:
        full_text_status: The document's ``full_text_status``.
        locator: Where its bytes came from (:data:`_FULL_TEXT_LOCATOR`).

    Returns:
        The URL, or ``None``.
    """
    if full_text_status != "ingested" or not locator:
        return None
    try:
        parts = urlsplit(locator)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    pmc = _EUROPE_PMC_XML_PATH.match(parts.path)
    if parts.hostname == "www.ebi.ac.uk" and pmc is not None:
        return f"https://europepmc.org/article/PMC/{pmc.group(1)}"
    return locator


#: Residual bucket for sources whose provider sent no publisher country.
#: A stable, public-vocabulary string: the frontend must not rename or
#: drop it, or the chart stops adding up to the population it draws.
GEOGRAPHY_NOT_REPORTED = "Not reported"

#: The evidence read's ``country`` value for the rows with no publisher
#: country, the link Landscape's "Not reported" row uses.
COUNTRY_NONE = "none"


def country_name(raw: str | None) -> str | None:
    """The short English name a publisher country is shown and filtered by.

    One name per country whichever way the provider spelled it (task 058,
    round 10): OpenAlex's ISO code ``GB``, Overton's ``UK`` and a written
    "United Kingdom" all read "United Kingdom", so the Landscape chart's row
    and the All sources filter it links to name the same set. A value the
    country tables do not know is kept as written.

    Args:
        raw: The provider's value, as :func:`publication_country` reads it.

    Returns:
        The country's display name, the value as written, or ``None`` when
        there is none.
    """
    text = raw.strip() if isinstance(raw, str) else ""
    if not text:
        return None
    if len(text) == 2 and text.isalpha() and text.upper() in COUNTRY_DISPLAY_NAMES:
        return COUNTRY_DISPLAY_NAMES[text.upper()]
    found = resolve_country(text)
    if found is not None and names_country(text):
        return found[1]
    return text


def publication_country(metadata: Mapping[str, Any]) -> str | None:
    """Read a document's publication country from its snapshot metadata.

    Shared by the source-geography chart and the options-scoping in-scope
    check (task 045, S9). The value is the provider's own: an ISO-3166
    alpha-2 code from OpenAlex, an Overton display name ("UK") from Overton.

    Args:
        metadata: The snapshot's envelope metadata.

    Returns:
        The publication country, or ``None`` when the provider sent none.
    """
    direct = _metadata_text(metadata, "publication_country")
    if direct is not None:
        return direct
    provider = metadata.get("provider_fields")
    if not isinstance(provider, Mapping):
        return None
    source = provider.get("source")
    if metadata.get("backend") == "overton" and isinstance(source, Mapping):
        country = source.get("country")
        return country if isinstance(country, str) and country else None
    location = provider.get("primary_location")
    if metadata.get("backend") == "openalex" and isinstance(location, Mapping):
        source = location.get("source")
        if isinstance(source, Mapping):
            country = source.get("country_code")
            return country if isinstance(country, str) and country else None
    return None


def _origin(origin: str, metadata: Mapping[str, Any]) -> Literal["OpenAlex", "Overton", "Uploaded"]:
    if origin == "uploaded":
        return "Uploaded"
    backend = metadata.get("backend")
    if backend == "overton":
        return "Overton"
    # Acquisition currently has only OpenAlex and Overton backends.  Keep the
    # public vocabulary closed rather than exposing the internal "acquired".
    return "OpenAlex"


def latest_row_by_id(rows: Iterable[Any], id_key: str, time_key: str) -> dict[uuid.UUID, Any]:
    """Pick the latest row per ``id_key``, comparing ``time_key`` timestamps.

    The shared effective-row discipline for every read model that resolves
    one durable id to its latest appraisal/classification/screen row
    (task 029 delta-review: exported so ``chat_turns`` reuses this instead of
    a second, parallel implementation).

    Args:
        rows: Rows carrying at least the ``id_key`` and ``time_key`` fields.
        id_key: Attribute name to group rows by.
        time_key: Attribute name whose later value wins within a group.

    Returns:
        A mapping from each distinct ``id_key`` value to its latest row.
    """
    latest: dict[uuid.UUID, Any] = {}
    for row in rows:
        key = cast(uuid.UUID, getattr(row, id_key))
        previous = latest.get(key)
        if previous is None or getattr(row, time_key) > getattr(previous, time_key):
            latest[key] = row
    return latest


def _latest_synthesis(conn: Connection, task_id: uuid.UUID) -> Any | None:
    return (
        conn.execute(
            select(synthesis_result)
            .where(synthesis_result.c.task_id == task_id)
            .order_by(
                synthesis_result.c.created_at.desc(), synthesis_result.c.synthesis_result_id.desc()
            )
            .limit(1)
        )
        .mappings()
        .one_or_none()
    )


def _latest_selection(conn: Connection, task_id: uuid.UUID) -> Any | None:
    return (
        conn.execute(
            select(selection_result)
            .where(selection_result.c.task_id == task_id)
            .order_by(
                selection_result.c.created_at.desc(), selection_result.c.selection_result_id.desc()
            )
            .limit(1)
        )
        .mappings()
        .one_or_none()
    )


def _selected_ids(value: Any) -> set[uuid.UUID]:
    selected: set[uuid.UUID] = set()
    if not isinstance(value, list):
        return selected
    for item in value:
        if not isinstance(item, Mapping):
            continue
        raw = item.get("tss_id")
        try:
            selected.add(uuid.UUID(str(raw)))
        except (TypeError, ValueError):
            continue
    return selected


def _cited_snapshot_ids(conn: Connection, artefact_id: uuid.UUID) -> set[uuid.UUID]:
    return set(
        conn.execute(
            select(chunk.c.source_snapshot_id)
            .distinct()
            .select_from(
                citation.join(annotation, citation.c.annotation_id == annotation.c.annotation_id)
                .join(chunk, citation.c.chunk_id == chunk.c.chunk_id)
                .join(block, block.c.block_id == annotation.c.block_id)
            )
            .where(block.c.artefact_id == artefact_id)
        ).scalars()
    )


def _effective_screens(conn: Connection, task_id: uuid.UUID) -> dict[uuid.UUID, Any]:
    effective = effective_screen_rows()
    rows = conn.execute(select(effective).where(effective.c.task_id == task_id)).all()
    return latest_row_by_id(rows, "task_source_snapshot_id", "screened_at")


def funnel_out(conn: Connection, task_id: uuid.UUID) -> FunnelOut:
    """Build full-flow counts, preserving missing-stage absence as ``None``."""
    found = int(
        conn.execute(
            select(func.count())
            .select_from(task_source_snapshot)
            .where(task_source_snapshot.c.task_id == task_id)
        ).scalar_one()
    )
    coverage_exists = (
        conn.execute(
            select(search_coverage_record.c.search_coverage_record_id)
            .where(search_coverage_record.c.task_id == task_id)
            .limit(1)
        ).scalar_one_or_none()
        is not None
    )
    effective = _effective_screens(conn, task_id)
    statuses = [row.status for row in effective.values()]
    # Distinct documents: a redrawn plan appraises a
    # document once per question; the `appraised=true` filter lists it once.
    appraised = int(
        conn.execute(
            select(func.count(func.distinct(source_appraisal_result.c.task_source_snapshot_id)))
            .where(source_appraisal_result.c.task_id == task_id)
        ).scalar_one()
    )
    full_text_rows = int(
        conn.execute(
            select(func.count())
            .select_from(task_source_snapshot)
            .where(
                task_source_snapshot.c.task_id == task_id,
                task_source_snapshot.c.full_text_status != "not_attempted",
            )
        ).scalar_one()
    )
    selection = _latest_selection(conn, task_id)
    extraction = conn.execute(
        select(extraction_result.c.extraction_result_id)
        .where(extraction_result.c.task_id == task_id)
        .limit(1)
    ).scalar_one_or_none()
    finding_count = int(
        conn.execute(
            select(func.count())
            .select_from(intervention_outcome_finding)
            .where(intervention_outcome_finding.c.task_id == task_id)
        ).scalar_one()
    ) + int(
        conn.execute(
            select(func.count())
            .select_from(implementation_context_finding)
            .where(implementation_context_finding.c.task_id == task_id)
        ).scalar_one()
    )
    synthesis = _latest_synthesis(conn, task_id)
    return FunnelOut(
        found=found if found or coverage_exists else None,
        relevant=sum(status == "relevant" for status in statuses) if statuses else None,
        screened_out=sum(status != "relevant" for status in statuses) if statuses else None,
        quality_checked=appraised if appraised else None,
        read_in_full=int(
            conn.execute(
                select(func.count())
                .select_from(task_source_snapshot)
                .where(
                    task_source_snapshot.c.task_id == task_id,
                    task_source_snapshot.c.full_text_status == "ingested",
                )
            ).scalar_one()
        )
        if full_text_rows
        else None,
        selected=len(_selected_ids(selection["selected"])) if selection is not None else None,
        findings=finding_count if extraction is not None else None,
        cited=len(_cited_snapshot_ids(conn, synthesis["artefact_id"]))
        if synthesis is not None
        else None,
    )


def landscape_out(
    conn: Connection, task_id: uuid.UUID, *, scope: Literal["cited"] | None = None
) -> LandscapeOut:
    """Return whole-screened-in or latest-artefact-cited distributions.

    Args:
        conn: Open database connection.
        task_id: Owning task.
        scope: ``"cited"`` restricts distributions to latest-artefact citations.

    Returns:
        Landscape distributions for the requested corpus scope.
    """
    relevant_ids = [
        key
        for key, value in _effective_screens(conn, task_id).items()
        if value.status == "relevant"
    ]
    if scope == "cited":
        synthesis = _latest_synthesis(conn, task_id)
        cited_snapshots = (
            _cited_snapshot_ids(conn, synthesis["artefact_id"]) if synthesis is not None else set()
        )
        if cited_snapshots:
            relevant_ids = list(
                conn.execute(
                    select(task_source_snapshot.c.task_source_snapshot_id).where(
                        task_source_snapshot.c.task_id == task_id,
                        task_source_snapshot.c.task_source_snapshot_id.in_(relevant_ids),
                        # Membership against a SET of candidate snapshots, not
                        # equality against one column — tss_owns_snapshot's
                        # `==` shape doesn't fit; stays hand-written.
                        (
                            task_source_snapshot.c.source_snapshot_id.in_(cited_snapshots)
                            | task_source_snapshot.c.full_text_snapshot_id.in_(cited_snapshots)
                        ),
                    )
                ).scalars()
            )
        else:
            relevant_ids = []
    if not relevant_ids:
        return LandscapeOut()
    base_rows = conn.execute(
        select(
            task_source_snapshot.c.task_source_snapshot_id,
            source_snapshot.c.metadata,
        )
        .select_from(
            # Explicit onclause: task_source_snapshot carries TWO FKs into
            # source_snapshot (envelope + full-text); the implicit join is ambiguous.
            task_source_snapshot.join(
                source_snapshot,
                task_source_snapshot.c.source_snapshot_id == source_snapshot.c.source_snapshot_id,
            )
        )
        .where(task_source_snapshot.c.task_source_snapshot_id.in_(relevant_ids))
    ).all()
    labels = labels_for_snapshots(
        conn, task_id=task_id, tss_ids=[row.task_source_snapshot_id for row in base_rows]
    )
    types: Counter[str] = Counter()
    years: Counter[str] = Counter()
    geographies: Counter[str] = Counter()
    for row in base_rows:
        metadata = row.metadata if isinstance(row.metadata, Mapping) else {}
        label = labels.get(row.task_source_snapshot_id)
        if label is not None and label.evidence_type is not None:
            types[label.evidence_type] += 1
        year = _year(metadata)
        if year is not None:
            years[str(year)] += 1
        # Honest absence (defect 3): a source whose provider sent no
        # publisher country is counted, never dropped, so the bars plus the
        # residual always equal the population drawn — at either scope, because
        # base_rows is already narrowed. An authorship country is never
        # substituted here; the slim authorships answer a different question.
        geography = country_name(publication_country(metadata))
        geographies[geography if geography is not None else GEOGRAPHY_NOT_REPORTED] += 1
    characterisation = conn.execute(
        select(characterisation_result.c.themes)
        .where(characterisation_result.c.task_id == task_id)
        .order_by(characterisation_result.c.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    themes: list[ThemeOut] = []
    relevant_id_set = set(relevant_ids)
    if isinstance(characterisation, Mapping) and isinstance(characterisation.get("themes"), list):
        for item in characterisation["themes"]:
            if isinstance(item, Mapping) and isinstance(item.get("name"), str):
                member_ids = _uuid_members(item.get("member_ids"))
                size: Any
                if scope == "cited":
                    size = sum(member_id in relevant_id_set for member_id in member_ids)
                    if size == 0:
                        continue
                else:
                    size = item.get("size")
                raw_theme_id = item.get("theme_id")
                try:
                    theme_id = uuid.UUID(raw_theme_id) if isinstance(raw_theme_id, str) else None
                except ValueError:
                    theme_id = None
                themes.append(
                    ThemeOut(
                        name=item["name"],
                        description=cast(str, item.get("description") or ""),
                        size=size if isinstance(size, int) else 0,
                        theme_id=theme_id,
                    )
                )
    return LandscapeOut(
        evidence_types=dict(types),
        years=dict(years),
        themes=themes,
        geographies=dict(geographies) if geographies else None,
    )


def groups_out(conn: Connection, task_id: uuid.UUID) -> GroupsOut:
    """Project the latest durable facet grouping payload."""
    payload = conn.execute(
        select(grouping_result.c.groups)
        .where(grouping_result.c.task_id == task_id)
        .order_by(grouping_result.c.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if not isinstance(payload, Mapping):
        return GroupsOut()
    facets: list[FacetGroupsOut] = []
    order = [*GROUPING_FACETS, *sorted(key for key in payload if key not in GROUPING_FACETS)]
    for facet in order:
        item = payload.get(facet)
        if not isinstance(item, Mapping):
            continue
        groups = [
            GroupOut(
                label=cast(str, group.get("label") or ""),
                description=cast(str, group.get("description") or ""),
                size=cast(int, group.get("size") or 0),
            )
            for group in item.get("groups", [])
            if isinstance(group, Mapping)
        ]
        residual = 0
        for key in ("ungrouped", "no_value"):
            value = item.get(key)
            if isinstance(value, Mapping) and isinstance(value.get("finding_ids"), list):
                residual += len(value["finding_ids"])
        facets.append(FacetGroupsOut(facet=facet, groups=groups, ungrouped=residual))
    return GroupsOut(facets=facets)


def _screen_event_reason(payload: Mapping[str, Any], status: str) -> str | None:
    """Pick the rep reason that explains the aggregated screen decision.

    Reps vote; the first reason from a rep agreeing with the final status
    wins ('unsure' votes count toward relevant, mirroring `_vote_decision`).
    No agreeing rep -> no reason: a disagreeing rep's text can argue the
    opposite of the shown status (review 028, security lane).
    """
    reps = payload.get("reps")
    if not isinstance(reps, list):
        return None
    candidates = [
        rep
        for rep in reps
        if isinstance(rep, Mapping) and isinstance(rep.get("reason"), str) and rep["reason"]
    ]
    for rep in candidates:
        decision = rep.get("decision")
        if decision == status or (status == "relevant" and decision == "unsure"):
            return cast(str, rep["reason"])
    return None


def _source_reason_maps(
    conn: Connection, task_id: uuid.UUID
) -> tuple[dict[uuid.UUID, str], dict[uuid.UUID, str]]:
    """Latest per-source screening/classification reasons from the event log.

    The assess LLMs' one-sentence reasons are event-payload-only (never
    result-row columns). Latest sequence wins, which tracks the effective
    screen for append-only re-screens; failed screens carry no decision and
    are skipped.
    """
    rows = conn.execute(
        select(event_log.c.event_type, event_log.c.payload)
        .where(
            event_log.c.task_id == task_id,
            event_log.c.event_type.in_(("source.screened", "source.classified")),
        )
        .order_by(event_log.c.sequence)
    ).all()
    screen_reasons: dict[uuid.UUID, str] = {}
    classification_reasons: dict[uuid.UUID, str] = {}
    for row in rows:
        payload = row.payload if isinstance(row.payload, Mapping) else {}
        try:
            tss_id = uuid.UUID(
                str(
                    payload.get("task_source_snapshot_id")
                    # Rows written before the project-to-task rename carry the old
                    # key; `event_log` is never rewritten.
                    or payload.get("project_source_snapshot_id")
                )
            )
        except (TypeError, ValueError):
            continue
        if row.event_type == "source.classified":
            reason = payload.get("reason")
            if isinstance(reason, str) and reason:
                classification_reasons[tss_id] = reason
        else:
            status = payload.get("status")
            if status not in ("relevant", "not_relevant"):
                continue
            reason = _screen_event_reason(payload, status)
            if reason is not None:
                screen_reasons[tss_id] = reason
    return screen_reasons, classification_reasons


def _expand_evidence_statuses(values: Iterable[str]) -> set[str]:
    """Expand the `Included` filter shortcut into its ladder positions."""
    expanded: set[str] = set()
    for value in values:
        if value == "Included":
            expanded.update(EVIDENCE_STATUS_INCLUDED)
        else:
            expanded.add(value)
    return expanded


def _read_depth(
    *, read_in_full: bool, status: str, screen_status: str | None, abstract: str | None
) -> Literal["full_text", "abstract", "title"] | None:
    """The read depth the sources table's Status column shows (task 058, round 13).

    The client's ``readDepthLabel``: the full text when it was collected; for
    a relevant or unavailable source, the abstract when it has one, else the
    title; no depth for the rest.
    """
    if read_in_full:
        return "full_text"
    if status == "unavailable" or screen_status == "relevant":
        return "abstract" if abstract and abstract.strip() else "title"
    return None


def _query_record_ids(
    conn: Connection, task_id: uuid.UUID, query_id: int
) -> tuple[str, set[str]] | None:
    """The backend and record ids one coverage row's search returned (round 12).

    ``query_id`` is a ``search.executed`` event's sequence, as the coverage
    read names its rows. A written query is that one call; a citations or
    lookup pass is every call of the same run, backend and verb. Events
    written before the ids were recorded carry none: an empty set.

    Returns:
        ``(backend, ids)``, or ``None`` when no search of this task has that key.
    """
    head = conn.execute(
        select(event_log.c.run_id, event_log.c.payload).where(
            event_log.c.task_id == task_id,
            event_log.c.sequence == query_id,
            event_log.c.event_type == "search.executed",
        )
    ).one_or_none()
    if head is None or not isinstance(head.payload, Mapping):
        return None
    backend = head.payload.get("backend")
    if not isinstance(backend, str):
        return None
    verb = head.payload.get("verb")
    payloads: list[Any] = [head.payload]
    if verb in _PASS_WORDS:
        payloads = list(
            conn.execute(
                select(event_log.c.payload).where(
                    event_log.c.task_id == task_id,
                    event_log.c.run_id == head.run_id,
                    event_log.c.event_type == "search.executed",
                    event_log.c.payload["backend"].astext == backend,
                    event_log.c.payload["verb"].astext == verb,
                )
            ).scalars()
        )
    ids: set[str] = set()
    for payload in payloads:
        values = payload.get("record_ids") if isinstance(payload, Mapping) else None
        if isinstance(values, list):
            ids.update(value for value in values if isinstance(value, str))
    return backend, ids


def evidence_page(
    conn: Connection,
    task_id: uuid.UUID,
    page: int,
    page_size: int,
    *,
    statuses: Iterable[str] | None = None,
    cited: bool | None = None,
    sort: Literal["title", "year", "type", "strength", "status", "relevance"] | None = None,
    order: Literal["asc", "desc"] | None = None,
    theme: uuid.UUID | None = None,
    origin: str | None = None,
    evidence_type: str | None = None,
    strength: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    country: str | None = None,
    query: int | None = None,
    depth: Literal["full_text", "abstract", "title"] | None = None,
    appraised: bool | None = None,
) -> Page[EvidenceItemOut]:
    """Return one evidence page, deriving status task-wide before paging.

    ``country`` keeps the sources whose publisher country is that country,
    by any spelling (:func:`country_name`); ``"none"`` (round 14) or
    ``"Not reported"`` keeps those with none, the Landscape chart's own
    bucket (task 058, round 10).

    ``theme`` keeps a characterisation theme's sources, or on an
    options-scoping task a longlist theme's: the documents of its options
    (task 058, round 14).

    ``query`` keeps the sources one search returned, named by the coverage
    row's ``query_id`` (:func:`_query_record_ids`, task 058, round 12): a
    row matches by its backend and backend record id. A key no search of this
    task has, or a search from before the ids were recorded, keeps nothing.

    ``depth`` keeps the rows the table's Status column shows at that read
    depth (:func:`_read_depth`); ``appraised`` keeps the documents the
    appraise stage scored (``True``) or did not (``False``), as the funnel's
    quality-checked row counts them (task 058, round 13).

    `status`/`cited`/`theme` filters are collection-true: status is derived for
    every task source (bounded — one task's worth of rows, the
    `funnel_out` precedent) before filtering and paginating, so
    `total_items` reflects the filtered collection, never the unfiltered
    task total or the page size. Sorting likewise runs over that complete
    collection before pagination; ingestion order remains the
    stable tie-breaker.
    """
    target_statuses = _expand_evidence_statuses(statuses) if statuses else None
    returned = _query_record_ids(conn, task_id, query) if query is not None else None
    if query is not None and (returned is None or not returned[1]):
        return Page(data=[], pagination=PageMeta(page=page, page_size=page_size, total_items=0))
    rows = conn.execute(
        select(
            task_source_snapshot.c.task_source_snapshot_id,
            task_source_snapshot.c.origin,
            task_source_snapshot.c.source_snapshot_id,
            task_source_snapshot.c.full_text_snapshot_id,
            task_source_snapshot.c.full_text_status,
            task_source_snapshot.c.full_text_error,
            source_snapshot.c.metadata,
            source_snapshot.c.source_locator,
            _FULL_TEXT_LOCATOR,
        )
        .select_from(
            # Explicit onclause — same two-FK ambiguity as landscape_out.
            task_source_snapshot.join(
                source_snapshot,
                task_source_snapshot.c.source_snapshot_id
                == source_snapshot.c.source_snapshot_id,
            ).outerjoin(
                _full_text_snapshot,
                task_source_snapshot.c.full_text_snapshot_id
                == _full_text_snapshot.c.source_snapshot_id,
            )
        )
        .where(task_source_snapshot.c.task_id == task_id)
        .order_by(
            task_source_snapshot.c.ingested_at.desc(),
            task_source_snapshot.c.task_source_snapshot_id.desc(),
        )
    ).all()
    screens = _effective_screens(conn, task_id)
    screen_reasons, classification_reasons = _source_reason_maps(conn, task_id)
    # One resolver for every label reader: own rows, then a
    # linked task's pinned walk for an inherited document, else absent.
    labels = labels_for_snapshots(
        conn, task_id=task_id, tss_ids=[row.task_source_snapshot_id for row in rows]
    )
    extracted = set(
        conn.execute(
            select(source_extraction_record.c.task_source_snapshot_id)
            .where(
                source_extraction_record.c.task_id == task_id,
                source_extraction_record.c.finding_count > 0,
            )
            .distinct()
        ).scalars()
    )
    selection = _latest_selection(conn, task_id)
    selected = _selected_ids(selection["selected"]) if selection is not None else set()
    synthesis = _latest_synthesis(conn, task_id)
    cited_snapshots = (
        _cited_snapshot_ids(conn, synthesis["artefact_id"]) if synthesis is not None else set()
    )
    appraised_sources = (
        set(
            conn.execute(
                select(source_appraisal_result.c.task_source_snapshot_id).where(
                    source_appraisal_result.c.task_id == task_id
                )
            ).scalars()
        )
        if appraised is not None
        else None
    )
    themed_sources = (
        set(
            conn.execute(
                select(source_tag.c.task_source_snapshot_id).where(
                    source_tag.c.task_id == task_id,
                    source_tag.c.theme_id == theme,
                )
            ).scalars()
        )
        # On an options-scoping task a longlist theme's id lists
        # the documents of its options. The two id spaces never collide.
        | _longlist_theme_sources(conn, task_id, theme)
        if theme is not None
        else None
    )
    wanted_country = (
        None
        if country is None
        else ""
        if country.strip() in (GEOGRAPHY_NOT_REPORTED, COUNTRY_NONE)
        else (country_name(country) or "").casefold()
    )
    sortable_items: list[tuple[EvidenceItemOut, int | None]] = []
    for row in rows:
        metadata = row.metadata if isinstance(row.metadata, Mapping) else {}
        screen = screens.get(row.task_source_snapshot_id)
        item_country = country_name(publication_country(metadata))
        if wanted_country is not None and (item_country or "").casefold() != wanted_country:
            continue
        if returned is not None and (
            metadata.get("backend") != returned[0]
            or metadata.get("backend_record_id") not in returned[1]
        ):
            continue
        # Python-side membership over an already-fetched row + a precomputed
        # set, not a SQL join — tss_owns_snapshot doesn't fit here.
        row_cited = (
            row.source_snapshot_id in cited_snapshots
            or row.full_text_snapshot_id in cited_snapshots
        )
        if row_cited:
            status, reason = "cited", None
        elif row.task_source_snapshot_id in extracted:
            status, reason = "findings_extracted", None
        elif row.task_source_snapshot_id in selected:
            status, reason = "selected", None
        elif (
            screen is not None
            and screen.status == "relevant"
            and row.full_text_status == "ingested"
        ):
            status, reason = "read_in_full", None
        elif (
            screen is not None
            and screen.status == "relevant"
            and row.full_text_status in {"fetch_failed", "parse_failed"}
            and row.full_text_error not in NOT_READ_YET_REASONS
        ):
            status, reason = "unavailable", row.full_text_error
        elif screen is not None and screen.status == "relevant":
            status, reason = ("not_selected", None) if selection is not None else ("relevant", None)
        elif screen is not None:
            status, reason = "screened_out", screen.screen_basis
        else:
            status, reason = "found", None
        if target_statuses is not None and status not in target_statuses:
            continue
        if cited is not None and row_cited != cited:
            continue
        if themed_sources is not None and row.task_source_snapshot_id not in themed_sources:
            continue
        label = labels.get(row.task_source_snapshot_id)
        quality_score = label.quality_score if label is not None else None
        item_origin = _origin(row.origin, metadata)
        evidence_type_value = label.evidence_type if label is not None else None
        tier = appraisal_label(quality_score, unrated=label is not None and label.unrated)
        year_value = _year(metadata)
        if origin is not None and item_origin != origin:
            continue
        if evidence_type is not None and evidence_type_value != evidence_type:
            continue
        if strength is not None and tier != strength:
            continue
        # Year bounds drop unknown-year rows — a bounded view never implies
        # an unknown year satisfied the bound.
        if (year_from is not None or year_to is not None) and (
            year_value is None
            or (year_from is not None and year_value < year_from)
            or (year_to is not None and year_value > year_to)
        ):
            continue
        abstract, abstract_source = _abstract_fields(metadata)
        if appraised_sources is not None and (
            (row.task_source_snapshot_id in appraised_sources) != appraised
        ):
            continue
        if depth is not None and (
            _read_depth(
                read_in_full=row.full_text_status == "ingested",
                status=status,
                screen_status=screen.status if screen is not None else None,
                abstract=abstract,
            )
            != depth
        ):
            continue
        sortable_items.append(
            (
                EvidenceItemOut(
                    source_id=row.task_source_snapshot_id,
                    title=_title(metadata, row.source_locator),
                    year=year_value,
                    venue=_venue(metadata),
                    origin=item_origin,
                    status=cast(Any, status),
                    status_reason=reason,
                    evidence_type=evidence_type_value,
                    appraisal_tier=tier,
                    cited=row_cited,
                    url=_url(metadata, row.source_locator),
                    screen_confidence=screen.screen_decision_confidence if screen else None,
                    screen_basis=screen.screen_basis if screen else None,
                    screen_stage=screen.screen_stage if screen else None,
                    screen_status=cast(Any, screen.status)
                    if screen
                    and screen.status in {"relevant", "not_relevant", "excluded_retracted"}
                    else None,
                    screen_reason=screen_reasons.get(row.task_source_snapshot_id),
                    classification_reason=classification_reasons.get(row.task_source_snapshot_id),
                    read_in_full=row.full_text_status == "ingested",
                    abstract=abstract,
                    abstract_source=abstract_source,
                    country=item_country,
                    full_text_url=_full_text_url(
                        row.full_text_status, row.full_text_locator
                    ),
                    full_text_status=cast(Any, row.full_text_status),
                ),
                quality_score,
            )
        )
    if sort is not None:
        direction = order or ("desc" if sort in ("year", "relevance") else "asc")

        def compare(
            left: tuple[EvidenceItemOut, int | None],
            right: tuple[EvidenceItemOut, int | None],
        ) -> int:
            return _compare_evidence_sort(left, right, sort=sort, direction=direction)

        sortable_items.sort(key=cmp_to_key(compare))
    items = [item for item, _score in sortable_items]
    total = len(items)
    page_items = items[(page - 1) * page_size : page * page_size]
    return Page(
        data=page_items, pagination=PageMeta(page=page, page_size=page_size, total_items=total)
    )


#: Full-text failure reasons that are not access failures: the
#: document was still being read when the stage stopped waiting (``not_ready``),
#: the queue refused its message (``send_failed``), or the cloud function failed
#: outside the per-document vocabulary (``worker_error``). Such a source is not
#: ``unavailable``; it reads as screened in and not read yet (``relevant`` /
#: ``not_selected``), and the next run tries it again. Defined once in
#: ``ingest_full_text`` and re-exported here.
NOT_READ_YET_REASONS = _NOT_READ_YET_REASONS


_EVIDENCE_STATUS_SORT_RANK = {
    "found": 0,
    "screened_out": 1,
    "relevant": 2,
    "not_selected": 3,
    "selected": 4,
    "read_in_full": 5,
    "findings_extracted": 6,
    "cited": 7,
    "unavailable": 8,
}


def _relevance_rank(item: EvidenceItemOut) -> float | None:
    """The p(relevant) spectrum: descending order = confidently relevant →
    uncertain → confidently irrelevant (owner, 2026-08-05). Retracted pins to
    the bottom of the screened set; unscreened rows are nulls (always last).
    """
    if item.screen_status == "relevant":
        return item.screen_confidence if item.screen_confidence is not None else 0.5
    if item.screen_status == "not_relevant":
        return 1.0 - item.screen_confidence if item.screen_confidence is not None else 0.5
    if item.screen_status == "excluded_retracted":
        return -1.0
    return None


def _compare_evidence_sort(
    left: tuple[EvidenceItemOut, int | None],
    right: tuple[EvidenceItemOut, int | None],
    *,
    sort: Literal["title", "year", "type", "strength", "status", "relevance"],
    direction: Literal["asc", "desc"],
) -> int:
    """Compare two already-projected evidence rows with nulls always last.

    Sorting by strength, an Unrated row (no score, task 056) comes after every
    scored row in both directions, and before a row with no appraisal at all.
    """
    left_item, left_score = left
    right_item, right_score = right
    left_value: str | int | float | None
    right_value: str | int | float | None
    if sort == "strength" and left_score is None and right_score is None:
        left_unrated = left_item.appraisal_tier == UNRATED_LABEL
        right_unrated = right_item.appraisal_tier == UNRATED_LABEL
        return 0 if left_unrated == right_unrated else (-1 if left_unrated else 1)
    if sort == "title":
        left_value, right_value = left_item.title.casefold(), right_item.title.casefold()
    elif sort == "year":
        left_value, right_value = left_item.year, right_item.year
    elif sort == "type":
        left_value, right_value = left_item.evidence_type, right_item.evidence_type
    elif sort == "strength":
        left_value, right_value = left_score, right_score
    elif sort == "relevance":
        left_value, right_value = _relevance_rank(left_item), _relevance_rank(right_item)
    else:
        left_value = _EVIDENCE_STATUS_SORT_RANK[left_item.status]
        right_value = _EVIDENCE_STATUS_SORT_RANK[right_item.status]
    if left_value is None:
        return 0 if right_value is None else 1
    if right_value is None:
        return -1
    if left_value == right_value:
        return 0
    if isinstance(left_value, str):
        right_text = cast(str, right_value)
        result = -1 if left_value < right_text else 1
    else:
        right_rank = cast(float, right_value)
        result = -1 if left_value < right_rank else 1
    return result if direction == "asc" else -result


def _latest_relevance(conn: Connection, task_id: uuid.UUID) -> dict[str, str]:
    row = conn.execute(
        select(extraction_result.c.extraction_provenance)
        .where(extraction_result.c.task_id == task_id)
        .order_by(extraction_result.c.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if not isinstance(row, Mapping) or not isinstance(row.get("relevance"), Mapping):
        return {}
    values = row["relevance"].get("annotations")
    return (
        {str(key): value for key, value in values.items() if value in {"priority", "normal"}}
        if isinstance(values, Mapping)
        else {}
    )


def _finding_ids_for_group(
    conn: Connection,
    task_id: uuid.UUID,
    *,
    facet: str | None,
    group: str | None,
    group_id: str | None,
) -> set[uuid.UUID] | None:
    """Resolve a `facet`+`group` or `group_id` filter to member finding ids.

    Returns `None` when no group filter was requested (caller does not
    restrict); returns a possibly-empty set otherwise — an unknown facet,
    group label, or `group_id` resolves to no members, i.e. an empty result,
    per the router's param-validation conventions for unrecognised values.
    """
    if group_id is None and facet is None and group is None:
        return None
    payload = conn.execute(
        select(grouping_result.c.groups)
        .where(grouping_result.c.task_id == task_id)
        .order_by(grouping_result.c.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    matches: set[uuid.UUID] = set()
    if not isinstance(payload, Mapping):
        return matches
    for payload_facet, facet_data in payload.items():
        if not isinstance(payload_facet, str) or not isinstance(facet_data, Mapping):
            continue
        for entry in facet_data.get("groups", []):
            if not isinstance(entry, Mapping):
                continue
            if group_id is not None:
                if entry.get("group_id") != group_id:
                    continue
            elif payload_facet != facet or entry.get("label") != group:
                continue
            members = entry.get("member_finding_ids")
            if not isinstance(members, list):
                continue
            for member in members:
                try:
                    matches.add(uuid.UUID(str(member)))
                except (TypeError, ValueError):
                    continue
    return matches


def findings_page(
    conn: Connection,
    task_id: uuid.UUID,
    page: int,
    page_size: int,
    *,
    profile: str | None = None,
    facet: str | None = None,
    group: str | None = None,
    group_id: str | None = None,
    source_id: uuid.UUID | None = None,
) -> Page[FindingOut]:
    """Page IOF and ICF findings with profile-discriminated durable detail.

    `profile`, `facet`+`group` (or `group_id`), and `source_id` filter the
    collection before pagination, so `total_items` reflects the filtered
    collection (collection-true counts), never the unfiltered total.

    The database filters, orders (newest first, equal times by id) and cuts
    the page; only the page's own findings are then read in full.
    """
    group_filter_ids = _finding_ids_for_group(
        conn, task_id, facet=facet, group=group, group_id=group_id
    )
    tables = {"iof": intervention_outcome_finding, "icf": implementation_context_finding}
    keys: list[Any] = []
    for name, finding in tables.items():
        if profile not in (None, name):
            continue
        # Every finding reaches a source through required foreign keys, so the
        # key query reads the finding table alone.
        key = select(
            literal(name).label("profile"),
            finding.c.finding_id.label("finding_id"),
            finding.c.created_at.label("created_at"),
        ).where(finding.c.task_id == task_id)
        if source_id is not None:
            key = key.where(
                finding.c.extraction_record_id.in_(
                    select(source_extraction_record.c.extraction_record_id).where(
                        source_extraction_record.c.task_source_snapshot_id == source_id
                    )
                )
            )
        if group_filter_ids is not None:
            key = key.where(finding.c.finding_id.in_(group_filter_ids))
        keys.append(key)
    collection = (keys[0] if len(keys) == 1 else union_all(*keys)).subquery()
    total = conn.execute(select(func.count()).select_from(collection)).scalar_one()
    page_keys = conn.execute(
        select(collection.c.profile, collection.c.finding_id)
        .order_by(collection.c.created_at.desc(), collection.c.finding_id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    full_rows: dict[uuid.UUID, Any] = {}
    for name, finding in tables.items():
        wanted = [key.finding_id for key in page_keys if key.profile == name]
        if not wanted:
            continue
        for full in (
            conn.execute(
                select(
                    finding,
                    source_extraction_record.c.task_source_snapshot_id,
                    source_snapshot.c.metadata,
                    source_snapshot.c.source_locator,
                )
                .select_from(_finding_source_join(finding))
                .where(finding.c.finding_id.in_(wanted))
            )
            .mappings()
            .all()
        ):
            full_rows[full["finding_id"]] = full
    rows = [(key.profile, full_rows[key.finding_id]) for key in page_keys]
    relevance = _latest_relevance(conn, task_id)
    groups = _finding_groups(conn, task_id)
    items: list[FindingOut] = []
    for profile, row in rows:
        metadata = row["metadata"] if isinstance(row["metadata"], Mapping) else {}
        common = {
            "finding_id": row["finding_id"],
            "statement": row["intervention"] if profile == "iof" else row["claim"],
            "source_id": row["task_source_snapshot_id"],
            "source_title": _title(metadata, row["source_locator"]),
            "relevance": cast(Any, relevance.get(str(row["finding_id"]))),
            "quote": _grounding_value(row["grounding"], "quote"),
            "quote_verified": _grounding_value(row["grounding"], "quote_verified"),
            "chunk_id": _grounding_value(row["grounding"], "chunk_id"),
            "groups": groups.get(row["finding_id"], {}),
        }
        if profile == "iof":
            statistics = row["statistics"] if isinstance(row["statistics"], Mapping) else {}
            items.append(
                IofFindingOut(
                    **common,
                    intervention=row["intervention"],
                    outcome=row["outcome"],
                    effect_direction=row["effect_direction"],
                    statistics=IofStatisticsOut.model_validate(statistics),
                    comparator=row["comparator"],
                    estimate_level=row["estimate_level"],
                    causality_by_design=row["causality_by_design"],
                    is_primary=row["is_primary"],
                    stratum_qualifiers=cast(list[dict[str, str]], row["stratum_qualifiers"]),
                    effect_basis=row["effect_basis"],
                    study_geography=row["study_geography"],
                    unit=row["unit"],
                    setting=row["setting"],
                    study_design=row["study_design"],
                )
            )
        else:
            items.append(
                IcfFindingOut(
                    **common,
                    context_type=row["context_type"],
                    claim=row["claim"],
                    context_label=row["context_label"],
                    intervention=row["intervention"],
                    outcome=row["outcome"],
                    unit=row["unit"],
                    setting=row["setting"],
                    study_geography=row["study_geography"],
                    study_design=row["study_design"],
                    claim_level=row["claim_level"],
                    claim_basis=row["claim_basis"],
                    level=row["level"],
                    resource_requirements=row["resource_requirements"],
                    workforce_requirements=row["workforce_requirements"],
                )
            )
    return Page(data=items, pagination=PageMeta(page=page, page_size=page_size, total_items=total))


def _finding_source_join(finding: Any) -> Any:
    """Join either finding table to its envelope source."""
    return (
        finding.join(
            source_extraction_record,
            finding.c.extraction_record_id == source_extraction_record.c.extraction_record_id,
        )
        .join(
            task_source_snapshot,
            task_source_snapshot.c.task_source_snapshot_id
            == source_extraction_record.c.task_source_snapshot_id,
        )
        .join(
            source_snapshot,
            source_snapshot.c.source_snapshot_id == task_source_snapshot.c.source_snapshot_id,
        )
    )


def _grounding_value(grounding: Any, key: str) -> Any | None:
    """Return one honest grounding value from the first stored anchor."""
    if not isinstance(grounding, list) or not grounding or not isinstance(grounding[0], Mapping):
        return None
    value = grounding[0].get(key)
    if key == "quote_verified":
        return value if isinstance(value, bool) else None
    if key == "chunk_id":
        try:
            return uuid.UUID(str(value)) if value is not None else None
        except (TypeError, ValueError):
            return None
    return value if isinstance(value, str) else None


def _finding_groups(conn: Connection, task_id: uuid.UUID) -> dict[uuid.UUID, dict[str, str]]:
    """Map latest grouping memberships to public facet-to-label values."""
    payload = conn.execute(
        select(grouping_result.c.groups)
        .where(grouping_result.c.task_id == task_id)
        .order_by(grouping_result.c.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if not isinstance(payload, Mapping):
        return {}
    result: dict[uuid.UUID, dict[str, str]] = {}
    for facet, facet_data in payload.items():
        if not isinstance(facet, str) or not isinstance(facet_data, Mapping):
            continue
        for group in facet_data.get("groups", []):
            if not isinstance(group, Mapping) or not isinstance(group.get("label"), str):
                continue
            members = group.get("member_finding_ids")
            if not isinstance(members, list):
                continue
            for member in members:
                try:
                    result.setdefault(uuid.UUID(str(member)), {})[facet] = group["label"]
                except (TypeError, ValueError):
                    continue
    return result


#: The user's direct actions on the longlist: every direct action is logged as
#: the user's turn in History. Written by
#: :mod:`policy_atlas.api.longlist_actions`, for the buttons and the chat verbs
#: alike.
OPTION_ADDED = "option.added"
OPTION_EXCLUDED = "option.excluded"
OPTION_INCLUDED = "option.included"
#: The user's two shortlist buttons (P9): *add to shortlist* and
#: *remove from shortlist*, written by the same module.
OPTION_SHORTLISTED = "option.shortlisted"
OPTION_UNSHORTLISTED = "option.unshortlisted"
#: A reason given after the user's own one-click exclusion:
#: the exclusion stands, its reason is filled in.
OPTION_EXCLUSION_REASON_ADDED = "option.exclusion_reason_added"
OPTION_EVENT_KINDS: tuple[str, ...] = (
    OPTION_ADDED,
    OPTION_EXCLUDED,
    OPTION_INCLUDED,
    OPTION_SHORTLISTED,
    OPTION_UNSHORTLISTED,
    OPTION_EXCLUSION_REASON_ADDED,
)
#: The not-covered note rewritten alone for the places as they stand:
#: one History line, Policy Atlas's.
SHORTLIST_NOTE_UPDATED = "shortlist.note_updated"
#: Policy Atlas's shortlist proposal: one event per proposal,
#: the record of its places, note, appetite and versions. Written by the
#: ``shortlist`` component; ``SHORTLIST_PROPOSED`` is imported from there (top
#: of this module) so the writer and the readers share one name. History
#: renders it as Policy Atlas's decision (``decided_by = "agent"``).


# The allowlisted audit events. The four lifecycle kinds appear under BOTH
# generations: `event_log` is append-only, so rows written before the
# project-to-task rename say
# `project.renamed` / `project.archived` and must still reach the read model.
_EVENT_KINDS = {
    "component.completed",
    "component.failed",
    "component.skipped",
    "search.executed",
    "run.opened",
    "run.parked",
    "run.finished",
    "run.interrupted",
    "plan.approved",
    *OPTION_EVENT_KINDS,
    SHORTLIST_PROPOSED,
    SHORTLIST_NOTE_UPDATED,
} | both_generations(*LIFECYCLE_EVENT_KINDS)


#: The verb each option event's History line uses.
_OPTION_VERBS = {
    OPTION_ADDED: "added",
    OPTION_EXCLUDED: "excluded",
    OPTION_INCLUDED: "included",
    OPTION_SHORTLISTED: "shortlisted",
    OPTION_UNSHORTLISTED: "unshortlisted",
    OPTION_EXCLUSION_REASON_ADDED: "gave a reason",
}

#: The bare lifecycle kind of each stored lifecycle event type, both
#: generations (``task.renamed`` and, from before the project-to-task rename,
#: ``project.renamed`` alike).
_LIFECYCLE_KIND = {
    event_type: kind
    for kind in LIFECYCLE_EVENT_KINDS
    for event_type in both_generations(kind)
}


def _event_decision(
    row: Any, people: history.People, walk_id: uuid.UUID | None = None
) -> DecisionOut:
    """One audit event as its History line (task 058, round 10: what happened, by whom)."""
    payload = row.payload if isinstance(row.payload, Mapping) else {}
    event_type = row.event_type
    actor: history.Actor | None = None
    decided_by: str | None = None
    if event_type in OPTION_EVENT_KINDS:
        actor = people.actor(payload.get("actor"))
        decided_by = "agent" if actor is history.SYSTEM else "user"
        summary = history.option_sentence(
            _OPTION_VERBS[event_type],
            str(payload.get("option_name") or "an option"),
            payload.get("reason"),
            actor,
        )
    elif event_type == SHORTLIST_NOTE_UPDATED:
        actor, decided_by = history.SYSTEM, "agent"
        summary = f"{history.POLICY_ATLAS} updated the shortlist note."
    elif event_type == SHORTLIST_PROPOSED:
        places = payload.get("places")
        count = len(places) if isinstance(places, list) else 0
        actor, decided_by = history.SYSTEM, "agent"
        summary = f"{history.POLICY_ATLAS} proposed {count} place{'' if count == 1 else 's'}."
    elif event_type in _LIFECYCLE_KIND:
        actor, decided_by = people.actor(payload.get("actor")), "user"
        summary = history.lifecycle_sentence(_LIFECYCLE_KIND[event_type], payload, actor)
    elif event_type == "plan.approved":
        # Only the task's owner approves its plan; the payload names no one.
        actor, decided_by = people.actor(None), "user"
        summary = f"{actor.subject} approved the plan."
    elif event_type.startswith("component."):
        summary = history.step_sentence(event_type, payload)
    elif event_type.startswith("labs."):
        # labs.<kind>.<verb>, written by policy_atlas.labs.store.
        raw_actor = payload.get("actor")
        who: Mapping[str, Any] = raw_actor if isinstance(raw_actor, Mapping) else {}
        actor, agent = people.actor(who.get("user_id")), who.get("agent")
        decided_by = "agent" if agent else "user"
        _, kind, verb = (event_type.split(".", 2) + ["", ""])[:3]
        title = payload.get("title")
        word = {"value_model": "cost-benefit model"}.get(kind, kind.replace("_", " "))
        thing = f"Labs {word}{f' “{title}”' if title else ''}"
        happened = {"succeeded": "finished", "failed": "failed", "stale": "is out of date"}
        if verb in happened:
            summary = f"The {thing} {happened[verb]}."
        else:
            done = {"created": "made", "updated": "changed"}.get(verb, verb)
            summary = f"{actor.subject}{f' (via {agent})' if agent else ''} {done} the {thing}."
    else:
        summary = history.run_sentence(event_type, payload)
    person = actor if actor is not None and actor is not history.SYSTEM else None
    return DecisionOut(
        sequence=int(row.sequence),
        occurred_at=row.occurred_at,
        kind=event_type,
        summary=summary,
        decided_by=cast(Any, decided_by),
        detail=dict(payload),
        capability_run_id=walk_id,
        actor_display=person.display if person is not None else None,
        actor_is_viewer=person.is_viewer if person is not None else None,
    )


def _search_decisions(
    rows: Sequence[Any], walks: Mapping[uuid.UUID, uuid.UUID]
) -> list[DecisionOut]:
    """One History line per run's searches, not one per query (task 058, round 10).

    The line quotes the first few distinct queries and counts the rest; the
    detail carries every query, in the order sent, so the row can expand to
    them. Raw search payloads (backends, filters, errors) stay off the page.
    """
    grouped: dict[uuid.UUID | None, list[Any]] = {}
    for row in rows:
        walk = walks.get(row.run_id) if row.run_id is not None else None
        grouped.setdefault(walk, []).append(row)
    out: list[DecisionOut] = []
    for walk, members in grouped.items():
        members.sort(key=lambda member: int(member.sequence))
        queries = list(
            dict.fromkeys(
                payload["query"].strip()
                for member in members
                if isinstance(payload := member.payload, Mapping)
                and isinstance(payload.get("query"), str)
                and payload["query"].strip()
            )
        )
        first = members[0]
        out.append(
            DecisionOut(
                sequence=int(first.sequence),
                occurred_at=first.occurred_at,
                kind="search.executed",
                summary=history.search_sentence(queries),
                detail={"queries": queries},
                capability_run_id=walk,
            )
        )
    return out


def walks_of_event_runs(
    conn: Connection,
    task_id: uuid.UUID,
    rows: Iterable[Mapping[Any, Any]],
    event_types: Collection[str] | None = None,
) -> dict[uuid.UUID, uuid.UUID]:
    """Each event's component run → the walk it belongs to, in one query (task 045).

    Args:
        conn: Open database connection.
        task_id: The task.
        rows: ``event_log`` rows as mappings.
        event_types: Only these events' runs, when given.

    Returns:
        Component run id → walk id, for runs that belong to a walk.
    """
    run_ids = {
        row["run_id"]
        for row in rows
        if row.get("run_id") is not None
        and (event_types is None or row["event_type"] in event_types)
    }
    if not run_ids:
        return {}
    return {
        run_id: walk_id
        for run_id, walk_id in conn.execute(
            select(runs.c.run_id, runs.c.capability_run_id)
            .where(runs.c.task_id == task_id)
            .where(runs.c.run_id.in_(run_ids))
        )
        if walk_id is not None
    }


def decisions_page(
    conn: Connection,
    task_id: uuid.UUID,
    page: int,
    page_size: int,
    viewer_user_id: str | None = None,
) -> Page[DecisionOut]:
    """Return the task's History: steering decisions plus the allowlisted audit events.

    A theory-of-change task also gets ``component.started``: its chat shows the
    step running now (task 054, round 6).

    Args:
        conn: Open database connection.
        task_id: The task.
        page: 1-indexed page.
        page_size: Rows per page.
        viewer_user_id: The reader, so their own acts read "You" (task 058,
            round 10); ``None`` names everyone.

    Returns:
        One page, newest first. A run's searches are one row, not one per query.
    """
    kinds = set(_EVENT_KINDS)
    if capability_of_task(conn, task_id) == THEORY_OF_CHANGE:
        kinds.add("component.started")
    rows = conn.execute(
        select(event_log).where(
            event_log.c.task_id == task_id,
            or_(event_log.c.event_type.in_(kinds), event_log.c.event_type.startswith("labs.")),
        )
    ).all()
    walks = walks_of_event_runs(conn, task_id, [row._mapping for row in rows])
    stories = steering_history(conn, task_id)
    people = history.People(
        conn,
        task_id,
        viewer_user_id,
        {
            row.payload["actor"]
            for row in rows
            if isinstance(row.payload, Mapping) and isinstance(row.payload.get("actor"), str)
        }
        | {
            row.payload["actor"]["user_id"]
            for row in rows
            if row.event_type.startswith("labs.")
            and isinstance(row.payload, Mapping)
            and isinstance(row.payload.get("actor"), Mapping)
            and isinstance(row.payload["actor"].get("user_id"), str)
        },
    )
    if "component.started" in kinds:
        # The item searches run as child walks (one per link): only the walk's own steps.
        own = set(
            conn.execute(
                select(capability_run.c.capability_run_id).where(
                    capability_run.c.task_id == task_id,
                    parentless_walk(),
                )
            ).scalars()
        )
        rows = [row for row in rows if row.event_type != "component.started" or row.run_id in own]
    decision_events: list[DecisionOut] = [
        _event_decision(row, people, walks.get(row.run_id) if row.run_id is not None else None)
        for row in rows
        if row.event_type != "search.executed"
    ]
    decision_events.extend(
        _search_decisions([row for row in rows if row.event_type == "search.executed"], walks)
    )
    for story in stories:
        labels: dict[str, str] = {}
        for event in story["events"]:
            payload = event["payload"] if isinstance(event["payload"], Mapping) else {}
            if event["event_type"] == "steering.pause":
                # The card the next decision answers: its options' labels.
                labels = history.option_labels(payload)
                continue
            if event["event_type"] != "steering.decision":
                continue
            # Rows written before the orchestrator-to-agent rename carry the old
            # actor word; the set would drop them.
            decided_by = canonical_actor(payload.get("decided_by"))
            actor = people.actor(None) if decided_by == "user" else history.SYSTEM
            option_id = payload.get("option_id")
            person = actor if actor is not history.SYSTEM else None
            decision_events.append(
                DecisionOut(
                    sequence=int(event["sequence"]),
                    occurred_at=event["occurred_at"],
                    kind="steering.decision",
                    summary=history.check_in_sentence(
                        payload,
                        labels.get(option_id) if isinstance(option_id, str) else None,
                        actor,
                    ),
                    decided_by=cast(Any, decided_by)
                    if decided_by in {"user", "agent", "standing_default"}
                    else None,
                    detail=dict(payload),
                    # A steering event's walk is its story's key, never an
                    # event_log.run_id join (see runtime.steering_history).
                    capability_run_id=story["capability_run_id"],
                    actor_display=person.display if person is not None else None,
                    actor_is_viewer=person.is_viewer if person is not None else None,
                )
            )
    decision_events.sort(key=lambda item: item.sequence, reverse=True)
    return Page(
        data=decision_events[(page - 1) * page_size : page * page_size],
        pagination=PageMeta(page=page, page_size=page_size, total_items=len(decision_events)),
    )


def artefact_out(conn: Connection, task_id: uuid.UUID) -> ArtefactOut | None:
    """Materialize the latest synthesis artefact with batched claims and citations."""
    synthesis = _latest_synthesis(conn, task_id)
    if synthesis is None:
        return None
    return artefact_from_spec(conn, task_id, synthesis)


def artefact_from_spec(
    conn: Connection, task_id: uuid.UUID, synthesis: Mapping[str, Any]
) -> ArtefactOut | None:
    """Materialize one artefact from its section specs, with batched claims and citations.

    The one read of a written output in the artefact shape: the task's latest
    synthesis (:func:`artefact_out`), and an option's assessment page.

    Args:
        conn: Open connection.
        task_id: The task.
        synthesis: A ``synthesis_result`` row, or the same keys for another
            written output: ``artefact_id``, ``evidence_scope_id``, ``blocks``
            (the section specs), ``counts``, ``characterisation_run_id`` and
            ``grouping_run_id``.

    Returns:
        The artefact, or ``None`` when its row is missing.
    """
    artefact_row = (
        conn.execute(select(artefact).where(artefact.c.artefact_id == synthesis["artefact_id"]))
        .mappings()
        .one_or_none()
    )
    if artefact_row is None:
        return None
    characterisation_themes = _characterisation_theme_refs(conn, task_id, synthesis)
    grouping_themes = _grouping_theme_refs(conn, task_id, synthesis)
    scope = conn.execute(
        select(evidence_scope.c.intent).where(
            evidence_scope.c.evidence_scope_id == synthesis["evidence_scope_id"]
        )
    ).scalar_one_or_none()
    specs = synthesis["blocks"] if isinstance(synthesis["blocks"], list) else []
    parsed_specs = [
        (item, uuid.UUID(item["block_id"]))
        for item in specs
        if isinstance(item, Mapping) and isinstance(item.get("block_id"), str)
    ]
    ids = [entry[1] for entry in parsed_specs]
    block_rows = (
        {
            row.block_id: row
            for row in conn.execute(
                select(
                    block.c.block_id,
                    block.c.content,
                    block.c.summary,
                    block.c.summary_status,
                ).where(block.c.block_id.in_(ids))
            ).all()
        }
        if ids
        else {}
    )
    annotations = (
        conn.execute(
            select(
                annotation.c.annotation_id,
                annotation.c.block_id,
                annotation.c.annotation_type,
                annotation.c.payload,
                addressable_unit.c.unit_id,
                addressable_unit.c.content,
                addressable_unit.c.locator,
            )
            .select_from(
                annotation.join(
                    addressable_unit,
                    (annotation.c.block_id == addressable_unit.c.block_id)
                    & (annotation.c.unit_id == addressable_unit.c.unit_id),
                )
            )
            .where(annotation.c.block_id.in_(ids))
        ).all()
        if ids
        else []
    )
    annotation_ids = [row.annotation_id for row in annotations]
    citation_rows = (
        conn.execute(
            select(
                citation.c.citation_id,
                citation.c.annotation_id,
                citation.c.chunk_id,
                citation.c.quote,
                annotation.c.payload,
                chunk.c.source_snapshot_id,
            )
            .select_from(
                citation.join(
                    annotation, citation.c.annotation_id == annotation.c.annotation_id
                ).join(chunk, citation.c.chunk_id == chunk.c.chunk_id)
            )
            .where(citation.c.annotation_id.in_(annotation_ids))
        ).all()
        if annotation_ids
        else []
    )
    snapshots = {row.source_snapshot_id for row in citation_rows}
    # The cited snapshot's own basis — not envelope-resolved: it
    # says whether THIS quote's snapshot is full text or an abstract only.
    text_basis_by_snapshot = (
        {
            row.source_snapshot_id: row.text_basis
            for row in conn.execute(
                select(source_snapshot.c.source_snapshot_id, source_snapshot.c.text_basis).where(
                    source_snapshot.c.source_snapshot_id.in_(snapshots)
                )
            )
        }
        if snapshots
        else {}
    )
    # Bibliographic authority is the document's ENVELOPE snapshot; a cited
    # full-text snapshot is only the textual authority (its metadata carries
    # fetch facts, never a title). Every display read resolves through the
    # envelope — unconditionally, not as a fallback.
    snapshot_to_tss: dict[uuid.UUID, uuid.UUID] = {}
    tss_to_envelope: dict[uuid.UUID, uuid.UUID] = {}
    for row in conn.execute(
        select(
            task_source_snapshot.c.task_source_snapshot_id,
            task_source_snapshot.c.source_snapshot_id,
            task_source_snapshot.c.full_text_snapshot_id,
        ).where(task_source_snapshot.c.task_id == task_id)
    ).all():
        snapshot_to_tss[row.source_snapshot_id] = row.task_source_snapshot_id
        tss_to_envelope[row.task_source_snapshot_id] = row.source_snapshot_id
        if row.full_text_snapshot_id is not None:
            snapshot_to_tss[row.full_text_snapshot_id] = row.task_source_snapshot_id

    def _envelope_id(snapshot_id: uuid.UUID) -> uuid.UUID:
        tss_id = snapshot_to_tss.get(snapshot_id)
        return tss_to_envelope.get(tss_id, snapshot_id) if tss_id is not None else snapshot_id

    # The task's documents a section's table rows cite (an option page's
    # tables), in table order: one cited by no sentence still gets a reference.
    row_documents = [
        row_document
        for item, _ in parsed_specs
        for row in item.get("table") or []
        for cite in row.get("cites") or []
        if (row_document := uuid.UUID(str(cite["task_source_snapshot_id"]))) in tss_to_envelope
    ]
    envelope_ids = {_envelope_id(snapshot_id) for snapshot_id in snapshots} | {
        tss_to_envelope[row_document] for row_document in row_documents
    }
    meta = (
        {
            row.source_snapshot_id: (
                row.metadata if isinstance(row.metadata, Mapping) else {},
                row.source_locator,
            )
            for row in conn.execute(
                select(
                    source_snapshot.c.source_snapshot_id,
                    source_snapshot.c.metadata,
                    source_snapshot.c.source_locator,
                ).where(source_snapshot.c.source_snapshot_id.in_(envelope_ids))
            ).all()
        }
        if envelope_ids
        else {}
    )
    # The appraisal tier and the classified evidence type (the rubric's
    # scoring input, surfaced with the label so the UI can say WHY a citation
    # carries a band) — both through the label resolver, over
    # the documents the citations can resolve to.
    citation_labels = labels_for_snapshots(conn, task_id=task_id, tss_ids=set(tss_to_envelope))
    citations_by_annotation: dict[uuid.UUID, list[Any]] = {}
    for row in citation_rows:
        citations_by_annotation.setdefault(row.annotation_id, []).append(row)
    # Reference numbers go to documents in order of first citation, so the
    # walk below must be in one fixed order or a report could renumber between
    # two loads. The order is the order the run saved and
    # numbered its sections live: body sections in report order, then the key
    # findings, then the case studies (``_save_rank``); within a block, claims
    # by their span; within a claim, citations by chunk, quote and id. The live
    # mirror is ``evidence_search/synthesis/live_citations.py``.
    rank_by_block = _save_rank(parsed_specs)
    annotations = sorted(annotations, key=lambda row: _annotation_order(row, rank_by_block))
    for rows in citations_by_annotation.values():
        rows.sort(key=lambda row: (row.chunk_id, row.quote, row.citation_id))
    refs: dict[uuid.UUID, int] = {}
    reference_order: list[uuid.UUID] = []
    claims_by_block: dict[uuid.UUID, list[ClaimOut]] = {block_id: [] for block_id in ids}
    claims_alias_by_block: dict[uuid.UUID, dict[str, ClaimOut]] = {block_id: {} for block_id in ids}
    for row in annotations:
        locator = row.locator if isinstance(row.locator, Mapping) else {}
        start, end = locator.get("start"), locator.get("end")
        span = (start, end) if isinstance(start, int) and isinstance(end, int) else None
        row_payload = row.payload if isinstance(row.payload, Mapping) else {}
        claim_citations: list[CitationOut] = []
        for cited in citations_by_annotation.get(row.annotation_id, []):
            snapshot_id = cited.source_snapshot_id
            tss_id = snapshot_to_tss.get(snapshot_id)
            # Reference identity is the DOCUMENT, not the snapshot: abstract-
            # and full-text-grounded quotes from one source share one entry.
            doc_key = tss_id if tss_id is not None else snapshot_id
            if doc_key not in refs:
                refs[doc_key] = len(refs) + 1
                reference_order.append(doc_key)
            source_meta, locator_text = meta.get(_envelope_id(snapshot_id), ({}, "Unknown source"))
            label = citation_labels.get(tss_id) if tss_id is not None else None
            claim_citations.append(
                CitationOut(
                    citation_id=cited.citation_id,
                    n=refs[doc_key],
                    source_id=tss_id,
                    source_title=_title(source_meta, locator_text),
                    quote=cited.quote,
                    appraisal_label=appraisal_label(label.quality_score, unrated=label.unrated)
                    if label is not None
                    else None,
                    evidence_type=label.evidence_type if label is not None else None,
                    text_basis=text_basis_by_snapshot.get(snapshot_id),
                )
            )
        claim_type = (
            row.annotation_type
            if row.annotation_type
            in {"citation", "gap", "reasoning", "pattern", "theme", "unspanned_assertion"}
            else "reasoning"
        )
        claim_out = ClaimOut(
            claim_id=row.unit_id,
            claim_type=cast(Any, claim_type),
            text=row.content,
            span=span,
            citations=claim_citations,
            grounding_tier=cast(str, row_payload.get("verdict"))
            if isinstance(row_payload.get("verdict"), str)
            else None,
            grounding_rationale=cast(str, row_payload.get("rationale"))
            if isinstance(row_payload.get("rationale"), str)
            else None,
            weakly_grounded=_weakly_grounded(row.payload),
            gap=_gap_out(row.payload),
            theme=_theme_out(row.payload, characterisation_themes, grouping_themes),
            flags=[flag for flag in row_flags if isinstance(flag, str)]
            if isinstance(row_flags := row_payload.get("flags"), list)
            else [],
        )
        claims_by_block[row.block_id].append(claim_out)
        synthesis_claim_id = row_payload.get("claim_id")
        if isinstance(synthesis_claim_id, str):
            claims_alias_by_block[row.block_id][synthesis_claim_id] = claim_out
    section_entries: dict[tuple[str, str, str | None, str | None], list[uuid.UUID]] = {}
    for spec, block_id in parsed_specs:
        role: str = cast(
            str,
            spec.get("role")
            if spec.get("role") in {"key_findings", "case_studies", "standard", "conclusions"}
            else "standard",
        )
        title = cast(str, spec.get("title") or "")
        focus = cast(str | None, spec.get("focus")) if isinstance(spec.get("focus"), str) else None
        # Absent on every artefact synthesised before synthesis wrote a nav
        # label — the client
        # falls back to a shortened title rather than treating it as an error.
        nav_label = (
            cast(str | None, spec.get("nav_label"))
            if isinstance(spec.get("nav_label"), str)
            else None
        )
        section_entries.setdefault((title, role, focus, nav_label), []).append(block_id)
    # Build a lookup from block_id → rollup spec for card projection.
    spec_by_block_id: dict[uuid.UUID, Mapping[str, Any]] = {}
    for spec_item, bid in parsed_specs:
        spec_by_block_id[bid] = spec_item

    sections: list[SectionOut] = []
    for (title, role, focus, nav_label), section_block_ids in section_entries.items():
        single_block = block_rows.get(section_block_ids[0]) if len(section_block_ids) == 1 else None
        # Task case-study cards from the block rollup when role is case_studies.
        cards: list[CaseStudyCardOut] = []
        if role == "case_studies":
            for bid in section_block_ids:
                rollup_spec = spec_by_block_id.get(bid, {})
                raw_cards = rollup_spec.get("cards", [])
                if isinstance(raw_cards, list):
                    block_claims = claims_by_block.get(bid, [])
                    block_claim_by_id = {str(c.claim_id): c for c in block_claims}
                    block_claim_by_id.update(claims_alias_by_block.get(bid, {}))
                    claim_id_map = {str(c.claim_id): c.claim_id for c in block_claims}
                    for alias_id, claim in claims_alias_by_block.get(bid, {}).items():
                        claim_id_map.setdefault(alias_id, claim.claim_id)
                    for raw_card in raw_cards:
                        if not isinstance(raw_card, dict):
                            continue
                        card_id_str = raw_card.get("card_id")
                        try:
                            card_uuid = (
                                uuid.UUID(card_id_str)
                                if isinstance(card_id_str, str)
                                else uuid.uuid4()
                            )
                        except ValueError:
                            card_uuid = uuid.uuid4()
                        # Task per-card claims from stored claim_ids/spans
                        card_claims = _task_card_claims(
                            raw_card,
                            block_claim_by_id,
                        )
                        result_claim_str = raw_card.get("result_claim_id")
                        result_claim_uuid = (
                            claim_id_map.get(result_claim_str)
                            if isinstance(result_claim_str, str)
                            else None
                        )
                        if result_claim_uuid not in {claim.claim_id for claim in card_claims}:
                            result_ordinal = raw_card.get("result_ordinal")
                            if (
                                isinstance(result_ordinal, int)
                                and not isinstance(result_ordinal, bool)
                                and 0 <= result_ordinal < len(card_claims)
                            ):
                                result_claim_uuid = card_claims[result_ordinal].claim_id
                            else:
                                result_claim_uuid = None
                        strength, design, since_year = _card_evidence_fields(
                            raw_card,
                            card_claims,
                        )
                        cards.append(
                            CaseStudyCardOut(
                                card_id=card_uuid,
                                title=raw_card.get("title", ""),
                                prose=raw_card.get("prose", ""),
                                claims=card_claims,
                                result_claim_id=result_claim_uuid,
                                strength=strength,
                                design=design,
                                since_year=since_year,
                            )
                        )
        sections.append(
            SectionOut(
                title=title,
                role=cast(Any, role),
                focus=focus,
                nav_label=nav_label,
                blocks=[
                    BlockOut(
                        block_id=block_id,
                        prose=block_rows[block_id].content if block_id in block_rows else "",
                        claims=claims_by_block.get(block_id, []),
                    )
                    for block_id in section_block_ids
                ],
                cards=cards,
                summary=single_block.summary if single_block is not None else None,
                summary_status=(
                    cast(Any, single_block.summary_status) if single_block is not None else None
                ),
            )
        )
    # A document only a table row cites is numbered after the sentences' ones.
    for doc_key in row_documents:
        if doc_key not in refs:
            refs[doc_key] = len(refs) + 1
            reference_order.append(doc_key)
    refs_out = []
    for doc_key in reference_order:
        # doc_key is a tss id (envelope via tss_to_envelope) or, for a
        # snapshot with no task edge, the snapshot id itself.
        ref_entry = meta.get(tss_to_envelope.get(doc_key, doc_key))
        ref_meta, ref_locator = ref_entry if ref_entry is not None else ({}, "Unknown source")
        refs_out.append(
            ReferenceOut(
                n=refs[doc_key],
                source_id=doc_key if doc_key in tss_to_envelope else None,
                title=_title(ref_meta, ref_locator),
                year=_year(ref_meta),
                venue=_venue(ref_meta),
                # A missed metadata lookup has only the display placeholder —
                # never let that fall through _url's locator rung as a "URL".
                url=_url(ref_meta, ref_locator) if ref_entry is not None else None,
                authorships=_authorships(ref_meta),
            )
        )
    study_types = {
        evidence_type: int(count)
        for evidence_type, count in conn.execute(
            select(
                source_classification_result.c.primary_evidence_type,
                func.count(),
            )
            .where(source_classification_result.c.task_id == task_id)
            .where(
                source_classification_result.c.evidence_scope_id == synthesis["evidence_scope_id"]
            )
            .group_by(source_classification_result.c.primary_evidence_type)
        )
    }
    effective = effective_screen_rows()
    screen_statuses = (
        conn.execute(
            select(effective.c.status)
            .where(effective.c.task_id == task_id)
            .where(effective.c.evidence_scope_id == synthesis["evidence_scope_id"])
        )
        .scalars()
        .all()
    )
    reference_years = [reference.year for reference in refs_out if reference.year is not None]
    year_range = (min(reference_years), max(reference_years)) if reference_years else None
    # Task most_relevant_notes from counts JSONB.
    raw_counts = synthesis.get("counts")
    raw_mrs_notes = (
        raw_counts.get("most_relevant_notes", []) if isinstance(raw_counts, Mapping) else []
    )
    mrs_notes_out = [
        MostRelevantNoteOut(source_id=str(note["source_id"]), note=str(note["note"]))
        for note in (raw_mrs_notes if isinstance(raw_mrs_notes, list) else [])
        if isinstance(note, dict)
        and isinstance(note.get("source_id"), str)
        and isinstance(note.get("note"), str)
    ]
    raw_full_report_intro = (
        raw_counts.get("full_report_intro") if isinstance(raw_counts, Mapping) else None
    )
    full_report_intro_out = (
        raw_full_report_intro.strip()
        if isinstance(raw_full_report_intro, str) and raw_full_report_intro.strip() != ""
        else None
    )
    # What kind of artefact this is and how deep its pass went, exactly as the
    # roll-up recorded them: "baseline" / "scoping pass" for an
    # options-scoping baseline, absent for every Evidence search report. The
    # Result view reads these words; it never derives them.
    raw_template = raw_counts.get("template") if isinstance(raw_counts, Mapping) else None
    raw_depth_label = raw_counts.get("depth_label") if isinstance(raw_counts, Mapping) else None

    return ArtefactOut(
        artefact_id=artefact_row["artefact_id"],
        title=artefact_row["title"],
        question=scope or "",
        summary=cast(str | None, artefact_row["summary"]),
        summary_status=cast(Any, artefact_row["summary_status"]),
        coverage_snapshot=CoverageSnapshotOut(
            source_count=len(refs_out),
            study_types=study_types,
            year_range=year_range,
            included=sum(status == "relevant" for status in screen_statuses),
            screened_out=sum(status != "relevant" for status in screen_statuses),
        ),
        sections=sections,
        references=refs_out,
        most_relevant_notes=mrs_notes_out,
        full_report_intro=full_report_intro_out,
        template=raw_template if isinstance(raw_template, str) else None,
        created_at=artefact_row["created_at"],
        depth_label=raw_depth_label if isinstance(raw_depth_label, str) else None,
    )


def _card_evidence_fields(
    raw_card: dict[str, Any],
    card_claims: list[ClaimOut],
) -> tuple[str | None, str | None, int | None]:
    """Strength, design and year for a case-study card.

    Rollup JSONB may omit metadata when finding-level lookup missed; fill
    from the card claims' citation rows when present.

    Args:
        raw_card: One card dict from the rollup JSONB.
        card_claims: Projected claims for the card.

    Returns:
        Tuple of (strength, design, since_year).
    """
    strength = raw_card.get("strength") if isinstance(raw_card.get("strength"), str) else None
    design = raw_card.get("design") if isinstance(raw_card.get("design"), str) else None
    since_year = raw_card.get("since_year") if isinstance(raw_card.get("since_year"), int) else None
    for claim in card_claims:
        for cite in claim.citations:
            strength = strength or cite.appraisal_label
            design = design or cite.evidence_type
    return strength, design, since_year


def _task_card_claims(
    raw_card: dict[str, Any],
    block_claim_by_id: dict[str, ClaimOut],
) -> list[ClaimOut]:
    """Project per-card claims with spans re-anchored into card prose.

    Uses stored ``claim_ids`` and ``claim_spans`` from the rollup when
    available; falls back to substring matching for rollups written before
    per-card claim storage.

    Args:
        raw_card: One card dict from the rollup JSONB.
        block_claim_by_id: Block-level ClaimOut objects keyed by claim_id str.

    Returns:
        ClaimOut list with spans relative to card.prose.
    """
    card_prose = raw_card.get("prose", "")
    stored_ids = raw_card.get("claim_ids")
    stored_spans = raw_card.get("claim_spans")

    if isinstance(stored_ids, list) and stored_ids:
        span_by_id: dict[str, tuple[int, int] | None] = {}
        null_span_ids: set[str] = set()
        if isinstance(stored_spans, list):
            for entry in stored_spans:
                if isinstance(entry, dict):
                    cid = entry.get("claim_id")
                    sp = entry.get("span")
                    if isinstance(cid, str) and isinstance(sp, (list, tuple)) and len(sp) == 2:
                        span_by_id[cid] = (int(sp[0]), int(sp[1]))
                    elif isinstance(cid, str) and sp is None:
                        null_span_ids.add(cid)
        result: list[ClaimOut] = []
        trusted: list[bool] = []
        for cid in stored_ids:
            if not isinstance(cid, str):
                continue
            block_claim = block_claim_by_id.get(cid)
            if block_claim is None:
                continue
            span = span_by_id.get(cid)
            result.append(
                ClaimOut(
                    claim_id=block_claim.claim_id,
                    claim_type=block_claim.claim_type,
                    text=block_claim.text,
                    span=span,
                    citations=block_claim.citations,
                    weakly_grounded=block_claim.weakly_grounded,
                    gap=block_claim.gap,
                    theme=block_claim.theme,
                )
            )
            # A stored entry with an explicitly-null span is the write path's
            # own record that this claim's text bound into the card title, not
            # the prose (synthesise.py stores span=None on a prose miss) —
            # trust it rather than treating the miss as collision evidence.
            trusted.append(block_claim.text in card_prose or cid in null_span_ids)
        # Old case-study rollups minted aliases afresh for each card.  The
        # block alias map then resolves every colliding id to one claim, which
        # may not belong to this card.  Only trust stored aliases when their
        # resolved text is actually present in the card prose (or the write
        # path recorded the miss deliberately). An empty resolution means the
        # aliases are unusable — fall through to prose matching, don't return
        # an empty card.
        if result and all(trusted):
            return result

    # Fallback: match block claims whose text is a substring of card prose.
    # The lookup holds each claim under both its UUID and its synthesis alias,
    # so dedupe by identity before matching.
    unique_claims = {claim.claim_id: claim for claim in block_claim_by_id.values()}
    result = []
    for claim in unique_claims.values():
        pos = card_prose.find(claim.text)
        if pos >= 0:
            result.append(
                ClaimOut(
                    claim_id=claim.claim_id,
                    claim_type=claim.claim_type,
                    text=claim.text,
                    span=(pos, pos + len(claim.text)),
                    citations=claim.citations,
                    weakly_grounded=claim.weakly_grounded,
                    gap=claim.gap,
                    theme=claim.theme,
                )
            )
    result.sort(key=lambda claim: claim.span[0] if claim.span is not None else -1)
    return result


def _weakly_grounded(payload: Any) -> bool | None:
    """Map stored grounding warnings without inventing a verification result."""
    if not isinstance(payload, Mapping):
        return None
    for key in ("weakly_grounded", "quote_unverified"):
        value = payload.get(key)
        if isinstance(value, bool):
            return value
    anchors = payload.get("anchors")
    if isinstance(anchors, list):
        statuses = [item.get("match_status") for item in anchors if isinstance(item, Mapping)]
        if statuses:
            return any(status != "exact" for status in statuses)
    return None


def _gap_out(payload: Any) -> GapOut | None:
    """Return the approved structured claim gap, or omit malformed legacy payloads."""
    if not isinstance(payload, Mapping) or not isinstance(payload.get("gap"), Mapping):
        return None
    gap = payload["gap"]
    caveat = gap.get("caveat")
    result: dict[str, Any] = {}
    if isinstance(gap.get("grade"), str):
        result["grade"] = gap["grade"]
    if isinstance(caveat, Mapping):
        caveat_fields = {
            key: caveat[key]
            for key in ("search_space", "adequacy_verdict", "verdict_origin")
            if isinstance(caveat.get(key), str)
        }
        if caveat_fields:
            result["caveat"] = caveat_fields
    if isinstance(gap.get("inferred"), bool):
        result["inferred"] = gap["inferred"]
    return GapOut.model_validate(result) if result else None


def _characterisation_theme_refs(
    conn: Connection, task_id: uuid.UUID, synthesis: Mapping[str, Any]
) -> dict[str, ThemeRefItemOut]:
    """Return the artefact's own characterisation themes keyed by durable ids.

    Pinned to the synthesis row's (evidence_scope_id, characterisation_run_id)
    FK — "latest by created_at" let a later run's reused theme ids relabel an
    older committed artefact (review, 2026-07-29). No characterisation on the
    synthesis row means no themes to resolve.
    """
    if synthesis.get("characterisation_run_id") is None:
        return {}
    payload = conn.execute(
        select(characterisation_result.c.themes)
        .where(characterisation_result.c.task_id == task_id)
        .where(characterisation_result.c.evidence_scope_id == synthesis["evidence_scope_id"])
        .where(characterisation_result.c.run_id == synthesis["characterisation_run_id"])
    ).scalar_one_or_none()
    if not isinstance(payload, Mapping) or not isinstance(payload.get("themes"), list):
        return {}
    source_refs = _theme_sources_for_task_source_snapshots(
        conn,
        task_id,
        {
            member_id
            for item in payload["themes"]
            if isinstance(item, Mapping)
            for member_id in _uuid_members(item.get("member_ids"))
        },
    )
    result: dict[str, ThemeRefItemOut] = {}
    for item in payload["themes"]:
        if not isinstance(item, Mapping) or not isinstance(item.get("name"), str):
            continue
        theme_id = item.get("theme_id") or item.get("id") or item["name"]
        if not isinstance(theme_id, str) or not theme_id:
            continue
        description = item.get("description")
        size = item.get("size")
        result[theme_id] = ThemeRefItemOut(
            name=item["name"],
            description=description if isinstance(description, str) else None,
            size=size if isinstance(size, int) and not isinstance(size, bool) else None,
            sources=_resolved_theme_sources(item.get("member_ids"), source_refs),
        )
    return result


def _grouping_theme_refs(
    conn: Connection, task_id: uuid.UUID, synthesis: Mapping[str, Any]
) -> dict[str, ThemeRefItemOut]:
    """Return the artefact's own facet groups keyed by their durable group ids.

    Pinned to the synthesis row's (evidence_scope_id, grouping_run_id) FK for
    the same reason as `_characterisation_theme_refs`.
    """
    if synthesis.get("grouping_run_id") is None:
        return {}
    payload = conn.execute(
        select(grouping_result.c.groups)
        .where(grouping_result.c.task_id == task_id)
        .where(grouping_result.c.evidence_scope_id == synthesis["evidence_scope_id"])
        .where(grouping_result.c.run_id == synthesis["grouping_run_id"])
    ).scalar_one_or_none()
    if not isinstance(payload, Mapping):
        return {}
    finding_ids = {
        member_id
        for facet_payload in payload.values()
        if isinstance(facet_payload, Mapping)
        if isinstance(facet_payload.get("groups"), list)
        for group in facet_payload.get("groups", [])
        if isinstance(group, Mapping)
        for member_id in _uuid_members(group.get("member_finding_ids"))
    }
    source_refs = _theme_sources_for_findings(conn, task_id, finding_ids)
    result: dict[str, ThemeRefItemOut] = {}
    for facet, facet_payload in payload.items():
        if not isinstance(facet, str) or not isinstance(facet_payload, Mapping):
            continue
        groups = facet_payload.get("groups")
        if not isinstance(groups, list):
            continue
        for group in groups:
            if (
                not isinstance(group, Mapping)
                or not isinstance(group.get("group_id"), str)
                or not isinstance(group.get("label"), str)
            ):
                continue
            description = group.get("description")
            size = group.get("size")
            group_facet = group.get("facet")
            result[group["group_id"]] = ThemeRefItemOut(
                name=group["label"],
                description=description if isinstance(description, str) else None,
                size=size if isinstance(size, int) and not isinstance(size, bool) else None,
                facet=group_facet if isinstance(group_facet, str) else facet,
                sources=_resolved_theme_sources(group.get("member_finding_ids"), source_refs),
            )
    return result


def _uuid_members(values: Any) -> list[uuid.UUID]:
    """Parse the durable UUID member identifiers in their stored order."""
    if not isinstance(values, list):
        return []
    result: list[uuid.UUID] = []
    for value in values:
        try:
            result.append(uuid.UUID(str(value)))
        except (TypeError, ValueError):
            continue
    return result


def _resolved_theme_sources(
    member_ids: Any, source_refs: Mapping[uuid.UUID, ThemeSourceOut]
) -> list[ThemeSourceOut] | None:
    """Map resolvable member sources once, preserving stored member order."""
    if not isinstance(member_ids, list):
        return None
    result: list[ThemeSourceOut] = []
    seen: set[uuid.UUID] = set()
    for member_id in _uuid_members(member_ids):
        source = source_refs.get(member_id)
        if source is None or source.source_id in seen:
            continue
        seen.add(source.source_id)
        result.append(source)
    return result


def _theme_sources_for_task_source_snapshots(
    conn: Connection, task_id: uuid.UUID, source_ids: set[uuid.UUID]
) -> dict[uuid.UUID, ThemeSourceOut]:
    """Map task-source-snapshot ids to the envelope source display details."""
    if not source_ids:
        return {}
    rows = conn.execute(
        select(
            task_source_snapshot.c.task_source_snapshot_id,
            source_snapshot.c.metadata,
            source_snapshot.c.source_locator,
        )
        .select_from(
            task_source_snapshot.join(
                source_snapshot,
                task_source_snapshot.c.source_snapshot_id == source_snapshot.c.source_snapshot_id,
            )
        )
        .where(
            task_source_snapshot.c.task_id == task_id,
            task_source_snapshot.c.task_source_snapshot_id.in_(source_ids),
        )
    ).all()
    return {
        row.task_source_snapshot_id: ThemeSourceOut(
            source_id=row.task_source_snapshot_id,
            title=_title(
                row.metadata if isinstance(row.metadata, Mapping) else {}, row.source_locator
            ),
        )
        for row in rows
    }


def _theme_sources_for_findings(
    conn: Connection, task_id: uuid.UUID, finding_ids: set[uuid.UUID]
) -> dict[uuid.UUID, ThemeSourceOut]:
    """Map finding ids to their sources through the findings read-model join."""
    if not finding_ids:
        return {}
    result: dict[uuid.UUID, ThemeSourceOut] = {}
    for finding in (intervention_outcome_finding, implementation_context_finding):
        rows = conn.execute(
            select(
                finding.c.finding_id,
                source_extraction_record.c.task_source_snapshot_id,
                source_snapshot.c.metadata,
                source_snapshot.c.source_locator,
            )
            .select_from(_finding_source_join(finding))
            .where(finding.c.task_id == task_id, finding.c.finding_id.in_(finding_ids))
        ).all()
        for row in rows:
            metadata = row.metadata if isinstance(row.metadata, Mapping) else {}
            result[row.finding_id] = ThemeSourceOut(
                source_id=row.task_source_snapshot_id,
                title=_title(metadata, row.source_locator),
            )
    return result


def _theme_out(
    payload: Any,
    characterisation_themes: Mapping[str, ThemeRefItemOut],
    grouping_themes: Mapping[str, ThemeRefItemOut],
) -> ThemeRefOut | None:
    """Resolve a theme claim's durable references, omitting stale references."""
    if not isinstance(payload, Mapping) or not isinstance(payload.get("theme"), Mapping):
        return None
    theme = payload["theme"]
    source = theme.get("source")
    referenced_ids = theme.get("referenced_ids")
    if source not in {"characterisation", "grouping"} or not isinstance(referenced_ids, list):
        return None
    references = characterisation_themes if source == "characterisation" else grouping_themes
    items = [
        references[ref] for ref in referenced_ids if isinstance(ref, str) and ref in references
    ]
    if not items:
        return None
    base = theme.get("base")
    return ThemeRefOut(
        source=source,
        base=base if isinstance(base, str) else None,
        items=items,
    )


def coverage_out(conn: Connection, task_id: uuid.UUID) -> CoverageOut | None:
    """Compose the latest coverage record as one sentence with its evidence base."""
    row = (
        conn.execute(
            select(search_coverage_record)
            .where(search_coverage_record.c.task_id == task_id)
            .order_by(search_coverage_record.c.created_at.desc())
            .limit(1)
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    backend_names = _coverage_backend_names(row["backends"])
    base = {
        "stop_condition": row["stop_condition"],
        "adequacy_verdict": row["adequacy_verdict"],
        "verdict_origin": row["verdict_origin"],
        "backends": backend_names,
    }
    counts = funnel_out(conn, task_id).model_dump(include={"found", "relevant", "screened_out"})
    base["counts"] = counts
    adequacy = (
        "Coverage was judged adequate."
        if row["adequacy_verdict"] == "adequate"
        else "Coverage was judged inadequate."
    )
    stop_sentence = {
        "completed": "Searching completed.",
    }.get(
        row["stop_condition"],
        f"Searching stopped because {row['stop_condition'].replace('_', ' ')}.",
    )
    return CoverageOut(
        sentence=f"{stop_sentence} {adequacy}",
        base=base,
        backends=backend_names,
        backends_detail=_backend_details(
            conn,
            task_id,
            # Same row the sentence and the backend list come from, so every
            # part of this card describes one question.
            _acquire_run_ids(conn, task_id, row["evidence_scope_id"]),
            backend_names,
        ),
    )


def _public_backend_name(value: str) -> str | None:
    """Translate a durable backend key into the closed public vocabulary."""
    return {"openalex": "OpenAlex", "overton": "Overton"}.get(value)


#: The search verbs that are passes, not written queries: the pass
#: kind and its finished words (``ACTIVITY`` keys, many and one).
_PASS_WORDS: dict[str, tuple[Literal["citations", "lookup"], str, str]] = {
    "fetch_citations": (
        "citations",
        "search.citations_followed",
        "search.citations_followed_one",
    ),
    "fetch_references": ("lookup", "search.works_looked_up", "search.works_looked_up_one"),
    "fetch_by_id": ("lookup", "search.documents_looked_up", "search.documents_looked_up_one"),
}


def _acquire_run_ids(
    conn: Connection, task_id: uuid.UUID, evidence_scope_id: uuid.UUID
) -> list[uuid.UUID]:
    """Every acquire run of one evidence scope, oldest first.

    Acquire inserts one coverage record per run, so the column holds one id per
    round (task 031) — all of them, which is what makes ``results`` cumulative
    across rounds instead of last-round-only.

    Scoped to **one question**, not the whole task: approving a plan mints a
    new ``evidence_scope`` (``agent.py``), so a re-planned task holds
    the superseded question's coverage records too. Task-wide here would put
    the abandoned question's query strings and hits into this question's card,
    beside a ``sentence`` read from the current question's row. Round-cumulative
    is the fix task 031 wanted; question-cumulative is not (review stack).

    ``relevant`` next door stays task-wide by design — screening re-screens
    the whole task pool per question (docs/knowledge/
    coverage-base-task-pool-wide.md), and the contract's invariant 3 requires
    only that the copy never imply one number contains the other.

    The order here is for readability only — what makes the read model
    deterministic is the ``sequence`` ordering on the event select that consumes
    these ids, not the order of the ids themselves.
    """
    return list(
        conn.execute(
            select(search_coverage_record.c.acquired_by_run_id)
            .where(
                search_coverage_record.c.task_id == task_id,
                search_coverage_record.c.evidence_scope_id == evidence_scope_id,
            )
            .order_by(search_coverage_record.c.created_at)
        ).scalars()
    )


def _coverage_backend_names(backends: Any) -> list[str]:
    """Return coverage-record backends without trust class or execution mode."""
    if not isinstance(backends, list):
        return []
    result: list[str] = []
    for item in backends:
        key = item.get("backend") if isinstance(item, Mapping) else None
        name = _public_backend_name(key) if isinstance(key, str) else None
        if name is not None and name not in result:
            result.append(name)
    return result


def _backend_details(
    conn: Connection,
    task_id: uuid.UUID,
    run_ids: Sequence[uuid.UUID],
    backend_names: list[str],
) -> list[CoverageBackendDetailOut]:
    """Query hits across every acquire round, beside task-wide relevance.

    ``results`` sums the query hits of every acquire run given, not just the
    newest round's (task 031, defect 2). Before this slice the caller passed the
    latest coverage row's ``acquired_by_run_id`` alone, so a deep run's third
    round reported ~72 hits beside ~200 cumulative relevant sources — two grains
    on one line.

    ``relevant`` stays the task-wide unique count per backend (the documented
    task 027 §C.1 behaviour). The two numbers are now both cumulative, but they
    still count different things: hits are per call and pre-dedupe, so
    ``relevant`` is not a subset of ``results``.

    Args:
        conn: Open read connection.
        task_id: Owning task.
        run_ids: Every acquire run whose query hits belong in the total. Empty
            yields empty query lists rather than a silent last-round figure.
        backend_names: Public backend names to report, in display order.

    Returns:
        One detail row per backend name, in the order given.
    """
    events = (
        conn.execute(
            select(event_log.c.run_id, event_log.c.payload, event_log.c.sequence)
            .where(
                event_log.c.task_id == task_id,
                event_log.c.run_id.in_(run_ids),
                event_log.c.event_type == "search.executed",
            )
            # Emission order, so the pane lists round 1's queries before round
            # 2's. Spanning several runs made this load-bearing: without it the
            # rows come back in physical order and the list is non-deterministic
            # between identical requests.
            .order_by(event_log.c.sequence)
        )
        .all()
        if run_ids
        else []
    )
    queries: dict[str, list[CoverageQueryOut]] = {name: [] for name in backend_names}
    # A citations or lookup pass is many id calls; it is one row,
    # named in words, in the order the passes ran (one per run, backend and
    # verb). Before, its calls were listed as queries, their ids as the text.
    # A row's ``query_id`` is its event's sequence (a pass's: its
    # first call's), the key the sources filter takes.
    passes: dict[tuple[Any, str, str], tuple[set[str], int, int]] = {}
    for run_id, payload, sequence in events:
        if not isinstance(payload, Mapping):
            continue
        backend = payload.get("backend")
        name = _public_backend_name(backend) if isinstance(backend, str) else None
        query, results = payload.get("query"), payload.get("result_count")
        if name not in queries or not isinstance(query, str) or not isinstance(results, int):
            continue
        verb = payload.get("verb")
        if verb in _PASS_WORDS:
            key = (run_id, name, verb)
            ids, total, first = passes.get(key, (set(), 0, sequence))
            ids.update(part for part in query.split("|") if part)
            passes[key] = (ids, total + results, first)
            continue
        queries[name].append(
            CoverageQueryOut(query=query, results=results, query_id=sequence)
        )
    pass_rows: dict[str, list[CoveragePassOut]] = {name: [] for name in backend_names}
    for (_run_id, name, verb), (ids, total, first) in passes.items():
        kind, many, one = _PASS_WORDS[verb]
        words = activity(one) if len(ids) == 1 else activity(many, count=len(ids))
        pass_rows[name].append(
            CoveragePassOut.model_validate(
                {"pass": kind, "query": words, "results": total, "query_id": first}
            )
        )
    effective = effective_screen_rows()
    relevance_rows = (
        conn.execute(
            select(source_snapshot.c.metadata)
            .select_from(
                effective.join(
                    task_source_snapshot,
                    effective.c.task_source_snapshot_id
                    == task_source_snapshot.c.task_source_snapshot_id,
                ).join(
                    source_snapshot,
                    task_source_snapshot.c.source_snapshot_id
                    == source_snapshot.c.source_snapshot_id,
                )
            )
            .where(effective.c.task_id == task_id, effective.c.status == "relevant")
        )
        .scalars()
        .all()
    )
    relevant: Counter[str] = Counter()
    for metadata in relevance_rows:
        backend = metadata.get("backend") if isinstance(metadata, Mapping) else None
        name = _public_backend_name(backend) if isinstance(backend, str) else None
        if name is not None:
            relevant[name] += 1
    return [
        CoverageBackendDetailOut(
            backend=name,
            results=sum(query.results for query in queries[name])
            + sum(row.results for row in pass_rows[name]),
            relevant=relevant[name],
            queries=queries[name],
            passes=pass_rows[name],
        )
        for name in backend_names
    ]


def source_dossier_out(
    conn: Connection, task_id: uuid.UUID, source_id: uuid.UUID
) -> SourceDossierOut | None:
    """Materialize one owner-authorized source dossier from durable records only."""
    row = (
        conn.execute(
            select(
                task_source_snapshot.c.task_source_snapshot_id,
                task_source_snapshot.c.origin,
                task_source_snapshot.c.source_snapshot_id,
                task_source_snapshot.c.full_text_snapshot_id,
                task_source_snapshot.c.full_text_status,
                task_source_snapshot.c.full_text_error,
                source_snapshot.c.metadata,
                source_snapshot.c.source_locator,
                _FULL_TEXT_LOCATOR,
            )
            .select_from(
                task_source_snapshot.join(
                    source_snapshot,
                    task_source_snapshot.c.source_snapshot_id
                    == source_snapshot.c.source_snapshot_id,
                ).outerjoin(
                    _full_text_snapshot,
                    task_source_snapshot.c.full_text_snapshot_id
                    == _full_text_snapshot.c.source_snapshot_id,
                )
            )
            .where(
                task_source_snapshot.c.task_id == task_id,
                task_source_snapshot.c.task_source_snapshot_id == source_id,
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    metadata = row["metadata"] if isinstance(row["metadata"], Mapping) else {}
    screen = _effective_screens(conn, task_id).get(source_id)
    screen_reasons, classification_reasons = _source_reason_maps(conn, task_id)
    selection = _latest_selection(conn, task_id)
    selected = _selected_ids(selection["selected"]) if selection is not None else set()
    extracted = (
        conn.execute(
            select(source_extraction_record.c.extraction_record_id)
            .where(
                source_extraction_record.c.task_id == task_id,
                source_extraction_record.c.task_source_snapshot_id == source_id,
                source_extraction_record.c.finding_count > 0,
            )
            .limit(1)
        ).scalar_one_or_none()
        is not None
    )
    synthesis = _latest_synthesis(conn, task_id)
    cited_ids = (
        _cited_snapshot_ids(conn, synthesis["artefact_id"]) if synthesis is not None else set()
    )
    # Python-side membership over an already-fetched row + a precomputed set,
    # not a SQL join — tss_owns_snapshot doesn't fit here.
    cited = row["source_snapshot_id"] in cited_ids or row["full_text_snapshot_id"] in cited_ids
    if cited:
        status, reason = "cited", None
    elif extracted:
        status, reason = "findings_extracted", None
    elif source_id in selected:
        status, reason = "selected", None
    elif (
        screen is not None and screen.status == "relevant" and row["full_text_status"] == "ingested"
    ):
        status, reason = "read_in_full", None
    elif (
        screen is not None
        and screen.status == "relevant"
        and row["full_text_status"] in {"fetch_failed", "parse_failed"}
        and row["full_text_error"] not in NOT_READ_YET_REASONS
    ):
        status, reason = "unavailable", row["full_text_error"]
    elif screen is not None and screen.status == "relevant":
        status, reason = ("not_selected", None) if selection is not None else ("relevant", None)
    elif screen is not None:
        status, reason = "screened_out", screen.screen_basis
    else:
        status, reason = "found", None
    label = labels_for_snapshots(conn, task_id=task_id, tss_ids=[source_id]).get(source_id)
    provider_value = metadata.get("provider_fields")
    provider: Mapping[str, Any] = provider_value if isinstance(provider_value, Mapping) else {}
    abstract, abstract_source = _abstract_fields(metadata)
    tags = [
        SourceTagOut(tag=tag_row.tag, tag_type=tag_row.tag_type, asserted_by=tag_row.asserted_by)
        for tag_row in conn.execute(
            select(source_tag.c.tag, source_tag.c.tag_type, source_tag.c.asserted_by)
            .where(
                source_tag.c.task_id == task_id,
                source_tag.c.task_source_snapshot_id == source_id,
            )
            .order_by(source_tag.c.tag_type, source_tag.c.tag, source_tag.c.asserted_by)
        ).all()
    ]
    return SourceDossierOut(
        source_id=source_id,
        title=_title(metadata, row["source_locator"]),
        year=_year(metadata),
        venue=_venue(metadata),
        origin=_origin(row["origin"], metadata),
        status=cast(Any, status),
        status_reason=reason,
        evidence_type=label.evidence_type if label is not None else None,
        appraisal_tier=appraisal_label(label.quality_score, unrated=label.unrated)
        if label is not None
        else None,
        cited=cited,
        url=_url(metadata, row["source_locator"]),
        screen_confidence=screen.screen_decision_confidence if screen else None,
        screen_basis=screen.screen_basis if screen else None,
        screen_stage=screen.screen_stage if screen else None,
        screen_status=cast(Any, screen.status)
        if screen and screen.status in {"relevant", "not_relevant", "excluded_retracted"}
        else None,
        screen_reason=screen_reasons.get(source_id),
        classification_reason=classification_reasons.get(source_id),
        read_in_full=row["full_text_status"] == "ingested",
        abstract=abstract,
        abstract_source=abstract_source,
        full_text_url=_full_text_url(row["full_text_status"], row["full_text_locator"]),
        full_text_status=cast(Any, row["full_text_status"]),
        publisher=_metadata_text(metadata, "publisher_org"),
        record_type=_metadata_text(metadata, "record_type"),
        language=_metadata_text(metadata, "language"),
        doi=_metadata_text(metadata, "doi"),
        cited_by_count=provider.get("cited_by_count")
        if isinstance(provider.get("cited_by_count"), int)
        and not isinstance(provider.get("cited_by_count"), bool)
        else None,
        fwci=provider.get("fwci")
        if isinstance(provider.get("fwci"), (float, int))
        and not isinstance(provider.get("fwci"), bool)
        else None,
        tags=tags,
        cited_in=_source_cited_in(conn, task_id, source_id),
        authorships=_authorships(metadata),
    )


def source_records_out(
    conn: Connection,
    task_id: uuid.UUID,
    source_id: uuid.UUID,
    *,
    option_id: uuid.UUID | None = None,
) -> SourceRecordsOut:
    """A document's intervention profile records under the options (R67).

    The source dossier's slot on an options-scoping task (task 046,
    amendment 3): every record of the document that is a member of an option
    of this task, one entry per (option, record), in the record's own words.
    The document's DOI twins among this task's member documents count as the
    document (the documents list collapses them, R67). Every read is keyed by
    ``task_id``, so a source row, an option or a record of another task
    yields nothing; the route's read grade has already decided the task.

    Args:
        conn: Open database connection. Read-only.
        task_id: The task, already authorised by the route.
        source_id: This task's document row (``task_source_snapshot_id``).
        option_id: Only this option's records, when given. A merged
            duplicate's id reads as its kept option, as the card does.

    Returns:
        The records; empty when the document has none under the option(s),
        when ``source_id`` is not this task's row, or when ``option_id`` is not
        an option of this task.
    """
    empty = SourceRecordsOut(task_source_snapshot_id=source_id)
    if option_id is not None:
        found = conn.execute(
            select(option.c.option_id, option.c.merged_into_option_id).where(
                option.c.task_id == task_id, option.c.option_id == option_id
            )
        ).one_or_none()
        if found is None:
            return empty
        option_id = found.merged_into_option_id or found.option_id
    tss, om, ipr = task_source_snapshot, option_membership, intervention_profile_record
    with_metadata = tss.join(
        source_snapshot, source_snapshot.c.source_snapshot_id == tss.c.source_snapshot_id
    )
    opened = conn.execute(
        select(source_snapshot.c.metadata)
        .select_from(with_metadata)
        .where(tss.c.task_id == task_id, tss.c.task_source_snapshot_id == source_id)
    ).one_or_none()
    if opened is None:
        return empty
    documents = {source_id}
    doi = normalise_doi(_as_mapping(opened.metadata))
    if doi is not None:
        members = (
            select(om.c.task_source_snapshot_id)
            .where(om.c.task_id == task_id, om.c.unit_kind == "interventions")
            .scalar_subquery()
        )
        documents.update(
            row.task_source_snapshot_id
            for row in conn.execute(
                select(tss.c.task_source_snapshot_id, source_snapshot.c.metadata)
                .select_from(with_metadata)
                .where(tss.c.task_id == task_id, tss.c.task_source_snapshot_id.in_(members))
            )
            if normalise_doi(_as_mapping(row.metadata)) == doi
        )
    query = (
        select(
            om.c.option_id,
            option.c.name,
            ipr.c.record_id,
            ipr.c.intervention,
            ipr.c.setting,
            ipr.c.unit,
            ipr.c.outcome,
            ipr.c.study_geography,
            ipr.c.role,
            ipr.c.created_at,
        )
        .select_from(
            om.join(ipr, (ipr.c.record_id == om.c.unit_id) & (ipr.c.task_id == om.c.task_id)).join(
                option,
                (option.c.option_id == om.c.option_id) & (option.c.task_id == om.c.task_id),
            )
        )
        .where(om.c.task_id == task_id)
        .where(om.c.unit_kind == "interventions")
        .where(om.c.task_source_snapshot_id.in_(documents))
        .where(option.c.merged_into_option_id.is_(None))
        .where(ipr.c.role.in_(ROLE_BUCKETS))
    )
    if option_id is not None:
        query = query.where(om.c.option_id == option_id)
    rank = {role: index for index, role in enumerate(ROLE_BUCKETS)}
    rows = sorted(
        conn.execute(query),
        key=lambda r: (
            r.name.casefold(),
            str(r.option_id),
            rank[r.role],
            r.created_at,
            str(r.record_id),
        ),
    )
    return SourceRecordsOut(
        task_source_snapshot_id=source_id,
        records=[
            OptionRecordOut(
                option_id=r.option_id,
                option_name=r.name,
                record_id=r.record_id,
                intervention=r.intervention,
                setting=r.setting,
                unit=r.unit,
                outcome=r.outcome,
                study_geography=r.study_geography,
                role=cast(Any, r.role),
            )
            for r in rows
        ],
    )


def _source_cited_in(
    conn: Connection, task_id: uuid.UUID, source_id: uuid.UUID
) -> list[CitedInOut]:
    """Return only latest-synthesis claims citing either snapshot linked to a source."""
    synthesis = _latest_synthesis(conn, task_id)
    if synthesis is None:
        return []
    specs = synthesis["blocks"] if isinstance(synthesis["blocks"], list) else []
    titles = {
        uuid.UUID(item["block_id"]): item.get("title", "")
        for item in specs
        if isinstance(item, Mapping) and isinstance(item.get("block_id"), str)
    }
    if not titles:
        return []
    source = conn.execute(
        select(
            task_source_snapshot.c.source_snapshot_id,
            task_source_snapshot.c.full_text_snapshot_id,
        ).where(
            task_source_snapshot.c.task_id == task_id,
            task_source_snapshot.c.task_source_snapshot_id == source_id,
        )
    ).one_or_none()
    if source is None:
        return []
    snapshot_ids = [source.source_snapshot_id]
    if source.full_text_snapshot_id is not None:
        snapshot_ids.append(source.full_text_snapshot_id)
    rows = conn.execute(
        select(addressable_unit.c.content, citation.c.quote, annotation.c.block_id)
        .select_from(
            citation.join(annotation, citation.c.annotation_id == annotation.c.annotation_id)
            .join(addressable_unit, annotation.c.unit_id == addressable_unit.c.unit_id)
            .join(chunk, citation.c.chunk_id == chunk.c.chunk_id)
        )
        .where(annotation.c.block_id.in_(titles), chunk.c.source_snapshot_id.in_(snapshot_ids))
        .order_by(citation.c.created_at, citation.c.citation_id)
    ).all()
    return [
        CitedInOut(
            claim=row.content, quote=row.quote, section_title=cast(str, titles[row.block_id])
        )
        for row in rows
    ]


# Immediate window around a located quote. Neighbour chunks are only attached
# when this window hits that edge of the current chunk, and then only a short
# snippet — never the whole adjacent chunk (that read as off-topic grey text).
_CONTEXT_SIDE_CHARS = 800
_ADJACENT_SNIPPET_CHARS = 220
_ELLIPSIS = "..."


def _adjacent_chunk(conn: Connection, source_snapshot_id: uuid.UUID, sequence: int) -> str | None:
    """Return one adjacent chunk's content when the sequence exists."""
    return conn.execute(
        select(chunk.c.content).where(
            chunk.c.source_snapshot_id == source_snapshot_id, chunk.c.sequence == sequence
        )
    ).scalar_one_or_none()


def _snap_start(text: str, index: int, *, not_past: int) -> int:
    """Advance a start cut to the next word, without crossing ``not_past``.

    A mid-word cut drops the partial word. An unspaced run that reaches the
    quote is left as-is so the window does not collapse onto the span.
    """
    if index <= 0:
        return 0
    limit = min(not_past, len(text))
    if index >= limit:
        return limit
    if not text[index].isspace() and not text[index - 1].isspace():
        at = index
        while at < limit and not text[at].isspace():
            at += 1
        if at >= limit:
            return index
        index = at
    while index < limit and text[index].isspace():
        index += 1
    return index


def _snap_end(text: str, index: int, *, not_before: int) -> int:
    """Retreat an end cut to the previous word, without crossing ``not_before``.

    A mid-word cut drops the partial word. An unspaced run out of the quote
    is left as-is so the window does not collapse onto the span.
    """
    if index >= len(text):
        return len(text)
    limit = max(not_before, 0)
    if index <= limit:
        return limit
    if not text[index - 1].isspace() and (index == len(text) or not text[index].isspace()):
        at = index
        while at > limit and not text[at - 1].isspace():
            at -= 1
        if at <= limit:
            return index
        index = at
    while index > limit and text[index - 1].isspace():
        index -= 1
    return index


def _edge_snippet(raw: str, *, from_end: bool) -> str:
    """Clip an adjacent chunk to a short seam snippet, ellipsis-marked both sides."""
    if from_end:
        start = _snap_start(raw, max(0, len(raw) - _ADJACENT_SNIPPET_CHARS), not_past=len(raw))
        snippet = raw[start:].strip()
        if snippet == "":
            snippet = raw[-_ADJACENT_SNIPPET_CHARS:].strip()
            start = max(0, len(raw) - _ADJACENT_SNIPPET_CHARS)
        prefix = _ELLIPSIS if start > 0 else ""
        return f"{prefix}{snippet}{_ELLIPSIS}"
    end = _snap_end(raw, min(len(raw), _ADJACENT_SNIPPET_CHARS), not_before=0)
    snippet = raw[:end].strip()
    if snippet == "":
        snippet = raw[:_ADJACENT_SNIPPET_CHARS].strip()
        end = min(len(raw), _ADJACENT_SNIPPET_CHARS)
    suffix = _ELLIPSIS if end < len(raw) else ""
    return f"{_ELLIPSIS}{snippet}{suffix}"


def _clamped_quote_window(
    conn: Connection,
    task_id: uuid.UUID,
    text: str,
    quote: str,
    sequence: int | None,
    source_snapshot_id: uuid.UUID,
) -> ChunkContextOut | None:
    """Clamp a unique quote to a local window, with short edge neighbours.

    Args:
        conn: Open connection.
        task_id: Owning task (for year/venue).
        text: The cited chunk's raw content.
        quote: The citation or chat quote, as stored.
        sequence: Chunk sequence in the snapshot, or ``None`` when ``text``
            is not a chunk (a theory-of-change judgement read the title and
            abstract): then no neighbouring chunk is shown.
        source_snapshot_id: Snapshot the chunk belongs to.

    Returns:
        The window, or ``None`` when the quote is absent or ambiguous.
    """
    span = locate_unique_span(build_basis([(None, text)]), quote)
    if span is None:
        return None
    position, end = span
    start_window = max(0, position - _CONTEXT_SIDE_CHARS)
    end_window = min(len(text), end + _CONTEXT_SIDE_CHARS)
    previous = None
    following = None
    if start_window == 0 and sequence is not None:
        raw = _adjacent_chunk(conn, source_snapshot_id, sequence - 1)
        if raw:
            previous = _edge_snippet(raw, from_end=True)
    if end_window == len(text) and sequence is not None:
        raw = _adjacent_chunk(conn, source_snapshot_id, sequence + 1)
        if raw:
            following = _edge_snippet(raw, from_end=False)
    start_window = _snap_start(text, start_window, not_past=position)
    end_window = _snap_end(text, end_window, not_before=end)
    prefix = _ELLIPSIS if start_window > 0 else ""
    suffix = _ELLIPSIS if end_window < len(text) else ""
    chunk_meta = _chunk_metadata(conn, task_id, source_snapshot_id)
    return ChunkContextOut(
        context=prefix + text[start_window:end_window] + suffix,
        span_start=position - start_window + len(prefix),
        span_end=end - start_window + len(prefix),
        clamped=start_window > 0 or end_window < len(text),
        previous=previous,
        next=following,
        year=_year(chunk_meta),
        venue=_venue(chunk_meta),
        authorships=_authorships(chunk_meta),
    )


def chunk_context_out(
    conn: Connection, task_id: uuid.UUID, citation_id: uuid.UUID
) -> ChunkContextOut | None:
    """Return a local window around an artefact citation's quote.

    Locates the stored quote with the same ``locate_unique_span`` locator as
    the chat/findings path (case, whitespace, curly quotes), then clamps to
    :data:`_CONTEXT_SIDE_CHARS` either side. An ambiguous or absent quote is
    honest absence, not a guessed span.
    """
    row = conn.execute(
        select(citation.c.quote, chunk.c.content, chunk.c.sequence, chunk.c.source_snapshot_id)
        .select_from(
            citation.join(annotation, citation.c.annotation_id == annotation.c.annotation_id)
            .join(block, annotation.c.block_id == block.c.block_id)
            .join(artefact, block.c.artefact_id == artefact.c.artefact_id)
            .join(chunk, chunk.c.chunk_id == citation.c.chunk_id)
        )
        .where(citation.c.citation_id == citation_id, artefact.c.task_id == task_id)
    ).one_or_none()
    if row is None:
        return None
    return _clamped_quote_window(
        conn,
        task_id,
        row.content,
        row.quote,
        row.sequence,
        row.source_snapshot_id,
    )


def chunk_quote_context_out(
    conn: Connection, task_id: uuid.UUID, chunk_id: uuid.UUID, quote: str
) -> ChunkContextOut | None:
    """Return the clamped context window for a chat citation's chunk + quote.

    The chunk must belong to the task's corpus (envelope or full-text
    snapshot link) — the same ownership boundary every read model enforces.
    Chat quotes are raw model output, so this locates the quote via
    ``quote_match.locate_unique_span`` — the canonical overlap-aware,
    word-boundary-guarded, case-fold-round-tripped locator (task 029
    delta-review) — rather than a repository-side exact-match fast path plus
    a second, parallel normaliser. It tolerates casefold, collapsed
    whitespace and curly quotes/dashes folded to straight — NOT Unicode NFC
    composition (a composed vs. decomposed accent pair is an honest absence,
    not a match; see the locator's own docstring) — with the matched span
    converted back to the true raw span so the displayed context and
    highlight always show the real source text. An ambiguous or absent
    quote has no honest recoverable span, so this returns absence rather
    than guessing.
    """
    row = conn.execute(
        select(chunk.c.content, chunk.c.sequence, chunk.c.source_snapshot_id)
        .select_from(
            chunk.join(
                task_source_snapshot,
                tss_owns_snapshot(chunk.c.source_snapshot_id),
            )
        )
        .where(chunk.c.chunk_id == chunk_id)
        .where(task_source_snapshot.c.task_id == task_id)
        .limit(1)
    ).one_or_none()
    if row is None:
        return None
    return _clamped_quote_window(
        conn, task_id, row.content, quote, row.sequence, row.source_snapshot_id
    )


def _chunk_metadata(
    conn: Connection, task_id: uuid.UUID, source_snapshot_id: uuid.UUID
) -> Mapping[str, Any]:
    """Find the envelope metadata for either immutable snapshot linked by a TSS."""
    metadata = conn.execute(
        select(source_snapshot.c.metadata)
        .select_from(
            task_source_snapshot.join(
                source_snapshot,
                task_source_snapshot.c.source_snapshot_id == source_snapshot.c.source_snapshot_id,
            )
        )
        .where(
            task_source_snapshot.c.task_id == task_id,
            tss_owns_snapshot(source_snapshot_id),
        )
    ).scalar_one_or_none()
    return metadata if isinstance(metadata, Mapping) else {}


# --- The options-scoping longlist ---
#
# Assembled, never written: the option rows as they stand, the latest
# ``longlist_result`` (themes, coverage, judgements, guesses, counts) and the
# membership rows behind "Show the documents". Read-only and deterministic;
# the same rows always give the same read model.

#: The ``judgements`` key of constrain's deterministic in-scope record —
#: ``options_scoping.constrain.constrain.IN_SCOPE_EVIDENCE_KEY``, not imported
#: because that module's in-scope check imports :func:`publication_country`
#: from here. Pinned equal by a test.
LONGLIST_IN_SCOPE_KEY = "in_scope_evidence"
#: The ``judgements`` key of constrain's authority label —
#: ``options_scoping.constrain.constrain.AUTHORITY_KEY``, not imported for the
#: same reason. It holds no verdict and is never a judgement. Pinned equal by
#: a test.
LONGLIST_AUTHORITY_KEY = "authority"

#: The default screens' ids, in the order the card lists them.
_SCREEN_ORDER: tuple[str, ...] = ("relevant", "distinct", "in_scope")
_VERDICTS = frozenset({"passes", "breaks", "cannot_check"})
_LEANINGS = frozenset({"likely_meets", "likely_falls_short", "cannot_say"})
_DOCUMENT_ROLES = frozenset({"evaluated", "described", "recommended", "mentioned"})
#: The role a linked finding's kind implies (the longlist component's rule).
_LINKED_FINDING_ROLE: dict[str, str] = {"iof": "evaluated", "icf": "described"}
_PROFILE_MARKS = frozenset({"less", "more"})
#: The two lines that state a fact, not a comparison: never marked.
#: The one profile line a row may lack (rows built before this line was added
#: hold eight).
OPTIONAL_PROFILE_LINE = "potential_impact"
_UNMARKED_LINES = frozenset({"who_decides", "dependencies"})
_AUTHORITY_LABELS = frozenset({"within_your_power", "needs_action_by", "unclear"})
log = structlog.get_logger()


def _as_mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _evaluated_countries_out(raw: object) -> list[EvaluatedCountryOut]:
    """Coverage's ``evaluated_countries``, read defensively (an older stored record has none)."""
    out: list[EvaluatedCountryOut] = []
    for item in raw if isinstance(raw, list) else []:
        entry = _as_mapping(item)
        country = entry.get("country")
        if isinstance(country, str) and country:
            out.append(
                EvaluatedCountryOut(country=country, documents=_count(entry.get("documents")))
            )
    return out


def _found_as(merged: list[str] | None, folded: object) -> list[str]:
    """The merged duplicates' names, then the folded seeds' (coverage ``folded``).

    De-duplicated on the case-folded name, the first spelling kept (task 046,
    amendment 3, R63).
    """
    names = [*(merged or []), *(_string_list(folded))]
    out: dict[str, str] = {}
    for name in names:
        out.setdefault(name.casefold(), name)
    return list(out.values())


def _lever_reason(result: Any | None, option_id: uuid.UUID) -> str | None:
    """The lever reason the longlist provenance recorded for an option (R29).

    ``provenance["lever_reason"]`` is ``{option_id: text}``, written by the
    longlist component beside the runner-up (a kept typing's reason is
    carried forward from an earlier build) — task 046.
    """
    if result is None:
        return None
    reasons = _as_mapping(_as_mapping(result.provenance).get("lever_reason"))
    reason = reasons.get(str(option_id))
    return reason if isinstance(reason, str) and reason.strip() else None


def _longlist_theme_sources(
    conn: Connection, task_id: uuid.UUID, theme_id: uuid.UUID
) -> set[uuid.UUID]:
    """The documents of every option in one longlist theme (task 058, round 14).

    The union of the theme's options' member documents in this task, as the
    latest longlist names the theme's options; empty when the task has no
    longlist or no such theme (an Evidence search task's ``theme`` is a
    characterisation theme instead).
    """
    result = _latest_longlist_row(conn, task_id)
    if result is None or not isinstance(result.themes, list):
        return set()
    option_ids: list[uuid.UUID] = []
    for raw in result.themes:
        theme = _as_mapping(raw)
        if str(theme.get("theme_id")) != str(theme_id):
            continue
        for value in _string_list(theme.get("option_ids")):
            try:
                option_ids.append(uuid.UUID(value))
            except ValueError:
                continue
    if not option_ids:
        return set()
    return {
        tss_id
        for tss_id in conn.execute(
            select(option_membership.c.task_source_snapshot_id).where(
                option_membership.c.task_id == task_id,
                option_membership.c.option_id.in_(option_ids),
                option_membership.c.task_source_snapshot_id.is_not(None),
            )
        ).scalars()
        if tss_id is not None
    }


def _latest_longlist_row(conn: Connection, task_id: uuid.UUID) -> Any | None:
    """The task's latest ``longlist_result`` row (a longlist exists iff one does)."""
    return conn.execute(
        select(longlist_result)
        .where(longlist_result.c.task_id == task_id)
        .order_by(longlist_result.c.created_at.desc(), longlist_result.c.longlist_result_id.desc())
        .limit(1)
    ).one_or_none()


def _scoping_plan_version(
    conn: Connection, task_id: uuid.UUID, version: int | None
) -> tuple[int, ScopingPlan | None] | None:
    """One plan version (``None``: the current approved one) and its scoping plan.

    Returns:
        ``(version, plan)`` — ``plan`` is ``None`` when the payload is not a
        valid scoping plan — or ``None`` when there is no such version.
    """
    row = (
        latest_approved_plan_row(conn, task_id)
        if version is None
        else conn.execute(
            select(task_plan.c.version, task_plan.c.payload)
            .where(task_plan.c.task_id == task_id)
            .where(task_plan.c.version == version)
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    try:
        plan = expect_scoping_plan(validate_plan(OPTIONS_SCOPING, row["payload"]))
    except ValueError:
        return int(row["version"]), None
    return int(row["version"]), plan


def _option_rows(
    conn: Connection, task_id: uuid.UUID, option_id: uuid.UUID | None = None
) -> list[Any]:
    """The task's options on the list: a merged duplicate is left out."""
    query = (
        select(option)
        .where(option.c.task_id == task_id)
        .where(option.c.merged_into_option_id.is_(None))
    )
    if option_id is not None:
        query = query.where(option.c.option_id == option_id)
    return list(conn.execute(query.order_by(option.c.created_at, option.c.option_id)))


def _also_found_as(
    conn: Connection, task_id: uuid.UUID, option_id: uuid.UUID | None = None
) -> dict[uuid.UUID, list[str]]:
    """Each kept option's merged duplicates' names, oldest first (one option's, when given)."""
    query = select(option.c.merged_into_option_id, option.c.name).where(
        option.c.task_id == task_id,
        option.c.merged_into_option_id.is_not(None)
        if option_id is None
        else option.c.merged_into_option_id == option_id,
    )
    out: dict[uuid.UUID, list[str]] = {}
    for kept, name in conn.execute(query.order_by(option.c.created_at, option.c.option_id)):
        out.setdefault(kept, []).append(name)
    return out


def _option_relations(
    conn: Connection, task_id: uuid.UUID, names: Mapping[uuid.UUID, str]
) -> dict[uuid.UUID, list[RelationOut]]:
    """Each option's relations, from its own side.

    A ``part_of`` row points from the component to the package: the
    component reads ``part_of`` the package, the package ``has_part`` the
    component.
    """
    out: dict[uuid.UUID, list[RelationOut]] = {}
    rows = conn.execute(
        select(option_relation.c.from_option_id, option_relation.c.to_option_id)
        .where(option_relation.c.task_id == task_id, option_relation.c.kind == "part_of")
        .order_by(option_relation.c.created_at, option_relation.c.relation_id)
    )
    for row in rows:
        component, package = row.from_option_id, row.to_option_id
        out.setdefault(component, []).append(
            RelationOut(kind="part_of", other_option_id=package, other_name=names.get(package, ""))
        )
        out.setdefault(package, []).append(
            RelationOut(
                kind="has_part", other_option_id=component, other_name=names.get(component, "")
            )
        )
    return out


def _design_record(result: Any | None, column: str, row: Any) -> Mapping[str, Any]:
    """The result's ``judgements`` or ``guesses`` entry for the option's design version."""
    if result is None:
        return {}
    by_option = _as_mapping(_as_mapping(getattr(result, column)).get(str(row.option_id)))
    return _as_mapping(by_option.get(str(row.design_version)))


def _in_scope_out(record: Mapping[str, Any]) -> InScopeOut | None:
    check = _as_mapping(record.get(LONGLIST_IN_SCOPE_KEY))
    restriction = check.get("restriction")
    if not isinstance(restriction, str) or not restriction:
        return None
    return InScopeOut(
        restriction=restriction,
        in_scope_documents=_count(check.get("in_scope_documents")),
        documents=_count(check.get("documents")),
    )


def _exclusion_out(row: Any) -> ExclusionOut | None:
    """Why an excluded option is excluded; ``None`` for an included one.

    An included option may still carry a ``by: "user"`` record — the marker a
    user's *include again* leaves so constrain never re-excludes it — which is
    never shown.
    """
    if row.state != "excluded":
        return None
    raw = _as_mapping(row.exclusion)
    if not raw:
        return None
    return ExclusionOut(
        constraint=str(raw.get("constraint") or ""),
        reason=str(raw.get("reason") or ""),
        by="user" if raw.get("by") == "user" else "constrain",
    )


def _string_list(value: object) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _profile_out(entry: Mapping[str, Any], option_id: uuid.UUID) -> OptionProfileOut | None:
    """The option's profile from its ``option_profile`` entry (R36, R37, R41).

    Served only when the entry holds the eight legacy lines, each with a
    sentence; otherwise ``None`` and a warning. The ninth line,
    ``potential_impact`` (task 055), is added when present and not blank and
    carries a mark like the six marked lines (owner, 2026-10-27, at the 055
    review). A mark that is not ``less`` or ``more`` is ``None``;
    ``who_decides`` and ``dependencies`` never carry one.
    """
    if not entry:
        return None
    stored = _as_mapping(entry.get("lines"))
    lines: list[ProfileLineOut] = []
    for key in PROFILE_LINE_KEYS:
        line = _as_mapping(stored.get(key))
        sentence = line.get("sentence")
        if key == OPTIONAL_PROFILE_LINE and (not isinstance(sentence, str) or not sentence.strip()):
            # A row written before the ninth line existed serves its eight.
            continue
        if not isinstance(sentence, str) or not sentence.strip():
            log.warning("readmodel.option_profile_incomplete", option_id=str(option_id))
            return None
        mark = line.get("mark")
        lines.append(
            ProfileLineOut(
                key=cast(Any, key),
                sentence=sentence,
                mark=cast(Any, mark)
                if mark in _PROFILE_MARKS and key not in _UNMARKED_LINES
                else None,
            )
        )
    setting = _as_mapping(entry.get("setting"))
    settings = [
        value
        for value in (setting.get("main"), setting.get("second"))
        if isinstance(value, str) and value.strip()
    ]
    stored_acts_on = setting.get("acts_on")
    acts_on = (
        [value for value in stored_acts_on if isinstance(value, str) and value.strip()]
        if isinstance(stored_acts_on, list)
        else []
    )
    return OptionProfileOut(lines=lines, settings=settings, acts_on=acts_on)


def _authority_out(record: Mapping[str, Any]) -> AuthorityOut | None:
    """The authority label constrain wrote under ``judgements`` (R43), or ``None``."""
    entry = _as_mapping(record.get(LONGLIST_AUTHORITY_KEY))
    label = entry.get("label")
    if label not in _AUTHORITY_LABELS:
        return None
    body, reason = entry.get("body"), entry.get("reason")
    return AuthorityOut(
        label=cast(Any, label),
        body=body if isinstance(body, str) and body.strip() else None,
        reason=reason if isinstance(reason, str) and reason.strip() else None,
    )


def _outcome_counts_out(raw: object) -> OutcomeCountsOut:
    """Coverage's ``outcome_counts``, read defensively (R42)."""
    counts = _as_mapping(raw)
    by_outcome: list[OutcomeCountOut] = []
    listed = counts.get("by_outcome")
    for item in listed if isinstance(listed, list) else []:
        entry = _as_mapping(item)
        outcome = entry.get("outcome")
        if isinstance(outcome, str) and outcome:
            by_outcome.append(
                OutcomeCountOut(
                    outcome=outcome,
                    documents=_count(entry.get("documents")),
                    evaluated=_count(entry.get("evaluated")),
                )
            )
    return OutcomeCountsOut(
        evaluating_documents=_count(counts.get("evaluating_documents")),
        by_outcome=by_outcome,
    )


def _option_summary_fields(
    row: Any,
    coverage: Mapping[str, Any],
    relations: list[RelationOut],
    record: Mapping[str, Any],
    profile_entry: Mapping[str, Any],
    *,
    search_pending: bool = False,
    from_section: str | None = None,
    also_found_as: list[str] | None = None,
    lever_reason: str | None = None,
    outcomes_total: int = 0,
    where_country: str | None = None,
    measure_names: Mapping[str, str] | None = None,
    assessment: Any | None = None,
    assessment_runs: Mapping[str, uuid.UUID] | None = None,
) -> dict[str, Any]:
    maturity = maturity_of(coverage, where_country=where_country, today_year=date.today().year)
    return {
        "option_id": row.option_id,
        "name": row.name,
        "description": row.description,
        "outcomes_served": _string_list(row.outcomes),
        "origin": row.origin,
        "state": row.state,
        "exclusion": _exclusion_out(row),
        "no_in_scope_evidence": bool(row.no_in_scope_evidence),
        "primary_lever_type": row.primary_lever_type,
        "lever_none_fits_reason": row.lever_none_fits_reason,
        "lever_reason": lever_reason,
        "secondary_lever_types": _string_list(row.secondary_lever_types),
        "ambition": row.ambition if row.ambition in _PROFILE_MARKS else None,
        "ambition_reason": row.ambition_reason,
        "profile": _profile_out(profile_entry, row.option_id),
        "authority": _authority_out(record),
        "taxonomy_version": row.taxonomy_version,
        "document_count": _count(coverage.get("documents")),
        "evaluated_count": _count(_as_mapping(coverage.get("role")).get("evaluated")),
        "relations": relations,
        "search_pending": search_pending,
        "from_section": from_section,
        "also_found_as": _found_as(also_found_as, coverage.get("folded")),
        "evaluated_countries": _evaluated_countries_out(coverage.get("evaluated_countries")),
        "outcomes_evaluated": _count(coverage.get("outcomes_evaluated")),
        "outcomes_total": outcomes_total,
        "shortlist": _shortlist_state_out(row),
        "maturity": MaturityOut(**asdict(maturity)) if maturity is not None else None,
        "status": row.status,
        "status_basis": _status_basis_out(row.status_basis, measure_names or {}),
        "status_also_in": _string_list(row.status_also_in),
        "would_be_new": row.would_be_new,
        "assessment": (
            OptionAssessmentStateOut(
                state=assessment.state,
                failure_reason=assessment.failure_reason,
                current=assessment.design_version == row.design_version,
                capability_run_id=(assessment_runs or {}).get(str(assessment.option_assessment_id)),
            )
            if assessment is not None
            else None
        ),
    }


def _assessment_runs(conn: Connection, task_id: uuid.UUID) -> dict[str, uuid.UUID]:
    """Each assessment row's run: the parent walk whose intent record lists it.

    The row itself holds its option walk only once that walk opens, so the
    parent is read from the run's intent record, which lists every row it
    queued.
    """
    found: dict[str, uuid.UUID] = {}
    for run_id, context in conn.execute(
        select(capability_run.c.capability_run_id, evidence_scope.c.context)
        .join(
            evidence_scope,
            evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id,
        )
        .where(capability_run.c.task_id == task_id)
        .where(parentless_walk())
        .where(evidence_scope.c.purpose == ASSESSMENT_PURPOSE)
    ).tuples():
        for value in _string_list(_as_mapping(context).get(OPTION_ASSESSMENT_IDS_KEY)):
            found[value] = run_id
    return found


def _measure_names(conn: Connection, task_id: uuid.UUID, rows: Iterable[Any]) -> dict[str, str]:
    """The names of the task's measures the options' statuses rest on, by id."""
    ids = {
        measure
        for row in rows
        for measure in _string_list(_as_mapping(row.status_basis).get("measures"))
    }
    parsed = _uuid_members(list(ids))
    if not parsed:
        return {}
    return {
        str(measure_id): name
        for measure_id, name in conn.execute(
            select(baseline_measure.c.baseline_measure_id, baseline_measure.c.name)
            .where(baseline_measure.c.task_id == task_id)
            .where(baseline_measure.c.baseline_measure_id.in_(parsed))
        )
    }


def _status_basis_out(stored: Any, names: Mapping[str, str]) -> StatusBasisOut | None:
    """An option's stored status basis, its measures by name; ``None`` until it is marked."""
    if not isinstance(stored, Mapping):
        return None

    def text(key: str) -> str | None:
        value = stored.get(key)
        return value if isinstance(value, str) else None

    return StatusBasisOut(
        where=text("where"),
        date=text("date"),
        phrase=text("phrase"),
        home_government=text("home_government"),
        measures=[
            names[m] for m in _string_list(stored.get("measures")) if m in names
        ],
    )


def _shortlist_state_out(row: Any) -> ShortlistStateOut | None:
    """The option's place on the shortlist; ``None`` when it holds none (task 055)."""
    if row.shortlist_state not in OPTION_SHORTLIST_STATES:
        return None
    return ShortlistStateOut(state=row.shortlist_state, reason=row.shortlist_reason)


def _shortlist_out(
    stored: object, current: ScopingPlan | None, places: Iterable[uuid.UUID] = ()
) -> ShortlistOut:
    """The latest shortlist proposal, as the longlist serves it (task 055, PG1).

    A row written before the shortlist existed holds ``{}``: no note, no
    provenance. The proposal is stale when it was made under another risk
    appetite than the current plan's, or when there is none yet (the caller
    only asks when a built longlist exists).

    Args:
        stored: ``longlist_result.shortlist``.
        current: The current approved plan, or ``None`` when it cannot be read.
        places: The options now on the shortlist, for ``note_stale``.

    Returns:
        The served proposal.
    """
    shortlist = _as_mapping(stored)
    provenance = dict(_as_mapping(shortlist.get("provenance")))
    note = shortlist.get("note")
    return ShortlistOut(
        note=note if isinstance(note, str) and note.strip() else None,
        provenance=provenance,
        stale=shortlist_proposal_stale(provenance, current),
        note_stale=note_stale(shortlist, places),
    )


def _plan_inputs_changed(current: ScopingPlan | None, built_from: ScopingPlan | None) -> bool:
    """Whether the current plan would build a different longlist (task 055, A6).

    Compares :func:`longlist_inputs` of the current approved plan with that of
    the plan version the longlist was built from. ``False`` when the current
    plan cannot be read; ``True`` when only the pinned plan cannot be, which
    is what the shortlist opener refuses as ``plan_stale``
    (:func:`~policy_atlas.api.longlist_start._refuse_shortlist`), so the
    screen offers the rebuild the server asks for.
    """
    if current is None:
        return False
    if built_from is None:
        return True
    return longlist_inputs(current) != longlist_inputs(built_from)


def _report_sections(
    conn: Connection, task_id: uuid.UUID, rows: Iterable[Any]
) -> dict[uuid.UUID, str]:
    """The report section each *from your evidence search* option came from (F3).

    ``suggest`` records it in its run's ``component.completed`` summary under
    ``report_sections`` (``{option_id: heading}``); the option row's
    ``created_by_run_id`` names that run.
    """
    wanted = {
        row.option_id: row.created_by_run_id
        for row in rows
        if row.origin == "from_evidence_search" and row.created_by_run_id is not None
    }
    if not wanted:
        return {}
    sections: dict[str, Any] = {}
    for (payload,) in conn.execute(
        select(event_log.c.payload)
        .where(event_log.c.task_id == task_id)
        .where(event_log.c.run_id.in_(set(wanted.values())))
        .where(event_log.c.event_type == "component.completed")
        .order_by(event_log.c.sequence)
    ):
        summary = _as_mapping(payload)
        if summary.get("component") == "suggest":
            sections.update(_as_mapping(summary.get("report_sections")))
    out: dict[uuid.UUID, str] = {}
    for oid in wanted:
        heading = sections.get(str(oid))
        if isinstance(heading, str) and heading.strip():
            out[oid] = heading
    return out


def _option_coverage(result: Any | None, option_id: uuid.UUID) -> Mapping[str, Any]:
    """The option's coverage in the result; an option added since has none yet."""
    if result is not None:
        coverage = _as_mapping(result.coverage).get(str(option_id))
        if isinstance(coverage, Mapping):
            return coverage
    return empty_coverage()


def _walk_of_run(conn: Connection, task_id: uuid.UUID, run_id: uuid.UUID) -> uuid.UUID | None:
    value = conn.execute(
        select(runs.c.capability_run_id).where(runs.c.run_id == run_id, runs.c.task_id == task_id)
    ).scalar_one_or_none()
    return value if isinstance(value, uuid.UUID) else None


@dataclass(frozen=True)
class _AddedSearch:
    """An option added since the build, read through its own option search.

    ``pending`` while that walk is running or paused; ``units`` once it has
    ended (empty when it found nothing): one row per intervention profile
    record the search found, with its document's snapshot fields.
    """

    pending: bool
    units: tuple[Any, ...] = ()


def _added_searches(
    conn: Connection,
    task_id: uuid.UUID,
    option_ids: Collection[uuid.UUID],
) -> dict[uuid.UUID, _AddedSearch]:
    """Each given option's latest parentless option search, and what it found.

    An option added after the build (the verb *add*, ``POST /options``) has an
    option search of its own — a walk with no parent under a ``targeted``
    intent record naming the option — but nothing assigns its records to the
    option until the next build. Until then the read model reads them
    straight from that scope: its latest intervention-profile roll-up (the
    records the profile wrote over the scope's screened-in documents, the set
    the longlist component reads), comparators left out. The longlist walk's
    own children are never read here: their records are the build's to assign.

    Args:
        conn: Open database connection. Read-only.
        task_id: The task.
        option_ids: The options to look up (those with no membership row and
            no coverage in the latest build).

    Returns:
        One entry per option that has such a search.
    """
    if not option_ids:
        return {}
    wanted = {str(oid) for oid in option_ids}
    walks = conn.execute(
        select(
            capability_run.c.status,
            capability_run.c.evidence_scope_id,
            evidence_scope.c.context["option_id"].astext.label("option_id"),
        )
        .select_from(
            capability_run.join(
                evidence_scope,
                (evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id)
                & (evidence_scope.c.task_id == capability_run.c.task_id),
            )
        )
        .where(capability_run.c.task_id == task_id)
        .where(parentless_walk())
        .where(evidence_scope.c.purpose == "targeted")
        .where(evidence_scope.c.context["option_id"].astext.in_(wanted))
        .order_by(capability_run.c.started_at.desc(), capability_run.c.capability_run_id.desc())
    ).all()
    latest: dict[uuid.UUID, Any] = {}
    for walk in walks:
        latest.setdefault(uuid.UUID(walk.option_id), walk)
    ended = {
        oid: walk.evidence_scope_id
        for oid, walk in latest.items()
        if walk.status not in run_status.ACTIVE
    }
    record_ids: dict[uuid.UUID, list[uuid.UUID]] = {}
    if ended:
        scopes = set(ended.values())
        rollups = conn.execute(
            select(extraction_result.c.evidence_scope_id, extraction_result.c.docs)
            .where(extraction_result.c.task_id == task_id)
            .where(extraction_result.c.evidence_scope_id.in_(scopes))
            .order_by(
                extraction_result.c.created_at.desc(),
                extraction_result.c.extraction_result_id.desc(),
            )
        )
        # Newest first, read lazily: stop once every scope has its roll-up.
        for rollup in rollups:
            if len(record_ids) == len(scopes):
                break
            if rollup.evidence_scope_id in record_ids:
                continue
            docs = rollup.docs if isinstance(rollup.docs, list) else []
            ids = record_ids_by_profile([d for d in docs if isinstance(d, Mapping)]).get(
                INTERVENTIONS_PROFILE_ID
            )
            if ids is None:
                continue
            parsed: list[uuid.UUID] = []
            for raw in ids:
                try:
                    parsed.append(uuid.UUID(str(raw)))
                except ValueError:
                    continue
            record_ids[rollup.evidence_scope_id] = parsed
    units_by_scope: dict[uuid.UUID, list[Any]] = {}
    all_ids = {rid for ids in record_ids.values() for rid in ids}
    if all_ids:
        # One extraction record can be listed by several searches' roll-ups
        # (a shared document): credit it to every scope that lists it.
        scopes_of: dict[uuid.UUID, list[uuid.UUID]] = {}
        for scope, ids in record_ids.items():
            for rid in ids:
                scopes_of.setdefault(rid, []).append(scope)
        ipr = intervention_profile_record
        rows = conn.execute(
            select(
                ipr.c.record_id,
                ipr.c.extraction_record_id,
                ipr.c.role,
                ipr.c.unit,
                ipr.c.setting,
                ipr.c.outcome,
                ipr.c.study_geography,
                ipr.c.unit_tag,
                ipr.c.outcome_tag,
                ipr.c.intervention,
                ipr.c.programme_name,
                ipr.c.study_country,
                ipr.c.created_at,
                source_extraction_record.c.task_source_snapshot_id,
                source_extraction_record.c.basis,
                source_snapshot.c.metadata,
                source_snapshot.c.source_locator,
            )
            .select_from(
                ipr.join(
                    source_extraction_record,
                    (source_extraction_record.c.extraction_record_id == ipr.c.extraction_record_id)
                    & (source_extraction_record.c.task_id == ipr.c.task_id),
                )
                .join(
                    task_source_snapshot,
                    (
                        task_source_snapshot.c.task_source_snapshot_id
                        == source_extraction_record.c.task_source_snapshot_id
                    )
                    & (task_source_snapshot.c.task_id == ipr.c.task_id),
                )
                .join(
                    source_snapshot,
                    source_snapshot.c.source_snapshot_id
                    == task_source_snapshot.c.source_snapshot_id,
                )
            )
            .where(ipr.c.task_id == task_id)
            .where(ipr.c.extraction_record_id.in_(all_ids))
            .where(ipr.c.role != "comparator")
            .order_by(source_extraction_record.c.task_source_snapshot_id, ipr.c.record_id)
        ).all()
        for row in rows:
            if row.role not in _DOCUMENT_ROLES:
                continue
            for scope in scopes_of[row.extraction_record_id]:
                units_by_scope.setdefault(scope, []).append(row)
    return {
        oid: _AddedSearch(
            pending=oid not in ended,
            units=tuple(units_by_scope.get(ended[oid], ())) if oid in ended else (),
        )
        for oid in latest
    }


def _search_labels(
    conn: Connection, task_id: uuid.UUID, searches: Iterable[_AddedSearch]
) -> dict[uuid.UUID, DocumentLabels]:
    """The labels of every document the given added searches found, in one read."""
    tss_ids = {unit.task_source_snapshot_id for search in searches for unit in search.units}
    return labels_for_snapshots(conn, task_id=task_id, tss_ids=tss_ids) if tss_ids else {}


def _member_documents(conn: Connection, task_id: uuid.UUID) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Each option's member documents in this task (task 058, round 14)."""
    documents: dict[uuid.UUID, set[uuid.UUID]] = {}
    for option_id, tss_id in conn.execute(
        select(option_membership.c.option_id, option_membership.c.task_source_snapshot_id).where(
            option_membership.c.task_id == task_id,
            option_membership.c.task_source_snapshot_id.is_not(None),
        )
    ).all():
        documents.setdefault(option_id, set()).add(tss_id)
    return documents


def _members_by_option(conn: Connection, task_id: uuid.UUID) -> set[uuid.UUID]:
    """The task's options that hold at least one membership row."""
    return {
        oid
        for (oid,) in conn.execute(
            select(option_membership.c.option_id)
            .where(option_membership.c.task_id == task_id)
            .distinct()
        )
    }


def _needs_search_read(
    rows: Iterable[Any], result: Any | None, members: set[uuid.UUID]
) -> list[uuid.UUID]:
    """Options with no membership row and no coverage in the latest build."""
    coverage = _as_mapping(result.coverage) if result is not None else {}
    return [
        row.option_id
        for row in rows
        if row.option_id not in members and str(row.option_id) not in coverage
    ]


def _search_coverage(
    conn: Connection,
    task_id: uuid.UUID,
    search: _AddedSearch,
    plan_outcomes: Sequence[str] = (),
    *,
    labels: Mapping[uuid.UUID, DocumentLabels],
    folds: Mapping[str, Mapping[str, str]] | None = None,
    where_country: str | None = None,
) -> Mapping[str, Any]:
    """An added option's coverage from its own search's records (DOI-collapsed).

    The list's stored folding maps give its kinds (task 046, amendment 3, S21);
    the plan's Where country leads its evaluated countries (amendment 4, S29).
    """
    if not search.units:
        return empty_coverage()
    return option_coverage(
        [
            CoverageMember(
                unit_kind="interventions",
                doc_key=document_key(
                    doi=normalise_doi(_as_mapping(unit.metadata)),
                    document_id=unit.task_source_snapshot_id,
                ),
                tss_id=unit.task_source_snapshot_id,
                role=unit.role,
                basis=unit.basis,
                flagged=False,
                unit=unit.unit,
                setting=unit.setting,
                outcome=unit.outcome,
                study_geography=unit.study_geography,
                intervention=unit.intervention,
                unit_tag=unit.unit_tag,
                outcome_tag=unit.outcome_tag,
                programme_name=unit.programme_name,
                study_country=unit.study_country,
                year=_year(_as_mapping(unit.metadata)),
            )
            for unit in search.units
        ],
        labels=labels,
        plan_outcomes=plan_outcomes,
        folds=folds,
        where_country=where_country,
    )


def _search_documents(
    search: _AddedSearch, context: _LineContext, labels: Mapping[uuid.UUID, DocumentLabels]
) -> list[_DocumentLine]:
    """An added option's documents from its own search, collapsed per document."""
    out: list[_DocumentEntry] = []
    for unit in search.units:
        tss_id = unit.task_source_snapshot_id
        metadata = _as_mapping(unit.metadata)
        label = labels.get(tss_id)
        evidence_type, tier = _label_fields(label)
        title = _title(metadata, unit.source_locator)
        out.append(
            (
                document_key(doi=normalise_doi(metadata), document_id=tss_id),
                OptionDocumentOut(
                    task_source_snapshot_id=tss_id,
                    title=title,
                    role=cast(Any, unit.role),
                    evidence_type=evidence_type,
                    tier=tier,
                    year=metadata_year(metadata),
                    authors=[author.name for author in _authorships(metadata)],
                    venue=_venue(metadata),
                ),
                label.quality_score if label is not None else None,
                (unit.study_country, unit.study_geography),
                _LineRecord(
                    record_id=unit.record_id,
                    role=unit.role,
                    created_at=unit.created_at,
                    programme_name=unit.programme_name,
                    unit=unit.unit,
                    outcome=unit.outcome,
                    outcome_tag=unit.outcome_tag,
                    study_country=unit.study_country,
                    study_geography=unit.study_geography,
                    setting=unit.setting,
                ),
            )
        )
    return _collapse_document_lines(out, context)


def _plan_outcomes(plan: ScopingPlan | None) -> list[str]:
    return [outcome.text for outcome in plan.outcomes] if plan is not None else []


def _plan_where_country(plan: ScopingPlan | None) -> str | None:
    """The plan's Where as one country's short name, or ``None`` (task 046, amendment 4, S29a)."""
    resolved = resolve_country(plan.where.text) if plan is not None else None
    return resolved[1] if resolved is not None else None


def _plan_target_unit(plan: ScopingPlan | None) -> str | None:
    """The plan's target unit as the folding call read it (place stripped)."""
    if plan is None:
        return None
    target_unit = longlist_plan_data(plan)["target_unit"]
    return target_unit if isinstance(target_unit, str) else None


def longlist_out(conn: Connection, task_id: uuid.UUID) -> LonglistOut | None:
    """Assemble the task's longlist, or ``None`` when no longlist exists.

    The latest ``longlist_result`` (by ``created_at``, the ``artefact_out``
    idiom) supplies the themes, the coverage and the run counts; every option
    row of the task is listed as it stands, so an option the user excluded or
    added since the build reads as it is now.

    Args:
        conn: Open database connection. Read-only.
        task_id: The options-scoping task.

    Returns:
        The longlist, or ``None`` (the route's 404) before the first build.
    """
    result = _latest_longlist_row(conn, task_id)
    if result is None:
        return None
    rows = _option_rows(conn, task_id)
    by_id = {row.option_id: row for row in rows}
    relations = _option_relations(conn, task_id, {row.option_id: row.name for row in rows})
    built_from = _scoping_plan_version(conn, task_id, int(result.plan_version))
    current = _scoping_plan_version(conn, task_id, None)
    current_plan = current[1] if current is not None else None

    themes: list[LonglistThemeOut] = []
    themed: list[uuid.UUID] = []
    documents_by_option = _member_documents(conn, task_id)
    for raw in result.themes if isinstance(result.themes, list) else []:
        theme = _as_mapping(raw)
        try:
            theme_id = uuid.UUID(str(theme.get("theme_id")))
        except ValueError:
            continue
        option_ids: list[uuid.UUID] = []
        for value in _string_list(theme.get("option_ids")):
            try:
                oid = uuid.UUID(value)
            except ValueError:
                continue
            if oid in by_id and oid not in themed:
                option_ids.append(oid)
                themed.append(oid)
        themes.append(
            LonglistThemeOut(
                theme_id=theme_id,
                name=str(theme.get("name") or ""),
                description=str(theme.get("description") or ""),
                option_ids=option_ids,
                # Each document once, however many of the theme's
                # options hold it; the count `evidence?theme=` lists.
                document_count=len(
                    set().union(*(documents_by_option.get(oid, set()) for oid in option_ids))
                ),
            )
        )
    themed_set = set(themed)
    unthemed = [row.option_id for row in rows if row.option_id not in themed_set]
    searches = _added_searches(
        conn, task_id, _needs_search_read(rows, result, _members_by_option(conn, task_id))
    )
    plan_outcomes = _plan_outcomes(built_from[1] if built_from else None)
    where_country = _plan_where_country(built_from[1] if built_from else None)
    folds = stored_folds(result.option_profile)
    sections = _report_sections(conn, task_id, rows)
    merged = _also_found_as(conn, task_id)
    search_labels = _search_labels(conn, task_id, searches.values())
    measure_names = _measure_names(conn, task_id, rows)
    assessments = latest_assessments(
        conn, task_id=task_id, design_versions={row.option_id: row.design_version for row in rows}
    )
    assessment_runs = _assessment_runs(conn, task_id) if assessments else {}

    def coverage_of(oid: uuid.UUID) -> Mapping[str, Any]:
        search = searches.get(oid)
        if search is not None:
            return _search_coverage(
                conn,
                task_id,
                search,
                plan_outcomes,
                labels=search_labels,
                folds=folds,
                where_country=where_country,
            )
        return _option_coverage(result, oid)

    options = [
        OptionSummaryOut(
            **_option_summary_fields(
                by_id[oid],
                coverage_of(oid),
                relations.get(oid, []),
                _design_record(result, "judgements", by_id[oid]),
                _design_record(result, "option_profile", by_id[oid]),
                search_pending=oid in searches and searches[oid].pending,
                from_section=sections.get(oid),
                also_found_as=merged.get(oid),
                lever_reason=_lever_reason(result, oid),
                outcomes_total=len(plan_outcomes),
                where_country=where_country,
                measure_names=measure_names,
                assessment=assessments.get(oid),
                assessment_runs=assessment_runs,
            )
        )
        for oid in [*themed, *unthemed]
    ]
    counts = LonglistCountsOut(
        options=len(rows),
        themes=len(themes),
        included=sum(1 for row in rows if row.state == "included"),
        excluded=sum(1 for row in rows if row.state == "excluded"),
        no_in_scope=sum(1 for row in rows if row.state == "included" and row.no_in_scope_evidence),
        none_fits=sum(
            1
            for row in rows
            if row.primary_lever_type is None and row.lever_none_fits_reason is not None
        ),
    )
    taxonomy = _as_mapping(result.provenance).get("taxonomy_version")
    return LonglistOut(
        run_id=result.run_id,
        capability_run_id=_walk_of_run(conn, task_id, result.run_id),
        plan_version=int(result.plan_version),
        counts=counts,
        themes=themes,
        unthemed_option_ids=unthemed,
        options=options,
        lever_types=list(LEVER_TYPE_KEYS),
        lever_type_definitions=[
            LeverTypeOut(key=lever.key, definition=lever.definition) for lever in LEVER_TYPES
        ],
        # ponytail: the current taxonomy only; no v1-typed list was ever deployed.
        lever_type_definitions_by_version={
            TAXONOMY_VERSION: [
                LeverTypeOut(key=lever.key, definition=lever.definition) for lever in LEVER_TYPES
            ]
        },
        taxonomy_version=taxonomy if isinstance(taxonomy, str) else TAXONOMY_VERSION,
        shortlist=_shortlist_out(
            result.shortlist,
            current_plan,
            [
                row.option_id
                for row in rows
                if row.shortlist_state in PLACE_STATES and row.merged_into_option_id is None
            ],
        ),
        plan_inputs_changed=_plan_inputs_changed(
            current_plan, built_from[1] if built_from else None
        ),
        question=current_plan.question if current_plan else None,
        where=current_plan.where.text if current_plan else None,
        risk_appetite=current_plan.risk_appetite if current_plan else None,
    )


def _constraint_order(constraint_id: str) -> tuple[int, int, str]:
    """Requirements by number, then the three screens, then anything else."""
    prefix, _, number = constraint_id.partition("-")
    if prefix == "req" and number.isdigit():
        return 0, int(number), constraint_id
    if constraint_id in _SCREEN_ORDER:
        return 1, _SCREEN_ORDER.index(constraint_id), constraint_id
    if prefix == "pref" and number.isdigit():
        return 2, int(number), constraint_id
    return 3, 0, constraint_id


def _judgements_out(record: Mapping[str, Any]) -> list[JudgementOut]:
    out: list[JudgementOut] = []
    for constraint_id in sorted(record, key=_constraint_order):
        if constraint_id in (LONGLIST_IN_SCOPE_KEY, LONGLIST_AUTHORITY_KEY):
            continue
        entry = _as_mapping(record[constraint_id])
        verdict = entry.get("verdict")
        if verdict not in _VERDICTS:
            continue
        out.append(
            JudgementOut(
                constraint_id=constraint_id,
                constraint_text=str(entry.get("constraint_text") or constraint_id),
                verdict=cast(Any, verdict),
                reason=str(entry.get("reason") or ""),
            )
        )
    return out


def _guesses_out(record: Mapping[str, Any]) -> list[GuessOut]:
    out: list[GuessOut] = []
    for constraint_id in sorted(record, key=_constraint_order):
        entry = _as_mapping(record[constraint_id])
        leaning = entry.get("leaning")
        guess = entry.get("guess")
        if leaning not in _LEANINGS or not isinstance(guess, str):
            continue
        out.append(
            GuessOut(
                constraint_id=constraint_id,
                constraint_text=str(entry.get("constraint_text") or constraint_id),
                guess=guess,
                leaning=cast(Any, leaning),
            )
        )
    return out


def _evidence_profile(coverage: Mapping[str, Any]) -> EvidenceProfileOut:
    return EvidenceProfileOut(
        outcome_counts=_outcome_counts_out(coverage.get("outcome_counts")),
    )


def _design_out(row: Any) -> OptionDesignOut:
    raw = _as_mapping(row.design)
    return OptionDesignOut(
        name=str(raw.get("name") or row.name),
        description=str(raw.get("description") or row.description),
        design_features=_string_list(raw.get("design_features")),
        outcomes_served=_string_list(raw.get("outcomes_served")) or _string_list(row.outcomes),
        assumed=_string_list(raw.get("assumed")),
        version=int(row.design_version),
    )


def _label_fields(label: DocumentLabels | None) -> tuple[str | None, str | None]:
    if label is None or label.provenance == "absent":
        return None, None
    return label.evidence_type, appraisal_label(label.quality_score, unrated=label.unrated)


def _option_documents(
    conn: Connection, task_id: uuid.UUID, members: Sequence[Any], context: _LineContext
) -> list[_DocumentLine]:
    """The documents behind an option, one per document (DOI twins collapsed, R67).

    Own records resolve through this task's document row; a linked task's
    finding resolves through the source task's document row (the reach the
    longlist component already has through the link) and, where the task
    holds the same snapshot, this task's row for its labels. Each line
    carries its first member record's fields (task 046, amendment 4, S30).
    ``members`` are the option's membership rows.
    """
    if not members:
        return []
    own_ids = [m.unit_id for m in members if m.unit_kind == "interventions"]
    records = (
        {
            row.record_id: row
            for row in conn.execute(
                select(
                    intervention_profile_record.c.record_id,
                    intervention_profile_record.c.role,
                    intervention_profile_record.c.study_geography,
                    intervention_profile_record.c.study_country,
                    intervention_profile_record.c.unit,
                    intervention_profile_record.c.setting,
                    intervention_profile_record.c.outcome,
                    intervention_profile_record.c.outcome_tag,
                    intervention_profile_record.c.programme_name,
                    intervention_profile_record.c.created_at,
                )
                .where(intervention_profile_record.c.task_id == task_id)
                .where(intervention_profile_record.c.record_id.in_(own_ids))
            )
        }
        if own_ids
        else {}
    )
    linked = [m for m in members if m.unit_kind in _LINKED_FINDING_ROLE]
    findings: dict[tuple[uuid.UUID, uuid.UUID], Any] = {}
    if linked:
        fru = finding_reference_union
        source_tss = task_source_snapshot.alias("source_tss")
        for row in conn.execute(
            select(
                fru.c.finding_id,
                fru.c.task_id,
                fru.c.kind,
                fru.c.study_geography,
                source_snapshot.c.source_snapshot_id,
                source_snapshot.c.metadata,
                source_snapshot.c.source_locator,
            )
            .select_from(
                fru.join(
                    source_extraction_record,
                    (source_extraction_record.c.extraction_record_id == fru.c.extraction_record_id)
                    & (source_extraction_record.c.task_id == fru.c.task_id),
                )
                .join(
                    source_tss,
                    (
                        source_tss.c.task_source_snapshot_id
                        == source_extraction_record.c.task_source_snapshot_id
                    )
                    & (source_tss.c.task_id == fru.c.task_id),
                )
                .join(
                    source_snapshot,
                    source_snapshot.c.source_snapshot_id == source_tss.c.source_snapshot_id,
                )
            )
            .where(fru.c.task_id.in_({m.unit_task_id for m in linked}))
            .where(fru.c.finding_id.in_([m.unit_id for m in linked]))
            # Only a task this one is linked from: a membership row's
            # task id is not trusted on its own.
            .where(
                select(task_link.c.link_id)
                .where(task_link.c.target_task_id == task_id)
                .where(task_link.c.source_task_id == fru.c.task_id)
                .exists()
            )
        ):
            findings[(row.task_id, row.finding_id)] = row
    own_by_snapshot = (
        {
            row.source_snapshot_id: row.task_source_snapshot_id
            for row in conn.execute(
                select(
                    task_source_snapshot.c.source_snapshot_id,
                    task_source_snapshot.c.task_source_snapshot_id,
                )
                .where(task_source_snapshot.c.task_id == task_id)
                .where(
                    task_source_snapshot.c.source_snapshot_id.in_(
                        {row.source_snapshot_id for row in findings.values()}
                    )
                )
            )
        }
        if findings
        else {}
    )
    member_tss = {m.task_source_snapshot_id for m in members if m.task_source_snapshot_id}
    documents = (
        {
            row.task_source_snapshot_id: row
            for row in conn.execute(
                select(
                    task_source_snapshot.c.task_source_snapshot_id,
                    source_snapshot.c.metadata,
                    source_snapshot.c.source_locator,
                )
                .select_from(
                    task_source_snapshot.join(
                        source_snapshot,
                        source_snapshot.c.source_snapshot_id
                        == task_source_snapshot.c.source_snapshot_id,
                    )
                )
                .where(task_source_snapshot.c.task_id == task_id)
                .where(task_source_snapshot.c.task_source_snapshot_id.in_(member_tss))
            )
        }
        if member_tss
        else {}
    )
    labels = labels_for_snapshots(
        conn, task_id=task_id, tss_ids=member_tss | set(own_by_snapshot.values())
    )

    out: list[_DocumentEntry] = []
    for member in members:
        if member.unit_kind == "interventions":
            record = records.get(member.unit_id)
            document = documents.get(member.task_source_snapshot_id)
            if record is None or document is None or record.role not in _DOCUMENT_ROLES:
                continue
            tss_id = member.task_source_snapshot_id
            label = labels.get(tss_id)
            role, geography = record.role, record.study_geography
            country: str | None = record.study_country
            metadata, locator = _as_mapping(document.metadata), document.source_locator
            doc_id: uuid.UUID = tss_id
            line_record: _LineRecord | None = _LineRecord(
                record_id=record.record_id,
                role=record.role,
                created_at=record.created_at,
                programme_name=record.programme_name,
                unit=record.unit,
                outcome=record.outcome,
                outcome_tag=record.outcome_tag,
                study_country=record.study_country,
                study_geography=record.study_geography,
                setting=record.setting,
            )
        else:
            finding = findings.get((member.unit_task_id, member.unit_id))
            if finding is None:
                continue
            tss_id = own_by_snapshot.get(finding.source_snapshot_id)
            label = labels.get(tss_id) if tss_id is not None else None
            role, geography = _LINKED_FINDING_ROLE[member.unit_kind], finding.study_geography
            country = None  # a linked finding carries no study_country
            metadata, locator = _as_mapping(finding.metadata), finding.source_locator
            doc_id = tss_id if tss_id is not None else finding.source_snapshot_id
            line_record = None  # a linked finding has no intervention record
        evidence_type, tier = _label_fields(label)
        title = _title(metadata, locator)
        out.append(
            (
                document_key(doi=normalise_doi(metadata), document_id=doc_id),
                OptionDocumentOut(
                    task_source_snapshot_id=tss_id,
                    title=title,
                    role=cast(Any, role),
                    evidence_type=evidence_type,
                    tier=tier,
                    year=metadata_year(metadata),
                    authors=[author.name for author in _authorships(metadata)],
                    venue=_venue(metadata),
                ),
                label.quality_score if label is not None else None,
                (country, geography),
                line_record,
            )
        )
    return _collapse_document_lines(out, context)


def _place_documents(lines: Sequence[_DocumentLine]) -> list[PlaceDocument]:
    """The evaluating documents of an option's lines, as the place sentences read them (S31).

    The read side's input builder: each ``evaluated`` line with its first
    record's words, its top level resolved to one display name.
    """
    out: list[PlaceDocument] = []
    for line in lines:
        doc = line.document
        if doc.role != "evaluated":
            continue
        out.append(
            PlaceDocument(
                doc_key=str(doc.task_source_snapshot_id or doc.title),
                role=doc.role,
                place=place_name(doc.place or NOT_STATED),
                programme_name=doc.programme_name,
                unit=line.unit,
                tried_on_kind=doc.tried_on_kind,
                setting=line.setting,
                outcome=line.outcome,
                measured=doc.measured,
                study_geography=line.study_geography,
                place_detail=doc.place_detail,
                tier=doc.tier,
                quality_score=line.quality_score,
                evidence_type=doc.evidence_type,
                year=doc.year,
                title=doc.title,
            )
        )
    return out


def _place_sentences_out(
    stored: object,
    lines: Sequence[_DocumentLine],
    *,
    where_country: str | None,
    target_unit: str | None = None,
) -> list[PlaceSentenceOut]:
    """The card's place sentences (task 046, amendment 4, R80; S31; PA4-15).

    The coverage's stored ``place_sentences`` when it holds the key; else
    (an added option read from its own search, a row the profile step has not
    run on) template sentences built from the option's document lines now,
    ``generated`` false. No model runs on a read.
    """
    if isinstance(stored, list):
        out: list[PlaceSentenceOut] = []
        for entry in stored:
            if not isinstance(entry, Mapping):
                continue
            place, sentence = entry.get("place"), entry.get("sentence")
            if not isinstance(place, str) or not isinstance(sentence, str):
                continue
            out.append(
                PlaceSentenceOut(
                    place=place,
                    sentence=sentence,
                    generated=entry.get("generated") is True,
                    where=entry.get("where") is True,
                )
            )
        return out
    return [
        PlaceSentenceOut(
            place=group.place,
            sentence=template_sentence(group, target_unit=target_unit),
            generated=False,
            where=group.is_where,
        )
        for group in group_places(_place_documents(lines), where_country=where_country)
    ]


#: A child walk's status → the option row's search status.
_SEARCH_STATUS: dict[str, OptionSearchStatus] = {
    "running": "searching",
    "paused": "searching",
    "succeeded": "searched",
    "degraded": "searched",
    "failed": "failed",
    "aborted": "failed",
    "interrupted": "failed",
}


def options_out(conn: Connection, task_id: uuid.UUID) -> OptionsOut:
    """Every option row of the task, each with where its own search stands (task 058, N22).

    Served while the longlist is being built, so it reads the option rows and
    the option searches only, never the longlist result. An option's search
    is the most recent walk under a ``targeted`` intent record naming the
    option (a longlist walk's child, or the walk *add* opened); ``found`` is
    the acquire count of that walk's latest acquire completion.

    Args:
        conn: Open database connection. Read-only.
        task_id: The task. Only its own options are read.

    Returns:
        The rows oldest first, or an empty list before any option exists.
    """
    rows = conn.execute(
        select(
            option.c.option_id,
            option.c.name,
            option.c.description,
            option.c.origin,
            option.c.state,
            option.c.merged_into_option_id,
        )
        .where(option.c.task_id == task_id)
        .order_by(option.c.created_at, option.c.option_id)
    ).all()
    if not rows:
        return OptionsOut()
    option_key = evidence_scope.c.context["option_id"].astext
    walks = conn.execute(
        select(capability_run.c.capability_run_id, capability_run.c.status, option_key)
        .select_from(
            capability_run.join(
                evidence_scope,
                (evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id)
                & (evidence_scope.c.task_id == capability_run.c.task_id),
            )
        )
        .where(capability_run.c.task_id == task_id)
        .where(evidence_scope.c.purpose == "targeted")
        .where(option_key.in_([str(row.option_id) for row in rows]))
        .order_by(capability_run.c.started_at.desc(), capability_run.c.capability_run_id.desc())
    ).all()
    latest: dict[str, tuple[uuid.UUID, str]] = {}
    for walk_id, status, option_id in walks:
        latest.setdefault(option_id, (walk_id, status))
    acquired: dict[uuid.UUID, int] = {}
    if latest:
        completions = conn.execute(
            select(runs.c.capability_run_id, event_log.c.payload["acquired"].astext)
            .select_from(
                event_log.join(
                    runs,
                    (runs.c.run_id == event_log.c.run_id) & (runs.c.task_id == event_log.c.task_id),
                )
            )
            .where(event_log.c.task_id == task_id)
            .where(event_log.c.event_type == "component.completed")
            .where(event_log.c.payload["component"].astext == "acquire")
            .where(runs.c.capability_run_id.in_([walk_id for walk_id, _ in latest.values()]))
            .order_by(event_log.c.sequence.desc())
        )
        for walk_id, value in completions:
            if walk_id in acquired:
                continue
            try:
                acquired[walk_id] = int(value)
            except (TypeError, ValueError):
                continue
    options: list[OptionProgressOut] = []
    for row in rows:
        search = latest.get(str(row.option_id))
        options.append(
            OptionProgressOut(
                option_id=row.option_id,
                name=row.name,
                description=row.description,
                origin=row.origin,
                state=row.state,
                merged_into_option_id=row.merged_into_option_id,
                search_status=(
                    "queued" if search is None else _SEARCH_STATUS.get(search[1], "searching")
                ),
                found=acquired.get(search[0]) if search is not None else None,
            )
        )
    return OptionsOut(options=options)


def option_out(conn: Connection, task_id: uuid.UUID, option_id: uuid.UUID) -> OptionOut | None:
    """Assemble one option's card, or ``None`` when the task holds no such option.

    Assembled from the passes' outputs, no writer (D15): the option row, its
    coverage, judgements and guesses in the latest ``longlist_result`` for
    its current design version (D10), and its membership rows. An option
    added since the last build reads with an empty profile.

    Args:
        conn: Open database connection. Read-only.
        task_id: The options-scoping task.
        option_id: The option. A merged duplicate's id reads as its kept
            option's card, so a link to it keeps working.

    Returns:
        The card, or ``None`` (the route's 404).
    """
    kept = conn.execute(
        select(option.c.merged_into_option_id).where(
            option.c.task_id == task_id, option.c.option_id == option_id
        )
    ).scalar_one_or_none()
    if kept is not None:
        option_id = kept
    rows = _option_rows(conn, task_id, option_id)
    if not rows:
        return None
    row = rows[0]
    result = _latest_longlist_row(conn, task_id)
    names = {
        oid: name
        for oid, name in conn.execute(
            select(option.c.option_id, option.c.name).where(option.c.task_id == task_id)
        )
    }
    relations = _option_relations(conn, task_id, names).get(option_id, [])
    judgements = _design_record(result, "judgements", row)
    plan_row = _scoping_plan_version(
        conn, task_id, int(result.plan_version) if result is not None else None
    )
    plan = plan_row[1] if plan_row is not None else None
    plan_outcomes = _plan_outcomes(plan)
    context = _line_context(result.option_profile if result is not None else None, plan_outcomes)
    members = list(
        conn.execute(
            select(option_membership)
            .where(option_membership.c.task_id == task_id)
            .where(option_membership.c.option_id == option_id)
        )
    )
    search = _added_searches(
        conn, task_id, _needs_search_read(rows, result, {m.option_id for m in members})
    ).get(option_id)
    target_unit, where_country = _plan_target_unit(plan), _plan_where_country(plan)
    if search is not None:
        labels = _search_labels(conn, task_id, [search])
        coverage = _search_coverage(
            conn,
            task_id,
            search,
            plan_outcomes,
            labels=labels,
            folds=stored_folds(result.option_profile if result is not None else None),
            where_country=where_country,
        )
        lines = _search_documents(search, context, labels)
    else:
        coverage = _option_coverage(result, option_id)
        lines = _option_documents(conn, task_id, members, context)
    documents = [line.document for line in lines]
    place_sentences = _place_sentences_out(
        coverage.get(PLACE_SENTENCES_KEY),
        lines,
        target_unit=target_unit,
        where_country=where_country,
    )
    design = _design_out(row)
    return OptionOut(
        **_option_summary_fields(
            row,
            coverage,
            relations,
            judgements,
            _design_record(result, "option_profile", row),
            search_pending=search is not None and search.pending,
            from_section=_report_sections(conn, task_id, rows).get(option_id),
            also_found_as=_also_found_as(conn, task_id, option_id).get(option_id),
            lever_reason=_lever_reason(result, option_id),
            outcomes_total=len(plan_outcomes),
            where_country=where_country,
            measure_names=_measure_names(conn, task_id, [row]),
            assessment=latest_assessments(
                conn, task_id=task_id, design_versions={option_id: row.design_version}
            ).get(option_id),
            assessment_runs=_assessment_runs(conn, task_id),
        ),
        design=design,
        design_features=list(design.design_features),
        evidence=_evidence_profile(coverage),
        judgements=_judgements_out(judgements),
        guesses=_guesses_out(_design_record(result, "guesses", row)),
        in_scope=_in_scope_out(judgements),
        documents=documents,
        run_id=result.run_id if result is not None else None,
        capability_run_id=(
            _walk_of_run(conn, task_id, result.run_id) if result is not None else None
        ),
        plan_version=int(result.plan_version) if result is not None else None,
        place_sentences=place_sentences,
    )

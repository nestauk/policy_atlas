"""Citations for the live report as each section is checked.

In plain terms: while the report is written, the page shows each finished
section before the whole report is saved. This module gives that finished
section its citation markers: for each source a checked claim cites, the
claim's stretch of text, the source's reference number, its title and the
checker's verdict, so the page can show ``[3]`` where the saved report will.

The reference numbers follow the rule the saved report's read model uses
(``api/read_models/repository.py``, ``artefact_out``): one number per
document, the document being the task's source (else the cited snapshot when
no task source holds it), numbered from 1 in order of first citation. Both
sides walk the citations in one fixed order: sections in the order the run
saves them (body sections as written, then the key findings, then the case
studies); within a section, claims by their span (start, then end); within a
claim, citations by chunk id, then quote. One :class:`ReferenceNumbering`
lives for one synthesis run and numbers the sections in the order they are
saved, so a number once given never changes during the run.

Each entry also carries the ids the saved report will give the citation and
its claim, and the checked quote, taken from the section's rows the run holds
in memory until it saves the whole report, so the page can show a citation's
context and its provenance sheet before the report is committed.
"""

from __future__ import annotations

import html
import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Protocol, cast

from sqlalchemy import or_, select
from sqlalchemy.engine import Connection

from policy_atlas.core.schema import (
    chunk,
    source_snapshot,
    task_source_snapshot,
)
from policy_atlas.evidence_search.synthesis.synthesis_tools import (
    ConnectionFactory,
    reading,
    source_short_name,
)

#: The title the read model gives a source whose record is missing.
UNKNOWN_SOURCE = "Unknown source"

#: A section's saved ids: ``(claim start, claim end, chunk id, quote)`` to the
#: ``(citation id, claim id)`` pairs of the citations with that key, in id order.
SavedIds = dict[tuple[int, int, uuid.UUID, str], list[tuple[str, str]]]


def saved_ids(
    block_id: str | uuid.UUID,
    *,
    units: Iterable[Mapping[str, Any]],
    annotations: Iterable[Mapping[str, Any]],
    citations: Iterable[Mapping[str, Any]],
) -> SavedIds:
    """The ids a section's citations and claims are saved under, from the rows to save.

    A claim's span is unique in its block (claims never overlap), so the key
    finds the claim's row; two citations of one claim with the same chunk and
    quote take their ids in id order, the read model's order.

    Args:
        block_id: The section's block.
        units: ``addressable_unit`` rows (``unit_id``, ``block_id``, ``locator``).
        annotations: ``annotation`` rows (``annotation_id``, ``block_id``, ``unit_id``).
        citations: ``citation`` rows (``citation_id``, ``annotation_id``,
            ``chunk_id``, ``quote``).

    Returns:
        The section's ids by claim span, chunk and quote.
    """
    block = uuid.UUID(str(block_id))
    locator_by_unit = {row["unit_id"]: row["locator"] for row in units if row["block_id"] == block}
    unit_by_annotation = {
        row["annotation_id"]: row["unit_id"]
        for row in annotations
        if row["block_id"] == block and row["unit_id"] in locator_by_unit
    }
    saved: SavedIds = {}
    for row in sorted(citations, key=lambda row: row["citation_id"]):
        unit_id = unit_by_annotation.get(row["annotation_id"])
        if unit_id is None:
            continue
        locator = locator_by_unit[unit_id]
        locator = locator if isinstance(locator, Mapping) else {}
        start, end = locator.get("start"), locator.get("end")
        if not isinstance(start, int) or not isinstance(end, int):
            continue
        saved.setdefault((start, end, row["chunk_id"], row["quote"]), []).append(
            (str(row["citation_id"]), str(unit_id))
        )
    return saved


class _CitationRow(Protocol):
    @property
    def chunk_id(self) -> str: ...

    @property
    def quote(self) -> str: ...


class _Claim(Protocol):
    @property
    def span(self) -> tuple[int, int] | None: ...

    @property
    def verdict(self) -> str | None: ...

    @property
    def rationale(self) -> str | None: ...

    @property
    def citation_rows(self) -> Sequence[_CitationRow]: ...


def _title(metadata: Mapping[str, Any], locator: str | None) -> str:
    """Name a source as the read model's ``_title`` does (title, else locator)."""
    title = metadata.get("title")
    if isinstance(title, str) and title:
        return html.unescape(title)
    return locator or UNKNOWN_SOURCE


class ReferenceNumbering:
    """Number a run's cited sources as the saved report will, section by section.

    Args:
        source: A connection to read on, or a factory of short reads.
        task_id: The task whose sources are cited.
    """

    def __init__(self, source: Connection | ConnectionFactory, *, task_id: uuid.UUID) -> None:
        self._source = source
        self._task_id = task_id
        self._numbers: dict[uuid.UUID, int] = {}

    def citations(
        self, claims: Sequence[_Claim], *, saved: SavedIds | None = None
    ) -> list[dict[str, Any]]:
        """Give one section's checked claims their citation entries, numbering new sources.

        Call once per section, in the order the sections are saved (body
        sections as written, then the key findings, then the case studies).

        Args:
            claims: The section's claims as persisted (each with its bound
                ``span`` into the section prose, its ``citation_rows`` and
                its ``verdict``).
            saved: The ids the section's rows are saved under
                (:func:`saved_ids`). When given, each entry carries the
                ``citation_id`` and ``claim_id`` (the claim's addressable-unit
                id, the id the committed report's claim carries); otherwise
                both are ``None``.

        Returns:
            One entry per citation row, claims by span and each claim's
            citations by chunk id then quote (the read model's order):
            ``start``, ``end`` (the
            claim's span), ``n``, ``source_id`` (the task source id as a
            string, or ``None``), ``title``, ``citation_id`` and ``claim_id`` (strings, or
            ``None`` without a saved row to match), ``chunk_id`` (the cited
            chunk, a string; the chunks are committed long before the report,
            so the page reads the passage by chunk and quote while the report
            is still being written) and ``quote``. A
            citation whose chunk is unknown is left out, as the read model
            leaves it out.
        """
        chunk_ids: set[uuid.UUID] = set()
        for claim in claims:
            for row in claim.citation_rows:
                chunk_ids.add(uuid.UUID(str(row.chunk_id)))
        if not chunk_ids:
            return []
        with reading(self._source) as conn:
            return self._entries(conn, claims, chunk_ids, saved or {})

    def _entries(
        self,
        conn: Connection,
        claims: Sequence[_Claim],
        chunk_ids: set[uuid.UUID],
        saved: SavedIds,
    ) -> list[dict[str, Any]]:
        snapshot_by_chunk = {
            row.chunk_id: row.source_snapshot_id
            for row in conn.execute(
                select(chunk.c.chunk_id, chunk.c.source_snapshot_id).where(
                    chunk.c.chunk_id.in_(chunk_ids)
                )
            )
        }
        snapshots = set(snapshot_by_chunk.values())
        snapshot_to_tss: dict[uuid.UUID, uuid.UUID] = {}
        tss_to_envelope: dict[uuid.UUID, uuid.UUID] = {}
        if snapshots:
            for row in conn.execute(
                select(
                    task_source_snapshot.c.task_source_snapshot_id,
                    task_source_snapshot.c.source_snapshot_id,
                    task_source_snapshot.c.full_text_snapshot_id,
                ).where(
                    task_source_snapshot.c.task_id == self._task_id,
                    or_(
                        task_source_snapshot.c.source_snapshot_id.in_(snapshots),
                        task_source_snapshot.c.full_text_snapshot_id.in_(snapshots),
                    ),
                )
            ):
                snapshot_to_tss[row.source_snapshot_id] = row.task_source_snapshot_id
                tss_to_envelope[row.task_source_snapshot_id] = row.source_snapshot_id
                if row.full_text_snapshot_id is not None:
                    snapshot_to_tss[row.full_text_snapshot_id] = row.task_source_snapshot_id

        def envelope_of(snapshot_id: uuid.UUID) -> uuid.UUID:
            # Bibliographic authority is the document's envelope snapshot,
            # as in the read model.
            tss_id = snapshot_to_tss.get(snapshot_id)
            return tss_to_envelope.get(tss_id, snapshot_id) if tss_id is not None else snapshot_id

        envelopes = {envelope_of(snapshot_id) for snapshot_id in snapshots}
        titles = {
            row.source_snapshot_id: _title(
                row.metadata if isinstance(row.metadata, Mapping) else {},
                row.source_locator,
            )
            for row in conn.execute(
                select(
                    source_snapshot.c.source_snapshot_id,
                    source_snapshot.c.metadata,
                    source_snapshot.c.source_locator,
                ).where(source_snapshot.c.source_snapshot_id.in_(envelopes))
            )
        }
        remaining = {key: list(ids) for key, ids in saved.items()}
        entries: list[dict[str, Any]] = []
        spanned = sorted(
            (claim for claim in claims if claim.span is not None),
            key=lambda claim: cast("tuple[int, int]", claim.span),
        )
        for claim in spanned:
            start, end = cast("tuple[int, int]", claim.span)
            rows = sorted(
                claim.citation_rows,
                key=lambda row: (uuid.UUID(str(row.chunk_id)), row.quote),
            )
            for cited in rows:
                snapshot_id = snapshot_by_chunk.get(uuid.UUID(str(cited.chunk_id)))
                if snapshot_id is None:
                    continue
                tss_id = snapshot_to_tss.get(snapshot_id)
                # Reference identity is the document, not the snapshot.
                doc_key = tss_id if tss_id is not None else snapshot_id
                if doc_key not in self._numbers:
                    self._numbers[doc_key] = len(self._numbers) + 1
                ids = remaining.get((start, end, uuid.UUID(str(cited.chunk_id)), cited.quote))
                citation_id, claim_id = ids.pop(0) if ids else (None, None)
                entries.append(
                    {
                        "start": start,
                        "end": end,
                        "n": self._numbers[doc_key],
                        "source_id": str(tss_id) if tss_id is not None else None,
                        "title": titles.get(envelope_of(snapshot_id), UNKNOWN_SOURCE),
                        "citation_id": citation_id,
                        "claim_id": claim_id,
                        "chunk_id": str(cited.chunk_id),
                        "quote": cited.quote,
                    }
                )
        return entries

    def claim_verdicts(
        self, claims: Sequence[_Claim], *, saved: SavedIds | None = None
    ) -> list[dict[str, Any]]:
        """One section's checked claims with the checker's verdict.

        The verdict is the claim's, not a citation's: one entry per spanned
        claim that cites, in span order.

        Args:
            claims: The section's claims as persisted.
            saved: The ids the section's rows are saved under
                (:func:`saved_ids`); when given, each entry carries the
                claim's id.

        Returns:
            ``claim_id`` (string, or ``None``), ``start``, ``end``, ``tier``
            (the verdict, or ``None`` when not checked) and ``rationale``.
        """
        claim_ids: dict[tuple[int, int], str] = {}
        for (start, end, _chunk, _quote), ids in (saved or {}).items():
            if ids:
                claim_ids.setdefault((start, end), ids[0][1])
        entries: list[dict[str, Any]] = []
        for claim in sorted(
            (claim for claim in claims if claim.span is not None and claim.citation_rows),
            key=lambda claim: cast("tuple[int, int]", claim.span),
        ):
            start, end = cast("tuple[int, int]", claim.span)
            entries.append(
                {
                    "claim_id": claim_ids.get((start, end)),
                    "start": start,
                    "end": end,
                    "tier": claim.verdict if isinstance(claim.verdict, str) else None,
                    "rationale": claim.rationale if isinstance(claim.rationale, str) else None,
                }
            )
        return entries


def source_names(
    conn: Connection, *, task_id: uuid.UUID, source_ids: Sequence[str]
) -> dict[str, tuple[str, str]]:
    """Name a task's sources for the live page: short name and reference title.

    Args:
        conn: Open database connection.
        task_id: The task whose sources are named.
        source_ids: Task source ids (strings); ids that are not this task's
            sources, or not ids at all, are left out.

    Returns:
        ``{source_id: (short_name, title)}``: the short name as the page's
        "Drawing on" line gives it ("Smith 2023") and the title as the saved
        report's references give it.
    """
    wanted: list[uuid.UUID] = []
    for source_id in source_ids:
        try:
            wanted.append(uuid.UUID(str(source_id)))
        except ValueError:
            continue
    if not wanted:
        return {}
    rows = conn.execute(
        select(
            task_source_snapshot.c.task_source_snapshot_id,
            source_snapshot.c.metadata,
            source_snapshot.c.source_locator,
        )
        .join(
            source_snapshot,
            source_snapshot.c.source_snapshot_id == task_source_snapshot.c.source_snapshot_id,
        )
        .where(
            task_source_snapshot.c.task_id == task_id,
            task_source_snapshot.c.task_source_snapshot_id.in_(wanted),
        )
    )
    names: dict[str, tuple[str, str]] = {}
    for row in rows:
        metadata = row.metadata if isinstance(row.metadata, Mapping) else {}
        names[str(row.task_source_snapshot_id)] = (
            source_short_name(metadata, row.source_locator),
            _title(metadata, row.source_locator),
        )
    return names
